from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.config import Settings
from app.models import NotificationHistory, PriceObservation
from app.services import daily_summary
from tests.conftest import amazon_offer, amazon_snapshot, myntra_snapshot
from tests.test_tracking_and_stats import AMZ_URL, MYN_URL, check, register


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def send(self, subject, body, to, html=None):
        self.sent.append({"subject": subject, "body": body, "to": list(to), "html": html})


def cfg(settings, **kw):
    base = {"smtp_username": "u@gmail.com", "smtp_password": "pw", "email_from": "u@gmail.com",
            "email_to": "me@example.com", "daily_summary_enabled": True, "daily_summary_time": "08:00",
            "daily_summary_timezone": "Asia/Kolkata"}
    return Settings(**{**settings.model_dump(), **base, **kw}, _env_file=None)


def backdate(c, pid, hours):
    """Move all existing observations of a product into the past."""
    with c.db.session_factory() as s:
        for o in s.scalars(select(PriceObservation).where(PriceObservation.product_id == pid)):
            o.observed_at = o.observed_at - timedelta(hours=hours)
        s.commit()


def test_summary_reports_drop_increase_unchanged_and_stock(container, settings, amazon, myntra):
    c = container
    amazon.push(amazon_snapshot(offers=[amazon_offer("A", 1200)]), amazon_snapshot(offers=[amazon_offer("A", 1000)]),
                amazon_snapshot(offers=[amazon_offer("A", 900)]))
    a_pid, _ = register(c, AMZ_URL)                        # 1200 (yesterday)
    check(c, a_pid)                                        # 1000 (yesterday, the previous low)
    backdate(c, a_pid, 30)
    check(c, a_pid)                                        # 900 today -> dropped, new all-time low

    myntra.push(myntra_snapshot(sizes={"S": [("1", 259, 5)]}), myntra_snapshot(sizes={"S": [("1", 259, 0)]}))
    m_pid, _ = register(c, MYN_URL)
    backdate(c, m_pid, 30)
    check(c, m_pid)                                        # sold out today

    now = datetime.now(UTC)
    with c.db.session_factory() as db:
        s = daily_summary.build_summary(db, now - timedelta(days=1), now)
    by_id = {i.product.id: i for i in s.items}
    a, m = by_id[a_pid], by_id[m_pid]
    assert a.status == "dropped" and a.start_price == Decimal("1000.00") and a.end_price == Decimal("900.00")
    assert a.difference == Decimal("-100.00") and a.percent == Decimal("-10.00") and a.new_all_time_low
    assert m.status == "unavailable" and m.stock_change == "out_of_stock"
    assert s.items[0].product.id == a_pid  # drops first

    subject, text, html = daily_summary.render(s, cfg(settings))
    assert "1 dropped" in subject
    assert "▼ ₹100.00 (-10.00%)" in text and "New all-time low" in text and "Went out of stock" in text
    assert "Daily summary" in html and "₹900.00" in html and "Went out of stock" in html


def test_unchanged_product(container, settings, amazon):
    c = container
    amazon.push(amazon_snapshot(offers=[amazon_offer("A", 1000)]), amazon_snapshot(offers=[amazon_offer("A", 1000)]))
    pid, _ = register(c, AMZ_URL)
    backdate(c, pid, 30)
    check(c, pid)
    now = datetime.now(UTC)
    with c.db.session_factory() as db:
        item = daily_summary.build_summary(db, now - timedelta(days=1), now).items[0]
    assert item.status == "unchanged" and item.difference == 0
    _, text, html = daily_summary.render(daily_summary.Summary(now - timedelta(days=1), now, [item]), cfg(settings))
    assert "same as before" in html


def test_scheduled_send_once_per_day_and_only_after_time(container, settings, amazon):
    c = container
    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000)])
    register(c, AMZ_URL)
    s, n = cfg(settings), FakeNotifier()
    ist_0730 = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)   # 07:30 IST
    ist_0805 = datetime(2026, 12, 21, 2, 35, tzinfo=UTC)  # 08:05 IST
    assert daily_summary.maybe_send(c.db.session_factory, s, n, ist_0730) is None
    assert daily_summary.maybe_send(c.db.session_factory, s, n, ist_0805) is not None
    assert daily_summary.maybe_send(c.db.session_factory, s, n, ist_0805 + timedelta(hours=3)) is None
    assert len(n.sent) == 1 and n.sent[0]["to"] == ["me@example.com"] and n.sent[0]["html"]
    with c.db.session_factory() as db:
        note = db.scalar(select(NotificationHistory).where(NotificationHistory.alert_type == "daily_summary"))
        assert note.dedup_key == "summary:2026-12-21" and note.status == "sent" and note.product_id is None
    # next day sends again
    assert daily_summary.maybe_send(c.db.session_factory, s, n, ist_0805 + timedelta(days=1)) is not None
    assert len(n.sent) == 2


def test_disabled_or_no_products_sends_nothing(container, settings, amazon):
    n = FakeNotifier()
    at = datetime(2026, 12, 21, 6, 0, tzinfo=UTC)
    assert daily_summary.maybe_send(container.db.session_factory, cfg(settings), n, at) is None  # no products
    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000)])
    register(container, AMZ_URL)
    assert daily_summary.maybe_send(container.db.session_factory, cfg(settings, daily_summary_enabled=False), n, at) is None
    assert n.sent == []


def test_summary_recipients_override(settings):
    assert cfg(settings, daily_summary_recipients="a@x.com, b@x.com").summary_recipients == ["a@x.com", "b@x.com"]
    assert cfg(settings).summary_recipients == ["me@example.com"]


def test_summary_settings_validation_and_endpoints(container, settings, amazon):
    from fastapi.testclient import TestClient
    from app.main import create_app

    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000)])
    n = FakeNotifier()
    container.alerts.notifier = n
    with TestClient(create_app(settings, container)) as client:
        client.post("/api/products", json={"url": AMZ_URL})
        assert client.put("/api/settings", json={"values": {"daily_summary_time": "25:00"}}).status_code == 422
        assert client.put("/api/settings", json={"values": {"daily_summary_timezone": "Mars/Base"}}).status_code == 422
        r = client.put("/api/settings", json={"values": {"daily_summary_enabled": True, "daily_summary_time": "07:30",
                                                         "daily_summary_timezone": "Europe/London"}})
        assert r.status_code == 200 and container.settings.daily_summary_enabled
        assert container.settings.daily_summary_time == "07:30"
        p = client.get("/api/settings/summary-preview")
        assert p.status_code == 200 and "Daily summary" in p.text
        assert client.post("/api/settings/send-summary").status_code == 409  # SMTP not configured
        client.put("/api/settings", json={"values": {"smtp_username": "u@gmail.com", "smtp_password": "pw",
                                                     "email_from": "u@gmail.com", "email_to": "me@example.com"}})
        r = client.post("/api/settings/send-summary")
        assert r.status_code == 200 and n.sent and "Daily summary" in n.sent[0]["subject"]
