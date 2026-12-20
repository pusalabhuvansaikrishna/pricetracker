from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import (
    MonitoringExecutionLog,
    PriceObservation,
    Product,
    ProductVariant,
    SellerOffer,
)
from app.providers.base import ProviderNetworkError, AccessBlockedError
from app.services import analytics, registration
from app.services.tracking import run_check
from tests.conftest import amazon_offer, amazon_snapshot, myntra_snapshot, utc

AMZ_URL = "https://www.amazon.in/dp/B0TESTASIN"
MYN_URL = "https://www.myntra.com/tshirts/hrx/x/1700944/buy"


def register(c, url, **kw):
    return registration.register(c.db.session_factory, c.registry, c.cache, url,
                                 interval_seconds=kw.get("interval", 60), alert_engine=c.alerts)


def check(c, pid):
    return run_check(c.db.session_factory, c.registry, pid, alert_engine=c.alerts)


def obs(c, pid, scope="product"):
    with c.db.session_factory() as s:
        return list(s.scalars(select(PriceObservation).where(PriceObservation.product_id == pid, PriceObservation.scope == scope)
                              .order_by(PriceObservation.id)))


def test_registration_and_duplicate_prevention(container, amazon):
    amazon.push(amazon_snapshot(offers=[amazon_offer("A", 1000)]))
    pid, created = register(container, AMZ_URL)
    assert created
    # different URL forms of the same ASIN -> same product, no extra fetch
    pid2, created2 = register(container, "https://www.amazon.in/Acme/dp/B0TESTASIN/ref=xyz?th=1")
    assert (pid2, created2) == (pid, False)
    assert amazon.calls == 1
    with container.db.session_factory() as s:
        assert s.scalar(select(func.count(Product.id))) == 1
        p = s.get(Product, pid)
        assert p.monitoring.status == "active" and p.monitoring.interval_seconds == 60


def test_failed_fetch_does_not_register(container, amazon):
    amazon.push(AccessBlockedError("captcha"))
    with pytest.raises(AccessBlockedError):
        register(container, AMZ_URL)
    with container.db.session_factory() as s:
        assert s.scalar(select(func.count(Product.id))) == 0


def test_preview_then_register_uses_cache(container, amazon):
    amazon.push(amazon_snapshot(offers=[amazon_offer("A", 1000)]))
    with container.db.session_factory() as s:
        res = registration.preview(s, container.registry, container.cache, AMZ_URL)
    assert res.existing_product_id is None
    register(container, AMZ_URL)
    assert amazon.calls == 1


def test_unchanged_prices_still_create_observations(container, amazon):
    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000), amazon_offer("B", 1100)])
    pid, _ = register(container, AMZ_URL)
    for _ in range(3):
        assert check(container, pid).status == "success"
    product_rows = obs(container, pid)
    assert len(product_rows) == 4  # registration + 3 checks
    assert {r.effective_price for r in product_rows} == {Decimal("1000.00")}
    assert len(obs(container, pid, "offer")) == 8


def test_price_increase_and_decrease(container, amazon):
    amazon.push(
        amazon_snapshot(offers=[amazon_offer("A", 1000)]),
        amazon_snapshot(offers=[amazon_offer("A", 1200)]),
        amazon_snapshot(offers=[amazon_offer("A", 900)]),
    )
    pid, _ = register(container, AMZ_URL)
    check(container, pid)
    with container.db.session_factory() as s:
        st = analytics.product_statistics(s, s.get(Product, pid))
    assert st["change"]["direction"] == "up" and st["change"]["difference"] == Decimal("200.00")
    assert st["change"]["percent"] == Decimal("20.00")
    check(container, pid)
    with container.db.session_factory() as s:
        st = analytics.product_statistics(s, s.get(Product, pid))
    assert st["change"]["direction"] == "down" and st["change"]["difference"] == Decimal("-300.00")
    assert st["change"]["percent"] == Decimal("-25.00")
    assert st["historical"]["min"] == Decimal("900.00") and st["historical"]["max"] == Decimal("1200.00")
    assert st["historical"]["avg"] == Decimal("1033.33")
    assert st["since_first"]["difference"] == Decimal("-100.00")


