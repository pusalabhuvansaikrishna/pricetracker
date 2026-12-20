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

    def send(self, subject, body, to, html=None):
        if self.fail:
            raise ConnectionError("smtp down")
        self.sent.append((subject, body))
        self.html = getattr(self, "html", []) + [html]
        self.recipients = getattr(self, "recipients", []) + [list(to)]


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
        a = PriceAlert(product_id=pid, **{"state": {}, **kw})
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
    mod.EmailNotifier(s).send("Subj", "Body", ["me@x.com"])
    assert events == [("connect", "smtp.gmail.com", 587), ("starttls",), ("login", "u@gmail.com", "pw"),
                      ("send", "me@x.com", "Subj")]


# ------------------------------------------------------------------ recipients & reminder frequency
from datetime import UTC, datetime, timedelta  # noqa: E402


def set_product_emails(c, pid, emails):
    with c.db.session_factory() as s:
        s.get(Product, pid).alert_emails = emails
        s.commit()


def age_last_notification(c, aid, by):
    with c.db.session_factory() as s:
        a = s.get(PriceAlert, aid)
        a.last_notified_at = a.last_notified_at - by
        s.commit()


def test_product_recipients_override_env_default(email_container, amazon):
    c = email_container
    seq(amazon, 1200, 900)
    pid, _ = register(c, AMZ_URL)
    set_product_emails(c, pid, ["a@example.com", "b@example.com"])
    add_alert(c, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("1000"))
    check(c, pid)
    n = notes(c)
    assert len(n) == 1 and n[0].status == "sent" and n[0].recipients == "a@example.com, b@example.com"
    assert c.alerts.fake.recipients == [["a@example.com", "b@example.com"]]


def test_falls_back_to_email_to(email_container, amazon):
    c = email_container
    seq(amazon, 1200, 900)
    pid, _ = register(c, AMZ_URL)
    add_alert(c, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("1000"))
    check(c, pid)
    assert notes(c)[0].recipients == "me@example.com"
    assert c.alerts.fake.recipients == [["me@example.com"]]


def test_no_recipient_anywhere_is_recorded_not_sent(container, settings, amazon):
    s = Settings(**{**settings.model_dump(), "smtp_username": "u@example.com", "smtp_password": "pw",
                    "email_from": "u@example.com", "email_to": None}, _env_file=None)
    container.alerts = AlertEngine(s, FakeNotifier())
    seq(amazon, 1200, 900)
    pid, _ = register(container, AMZ_URL)
    add_alert(container, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("1000"))
    check(container, pid)
    n = notes(container)
    assert n[0].status == "not_configured" and "No recipient" in n[0].error
    assert container.alerts.notifier.sent == []


def test_once_frequency_never_reminds(email_container, amazon):
    c = email_container
    seq(amazon, 1200, 900, 900)
    pid, _ = register(c, AMZ_URL)
    aid = add_alert(c, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("1000"))
    check(c, pid)
    age_last_notification(c, aid, timedelta(days=3))
    check(c, pid)
    assert len(notes(c)) == 1


def test_hourly_reminders_while_condition_holds(email_container, amazon):
    c = email_container
    seq(amazon, 1200, 900, 880, 870, 1100, 1100)
    pid, _ = register(c, AMZ_URL)
    aid = add_alert(c, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("1000"),
                    frequency="hourly")
    check(c, pid)                      # 900: fires
    check(c, pid)                      # 880: still true but < 1h since last email -> nothing
    assert len(notes(c)) == 1
    age_last_notification(c, aid, timedelta(minutes=59))
    check(c, pid)                      # 870: due (within grace) -> reminder
    n = notes(c)
    assert len(n) == 2 and n[1].is_reminder and n[1].dedup_key == f"alert:{aid}:1:r1"
    assert n[1].new_price == Decimal("870.00") and n[1].previous_price == Decimal("880.00")
    assert "Reminder" in n[1].subject and "Still at or below target" in n[1].subject
    assert "every hour" in n[1].body
    age_last_notification(c, aid, timedelta(hours=2))
    check(c, pid)                      # 1100: condition false -> no reminder, deactivates
    age_last_notification(c, aid, timedelta(hours=2))
    check(c, pid)
    assert len(notes(c)) == 2
    with c.db.session_factory() as s:
        assert s.get(PriceAlert, aid).state["active"] is False


def test_daily_reminder_waits_a_day(email_container, amazon):
    c = email_container
    seq(amazon, 1200, 900, 900, 900)
    pid, _ = register(c, AMZ_URL)
    aid = add_alert(c, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("1000"),
                    frequency="daily")
    check(c, pid)
    age_last_notification(c, aid, timedelta(hours=5))
    check(c, pid)
    assert len(notes(c)) == 1
    age_last_notification(c, aid, timedelta(hours=20))
    check(c, pid)
    assert len(notes(c)) == 2 and notes(c)[1].is_reminder


