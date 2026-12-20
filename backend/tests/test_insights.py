import csv
import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models import PriceObservation, Product
from app.services import insights
from tests.conftest import amazon_offer, amazon_snapshot
from tests.test_tracking_and_stats import AMZ_URL, check, register


def series(c, amazon, prices, mrps=None):
    """Register a product and record one check per price, spread one day apart (oldest first)."""
    snaps = [amazon_snapshot(offers=[amazon_offer("A", p)]) for p in prices]
    amazon.push(*snaps)
    pid, _ = register(c, AMZ_URL)
    for _ in prices[1:]:
        check(c, pid)
    now = datetime.now(UTC)
    with c.db.session_factory() as s:
        obs = list(s.scalars(
            select(PriceObservation).where(PriceObservation.product_id == pid, PriceObservation.scope == "product")
            .order_by(PriceObservation.id)
        ))
        assert len(obs) == len(prices)
        for i, o in enumerate(obs):
            o.observed_at = now - timedelta(days=len(prices) - 1 - i, minutes=1)
            if mrps is not None:
                o.mrp = Decimal(mrps[i]) if mrps[i] is not None else None
        s.commit()
    return pid


def insight(c, pid):
    with c.db.session_factory() as db:
        return insights.deal_insight(db, db.get(Product, pid))


def test_insufficient_data_is_not_judged(container, amazon):
    pid = series(container, amazon, [1000, 900])
    r = insight(container, pid)
    assert r["verdict"] == "insufficient_data" and r["days_with_data"] == 2


def test_lowest_seen(container, amazon):
    pid = series(container, amazon, [1200, 1100, 1150, 999])
    r = insight(container, pid)
    assert r["verdict"] == "lowest_seen"
    assert r["low_90d"] == Decimal("999.00") and r["high_90d"] == Decimal("1200.00")
    assert r["all_time_low"] == Decimal("999.00")


def test_near_low_typical_and_above(container, amazon):
    assert insight(container, series(container, amazon, [1000, 1100, 1100, 1020]))["verdict"] == "near_low"


@pytest.mark.parametrize(("prices", "verdict"), [
    ([1000, 1200, 1100, 1100], "typical"),
    ([1000, 1000, 1000, 1300], "above_typical"),
    ([1000, 1000, 1000], "stable"),
])
def test_verdicts(container, amazon, prices, verdict):
    r = insight(container, series(container, amazon, prices))
    assert r["verdict"] == verdict
    if verdict == "above_typical":
        assert r["typical_90d"] == Decimal("1000.00") and r["vs_typical_percent"] == Decimal("30.00")


def test_mrp_inflation_warning(container, amazon):
    pid = series(container, amazon, [999, 999, 999], mrps=[1499, 1499, 2499])
    w = insight(container, pid)["mrp_warning"]
    assert w and w["previous_mrp"] == Decimal("1499") and w["current_mrp"] == Decimal("2499")
    assert "overstated" in w["message"]


def test_no_mrp_warning_when_price_also_dropped(container, amazon):
    pid = series(container, amazon, [1200, 1200, 999], mrps=[1499, 1499, 2499])
    assert insight(container, pid)["mrp_warning"] is None


def test_insights_and_csv_endpoints(container, settings, amazon):
    pid = series(container, amazon, [1200, 1100, 1000])
    with container.db.session_factory() as s:  # store-supplied text that looks like a formula
        o = s.scalars(select(PriceObservation).where(PriceObservation.product_id == pid, PriceObservation.scope == "product")).first()
        o.details = {**(o.details or {}), "seller_name": "=HYPERLINK(\"x\")"}
        o.seller_id = None
        s.commit()
    with TestClient(create_app(settings, container)) as client:
        r = client.get(f"/api/products/{pid}/insights")
        assert r.status_code == 200 and r.json()["verdict"] == "lowest_seen"
        assert r.json()["low_90d"] == "1000.00"  # money stays an exact string

        r = client.get(f"/api/products/{pid}/history.csv")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        assert "attachment" in r.headers["content-disposition"]
        rows = list(csv.reader(io.StringIO(r.text)))
        assert rows[0][0] == "observed_at_utc" and len(rows) == 4
        assert [row[4] for row in rows[1:]] == ["1200.00", "1100.00", "1000.00"]
        assert any(cell.startswith("'=") for row in rows for cell in row)

        assert client.get("/api/products/999999/insights").status_code == 404
