from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.models import NotificationHistory, PriceAlert, Product, Seller
from app.providers.base import ProviderNetworkError
from app.services.alerts import AlertEngine
from tests.conftest import AMAZON_FEATURED_CAPS, amazon_offer, amazon_snapshot
from tests.test_tracking_and_stats import AMZ_URL, check, register


class FakeNotifier:
    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    def send(self, subject, body):
        if self.fail:
            raise ConnectionError("smtp down")
        self.sent.append((subject, body))


@pytest.fixture
def email_container(container, settings):
    s = Settings(**{**settings.model_dump(), "smtp_username": "u@example.com", "smtp_password": "app-password",
                    "email_from": "u@example.com", "email_to": "me@example.com"}, _env_file=None)
    notifier = FakeNotifier()
    container.alerts = AlertEngine(s, notifier)
    container.alerts.fake = notifier
    return container


def add_alert(c, pid, **kw):
    with c.db.session_factory() as s:
        a = PriceAlert(product_id=pid, state={}, **kw)
        s.add(a)
        s.commit()
        return a.id


def notes(c):
    with c.db.session_factory() as s:
        return list(s.scalars(select(NotificationHistory).order_by(NotificationHistory.id)))


def seq(amazon, *prices, name="Alpha"):
    amazon.push(*[amazon_snapshot(offers=[amazon_offer("A", p, name=name)]) for p in prices])


def test_target_price_fires_once_and_rearms(email_container, amazon):
    c = email_container
    seq(amazon, 1200, 950, 940, 930, 1100, 900)
    pid, _ = register(c, AMZ_URL)
    add_alert(c, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("1000"))
    for _ in range(5):
        check(c, pid)
    n = notes(c)
    assert len(n) == 2  # 950 (crossed), then 900 (after re-arming at 1100); 940/930 deduplicated
    assert n[0].new_price == Decimal("950.00") and n[0].previous_price == Decimal("1200.00")
    assert n[0].price_difference == Decimal("-250.00") and n[0].percent_change == Decimal("-20.83")
    assert n[1].new_price == Decimal("900.00")
    assert all(x.status == "sent" for x in n)
    subject, body = c.alerts.fake.sent[0]
    assert "Target price reached" in subject
    for field in ("Acme Earbuds", "Amazon India", "Alpha", "₹1,200.00", "₹950.00", "-20.83%", "amazon.in/dp/B0TESTASIN", "UTC"):
        assert field in body


def test_failed_checks_do_not_trigger_or_rearm(email_container, amazon):
    c = email_container
    amazon.push(amazon_snapshot(offers=[amazon_offer("A", 1200)]), amazon_snapshot(offers=[amazon_offer("A", 900)]),
                ProviderNetworkError("down"), ProviderNetworkError("down"), amazon_snapshot(offers=[amazon_offer("A", 900)]))
    pid, _ = register(c, AMZ_URL)
    add_alert(c, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("1000"))
    for _ in range(4):
        check(c, pid)
    assert len(notes(c)) == 1


def test_percent_drop_uses_peak_reference(email_container, amazon):
    c = email_container
    seq(amazon, 1000, 1100, 1000, 980, 1500, 1300)
    pid, _ = register(c, AMZ_URL)
    add_alert(c, pid, alert_type="percent_drop", scope="cheapest", drop_percent=Decimal("10"))
    for _ in range(5):
        check(c, pid)
    n = notes(c)
    # reference 1100 -> 980 is a 10.9% drop (fires); then reset to 980 -> peak 1500 -> 1300 is 13.3% (fires)
    assert [x.new_price for x in n] == [Decimal("980.00"), Decimal("1300.00")]
    assert n[0].previous_price == Decimal("1100.00") and n[0].percent_change == Decimal("-10.91")


def test_cheapest_seller_change(email_container, amazon):
    c = email_container
    amazon.push(
        amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha"), amazon_offer("B", 1100, name="Bravo")]),
        amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha"), amazon_offer("B", 1100, name="Bravo")]),
        amazon_snapshot(offers=[amazon_offer("A", 1200, name="Alpha"), amazon_offer("B", 1100, name="Bravo")]),
        amazon_snapshot(offers=[amazon_offer("A", 1200, name="Alpha"), amazon_offer("B", 1050, name="Bravo")]),
    )
    pid, _ = register(c, AMZ_URL)
    add_alert(c, pid, alert_type="cheapest_seller_change", scope="cheapest")
    for _ in range(3):
        check(c, pid)
    n = notes(c)
    assert len(n) == 1 and n[0].seller_name == "Bravo"
    assert "Previous cheapest seller: Alpha" in n[0].body


