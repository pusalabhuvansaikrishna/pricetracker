"""Deal insights: is the current price actually a good one?

Everything here is computed from prices *this app has observed* - never from a store's
own "was" price or from third-party history. The verdict says how much data it rests on,
and returns ``insufficient_data`` rather than guessing when there isn't enough.
"""

from __future__ import annotations

import statistics
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import PriceObservation, Product
from app.money import to_decimal

WINDOW = timedelta(days=90)
MIN_DAYS = 3          # distinct days with a price before we judge anything
NEAR_LOW = Decimal("1.03")    # within 3% of the 90-day low
ABOVE_TYPICAL = Decimal("1.05")  # 5% above the typical (median daily) price

VERDICT_TEXT = {
    "unavailable": "No purchasable price right now.",
    "insufficient_data": "Not enough history yet - check back after a few days of tracking.",
    "lowest_seen": "Lowest price recorded so far.",
    "near_low": "Close to the lowest price of the last 90 days.",
    "typical": "About the usual price.",
    "above_typical": "Higher than usual - waiting may pay off.",
    "stable": "The price hasn't moved since tracking began.",
}


def _q(v: Decimal | None) -> Decimal | None:
    return v.quantize(Decimal("0.01")) if v is not None else None


def deal_insight(db: Session, product: Product, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    base = (PriceObservation.product_id == product.id, PriceObservation.scope == "product")

    latest = db.scalar(
        select(PriceObservation).where(*base)
        .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc()).limit(1)
    )
    first_at = db.scalar(select(func.min(PriceObservation.observed_at)).where(*base))
    all_time_low = db.scalar(
        select(func.min(PriceObservation.effective_price)).where(*base, PriceObservation.effective_price.is_not(None))
    )
    rows = db.execute(
        select(PriceObservation.observed_at, PriceObservation.effective_price, PriceObservation.mrp)
        .where(*base, PriceObservation.observed_at >= now - WINDOW)
        .order_by(PriceObservation.observed_at, PriceObservation.id)
    ).all()

    daily: dict = {}
    for at, price, _mrp in rows:
        if price is None:
            continue
        day = at.date()
        p = to_decimal(price)
        daily[day] = min(daily.get(day, p), p)
    lows_30 = [p for d, p in daily.items() if d >= (now - timedelta(days=30)).date()]
    current = to_decimal(latest.effective_price) if latest is not None and latest.effective_price is not None else None
    all_time_low = to_decimal(all_time_low) if all_time_low is not None else None
    prices = list(daily.values())
    typical = _q(Decimal(statistics.median(prices))) if prices else None

    if current is None:
        verdict = "unavailable"
    elif len(daily) < MIN_DAYS:
        verdict = "insufficient_data"
    elif min(prices) == max(prices) and current == prices[0]:
        verdict = "stable"
    elif all_time_low is not None and current <= all_time_low:
        verdict = "lowest_seen"
    elif current <= min(prices) * NEAR_LOW:
        verdict = "near_low"
    elif typical is not None and current > typical * ABOVE_TYPICAL:
        verdict = "above_typical"
    else:
        verdict = "typical"

    return {
        "verdict": verdict,
        "message": VERDICT_TEXT[verdict],
        "current_price": current,
        "low_30d": min(lows_30) if lows_30 else None,
        "low_90d": min(prices) if prices else None,
        "high_90d": max(prices) if prices else None,
        "typical_90d": typical,
        "all_time_low": all_time_low,
        "vs_typical_percent": (
            _q((current - typical) / typical * 100) if current is not None and typical else None
        ),
        "days_with_data": len(daily),
        "tracking_since": first_at,
        "mrp_warning": _mrp_warning(rows, latest),
    }


def _mrp_warning(rows, latest: PriceObservation | None) -> dict | None:
    """Flag an inflated 'MRP': the list price went up while the selling price did not go down.

    That pattern makes the advertised discount look bigger without the deal getting better.
    """
    if latest is None or latest.mrp is None or latest.effective_price is None:
        return None
    cur_mrp, cur_price = to_decimal(latest.mrp), to_decimal(latest.effective_price)
    for at, price, mrp in reversed(rows):
        if mrp is None or price is None:
            continue
        mrp, price = to_decimal(mrp), to_decimal(price)
        if mrp == cur_mrp:
            continue
        if mrp < cur_mrp and price <= cur_price:
            return {
                "previous_mrp": mrp, "current_mrp": cur_mrp, "changed_after": at,
                "message": (f"The listed MRP went up from ₹{mrp:,} to ₹{cur_mrp:,} while the selling price "
                            "didn't drop, so the discount shown may be overstated."),
            }
        return None
    return None
