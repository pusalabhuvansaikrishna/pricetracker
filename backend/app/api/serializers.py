from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import PriceAlert, PriceObservation, Product, ProductVariant
from app.money import discount_percent, percent_change
from app.providers.base import COVERAGE_ALL_OFFERS, ProductSnapshot
from app.schemas import (
    CapabilitiesOut,
    MarketplaceOut,
    MonitoringOut,
    OfferPreview,
    PreviewOut,
    PriceSummary,
    ProductOut,
    VariantPreview,
)
from app.services.alerts import resolve_tracked_value
from app.services.analytics import latest_success_execution

TARGET_LABELS = {
    "cheapest": "Cheapest eligible offer",
    "featured": "Featured (Buy Box) offer",
    "seller": "Selected seller",
    "variant": "Selected size",
}


def _direction(prev, cur) -> str:
    if prev is None or cur is None:
        return "unknown"
    return "down" if cur < prev else ("up" if cur > prev else "unchanged")


def build_summary(db: Session, product: Product) -> PriceSummary:
    latest = db.scalar(
        select(PriceObservation)
        .where(PriceObservation.product_id == product.id, PriceObservation.scope == "product")
        .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc()).limit(1)
    )
    if latest is None:
        return PriceSummary()
    current = latest.effective_price
    previous = None
    if current is not None:
        # previous *different* price, so "previous price" is meaningful at short intervals
        previous = db.scalar(
            select(PriceObservation.effective_price)
            .where(
                PriceObservation.product_id == product.id,
                PriceObservation.scope == "product",
                PriceObservation.effective_price.is_not(None),
                PriceObservation.effective_price != current,
            )
            .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc()).limit(1)
        )
    mn, mx = db.execute(
        select(func.min(PriceObservation.effective_price), func.max(PriceObservation.effective_price)).where(
            PriceObservation.product_id == product.id, PriceObservation.scope == "product",
            PriceObservation.effective_price.is_not(None),
        )
    ).one()
    details = latest.details or {}
    summary = PriceSummary(
        current_price=current,
        previous_price=previous,
        price_change=(current - previous) if current is not None and previous is not None else None,
        percent_change=percent_change(previous, current),
        direction=_direction(previous, current) if previous is not None else ("unchanged" if current is not None else "unknown"),
        availability=latest.availability,
        mrp=latest.mrp,
        discount_percent=discount_percent(latest.price, latest.mrp),
        cheapest_seller=(latest.seller.name if latest.seller and latest.seller.name else details.get("seller_name")),
        cheapest_variant=latest.variant.label if latest.variant else None,
        historical_min=mn,
        historical_max=mx,
        last_checked_at=latest.observed_at,
        source_updated_at=latest.source_updated_at,
        offers_count=int(details.get("offers_count") or 0),
        eligible_count=int(details.get("eligible_count") or 0),
    )
    cfg = product.monitoring
    target = cfg.tracking_target if cfg else "cheapest"
    if target == "cheapest":
        summary.tracked_price, summary.tracked_label = current, TARGET_LABELS["cheapest"]
    else:
        obs = list(db.scalars(select(PriceObservation).where(PriceObservation.execution_id == latest.execution_id)))
        tv = resolve_tracked_value(
            obs, target, seller_id=cfg.target_seller_id, variant_id=cfg.target_variant_id,
            full_coverage=product.offer_coverage == COVERAGE_ALL_OFFERS,
        )
        label = TARGET_LABELS[target]
        if target == "seller" and tv.seller_name:
            label = f"Seller: {tv.seller_name}"
        if target == "variant" and tv.variant_label:
            label = f"Size {tv.variant_label}"
        summary.tracked_price, summary.tracked_label = tv.price, label
    return summary


def monitoring_out(product: Product) -> MonitoringOut | None:
    cfg = product.monitoring
    if cfg is None:
        return None
    out = MonitoringOut.model_validate(cfg)
    out.is_running = bool(cfg.locked_until and cfg.locked_until > datetime.now(UTC))
    return out


def product_out(db: Session, product: Product) -> ProductOut:
    alerts = list(db.scalars(select(PriceAlert).where(PriceAlert.product_id == product.id)))
    has_variants = db.scalar(select(func.count(ProductVariant.id)).where(ProductVariant.product_id == product.id)) or 0
    return ProductOut(
        id=product.id,
        marketplace=MarketplaceOut.model_validate(product.marketplace),
        store_name=product.store_name,
        external_id=product.external_id,
        title=product.title,
        brand=product.brand,
        image_url=product.image_url,
        url=product.url,
        color=product.color,
        currency=product.currency,
        data_source=product.data_source,
        offer_coverage=product.offer_coverage,
        coverage_note=product.coverage_note,
        alert_emails=list(product.alert_emails or []),
        attributes=product.attributes or {},
        created_at=product.created_at,
        monitoring=monitoring_out(product),
        summary=build_summary(db, product),
        alerts_count=len(alerts),
        target_reached=any(
            a.is_enabled and a.alert_type == "target_price" and (a.state or {}).get("armed") is False for a in alerts
        ),
        has_variants=has_variants > 0,
    )


def preview_out(snap: ProductSnapshot, provider, existing_id: int | None) -> PreviewOut:
    variant_labels = {v.variant_key: v.label for v in snap.variants}
    eligible = snap.eligible_offers
    lowest = min((o.effective_price for o in eligible), default=None)
    variants = []
    for v in snap.variants:
        v_eligible = [o.effective_price for o in eligible if o.variant_key == v.variant_key]
        variants.append(VariantPreview(variant_key=v.variant_key, label=v.label, is_available=v.is_available,
                                       lowest_price=min(v_eligible) if v_eligible else None))
    caps = snap.capabilities
    return PreviewOut(
        marketplace=MarketplaceOut(code=provider.code, name=provider.name),
        store_name=str((snap.attributes or {}).get("site_name") or provider.name),
        external_id=snap.identity.external_id,
        canonical_url=snap.url or snap.identity.canonical_url,
        title=snap.title,
        brand=snap.brand,
        image_url=snap.image_url,
        color=snap.color,
        headline_price=snap.headline_price,
        headline_mrp=snap.headline_mrp,
        discount_percent=discount_percent(snap.headline_price, snap.headline_mrp),
        availability=snap.availability,
        lowest_eligible_price=lowest,
        capabilities=CapabilitiesOut(**caps.__dict__),
        offers=[
            OfferPreview(
                offer_key=o.offer_key, seller_name=o.seller_name or o.seller_external_id,
                variant_label=variant_labels.get(o.variant_key) if o.variant_key else None,
                price=o.price, mrp=o.mrp, delivery_charge=o.delivery_charge, effective_price=o.effective_price,
                availability=o.availability, condition=o.condition, fulfilment=o.fulfilment,
                is_featured=o.is_featured, is_eligible=o.is_eligible,
            )
            for o in sorted(snap.offers, key=lambda o: (not o.is_eligible, o.effective_price or 0))
        ][:100],
        variants=variants,
        warnings=snap.warnings,
        fetched_at=snap.fetched_at,
        existing_product_id=existing_id,
    )


def latest_execution_id(db: Session, product_id: int) -> int | None:
    e = latest_success_execution(db, product_id)
    return e.id if e else None
