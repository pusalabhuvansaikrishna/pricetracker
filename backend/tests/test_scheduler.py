import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.models import MonitoringConfiguration, MonitoringExecutionLog, PriceObservation, Product
from app.providers.base import ProviderNetworkError, RateLimitedError
from app.services import monitoring
from app.services.scheduler import MonitoringScheduler, compute_next_run
from app.services.tracking import CheckOutcome
from tests.conftest import amazon_offer, amazon_snapshot
from tests.test_tracking_and_stats import AMZ_URL, register


def now():
    return datetime.now(UTC)


def cfg(c, pid):
    with c.db.session_factory() as s:
        return s.scalar(select(MonitoringConfiguration).where(MonitoringConfiguration.product_id == pid))


def set_cfg(c, pid, **values):
    with c.db.session_factory() as s:
        s.execute(update(MonitoringConfiguration).where(MonitoringConfiguration.product_id == pid).values(**values))
        s.commit()


@pytest.fixture
def product(container, amazon):
    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000)])
    pid, _ = register(container, AMZ_URL)
    return pid


def test_minimum_interval_enforced_everywhere(container, product):
    from app.services.registration import validate_interval
    with pytest.raises(ValueError):
        validate_interval(59)
    with container.db.session_factory() as s:
        p = s.get(Product, product)
        with pytest.raises(ValueError):
            monitoring.update_config(s, p, p.monitoring, interval_seconds=30)
    # database CHECK constraint is the last line of defence
    with pytest.raises(IntegrityError):
        set_cfg(container, product, interval_seconds=59)
    set_cfg(container, product, interval_seconds=60)
    assert cfg(container, product).interval_seconds == 60


def test_interval_change_takes_effect_without_restart(container, product):
    set_cfg(container, product, last_run_at=now(), next_run_at=now() + timedelta(hours=1), interval_seconds=3600)
    with container.db.session_factory() as s:
        p = s.get(Product, product)
        monitoring.update_config(s, p, p.monitoring, interval_seconds=120)
        s.commit()
    c = cfg(container, product)
    assert c.interval_seconds == 120
    assert c.next_run_at <= now() + timedelta(seconds=121)


def test_pause_resume_stop_start(container, product):
    with container.db.session_factory() as s:
        m = s.get(Product, product).monitoring
        monitoring.pause(m)
        assert m.status == "paused" and m.next_run_at is None
        with pytest.raises(monitoring.MonitoringStateError):
            monitoring.pause(m)
        monitoring.resume(m)
        assert m.status == "active" and m.next_run_at is not None
        monitoring.stop(m)
        assert m.status == "stopped" and m.next_run_at is None
        with pytest.raises(monitoring.MonitoringStateError):
            monitoring.resume(m)
        monitoring.start(m)
        assert m.status == "active" and m.next_run_at <= now()
        s.commit()


def test_paused_and_stopped_products_are_not_claimed(container, product):
    sched = container.scheduler
    set_cfg(container, product, status="paused", next_run_at=now() - timedelta(minutes=1))
    assert sched.claim_due() == []
    set_cfg(container, product, status="stopped")
    assert sched.claim_due() == []
    set_cfg(container, product, status="active")
    assert sched.claim_due() == [product]


def test_no_overlap_between_two_scheduler_instances(container, registry, settings, product):
    other = MonitoringScheduler(container.db.session_factory, registry, settings)
    set_cfg(container, product, next_run_at=now() - timedelta(seconds=1))
    assert container.scheduler.claim_due() == [product]
    assert other.claim_due() == []  # leased by the first instance
    assert container.scheduler.claim_due() == []  # and not re-claimed by the same instance either
    other._executor.shutdown()


def test_manual_check_refuses_while_scheduled_check_running(container, product):
    set_cfg(container, product, next_run_at=now() - timedelta(seconds=1))
    assert container.scheduler.claim_due() == [product]
    out = container.scheduler.run_now(product)
    assert out.status == "skipped" and out.error_type == "in_progress"


