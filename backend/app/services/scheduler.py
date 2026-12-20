"""DB-driven monitoring scheduler.

``monitoring_configurations`` is the source of truth (status, interval, next_run_at, lease). An
APScheduler interval job (the dispatcher) runs every few seconds with ``max_instances=1`` and:

1. claims due configurations with an atomic conditional UPDATE (a lease). Only one process or thread
   can win, so checks for one product never overlap, even with several backend replicas;
2. runs each claimed check in a bounded thread pool;
3. writes the next ``next_run_at`` (interval, exponential backoff after failures, or the provider's
   retry-after) and releases the lease.

Interval changes, pause, resume and stop only update the row, so they take effect on the next tick
without a restart. After a restart, active rows are picked up again and stale leases simply expire.
"""
from __future__ import annotations

import logging
import os
import socket
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import and_, delete, or_, select, update

from app.config import MIN_MONITOR_INTERVAL_SECONDS, Settings
from app.models import MonitoringConfiguration, MonitoringExecutionLog
from app.providers.registry import ProviderRegistry
from app.services.tracking import CheckOutcome, run_check

log = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(UTC)


def compute_next_run(
    interval_seconds: int,
    outcome: CheckOutcome,
    consecutive_failures: int,
    *,
    now: datetime,
    max_backoff: int = 3600,
) -> datetime:
    interval = max(interval_seconds, MIN_MONITOR_INTERVAL_SECONDS)
    if outcome.status == "success":
        return now + timedelta(seconds=interval)
    if outcome.status == "deferred":
        wait = max(interval, int(outcome.retry_after or 0), MIN_MONITOR_INTERVAL_SECONDS)
        return now + timedelta(seconds=min(wait, max(max_backoff, interval)))
    # failure: exponential backoff from the interval, capped (never shorter than the interval)
    exp = min(max(consecutive_failures - 1, 0), 6)
    wait = interval * (2**exp)
    if outcome.retry_after:
        wait = max(wait, int(outcome.retry_after))
    if not outcome.retryable:
        wait = max(wait, min(max_backoff, interval * 4))
    return now + timedelta(seconds=min(wait, max(max_backoff, interval)))


