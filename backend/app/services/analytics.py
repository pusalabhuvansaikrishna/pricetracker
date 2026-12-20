"""Price statistics and history series. All money maths uses Decimal; failed checks and NULL prices are
excluded because failures never create observations and NULL means "no purchasable price"."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import MonitoringExecutionLog, PriceObservation, Product, ProductVariant, SellerOffer
from app.money import decimal_mean, percent_change, to_decimal

RANGES = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30), "90d": timedelta(days=90), "all": None}

ELIGIBILITY_NOTE = (
    "Eligible offers are in stock, in new condition and have a known price. Effective price = price + delivery "
    "charge when the source reports delivery; otherwise the item price alone."
)


def _d(v) -> Decimal | None:
    return to_decimal(v) if v is not None else None


def latest_success_execution(db: Session, product_id: int) -> MonitoringExecutionLog | None:
    return db.scalar(
        select(MonitoringExecutionLog)
        .where(MonitoringExecutionLog.product_id == product_id, MonitoringExecutionLog.status == "success")
        .order_by(MonitoringExecutionLog.started_at.desc(), MonitoringExecutionLog.id.desc())
        .limit(1)
    )


def _aggregate(db: Session, *where, group_col=None):
    """min/max/sum/count of effective_price over priced observations."""
    cols = [
        func.min(PriceObservation.effective_price),
        func.max(PriceObservation.effective_price),
        func.sum(PriceObservation.effective_price),
        func.count(PriceObservation.effective_price),
        func.min(PriceObservation.observed_at),
        func.max(PriceObservation.observed_at),
    ]
    stmt = select(*( [group_col] if group_col is not None else []), *cols).where(
        PriceObservation.effective_price.is_not(None), *where
    )
    if group_col is not None:
        stmt = stmt.group_by(group_col)
    return db.execute(stmt).all()


def _agg_dict(row) -> dict:
    mn, mx, total, count, first, last = row[-6:]
    count = int(count or 0)
    avg = (_d(total) / count).quantize(Decimal("0.01")) if count and total is not None else None
    return {
        "min": _d(mn), "max": _d(mx), "avg": avg, "count": count,
        "first_observed_at": first.replace(tzinfo=UTC) if first and first.tzinfo is None else first,
        "last_observed_at": last.replace(tzinfo=UTC) if last and last.tzinfo is None else last,
    }


def _min_at(db: Session, product_id: int, scope: str, value: Decimal | None, *, extra=()) -> datetime | None:
    if value is None:
        return None
    return db.scalar(
        select(PriceObservation.observed_at)
        .where(PriceObservation.product_id == product_id, PriceObservation.scope == scope,
               PriceObservation.effective_price == value, *extra)
        .order_by(PriceObservation.observed_at.desc()).limit(1)
    )


def _seller_label(obs: PriceObservation | None, offer: SellerOffer | None = None) -> str | None:
    if offer is not None and offer.seller is not None:
        return offer.seller.name or offer.seller.external_id
    if obs is not None:
        if obs.seller is not None:
            return obs.seller.name or obs.seller.external_id
        return (obs.details or {}).get("seller_name")
    return None


def offer_rows(db: Session, product: Product) -> list[dict]:
    """Every offer ever seen for the product, with its latest observation and its own history stats."""
    offers = list(db.scalars(select(SellerOffer).where(SellerOffer.product_id == product.id)))
    if not offers:
        return []
    latest_ids = db.scalars(
        select(func.max(PriceObservation.id))
        .where(PriceObservation.product_id == product.id, PriceObservation.scope == "offer")
        .group_by(PriceObservation.offer_id)
    ).all()
    latest = {o.offer_id: o for o in db.scalars(select(PriceObservation).where(PriceObservation.id.in_(latest_ids)))}
    stats = {
        row[0]: _agg_dict(row)
        for row in _aggregate(
            db, PriceObservation.product_id == product.id, PriceObservation.scope == "offer",
            group_col=PriceObservation.offer_id,
        )
    }
    prev_price: dict[int, Decimal | None] = {}
    for offer in offers:
        prev = db.scalars(
            select(PriceObservation.effective_price)
            .where(PriceObservation.offer_id == offer.id, PriceObservation.scope == "offer",
                   PriceObservation.effective_price.is_not(None))
            .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc())
            .limit(2)
        ).all()
        prev_price[offer.id] = _d(prev[1]) if len(prev) > 1 else None

    rows = []
    for offer in offers:
        obs = latest.get(offer.id)
        s = stats.get(offer.id, {"min": None, "max": None, "avg": None, "count": 0})
        current = _d(obs.effective_price) if obs is not None else None
        prev = prev_price.get(offer.id)
        rows.append({
            "id": offer.id,
            "offer_key": offer.offer_key,
            "seller_id": offer.seller_id,
            "seller_name": _seller_label(obs, offer),
            "seller_external_id": offer.seller.external_id if offer.seller else None,
            "variant_id": offer.variant_id,
            "variant_label": offer.variant.label if offer.variant else None,
            "condition": offer.condition,
            "fulfilment": offer.fulfilment,
            "offer_url": offer.offer_url,
            "is_featured": offer.is_featured,
            "is_listed": offer.is_listed,
            "price": _d(obs.price) if obs else None,
            "mrp": _d(obs.mrp) if obs else None,
            "delivery_charge": _d(obs.delivery_charge) if obs else None,
            "delivery_known": bool(obs is not None and obs.delivery_charge is not None),
            "effective_price": current,
            "availability": (obs.availability if obs else "unknown") if offer.is_listed else "not_listed",
            "is_eligible": bool(obs and obs.is_eligible and offer.is_listed),
            "last_checked_at": obs.observed_at if obs else None,
            "source_updated_at": obs.source_updated_at if obs else None,
            "first_seen_at": offer.first_seen_at,
            "last_seen_at": offer.last_seen_at,
            "previous_price": prev,
            "price_change": (current - prev) if current is not None and prev is not None else None,
            "percent_change": percent_change(prev, current),
            "historical_min": s["min"],
            "historical_max": s["max"],
            "historical_avg": s["avg"],
            "observation_count": s["count"],
        })
    rows.sort(key=lambda r: (not r["is_eligible"], r["effective_price"] is None, r["effective_price"] or 0))
    return rows


def variant_rows(db: Session, product: Product) -> list[dict]:
    variants = list(db.scalars(select(ProductVariant).where(ProductVariant.product_id == product.id).order_by(ProductVariant.sort_order)))
    if not variants:
        return []
    latest_ids = db.scalars(
        select(func.max(PriceObservation.id))
        .where(PriceObservation.product_id == product.id, PriceObservation.scope == "variant")
        .group_by(PriceObservation.variant_id)
    ).all()
    latest = {o.variant_id: o for o in db.scalars(select(PriceObservation).where(PriceObservation.id.in_(latest_ids)))}
    stats = {
        row[0]: _agg_dict(row)
        for row in _aggregate(
            db, PriceObservation.product_id == product.id, PriceObservation.scope == "variant",
            group_col=PriceObservation.variant_id,
        )
    }
    current_offers = defaultdict(list)
    for r in offer_rows(db, product):
        if r["variant_id"] and r["is_eligible"] and r["effective_price"] is not None:
            current_offers[r["variant_id"]].append(r)
    rows = []
    for v in variants:
        obs = latest.get(v.id)
        s = stats.get(v.id, {"min": None, "max": None, "avg": None, "count": 0})
        prices = [o["effective_price"] for o in current_offers.get(v.id, [])]
        prev = db.scalars(
            select(PriceObservation.effective_price)
            .where(PriceObservation.variant_id == v.id, PriceObservation.scope == "variant",
                   PriceObservation.effective_price.is_not(None))
            .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc()).limit(2)
        ).all()
        current = _d(obs.effective_price) if obs else None
        previous = _d(prev[1]) if len(prev) > 1 else None
        rows.append({
            "id": v.id,
            "external_id": v.external_id,
            "label": v.label,
            "size": v.size,
            "color": v.color,
            "is_available": v.is_available,
            "is_listed": v.is_listed,
            "current_price": current,
            "mrp": _d(obs.mrp) if obs else None,
            "availability": obs.availability if obs else "unknown",
            "cheapest_seller": (obs.details or {}).get("seller_name") if obs else None,
            "current_lowest": min(prices) if prices else None,
            "current_highest": max(prices) if prices else None,
            "current_average": decimal_mean(prices),
            "eligible_offers": len(prices),
            "previous_price": previous,
            "price_change": (current - previous) if current is not None and previous is not None else None,
            "percent_change": percent_change(previous, current),
            "historical_min": s["min"],
            "historical_max": s["max"],
            "historical_avg": s["avg"],
            "observation_count": s["count"],
            "last_checked_at": obs.observed_at if obs else None,
            "first_seen_at": v.first_seen_at,
            "last_seen_at": v.last_seen_at,
        })
    return rows


def product_statistics(db: Session, product: Product) -> dict:
    latest_exec = latest_success_execution(db, product.id)
    current = {"lowest": None, "highest": None, "average": None, "spread": None,
               "cheapest_seller": None, "most_expensive_seller": None, "eligible_offers": 0, "total_offers": 0,
               "featured_price": None, "availability": "unknown", "observed_at": None}
    if latest_exec is not None:
        obs = list(db.scalars(select(PriceObservation).where(PriceObservation.execution_id == latest_exec.id)))
        offer_obs = [o for o in obs if o.scope == "offer"]
        eligible = [o for o in offer_obs if o.is_eligible and o.effective_price is not None]
        product_obs = next((o for o in obs if o.scope == "product"), None)
        current["total_offers"] = len(offer_obs)
        current["eligible_offers"] = len(eligible)
        current["observed_at"] = latest_exec.finished_at
        if product_obs is not None:
            current["availability"] = product_obs.availability
            current["featured_price"] = _d((product_obs.details or {}).get("featured_price"))
        if eligible:
            lo = min(eligible, key=lambda o: o.effective_price)
            hi = max(eligible, key=lambda o: o.effective_price)
            current.update(
                lowest=_d(lo.effective_price), highest=_d(hi.effective_price),
                average=decimal_mean(_d(o.effective_price) for o in eligible),
                spread=_d(hi.effective_price) - _d(lo.effective_price),
                cheapest_seller=_seller_label(lo), most_expensive_seller=_seller_label(hi),
            )
            if any(o.variant_id for o in eligible):
                lo_v, hi_v = lo.variant.label if lo.variant else None, hi.variant.label if hi.variant else None
                current["cheapest_variant"] = lo_v
                current["most_expensive_variant"] = hi_v

    agg = _aggregate(db, PriceObservation.product_id == product.id, PriceObservation.scope == "product")
    hist = _agg_dict(agg[0]) if agg else {"min": None, "max": None, "avg": None, "count": 0}
    hist["min_at"] = _min_at(db, product.id, "product", hist["min"])
    hist["max_at"] = _min_at(db, product.id, "product", hist["max"])

    # change vs previous successful observation (product-level series)
    last_two = list(db.scalars(
        select(PriceObservation).where(PriceObservation.product_id == product.id, PriceObservation.scope == "product")
        .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc()).limit(2)
    ))
    latest_price = _d(last_two[0].effective_price) if last_two else None
    previous_price = _d(last_two[1].effective_price) if len(last_two) > 1 else None
    change = {
        "current": latest_price,
        "previous": previous_price,
        "difference": (latest_price - previous_price) if latest_price is not None and previous_price is not None else None,
        "percent": percent_change(previous_price, latest_price),
        "direction": _direction(previous_price, latest_price),
    }
    # change vs first-ever price (total difference over tracked history)
    first = db.scalar(
        select(PriceObservation.effective_price)
        .where(PriceObservation.product_id == product.id, PriceObservation.scope == "product",
               PriceObservation.effective_price.is_not(None))
        .order_by(PriceObservation.observed_at.asc(), PriceObservation.id.asc()).limit(1)
    )
    first = _d(first)
    since_first = {
        "first_price": first,
        "difference": (latest_price - first) if latest_price is not None and first is not None else None,
        "percent": percent_change(first, latest_price),
    }

    sellers = [
        {k: r[k] for k in ("id", "seller_name", "variant_label", "condition", "historical_min", "historical_max",
                           "historical_avg", "observation_count", "effective_price", "is_listed")}
        for r in offer_rows(db, product)
    ]
    variants = variant_rows(db, product)
    return {
        "product_id": product.id,
        "currency": product.currency,
        "offer_coverage": product.offer_coverage,
        "coverage_note": product.coverage_note,
        "eligibility_note": ELIGIBILITY_NOTE,
        "series_note": (
            "Product-level figures track the lowest eligible price across all offers"
            + (" and sizes. Sizes are never averaged together — see per-size statistics." if variants else ".")
        ),
        "current": current,
        "historical": hist,
        "change": change,
        "since_first": since_first,
        "sellers": sellers,
        "variants": variants,
    }


def _direction(prev: Decimal | None, cur: Decimal | None) -> str:
    if prev is None or cur is None:
        return "unknown"
    if cur < prev:
        return "down"
    if cur > prev:
        return "up"
    return "unchanged"


# ------------------------------------------------------------------ history series
@dataclass
class SeriesSpec:
    key: str
    label: str
    kind: str  # product | offer | variant
    where: tuple


def _downsample(points: list[dict], max_points: int) -> tuple[list[dict], bool]:
    if len(points) <= max_points:
        return points, False
    start = datetime.fromisoformat(points[0]["t"])
    end = datetime.fromisoformat(points[-1]["t"])
    span = (end - start).total_seconds() or 1
    bucket = span / max_points
    buckets: dict[int, dict] = {}
    for p in points:
        idx = int((datetime.fromisoformat(p["t"]) - start).total_seconds() / bucket)
        cur = buckets.get(idx)
        if cur is None:
            buckets[idx] = dict(p)
            continue
        # keep the lowest price in the bucket (null prices only when the whole bucket is null)
        if p["price"] is not None and (cur["price"] is None or Decimal(p["price"]) < Decimal(cur["price"])):
            buckets[idx] = dict(p)
    return [buckets[k] for k in sorted(buckets)], True


def history(
    db: Session,
    product: Product,
    *,
    range_key: str = "30d",
    kind: str = "product",
    offer_id: int | None = None,
    variant_id: int | None = None,
    max_points: int = 1000,
) -> dict:
    if range_key not in RANGES:
        raise ValueError(f"range must be one of {', '.join(RANGES)}")
    delta = RANGES[range_key]
    since = datetime.now(UTC) - delta if delta else None

    specs: list[SeriesSpec] = []
    if kind == "product":
        specs.append(SeriesSpec("product", "Lowest eligible price", "product", (PriceObservation.scope == "product",)))
    elif kind == "offers":
        for o in db.scalars(select(SellerOffer).where(SellerOffer.product_id == product.id)):
            if offer_id is not None and o.id != offer_id:
                continue
            label = (o.seller.name or o.seller.external_id) if o.seller else "Offer"
            if o.variant is not None:
                label = f"{o.variant.label} · {label}"
            if o.condition and o.condition != "new":
                label += f" ({o.condition.replace('_', ' ')})"
            specs.append(SeriesSpec(f"offer-{o.id}", label, "offer",
                                    (PriceObservation.scope == "offer", PriceObservation.offer_id == o.id)))
    elif kind == "variants":
        for v in db.scalars(select(ProductVariant).where(ProductVariant.product_id == product.id).order_by(ProductVariant.sort_order)):
            if variant_id is not None and v.id != variant_id:
                continue
            specs.append(SeriesSpec(f"variant-{v.id}", f"Size {v.label}", "variant",
                                    (PriceObservation.scope == "variant", PriceObservation.variant_id == v.id)))
    else:
        raise ValueError("kind must be product, offers or variants")

    series = []
    any_downsampled = False
    for spec in specs:
        stmt = select(
            PriceObservation.observed_at, PriceObservation.effective_price, PriceObservation.price,
            PriceObservation.delivery_charge, PriceObservation.availability, PriceObservation.seller_id,
        ).where(PriceObservation.product_id == product.id, *spec.where)
        if since is not None:
            stmt = stmt.where(PriceObservation.observed_at >= since)
        stmt = stmt.order_by(PriceObservation.observed_at.asc(), PriceObservation.id.asc())
        points = [
            {
                "t": (t if t.tzinfo else t.replace(tzinfo=UTC)).isoformat(),
                "price": str(_d(eff)) if eff is not None else None,
                "item_price": str(_d(p)) if p is not None else None,
                "delivery": str(_d(dc)) if dc is not None else None,
                "availability": av,
            }
            for t, eff, p, dc, av, _sid in db.execute(stmt).all()
        ]
        points, ds = _downsample(points, max_points)
        any_downsampled |= ds
        priced = [Decimal(p["price"]) for p in points if p["price"] is not None]
        series.append({
            "key": spec.key, "label": spec.label, "kind": spec.kind, "points": points,
            "min": str(min(priced)) if priced else None, "max": str(max(priced)) if priced else None,
        })
    return {
        "product_id": product.id,
        "range": range_key,
        "kind": kind,
        "currency": product.currency,
        "downsampled": any_downsampled,
        "downsample_note": "Long ranges are reduced to the lowest price per time bucket." if any_downsampled else None,
        "series": series,
    }