def _seller_id(c, pid, ext):
    with c.db.session_factory() as s:
        return s.scalar(select(Seller.id).where(Seller.external_id == ext))


def test_seller_unavailable_and_available_again(email_container, amazon):
    c = email_container
    both = lambda: amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha"), amazon_offer("B", 1100, name="Bravo")])
    only_a = lambda: amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha")])
    b_oos = lambda: amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha"),
                                            amazon_offer("B", 1100, name="Bravo", availability="out_of_stock")])
    amazon.push(both(), both(), only_a(), only_a(), b_oos(), both(), both())
    pid, _ = register(c, AMZ_URL)
    sid = _seller_id(c, pid, "B")
    add_alert(c, pid, alert_type="seller_unavailable", scope="seller", seller_id=sid)
    add_alert(c, pid, alert_type="seller_available", scope="seller", seller_id=sid)
    for _ in range(6):
        check(c, pid)
    n = notes(c)
    assert [x.alert_type for x in n] == ["seller_unavailable", "seller_available"]
    assert n[0].seller_name is None or n[0].seller_name == "Bravo"
    assert "Bravo" in n[0].subject
    assert n[1].new_price == Decimal("1100.00")


def test_featured_only_coverage_never_infers_unavailability(email_container, amazon):
    c = email_container
    feat = lambda s, n: amazon_snapshot(offers=[amazon_offer(s, 1000, name=n, featured=True)], caps=AMAZON_FEATURED_CAPS)
    amazon.push(feat("A", "Alpha"), feat("A", "Alpha"), feat("B", "Bravo"), feat("B", "Bravo"))
    pid, _ = register(c, AMZ_URL)
    with c.db.session_factory() as s:
        s.get(Product, pid).offer_coverage = "featured_offer_only"
        s.commit()
    add_alert(c, pid, alert_type="seller_unavailable", scope="seller", seller_id=_seller_id(c, pid, "A"))
    for _ in range(3):
        check(c, pid)
    assert notes(c) == []  # seller A simply isn't featured any more; that is not "unavailable"


def test_dedup_key_unique_constraint(email_container, amazon):
    c = email_container
    seq(amazon, 1000)
    pid, _ = register(c, AMZ_URL)
    aid = add_alert(c, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("5000"))
    base = dict(product_id=pid, alert_id=aid, alert_type="target_price", status="sent", product_title="x",
                marketplace="Amazon India", subject="s", body="b")
    from datetime import UTC, datetime
    with c.db.session_factory() as s:
        s.add(NotificationHistory(dedup_key="alert:1:1", event_at=datetime.now(UTC), **base))
        s.commit()
        s.add(NotificationHistory(dedup_key="alert:1:1", event_at=datetime.now(UTC), **base))
        with pytest.raises(IntegrityError):
            s.commit()


def test_email_not_configured_is_recorded(container, amazon):
    seq(amazon, 1200, 900)
    pid, _ = register(container, AMZ_URL)
    add_alert(container, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("1000"))
    check(container, pid)
    n = notes(container)
    assert len(n) == 1 and n[0].status == "not_configured" and "not configured" in n[0].error


def test_email_failure_is_recorded(email_container, amazon):
    c = email_container
    c.alerts.notifier = FakeNotifier(fail=True)
    seq(amazon, 1200, 900)
    pid, _ = register(c, AMZ_URL)
    add_alert(c, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("1000"))
    check(c, pid)
    n = notes(c)
    assert n[0].status == "failed" and "smtp down" in n[0].error


def test_smtp_notifier_uses_starttls_and_login(monkeypatch, settings):
    from app.services import notifier as mod

    events = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            events.append(("connect", host, port))
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def ehlo(self): pass
        def starttls(self, context): events.append(("starttls",))
        def login(self, u, p): events.append(("login", u, p))
        def send_message(self, msg): events.append(("send", msg["To"], msg["Subject"]))

    monkeypatch.setattr(mod.smtplib, "SMTP", FakeSMTP)
    s = Settings(**{**settings.model_dump(), "smtp_username": "u@gmail.com", "smtp_password": "pw",
                    "email_from": "u@gmail.com", "email_to": "me@x.com"}, _env_file=None)
    mod.EmailNotifier(s).send("Subj", "Body")
    assert events == [("connect", "smtp.gmail.com", 587), ("starttls",), ("login", "u@gmail.com", "pw"),
                      ("send", "me@x.com", "Subj")]