class MonitoringScheduler:
    def __init__(self, session_factory, registry: ProviderRegistry, settings: Settings, alert_engine=None):
        self.session_factory = session_factory
        self.registry = registry
        self.settings = settings
        self.alert_engine = alert_engine
        self.instance_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._executor = ThreadPoolExecutor(max_workers=settings.scheduler_max_workers, thread_name_prefix="check")
        self._scheduler: BackgroundScheduler | None = None
        self._inflight: set[int] = set()
        self._lock = threading.Lock()
        self.started = False

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self.started:
            return
        self.recover()
        self._scheduler = BackgroundScheduler(timezone="UTC", job_defaults={"coalesce": True, "max_instances": 1})
        self._scheduler.add_job(
            self.dispatch, "interval", seconds=self.settings.scheduler_tick_seconds, id="monitor-dispatcher",
            replace_existing=True, next_run_time=utcnow(),
        )
        self._scheduler.add_job(
            self.prune_execution_logs, "interval", hours=24, id="execution-log-retention", replace_existing=True,
        )
        self._scheduler.add_job(
            self.daily_summary_tick, "interval", seconds=60, id="daily-summary", replace_existing=True,
        )
        self._scheduler.start()
        self.started = True
        log.info("monitoring scheduler started instance=%s tick=%ss", self.instance_id, self.settings.scheduler_tick_seconds)

    def daily_summary_tick(self) -> None:
        if self.alert_engine is None:
            return
        try:
            from app.services import daily_summary

            daily_summary.maybe_send(self.session_factory, self.settings, self.alert_engine.notifier)
        except Exception:  # noqa: BLE001 - never let the job die
            log.exception("daily summary job failed")

    def shutdown(self) -> None:
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
        self._executor.shutdown(wait=True, cancel_futures=True)
        # release any leases we still hold so another instance can continue immediately
        with self.session_factory() as db:
            db.execute(
                update(MonitoringConfiguration)
                .where(MonitoringConfiguration.locked_by == self.instance_id)
                .values(locked_by=None, locked_until=None)
            )
            db.commit()
        self.started = False

    def recover(self) -> int:
        """On startup: active configs without a next run (or long overdue) are scheduled; stale leases cleared."""
        now = utcnow()
        with self.session_factory() as db:
            db.execute(
                update(MonitoringConfiguration)
                .where(MonitoringConfiguration.locked_until.is_not(None), MonitoringConfiguration.locked_until < now)
                .values(locked_by=None, locked_until=None)
            )
            res = db.execute(
                update(MonitoringConfiguration)
                .where(MonitoringConfiguration.status == "active", MonitoringConfiguration.next_run_at.is_(None))
                .values(next_run_at=now)
            )
            active = db.scalar(
                select(MonitoringConfiguration.id).where(MonitoringConfiguration.status == "active").limit(1)
            )
            db.commit()
        log.info("scheduler recovery: %s configs rescheduled, active present=%s", res.rowcount, active is not None)
        return res.rowcount or 0

    # ------------------------------------------------------------------ dispatch
    def claim_due(self, limit: int | None = None) -> list[int]:
        """Atomically lease due configs. Returns product ids claimed by this instance."""
        now = utcnow()
        limit = limit or self.settings.scheduler_max_workers * 2
        with self._lock:
            capacity = max(0, self.settings.scheduler_max_workers * 2 - len(self._inflight))
        if capacity == 0:
            return []
        lease_until = now + timedelta(seconds=self.settings.scheduler_lease_seconds)
        claimed: list[int] = []
        with self.session_factory() as db:
            candidates = db.execute(
                select(MonitoringConfiguration.id, MonitoringConfiguration.product_id)
                .where(
                    MonitoringConfiguration.status == "active",
                    MonitoringConfiguration.next_run_at.is_not(None),
                    MonitoringConfiguration.next_run_at <= now,
                    or_(MonitoringConfiguration.locked_until.is_(None), MonitoringConfiguration.locked_until < now),
                )
                .order_by(MonitoringConfiguration.next_run_at.asc())
                .limit(min(limit, capacity))
            ).all()
            for cfg_id, product_id in candidates:
                res = db.execute(
                    update(MonitoringConfiguration)
                    .where(
                        MonitoringConfiguration.id == cfg_id,
                        MonitoringConfiguration.status == "active",
                        or_(MonitoringConfiguration.locked_until.is_(None), MonitoringConfiguration.locked_until < now),
                    )
                    .values(locked_by=self.instance_id, locked_until=lease_until)
                )
                if res.rowcount == 1:
                    claimed.append(product_id)
            db.commit()
        return claimed

    def dispatch(self) -> list[int]:
        try:
            claimed = self.claim_due()
        except Exception:  # noqa: BLE001
            log.exception("dispatcher failed to claim due checks")
            return []
        for product_id in claimed:
            with self._lock:
                if product_id in self._inflight:  # belt and braces: never two in-process runs
                    continue
                self._inflight.add(product_id)
            self._executor.submit(self._execute_claimed, product_id)
        return claimed

    def _execute_claimed(self, product_id: int) -> CheckOutcome | None:
        try:
            outcome = run_check(
                self.session_factory, self.registry, product_id, trigger="scheduler", alert_engine=self.alert_engine
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("check crashed product=%s", product_id)
            outcome = CheckOutcome(product_id, None, "failed", "internal_error", str(exc))
        finally:
            with self._lock:
                self._inflight.discard(product_id)
        try:
            self._finish(product_id, outcome)
        except Exception:  # noqa: BLE001
            log.exception("failed to reschedule product=%s", product_id)
        log.info("check product=%s status=%s err=%s", product_id, outcome.status, outcome.error_type)
        return outcome

    def _finish(self, product_id: int, outcome: CheckOutcome) -> None:
        now = utcnow()
        with self.session_factory() as db:
            cfg = db.scalar(select(MonitoringConfiguration).where(MonitoringConfiguration.product_id == product_id))
            if cfg is None:
                return
            if cfg.locked_by != self.instance_id:
                log.warning("lease for product=%s lost before finishing; not rescheduling", product_id)
                return
            next_run = None
            if cfg.status == "active":
                next_run = compute_next_run(
                    cfg.interval_seconds, outcome, cfg.consecutive_failures, now=now,
                    max_backoff=self.settings.scheduler_max_backoff_seconds,
                )
            cfg.next_run_at = next_run
            cfg.locked_by = None
            cfg.locked_until = None
            db.commit()

    def run_now(self, product_id: int, trigger: str = "manual") -> CheckOutcome:
        """Synchronous check that respects the same lease (no overlap with scheduled runs)."""
        now = utcnow()
        lease_until = now + timedelta(seconds=self.settings.scheduler_lease_seconds)
        with self.session_factory() as db:
            res = db.execute(
                update(MonitoringConfiguration)
                .where(
                    MonitoringConfiguration.product_id == product_id,
                    or_(MonitoringConfiguration.locked_until.is_(None), MonitoringConfiguration.locked_until < now),
                )
                .values(locked_by=self.instance_id, locked_until=lease_until)
            )
            db.commit()
        if res.rowcount != 1:
            return CheckOutcome(product_id, None, "skipped", "in_progress", "A check for this product is already running")
        with self._lock:
            self._inflight.add(product_id)
        try:
            outcome = run_check(self.session_factory, self.registry, product_id, trigger=trigger, alert_engine=self.alert_engine)
        finally:
            with self._lock:
                self._inflight.discard(product_id)
            with self.session_factory() as db:
                db.execute(
                    update(MonitoringConfiguration)
                    .where(MonitoringConfiguration.product_id == product_id, MonitoringConfiguration.locked_by == self.instance_id)
                    .values(locked_by=None, locked_until=None)
                )
                db.commit()
        return outcome

    def prune_execution_logs(self) -> int:
        """Delete old *failed/deferred* execution logs only. Successful runs own observations and are kept."""
        cutoff = utcnow() - timedelta(days=self.settings.execution_log_retention_days)
        with self.session_factory() as db:
            res = db.execute(
                delete(MonitoringExecutionLog).where(
                    and_(MonitoringExecutionLog.status != "success", MonitoringExecutionLog.started_at < cutoff)
                )
            )
            db.commit()
        return res.rowcount or 0

    def next_dispatch_time(self) -> datetime | None:
        if self._scheduler is None:
            return None
        job = self._scheduler.get_job("monitor-dispatcher")
        return job.next_run_time if job else None