def test_seller_unavailable_reminders(email_container, amazon):
    c = email_container
    amazon.push(
        amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha"), amazon_offer("B", 1100, name="Beta")]),
        amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha"), amazon_offer("B", 1100, name="Beta")]),
        amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha")]),
        amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha")]),
        amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha"), amazon_offer("B", 1100, name="Beta")]),
    )
    pid, _ = register(c, AMZ_URL)
    with c.db.session_factory() as s:
        beta = s.scalar(select(Seller).where(Seller.name == "Beta")).id
    aid = add_alert(c, pid, alert_type="seller_unavailable", scope="seller", seller_id=beta, frequency="hourly")
    check(c, pid)                      # baseline: available
    check(c, pid)                      # Beta gone -> fires
    age_last_notification(c, aid, timedelta(hours=1))
    check(c, pid)                      # still gone -> reminder
    n = notes(c)
    assert [x.is_reminder for x in n] == [False, True]
    assert "still unavailable" in n[1].subject
    age_last_notification(c, aid, timedelta(hours=1))
    check(c, pid)                      # back -> no reminder
    assert len(notes(c)) == 2


def test_cheapest_seller_change_never_reminds(email_container, amazon):
    c = email_container
    amazon.push(amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha")]),
                amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha")]),
                amazon_snapshot(offers=[amazon_offer("B", 900, name="Beta")]),
                amazon_snapshot(offers=[amazon_offer("B", 900, name="Beta")]))
    pid, _ = register(c, AMZ_URL)
    aid = add_alert(c, pid, alert_type="cheapest_seller_change", scope="cheapest", frequency="hourly")
    check(c, pid)                      # baseline
    check(c, pid)                      # change -> fires
    age_last_notification(c, aid, timedelta(days=2))
    check(c, pid)
    assert len(notes(c)) == 1


# ------------------------------------------------------------------ HTML email template
def test_alert_email_html_has_product_prices_and_buttons(email_container, amazon):
    c = email_container
    seq(amazon, 1200, 1500, 950)
    pid, _ = register(c, AMZ_URL)
    check(c, pid)  # 1500 -> highest
    add_alert(c, pid, alert_type="target_price", scope="cheapest", target_price=Decimal("1000"))
    check(c, pid)  # 950 -> fires
    html = c.alerts.fake.html[0]
    n = notes(c)[0]
    assert n.body_html == html
    assert "Target price reached" in html and "below your target" in html
    assert "₹950.00" in html                          # current price
    assert "₹1,500.00" in html                        # highest tracked
    assert "Lowest" in html and "Highest" in html
    assert 'href="https://www.amazon.in/dp/B0TESTASIN"' in html and "View on Amazon India" in html
    assert f"/products/{pid}" in html and "Price history" in html
    assert "#0a0a0b" in html and "#34d399" in html    # app palette
    # plain-text fallback still carries the figures
    assert "Highest tracked:      ₹1,500.00" in n.body


def test_email_html_escapes_marketplace_text():
    from app.services.email_templates import EmailContent, ProductCard, render_html

    html = render_html(EmailContent(
        eyebrow="Test", headline="<b>x</b>",
        product=ProductCard(title='<script>alert(1)</script> "Tee"', marketplace="Myntra",
                            url="javascript:alert(1)", image_url="javascript:x"),
        primary_cta=("Go", "javascript:alert(1)"),
    ), "http://localhost:3000")
    assert "<script>" not in html and "&lt;script&gt;" in html and "<b>x</b>" not in html
    assert "javascript:" not in html


def test_smtp_sends_html_alternative(monkeypatch, settings):
    import app.services.notifier as mod

    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def ehlo(self): pass
        def starttls(self, context): pass
        def login(self, u, p): pass
        def send_message(self, msg): sent.append(msg)

    monkeypatch.setattr(mod.smtplib, "SMTP", FakeSMTP)
    s = Settings(**{**settings.model_dump(), "smtp_username": "u@gmail.com", "smtp_password": "pw",
                    "email_from": "u@gmail.com"}, _env_file=None)
    mod.EmailNotifier(s).send("Subj", "Plain", ["a@x.com", "b@x.com"], html="<p>Rich</p>")
    msg = sent[0]
    assert msg["To"] == "a@x.com, b@x.com" and msg.get_content_type() == "multipart/alternative"
    assert msg.get_body(("plain",)).get_content().strip() == "Plain"
    assert msg.get_body(("html",)).get_content().strip() == "<p>Rich</p>"


# ------------------------------------------------------------------ back in stock / out of stock
from app.models import ProductVariant  # noqa: E402
from tests.conftest import myntra_snapshot  # noqa: E402
from tests.test_tracking_and_stats import MYN_URL  # noqa: E402