def test_failed_check_records_failure_and_no_price(container, amazon):
    amazon.push(amazon_snapshot(offers=[amazon_offer("A", 1000)]), ProviderNetworkError("timeout"))
    pid, _ = register(container, AMZ_URL)
    out = check(container, pid)
    assert out.status == "failed" and out.error_type == "network"
    assert len(obs(container, pid)) == 1  # failure produced no observation
    with container.db.session_factory() as s:
        logs = list(s.scalars(select(MonitoringExecutionLog).where(MonitoringExecutionLog.product_id == pid)
                              .order_by(MonitoringExecutionLog.id)))
        assert [l.status for l in logs] == ["success", "failed"]
        assert logs[1].error_message == "timeout"
        p = s.get(Product, pid)
        assert p.monitoring.consecutive_failures == 1 and p.monitoring.failure_count == 1
        st = analytics.product_statistics(s, p)
        assert st["current"]["lowest"] == Decimal("1000.00")  # failure did not look like a drop / zero


def test_multi_seller_statistics_and_delivery(container, amazon):
    amazon.push(amazon_snapshot(offers=[
        amazon_offer("A", 1000, 50, name="Alpha"),        # effective 1050
        amazon_offer("B", 1020, 0, name="Bravo"),         # effective 1020 -> cheapest
        amazon_offer("C", 1300, None, name="Charlie"),    # delivery unknown -> 1300
        amazon_offer("U", 500, 0, name="Used", condition="used_good"),  # not eligible
        amazon_offer("X", 400, 0, name="Oos", availability="out_of_stock"),  # not eligible
    ]))
    pid, _ = register(container, AMZ_URL)
    with container.db.session_factory() as s:
        p = s.get(Product, pid)
        st = analytics.product_statistics(s, p)
        cur = st["current"]
        assert cur["lowest"] == Decimal("1020.00") and cur["cheapest_seller"] == "Bravo"
        assert cur["highest"] == Decimal("1300.00") and cur["most_expensive_seller"] == "Charlie"
        assert cur["average"] == Decimal("1123.33")
        assert cur["spread"] == Decimal("280.00")
        assert cur["eligible_offers"] == 3 and cur["total_offers"] == 5
        offers = {o["seller_name"]: o for o in analytics.offer_rows(s, p)}
        assert offers["Alpha"]["effective_price"] == Decimal("1050.00") and offers["Alpha"]["delivery_known"]
        assert offers["Charlie"]["delivery_known"] is False
        assert offers["Used"]["is_eligible"] is False


def test_seller_disappearance_keeps_history(container, amazon):
    amazon.push(
        amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha"), amazon_offer("B", 1100, name="Bravo")]),
        amazon_snapshot(offers=[amazon_offer("A", 1010, name="Alpha")]),
    )
    pid, _ = register(container, AMZ_URL)
    check(container, pid)
    with container.db.session_factory() as s:
        p = s.get(Product, pid)
        b = s.scalar(select(SellerOffer).where(SellerOffer.product_id == pid, SellerOffer.offer_key.like("B|%")))
        assert b is not None and b.is_listed is False
        b_obs = s.scalars(select(PriceObservation).where(PriceObservation.offer_id == b.id)).all()
        assert len(b_obs) == 1 and b_obs[0].effective_price == Decimal("1100.00")
        rows = {o["seller_name"]: o for o in analytics.offer_rows(s, p)}
        assert rows["Bravo"]["availability"] == "not_listed" and rows["Bravo"]["historical_min"] == Decimal("1100.00")
        assert rows["Alpha"]["previous_price"] == Decimal("1000.00")
        assert rows["Alpha"]["price_change"] == Decimal("10.00")
        st = analytics.product_statistics(s, p)
        assert st["current"]["eligible_offers"] == 1
        hist = analytics.history(s, p, range_key="all", kind="offers")
        assert {x["label"] for x in hist["series"]} == {"Alpha", "Bravo"}


def test_seller_specific_history_min_max(container, amazon):
    amazon.push(
        amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha"), amazon_offer("B", 1500, name="Bravo")]),
        amazon_snapshot(offers=[amazon_offer("A", 800, name="Alpha"), amazon_offer("B", 1600, name="Bravo")]),
        amazon_snapshot(offers=[amazon_offer("A", 1200, name="Alpha"), amazon_offer("B", 1400, name="Bravo")]),
    )
    pid, _ = register(container, AMZ_URL)
    check(container, pid)
    check(container, pid)
    with container.db.session_factory() as s:
        rows = {o["seller_name"]: o for o in analytics.offer_rows(s, s.get(Product, pid))}
    assert (rows["Alpha"]["historical_min"], rows["Alpha"]["historical_max"]) == (Decimal("800.00"), Decimal("1200.00"))
    assert (rows["Bravo"]["historical_min"], rows["Bravo"]["historical_max"]) == (Decimal("1400.00"), Decimal("1600.00"))
    assert rows["Alpha"]["observation_count"] == 3