def test_dispatch_runs_check_and_reschedules(container, product):
    set_cfg(container, product, next_run_at=now() - timedelta(seconds=1), interval_seconds=60)
    sched = container.scheduler
    assert sched.dispatch() == [product]
    sched._executor.shutdown(wait=True)
    c = cfg(container, product)
    assert c.locked_by is None and c.last_status == "success" and c.success_count == 2
    assert now() + timedelta(seconds=50) < c.next_run_at <= now() + timedelta(seconds=61)
    with container.db.session_factory() as s:
        assert len(s.scalars(select(PriceObservation).where(PriceObservation.scope == "product")).all()) == 2


def test_failure_backoff_and_rate_limit_deferral(container, amazon, product):
    amazon.push(ProviderNetworkError("x"))
    set_cfg(container, product, next_run_at=now() - timedelta(seconds=1), interval_seconds=60, consecutive_failures=2)
    container.scheduler.dispatch()
    container.scheduler._executor.shutdown(wait=True)
    c = cfg(container, product)
    assert c.last_status == "failed" and c.consecutive_failures == 3
    assert c.next_run_at > now() + timedelta(seconds=200)  # 60 * 2^2 = 240s backoff


def test_compute_next_run():
    t = now()
    ok = CheckOutcome(1, 1, "success")
    assert compute_next_run(60, ok, 0, now=t) == t + timedelta(seconds=60)
    assert compute_next_run(10, ok, 0, now=t) == t + timedelta(seconds=60)  # floor even if DB were bypassed
    fail = CheckOutcome(1, 1, "failed")
    assert compute_next_run(60, fail, 1, now=t) == t + timedelta(seconds=60)
    assert compute_next_run(60, fail, 3, now=t) == t + timedelta(seconds=240)
    assert compute_next_run(60, fail, 50, now=t) == t + timedelta(seconds=3600)  # capped
    assert compute_next_run(7200, fail, 50, now=t) == t + timedelta(seconds=7200)  # never below interval
    deferred = CheckOutcome(1, 1, "deferred", retry_after=300)
    assert compute_next_run(60, deferred, 0, now=t) == t + timedelta(seconds=300)


def test_rate_limited_is_deferred_not_failed(container, amazon, product):
    amazon.push(RateLimitedError("tokens", retry_after=120))
    set_cfg(container, product, next_run_at=now() - timedelta(seconds=1))
    container.scheduler.dispatch()
    container.scheduler._executor.shutdown(wait=True)
    c = cfg(container, product)
    assert c.last_status == "deferred" and c.consecutive_failures == 0
    assert c.next_run_at >= now() + timedelta(seconds=110)


def test_recovery_after_restart(container, registry, settings, product):
    # Simulate a crash mid-check: lease held by a dead instance, and an active config with no next run
    set_cfg(container, product, locked_by="dead-host:1", locked_until=now() - timedelta(seconds=1), next_run_at=None)
    fresh = MonitoringScheduler(container.db.session_factory, registry, settings)
    fresh.recover()
    c = cfg(container, product)
    assert c.locked_by is None and c.next_run_at is not None and c.next_run_at <= now()
    assert fresh.claim_due() == [product]
    fresh._executor.shutdown()


def test_unexpired_lease_from_other_instance_blocks_claim(container, registry, settings, product):
    set_cfg(container, product, locked_by="other:1", locked_until=now() + timedelta(minutes=5),
            next_run_at=now() - timedelta(seconds=1))
    assert container.scheduler.claim_due() == []


def test_scheduler_start_and_shutdown_runs_due_checks(container, product, settings):
    set_cfg(container, product, next_run_at=now() - timedelta(seconds=1))
    sched = container.scheduler
    sched.start()
    try:
        deadline = time.time() + 10
        while time.time() < deadline and cfg(container, product).success_count < 2:
            time.sleep(0.2)
    finally:
        sched.shutdown()
    assert cfg(container, product).success_count == 2


def test_prune_only_removes_old_failures(container, product):
    old = now() - timedelta(days=400)
    with container.db.session_factory() as s:
        s.add(MonitoringExecutionLog(product_id=product, status="failed", started_at=old, trigger="scheduler"))
        s.commit()
    assert container.scheduler.prune_execution_logs() == 1
    with container.db.session_factory() as s:
        assert s.scalars(select(MonitoringExecutionLog).where(MonitoringExecutionLog.status == "success")).all()
