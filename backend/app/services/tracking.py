"""Runs a price check for a product and persists the results.

Successful check -> one execution log row (success) + observations for every offer, every variant and
one product-level row, even if nothing changed.
Failed check -> one execution log row (failed). No price observations are written, so a failure can
never look like a zero price, a price drop, or an unavailable product.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    IN_STOCK,
    OUT_OF_STOCK,
    UNKNOWN,
    Marketplace,
    MonitoringExecutionLog,
    PriceObservation,
    Product,
    ProductVariant,
    Seller,
    SellerOffer,
)
from app.money import decimal_mean
from app.providers.base import (
    COVERAGE_ALL_OFFERS,
    MarketplaceProvider,
    OfferSnapshot,
    ProductSnapshot,
    ProviderError,
)
from app.providers.registry import ProviderRegistry

log = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class CheckOutcome:
    product_id: int
    execution_id: int | None
    status: str  # success | failed | deferred
    error_type: str | None = None
    error_message: str | None = None
    retry_after: float | None = None
    retryable: bool = True
    observations: int = 0
    notification_ids: list[int] = field(default_factory=list)


# ------------------------------------------------------------------ marketplace rows
def get_or_create_marketplace(db: Session, provider: MarketplaceProvider) -> Marketplace:
    mp = db.scalar(select(Marketplace).where(Marketplace.code == provider.code))
    if mp is None:
        mp = Marketplace(code=provider.code, name=provider.name, base_url=provider.base_url, currency=provider.currency)
        db.add(mp)
        db.flush()
    return mp


def ensure_marketplaces(db: Session, registry: ProviderRegistry) -> None:
    for p in registry.all():
        get_or_create_marketplace(db, p)


# ------------------------------------------------------------------ persistence helpers
def _upsert_seller(db: Session, marketplace_id: int, external_id: str, name: str | None, cache: dict) -> Seller:
    if external_id in cache:
        seller = cache[external_id]
    else:
        seller = db.scalar(
            select(Seller).where(Seller.marketplace_id == marketplace_id, Seller.external_id == external_id)
        )
        if seller is None:
            seller = Seller(marketplace_id=marketplace_id, external_id=external_id, name=name)
            db.add(seller)
            db.flush()
        cache[external_id] = seller
    if name and seller.name != name:
        seller.name = name  # never overwrite a known name with None
    return seller


def _apply_product_info(product: Product, snap: ProductSnapshot) -> None:
    product.title = snap.title[:1000] or product.title
    if snap.brand:
        product.brand = snap.brand[:255]
    if snap.image_url:
        product.image_url = snap.image_url[:2000]
    if snap.url:
        product.url = snap.url[:2000]
    if snap.color:
        product.color = snap.color[:255]
    product.currency = snap.currency
    product.data_source = snap.capabilities.data_source
    product.offer_coverage = snap.capabilities.offer_coverage
    product.coverage_note = snap.capabilities.coverage_note
    merged = dict(product.attributes or {})
    merged.update({k: v for k, v in snap.attributes.items() if v is not None})
    product.attributes = merged


def _obs_from_offer(product, execution, offer_row, snap_offer: OfferSnapshot, snap, marketplace_code) -> PriceObservation:
    return PriceObservation(
        product_id=product.id,
        execution_id=execution.id,
        scope="offer",
        offer_id=offer_row.id,
        variant_id=offer_row.variant_id,
        seller_id=offer_row.seller_id,
        marketplace_code=marketplace_code,
        price=snap_offer.price,
        mrp=snap_offer.mrp,
        delivery_charge=snap_offer.delivery_charge,
        effective_price=snap_offer.effective_price,
        currency=snap.currency,
        availability=snap_offer.availability,
        is_eligible=snap_offer.is_eligible,
        condition=snap_offer.condition,
        data_source=snap.capabilities.data_source,
        observed_at=snap.fetched_at,
        source_updated_at=snap_offer.source_updated_at or snap.source_updated_at,
        details={
            **{k: v for k, v in snap_offer.details.items() if v is not None},
            "fulfilment": snap_offer.fulfilment,
            "is_featured": snap_offer.is_featured,
            "seller_name": snap_offer.seller_name,
        },
    )


def persist_snapshot(
    db: Session, product: Product, snap: ProductSnapshot, execution: MonitoringExecutionLog
) -> list[PriceObservation]:
    """Upsert sellers / variants / offers and write observations for one successful check."""
    if snap.identity.external_id != product.external_id:
        raise ValueError("snapshot does not belong to this product")
    now = snap.fetched_at
    marketplace_code = product.marketplace.code
    _apply_product_info(product, snap)
    full_coverage = snap.capabilities.offer_coverage == COVERAGE_ALL_OFFERS

    # ---- variants
    existing_variants = {v.external_id: v for v in db.scalars(
        select(ProductVariant).where(ProductVariant.product_id == product.id)
    )}
    seen_variant_keys: set[str] = set()
    for vs in snap.variants:
        v = existing_variants.get(vs.variant_key)
        if v is None:
            v = ProductVariant(product_id=product.id, external_id=vs.variant_key, label=vs.label, first_seen_at=now)
            db.add(v)
            existing_variants[vs.variant_key] = v
        v.label = vs.label
        v.size = vs.size
        v.color = vs.color
        v.sort_order = vs.sort_order
        v.attributes = vs.attributes
        v.is_available = vs.is_available
        v.is_listed = True
        v.last_seen_at = now
        seen_variant_keys.add(vs.variant_key)
    for key, v in existing_variants.items():
        if key not in seen_variant_keys and v.is_listed and snap.variants:
            # Gone from a complete size list: not purchasable. History is kept.
            v.is_listed = False
            v.is_available = False if full_coverage else None
    db.flush()

    # ---- sellers + offers
    seller_cache: dict[str, Seller] = {}
    existing_offers = {o.offer_key: o for o in db.scalars(select(SellerOffer).where(SellerOffer.product_id == product.id))}
    observations: list[PriceObservation] = []
    offer_rows: dict[str, SellerOffer] = {}
    for so in snap.offers:
        seller = (
            _upsert_seller(db, product.marketplace_id, so.seller_external_id, so.seller_name, seller_cache)
            if so.seller_external_id
            else None
        )
        variant = existing_variants.get(so.variant_key) if so.variant_key else None
        row = existing_offers.get(so.offer_key)
        if row is None:
            row = SellerOffer(product_id=product.id, offer_key=so.offer_key, first_seen_at=now)
            db.add(row)
            existing_offers[so.offer_key] = row
        row.seller_id = seller.id if seller else None
        row.variant_id = variant.id if variant else None
        row.condition = so.condition
        row.fulfilment = so.fulfilment
        row.offer_url = so.offer_url
        row.is_featured = so.is_featured
        row.is_listed = True
        row.last_seen_at = now
        offer_rows[so.offer_key] = row
    for key, row in existing_offers.items():
        if key not in offer_rows:
            row.is_listed = False  # seller disappeared: keep history, just mark it
            row.is_featured = False
    db.flush()

    for so in snap.offers:
        observations.append(_obs_from_offer(product, execution, offer_rows[so.offer_key], so, snap, marketplace_code))

    # ---- variant-level rows (lowest eligible seller per size)
    for vs in snap.variants:
        v = existing_variants[vs.variant_key]
        v_offers = [so for so in snap.offers if so.variant_key == vs.variant_key]
        eligible = [so for so in v_offers if so.is_eligible]
        best = min(eligible, key=lambda o: o.effective_price) if eligible else None
        if best is not None:
            availability = IN_STOCK
        elif vs.is_available is False:
            availability = OUT_OF_STOCK
        else:
            availability = UNKNOWN
        best_row = offer_rows[best.offer_key] if best else None
        observations.append(
            PriceObservation(
                product_id=product.id,
                execution_id=execution.id,
                scope="variant",
                offer_id=best_row.id if best_row else None,
                variant_id=v.id,
                seller_id=best_row.seller_id if best_row else None,
                marketplace_code=marketplace_code,
                price=best.price if best else None,
                mrp=best.mrp if best else None,
                delivery_charge=best.delivery_charge if best else None,
                effective_price=best.effective_price if best else None,
                currency=snap.currency,
                availability=availability,
                is_eligible=best is not None,
                condition=best.condition if best else None,
                data_source=snap.capabilities.data_source,
                observed_at=now,
                source_updated_at=snap.source_updated_at,
                details={
                    "offers_count": len(v_offers),
                    "eligible_count": len(eligible),
                    "seller_name": best.seller_name if best else None,
                    "highest_eligible": str(max(o.effective_price for o in eligible)) if eligible else None,
                },
            )
        )

    # ---- product-level row (lowest eligible offer overall)
    eligible = snap.eligible_offers
    best = min(eligible, key=lambda o: o.effective_price) if eligible else None
    worst = max(eligible, key=lambda o: o.effective_price) if eligible else None
    featured = next((so for so in snap.offers if so.is_featured and so.is_eligible), None)
    if best is not None:
        availability = IN_STOCK
    elif snap.availability == OUT_OF_STOCK or (snap.offers and all(o.availability == OUT_OF_STOCK for o in snap.offers)):
        availability = OUT_OF_STOCK
    elif full_coverage and not snap.offers and snap.availability != UNKNOWN:
        availability = snap.availability
    else:
        availability = UNKNOWN
    best_row = offer_rows[best.offer_key] if best else None
    observations.append(
        PriceObservation(
            product_id=product.id,
            execution_id=execution.id,
            scope="product",
            offer_id=best_row.id if best_row else None,
            variant_id=best_row.variant_id if best_row else None,
            seller_id=best_row.seller_id if best_row else None,
            marketplace_code=marketplace_code,
            price=best.price if best else None,
            mrp=(best.mrp if best and best.mrp else snap.headline_mrp),
            delivery_charge=best.delivery_charge if best else None,
            effective_price=best.effective_price if best else None,
            currency=snap.currency,
            availability=availability,
            is_eligible=best is not None,
            condition=best.condition if best else None,
            data_source=snap.capabilities.data_source,
            observed_at=now,
            source_updated_at=snap.source_updated_at,
            details={
                "offers_count": len(snap.offers),
                "eligible_count": len(eligible),
                "seller_name": best.seller_name if best else None,
                "highest_eligible": str(worst.effective_price) if worst else None,
                "highest_seller_name": worst.seller_name if worst else None,
                "average_eligible": str(decimal_mean(o.effective_price for o in eligible)) if eligible else None,
                "featured_offer_id": offer_rows[featured.offer_key].id if featured else None,
                "featured_price": str(featured.effective_price) if featured else None,
                "headline_price": str(snap.headline_price) if snap.headline_price is not None else None,
                "offer_coverage": snap.capabilities.offer_coverage,
            },
        )
    )
    db.add_all(observations)
    db.flush()
    return observations


# ------------------------------------------------------------------ running checks
def record_success(
    db: Session, product: Product, snap: ProductSnapshot, *, trigger: str, started_at: datetime, started_perf: float
) -> tuple[MonitoringExecutionLog, list[PriceObservation]]:
    execution = MonitoringExecutionLog(
        product_id=product.id,
        trigger=trigger,
        status="success",
        started_at=started_at,
        finished_at=utcnow(),
        duration_ms=int((time.perf_counter() - started_perf) * 1000),
        data_source=snap.capabilities.data_source,
        offers_count=len(snap.offers),
        source_updated_at=snap.source_updated_at,
        warnings=list(snap.warnings),
    )
    db.add(execution)
    db.flush()
    observations = persist_snapshot(db, product, snap, execution)
    execution.observations_count = len(observations)
    cfg = product.monitoring
    if cfg is not None:
        cfg.last_run_at = execution.finished_at
        cfg.last_success_at = execution.finished_at
        cfg.last_status = "success"
        cfg.last_error = None
        cfg.consecutive_failures = 0
        cfg.success_count = (cfg.success_count or 0) + 1
    return execution, observations


def record_failure(
    db: Session, product: Product, exc: Exception, *, trigger: str, started_at: datetime, started_perf: float,
    data_source: str | None,
) -> MonitoringExecutionLog:
    if isinstance(exc, ProviderError):
        error_type, message = exc.error_type, exc.message
        status = "deferred" if exc.error_type == "rate_limited" else "failed"
    else:
        error_type, message, status = "internal_error", f"{type(exc).__name__}: {exc}", "failed"
    execution = MonitoringExecutionLog(
        product_id=product.id,
        trigger=trigger,
        status=status,
        started_at=started_at,
        finished_at=utcnow(),
        duration_ms=int((time.perf_counter() - started_perf) * 1000),
        data_source=data_source,
        error_type=error_type,
        error_message=message[:4000],
    )
    db.add(execution)
    cfg = product.monitoring
    if cfg is not None:
        cfg.last_run_at = execution.finished_at
        cfg.last_status = status
        cfg.last_error = f"{error_type}: {message}"[:4000]
        if status == "failed":
            cfg.consecutive_failures = (cfg.consecutive_failures or 0) + 1
            cfg.failure_count = (cfg.failure_count or 0) + 1
    db.flush()
    return execution


def run_check(
    session_factory,
    registry: ProviderRegistry,
    product_id: int,
    *,
    trigger: str = "scheduler",
    alert_engine=None,
) -> CheckOutcome:
    """Fetch + persist one check. Network I/O happens outside any DB transaction."""
    with session_factory() as db:
        product = db.get(Product, product_id)
        if product is None:
            return CheckOutcome(product_id, None, "failed", "not_found", "Product no longer exists", retryable=False)
        provider = registry.get(product.marketplace.code)
        identity = provider.identity_for(product.external_id, product.url)
        data_source = provider.capabilities().data_source

    started_at, started_perf = utcnow(), time.perf_counter()
    snap: ProductSnapshot | None = None
    error: Exception | None = None
    try:
        snap = provider.fetch(identity)
    except ProviderError as exc:
        error = exc
        log.warning("check failed product=%s type=%s msg=%s", product_id, exc.error_type, exc.message)
    except Exception as exc:  # noqa: BLE001 - recorded, never swallowed silently
        error = exc
        log.exception("unexpected error checking product=%s", product_id)

    with session_factory() as db:
        try:
            product = db.get(Product, product_id)
            if product is None:
                return CheckOutcome(product_id, None, "failed", "not_found", "Product deleted during check", retryable=False)
            if error is not None or snap is None:
                execution = record_failure(
                    db, product, error, trigger=trigger, started_at=started_at, started_perf=started_perf,
                    data_source=data_source,
                )
                db.commit()
                pe = error if isinstance(error, ProviderError) else None
                return CheckOutcome(
                    product_id, execution.id, execution.status, execution.error_type, execution.error_message,
                    retry_after=pe.retry_after if pe else None,
                    retryable=pe.retryable if pe else True,
                )
            execution, observations = record_success(
                db, product, snap, trigger=trigger, started_at=started_at, started_perf=started_perf
            )
            notification_ids: list[int] = []
            if alert_engine is not None:
                notification_ids = alert_engine.evaluate(db, product, execution, observations, snap)
            db.commit()
        except Exception:
            db.rollback()
            raise
    outcome = CheckOutcome(product_id, execution.id, "success", observations=len(observations),
                           notification_ids=notification_ids)
    if alert_engine is not None and notification_ids:
        alert_engine.deliver(session_factory, notification_ids)
    return outcome