M_OUT = {"S": [("1", 259, 5)], "M": [("1", 259, 0), ("2", 299, 0)]}
M_IN = {"S": [("1", 259, 5)], "M": [("1", 279, 2), ("2", 299, 0)]}
ALL_OUT = {"S": [("1", 259, 0)], "M": [("1", 259, 0)]}


def variant_id(c, pid, label):
    with c.db.session_factory() as s:
        return s.scalar(select(ProductVariant.id).where(ProductVariant.product_id == pid, ProductVariant.label == label))


def api_alert(c, settings, pid, body):
    from fastapi.testclient import TestClient
    from app.main import create_app

    with TestClient(create_app(settings, c)) as client:
        r = client.post(f"/api/products/{pid}/alerts", json=body)
        assert r.status_code == 201, r.text
        return r.json()


def test_size_back_in_stock(email_container, myntra):
    c = email_container
    myntra.push(myntra_snapshot(sizes=M_OUT), myntra_snapshot(sizes=M_OUT), myntra_snapshot(sizes=M_IN),
                myntra_snapshot(sizes=M_IN))
    pid, _ = register(c, MYN_URL)
    m = variant_id(c, pid, "M")
    add_alert(c, pid, alert_type="back_in_stock", scope="variant", variant_id=m, state={"available": False})
    check(c, pid)  # still out
    assert notes(c) == []
    check(c, pid)  # M restocked
    check(c, pid)  # still in: no duplicate
    n = notes(c)
    assert len(n) == 1 and n[0].alert_type == "back_in_stock" and n[0].variant_label == "M"
    assert n[0].new_price == Decimal("279.00")
    assert "Size M back in stock at ₹279.00" in n[0].subject
    assert "Size M is back in stock" in n[0].body_html


def test_new_alert_starts_from_latest_availability(email_container, myntra, settings):
    """Created while the size is out of stock -> the very next check that sees it in stock fires."""
    c = email_container
    myntra.push(myntra_snapshot(sizes=M_OUT), myntra_snapshot(sizes=M_IN))
    pid, _ = register(c, MYN_URL)
    a = api_alert(c, settings, pid, {"alert_type": "back_in_stock", "scope": "variant", "variant_id": variant_id(c, pid, "M")})
    assert a["state"] == {"available": False}
    check(c, pid)
    assert len(notes(c)) == 1


def test_whole_product_back_in_stock_and_out_of_stock(email_container, myntra, settings):
    c = email_container
    myntra.push(myntra_snapshot(sizes=M_IN), myntra_snapshot(sizes=ALL_OUT), myntra_snapshot(sizes=ALL_OUT),
                myntra_snapshot(sizes=M_OUT))
    pid, _ = register(c, MYN_URL)
    api_alert(c, settings, pid, {"alert_type": "out_of_stock", "scope": "cheapest"})
    api_alert(c, settings, pid, {"alert_type": "back_in_stock", "scope": "cheapest"})
    check(c, pid)  # every size sold out -> out_of_stock fires
    check(c, pid)
    check(c, pid)  # size S available again -> back_in_stock fires
    n = notes(c)
    assert [x.alert_type for x in n] == ["out_of_stock", "back_in_stock"]
    assert n[0].new_price is None and "Product out of stock" in n[0].subject
    assert "Product back in stock" in n[1].subject


def test_back_in_stock_daily_reminder(email_container, myntra):
    c = email_container
    myntra.push(myntra_snapshot(sizes=M_OUT), myntra_snapshot(sizes=M_IN), myntra_snapshot(sizes=M_IN))
    pid, _ = register(c, MYN_URL)
    aid = add_alert(c, pid, alert_type="back_in_stock", scope="variant", variant_id=variant_id(c, pid, "M"),
                    frequency="daily", state={"available": False})
    check(c, pid)
    age_last_notification(c, aid, timedelta(days=1))
    check(c, pid)
    n = notes(c)
    assert [x.is_reminder for x in n] == [False, True] and "still in stock" in n[1].subject


def test_stock_alert_validation(email_container, myntra, settings):
    from fastapi.testclient import TestClient
    from app.main import create_app

    c = email_container
    myntra.push(myntra_snapshot(sizes=M_IN))
    pid, _ = register(c, MYN_URL)
    with TestClient(create_app(settings, c)) as client:
        assert client.post(f"/api/products/{pid}/alerts", json={"alert_type": "back_in_stock", "scope": "variant"}).status_code == 422
        assert client.post(f"/api/products/{pid}/alerts", json={"alert_type": "back_in_stock", "scope": "featured"}).status_code == 422
        r = client.post(f"/api/products/{pid}/alerts", json={"alert_type": "back_in_stock", "scope": "variant",
                                                             "variant_id": variant_id(c, pid, "M")})
        assert r.status_code == 201 and r.json()["state"] == {"available": True}
