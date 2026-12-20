"""Decimal money helpers. Floats are never used for monetary values."""
from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

TWO_PLACES = Decimal("0.01")


def to_decimal(value) -> Decimal | None:
    """Convert int/str/Decimal to a 2-dp Decimal. Returns None for missing/invalid values.

    Floats are converted through ``str`` to avoid binary artefacts.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        d = value
    else:
        try:
            if isinstance(value, float):
                value = repr(value)
            if isinstance(value, str):
                value = value.replace(",", "").replace("₹", "").replace("Rs.", "").strip()
                if not value:
                    return None
            d = Decimal(value)
        except (InvalidOperation, ValueError, TypeError):
            return None
    if not d.is_finite():
        return None
    return d.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def from_minor_units(value: int | None) -> Decimal | None:
    """Keepa style smallest-currency-unit integers (paise) -> rupees. Negative = unknown."""
    if value is None or value < 0:
        return None
    return (Decimal(value) / 100).quantize(TWO_PLACES)


def decimal_mean(values: Iterable[Decimal]) -> Decimal | None:
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return (sum(vals, Decimal(0)) / len(vals)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def percent_change(old: Decimal | None, new: Decimal | None) -> Decimal | None:
    if old is None or new is None or old == 0:
        return None
    return ((new - old) / old * 100).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def discount_percent(price: Decimal | None, mrp: Decimal | None) -> Decimal | None:
    if price is None or mrp is None or mrp <= 0 or price > mrp:
        return None
    return ((mrp - price) / mrp * 100).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