def test_out_of_stock_records_null_price_not_zero(container, amazon):
    amazon.push(amazon_snapshot(offers=[amazon_offer("A", 1000)]),
                amazon_snapshot(offers=[amazon_offer("A", 1000, availability="out_of_stock")]))
    pid, _ = register(container, AMZ_URL)
    check(container, pid)
    rows = obs(container, pid)
    assert rows[-1].price is None and rows[-1].availability == "out_of_stock"
    with container.db.session_factory() as s:
        st = analytics.product_statistics(s, s.get(Product, pid))
        assert st["historical"]["min"] == Decimal("1000.00")  # null excluded from stats


def test_myntra_variants_tracked_separately(container, myntra):
    myntra.push(
        myntra_snapshot(sizes={"S": [("1", 259, 5)], "M": [("1", 299, 3), ("2", 349, 1)], "L": [("1", 399, 2)]}),
        myntra_snapshot(sizes={"S": [("1", 249, 5)], "M": [("1", 299, 0), ("2", 349, 1)], "L": [("1", 399, 0)]}),
    )
    pid, _ = register(container, MYN_URL)
    check(container, pid)
    with container.db.session_factory() as s:
        p = s.get(Product, pid)
        variants = {v["label"]: v for v in analytics.variant_rows(s, p)}
        assert variants["S"]["current_price"] == Decimal("249.00")
        assert variants["S"]["previous_price"] == Decimal("259.00")
        assert variants["M"]["current_price"] == Decimal("349.00")  # seller 1 out of stock for M
        assert variants["M"]["current_lowest"] == variants["M"]["current_highest"] == Decimal("349.00")
        assert variants["L"]["current_price"] is None and variants["L"]["availability"] == "out_of_stock"
        assert variants["L"]["historical_min"] == Decimal("399.00")  # history kept for unavailable size
        assert variants["L"]["is_available"] is False
        # product-level series is the lowest available size, never an average across sizes
        st = analytics.product_statistics(s, p)
        assert st["current"]["lowest"] == Decimal("249.00") and st["current"]["cheapest_variant"] == "S"
        assert "never averaged" in st["series_note"]
        hist = analytics.history(s, p, range_key="all", kind="variants")
        assert [x["label"] for x in hist["series"]] == ["Size S", "Size M", "Size L"]
        assert hist["series"][2]["points"][-1]["price"] is None


def test_myntra_variant_removed_from_listing_keeps_history(container, myntra):
    myntra.push(myntra_snapshot(sizes={"S": [("1", 259, 5)], "M": [("1", 299, 3)]}),
                myntra_snapshot(sizes={"S": [("1", 259, 5)]}))
    pid, _ = register(container, MYN_URL)
    check(container, pid)
    with container.db.session_factory() as s:
        m = s.scalar(select(ProductVariant).where(ProductVariant.product_id == pid, ProductVariant.label == "M"))
        assert m.is_listed is False and m.is_available is False
        assert s.scalar(select(func.count()).select_from(PriceObservation).where(PriceObservation.variant_id == m.id)) >= 1


def test_history_ranges_and_downsampling(container, amazon):
    from datetime import datetime, UTC
    now = datetime.now(UTC)
    snaps = [amazon_snapshot(offers=[amazon_offer("A", 1000 + i)], at=now - timedelta(days=10) + timedelta(minutes=i))
             for i in range(120)]
    amazon.push(*snaps)
    pid, _ = register(container, AMZ_URL)
    for _ in range(119):
        check(container, pid)
    with container.db.session_factory() as s:
        p = s.get(Product, pid)
        assert analytics.history(s, p, range_key="7d")["series"][0]["points"] == []
        full = analytics.history(s, p, range_key="30d")
        assert len(full["series"][0]["points"]) == 120 and not full["downsampled"]
        small = analytics.history(s, p, range_key="all", max_points=50)
        assert small["downsampled"] and len(small["series"][0]["points"]) <= 51
        assert small["series"][0]["min"] == "1000.00"
        with pytest.raises(ValueError):
            analytics.history(s, p, range_key="5y")
