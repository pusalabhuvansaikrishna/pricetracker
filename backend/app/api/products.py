from __future__ import annotations

import csv
import io
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import exact_json, external_fetch_limit, get_container, get_db, get_product
from app.api.serializers import monitoring_out, preview_out, product_out
from app.container import Container
from app.models import (
    Marketplace,
    MonitoringExecutionLog,
    PriceAlert,
    PriceObservation,
    Product,
    ProductVariant,
    Seller,
    SellerOffer,
)
from app.schemas import (
    AlertIn,
    AlertOut,
    CheckOut,
    ExecutionOut,
    MonitorConfigIn,
    MonitoringOut,
    PreviewOut,
    ProductOut,
    ProductUpdateIn,
    RegisterIn,
    RegisterOut,
    UrlIn,
)
from app.services import analytics, email_templates, insights, monitoring, registration
from app.services.alerts import AlertEngine

router = APIRouter(prefix="/api/products", tags=["products"])

SortKey = Literal["created", "title", "price", "change", "last_checked"]


@router.post("/preview", response_model=PreviewOut, dependencies=[Depends(external_fetch_limit)])
def preview_product(body: UrlIn, db: Session = Depends(get_db), c: Container = Depends(get_container)):
    """Detect the marketplace, fetch product data and return a preview. Nothing is saved."""
    result = registration.preview(db, c.registry, c.cache, body.url)
    return preview_out(result.snapshot, result.detection.provider, result.existing_product_id)


@router.post("", response_model=RegisterOut, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(external_fetch_limit)],
             responses={200: {"description": "Product was already registered"}})
def register_product(body: RegisterIn, response: Response, c: Container = Depends(get_container)):
    """Register a product from its URL (deduplicated). Records the first observation immediately."""
    try:
        product_id, created = registration.register(
            c.db.session_factory, c.registry, c.cache, body.url,
            interval_seconds=body.interval_seconds, start_monitoring=body.start_monitoring, alert_engine=c.alerts,
            alert_emails=body.alert_emails,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not created:
        response.status_code = status.HTTP_200_OK
    with c.db.session_factory() as db:
        product = db.get(Product, product_id)
        return RegisterOut(created=created, product=product_out(db, product))


@router.get("", response_model=list[ProductOut])
def list_products(
    db: Session = Depends(get_db),
    marketplace: str | None = Query(default=None, description="marketplace code, e.g. amazon_in"),
    monitoring_status: Literal["active", "paused", "stopped"] | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=200),
    sort: SortKey = "created",
    order: Literal["asc", "desc"] = "desc",
):
    stmt = select(Product).join(Marketplace)
    if marketplace:
        stmt = stmt.where(Marketplace.code == marketplace)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(func.lower(Product.title).like(like), func.lower(Product.brand).like(like),
                              func.lower(Product.external_id).like(like)))
    items = [product_out(db, p) for p in db.scalars(stmt).unique()]
    if monitoring_status:
        items = [p for p in items if p.monitoring and p.monitoring.status == monitoring_status]

    def value(p: ProductOut):
        return {
            "title": p.title.lower(),
            "price": p.summary.current_price,
            "change": p.summary.percent_change,
            "last_checked": p.summary.last_checked_at,
            "created": p.created_at,
        }[sort]

    present = [p for p in items if value(p) is not None]
    missing = [p for p in items if value(p) is None]
    present.sort(key=value, reverse=(order == "desc"))
    items = present + missing  # products without a value always go last
    return items


@router.get("/{product_id}", response_model=ProductOut)
def get_product_detail(product: Product = Depends(get_product), db: Session = Depends(get_db)):
    return product_out(db, product)


@router.patch("/{product_id}", response_model=ProductOut)
def update_product(body: ProductUpdateIn, product: Product = Depends(get_product), db: Session = Depends(get_db)):
    """Update per-product settings (currently the alert recipient list)."""
    if body.alert_emails is not None:
        product.alert_emails = body.alert_emails
    db.flush()
    return product_out(db, product)


@router.post("/{product_id}/test-email", dependencies=[Depends(external_fetch_limit)])
def send_test_email(product: Product = Depends(get_product), db: Session = Depends(get_db),
                    c: Container = Depends(get_container)):
    """Send a test email to this product's alert recipients (or EMAIL_TO). Not recorded as an alert."""
    if not c.settings.smtp_configured:
        raise HTTPException(status_code=409, detail="Email is not configured (SMTP_USERNAME / SMTP_PASSWORD / EMAIL_FROM).")
    to = c.alerts.recipients_for(product)
    if not to:
        raise HTTPException(status_code=409, detail="No recipient: add alert emails to this product or set EMAIL_TO.")
    subject, body, html = email_templates.build_test_email(db, product, to, c.settings.public_app_url)
    try:
        c.alerts.notifier.send(subject, body, to, html=html)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Sending failed: {type(exc).__name__}: {exc}"[:500]) from exc
    return {"sent": True, "recipients": to}


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_product(product: Product = Depends(get_product), db: Session = Depends(get_db)):
    """Delete a product and all of its history (explicit user action)."""
    db.delete(product)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ offers / variants / stats / history
@router.get("/{product_id}/offers")
def get_offers(product: Product = Depends(get_product), db: Session = Depends(get_db)):
    return exact_json({
        "product_id": product.id,
        "offer_coverage": product.offer_coverage,
        "coverage_note": product.coverage_note,
        "eligibility_note": analytics.ELIGIBILITY_NOTE,
        "offers": analytics.offer_rows(db, product),
    })


@router.get("/{product_id}/variants")
def get_variants(product: Product = Depends(get_product), db: Session = Depends(get_db)):
    return exact_json({"product_id": product.id, "variants": analytics.variant_rows(db, product)})


@router.get("/{product_id}/statistics")
def get_statistics(product: Product = Depends(get_product), db: Session = Depends(get_db)):
    return exact_json(analytics.product_statistics(db, product))


@router.get("/{product_id}/insights")
def get_insights(product: Product = Depends(get_product), db: Session = Depends(get_db)):
    """Is the current price a good one, judged only against prices this app has recorded."""
    return exact_json(insights.deal_insight(db, product))


def _csv_cell(value) -> str:
    """Stringify for CSV, neutralising spreadsheet formula injection from store-supplied text."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@router.get("/{product_id}/history.csv")
def export_history_csv(product: Product = Depends(get_product), db: Session = Depends(get_db)):
    """Every product-level observation as CSV (one row per successful check)."""
    rows = db.scalars(
        select(PriceObservation)
        .where(PriceObservation.product_id == product.id, PriceObservation.scope == "product")
        .order_by(PriceObservation.observed_at, PriceObservation.id)
    )
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["observed_at_utc", "price", "mrp", "delivery_charge", "effective_price", "currency",
                "availability", "seller", "variant", "data_source"])
    for o in rows:
        seller = o.seller.name if o.seller and o.seller.name else (o.details or {}).get("seller_name")
        w.writerow([_csv_cell(v) for v in (
            o.observed_at.isoformat(), o.price, o.mrp, o.delivery_charge, o.effective_price, o.currency,
            o.availability, seller, o.variant.label if o.variant else None, o.data_source,
        )])
    filename = f"pricetracker-{product.id}-history.csv"
    return Response(
        content=buf.getvalue(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{product_id}/history")
def get_history(
    product: Product = Depends(get_product),
    db: Session = Depends(get_db),
    range: Literal["24h", "7d", "30d", "90d", "all"] = "30d",  # noqa: A002
    kind: Literal["product", "offers", "variants"] = "product",
    max_points: int = Query(default=1000, ge=50, le=5000),
):
    return analytics.history(db, product, range_key=range, kind=kind, max_points=max_points)


@router.get("/{product_id}/offers/{offer_id}/history")
def get_offer_history(
    offer_id: int,
    product: Product = Depends(get_product),
    db: Session = Depends(get_db),
    range: Literal["24h", "7d", "30d", "90d", "all"] = "30d",  # noqa: A002
):
    offer = db.get(SellerOffer, offer_id)
    if offer is None or offer.product_id != product.id:
        raise HTTPException(status_code=404, detail="Offer not found")
    return analytics.history(db, product, range_key=range, kind="offers", offer_id=offer_id)


@router.get("/{product_id}/variants/{variant_id}/history")
def get_variant_history(
    variant_id: int,
    product: Product = Depends(get_product),
    db: Session = Depends(get_db),
    range: Literal["24h", "7d", "30d", "90d", "all"] = "30d",  # noqa: A002
):
    variant = db.get(ProductVariant, variant_id)
    if variant is None or variant.product_id != product.id:
        raise HTTPException(status_code=404, detail="Variant not found")
    return analytics.history(db, product, range_key=range, kind="variants", variant_id=variant_id)


@router.get("/{product_id}/executions", response_model=list[ExecutionOut])
def get_executions(
    product: Product = Depends(get_product),
    db: Session = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=500),
    only_failures: bool = False,
):
    stmt = select(MonitoringExecutionLog).where(MonitoringExecutionLog.product_id == product.id)
    if only_failures:
        stmt = stmt.where(MonitoringExecutionLog.status != "success")
    return list(db.scalars(stmt.order_by(MonitoringExecutionLog.started_at.desc()).limit(limit)))


@router.get("/{product_id}/observations")
def get_recent_observations(
    product: Product = Depends(get_product),
    db: Session = Depends(get_db),
    limit: int = Query(default=20, ge=1, le=200),
):
    """Recent product-level observations (one per successful check)."""
    rows = db.scalars(
        select(PriceObservation)
        .where(PriceObservation.product_id == product.id, PriceObservation.scope == "product")
        .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc()).limit(limit)
    ).all()
    return exact_json([
        {
            "id": o.id, "observed_at": o.observed_at, "source_updated_at": o.source_updated_at,
            "price": o.price, "effective_price": o.effective_price, "mrp": o.mrp,
            "delivery_charge": o.delivery_charge, "availability": o.availability, "data_source": o.data_source,
            "seller_name": (o.seller.name if o.seller and o.seller.name else (o.details or {}).get("seller_name")),
            "variant_label": o.variant.label if o.variant else None,
            "offers_count": (o.details or {}).get("offers_count"),
            "eligible_count": (o.details or {}).get("eligible_count"),
        }
        for o in rows
    ])


# ------------------------------------------------------------------ monitoring controls
def _cfg(db: Session, product: Product, c: Container):
    return monitoring.get_or_create_config(db, product, c.settings.default_interval_seconds)


def _transition(product: Product, db: Session, c: Container, fn) -> MonitoringOut:
    cfg = _cfg(db, product, c)
    try:
        fn(cfg)
    except monitoring.MonitoringStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.flush()
    return monitoring_out(product)


@router.post("/{product_id}/monitor/start", response_model=MonitoringOut)
def monitor_start(product: Product = Depends(get_product), db: Session = Depends(get_db), c: Container = Depends(get_container)):
    return _transition(product, db, c, monitoring.start)


@router.post("/{product_id}/monitor/pause", response_model=MonitoringOut)
def monitor_pause(product: Product = Depends(get_product), db: Session = Depends(get_db), c: Container = Depends(get_container)):
    return _transition(product, db, c, monitoring.pause)


@router.post("/{product_id}/monitor/resume", response_model=MonitoringOut)
def monitor_resume(product: Product = Depends(get_product), db: Session = Depends(get_db), c: Container = Depends(get_container)):
    return _transition(product, db, c, monitoring.resume)


@router.post("/{product_id}/monitor/stop", response_model=MonitoringOut)
def monitor_stop(product: Product = Depends(get_product), db: Session = Depends(get_db), c: Container = Depends(get_container)):
    return _transition(product, db, c, monitoring.stop)


@router.patch("/{product_id}/monitor/config", response_model=MonitoringOut)
def monitor_config(
    body: MonitorConfigIn,
    product: Product = Depends(get_product),
    db: Session = Depends(get_db),
    c: Container = Depends(get_container),
):
    cfg = _cfg(db, product, c)
    try:
        monitoring.update_config(
            db, product, cfg,
            interval_seconds=body.interval_seconds,
            tracking_target=body.tracking_target,
            target_seller_id=body.target_seller_id,
            target_variant_id=body.target_variant_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    db.flush()
    return monitoring_out(product)


@router.post("/{product_id}/check", response_model=CheckOut, dependencies=[Depends(external_fetch_limit)])
def check_now(product: Product = Depends(get_product), db: Session = Depends(get_db), c: Container = Depends(get_container)):
    """Run a check immediately (respects the per-product lock; does not change the schedule)."""
    _cfg(db, product, c)
    db.commit()
    outcome = c.scheduler.run_now(product.id)
    if outcome.status == "skipped":
        raise HTTPException(status_code=409, detail=outcome.error_message)
    return CheckOut(status=outcome.status, execution_id=outcome.execution_id, error_type=outcome.error_type,
                    error_message=outcome.error_message, observations=outcome.observations)


# ------------------------------------------------------------------ alerts (per product)
def alert_out(a: PriceAlert) -> AlertOut:
    out = AlertOut.model_validate(a)
    out.seller_name = a.seller.name or a.seller.external_id if a.seller else None
    out.variant_label = a.variant.label if a.variant else None
    return out


@router.post("/{product_id}/alerts", response_model=AlertOut, status_code=status.HTTP_201_CREATED)
def create_alert(body: AlertIn, product: Product = Depends(get_product), db: Session = Depends(get_db)):
    if body.seller_id is not None:
        seller = db.get(Seller, body.seller_id)
        if seller is None or seller.marketplace_id != product.marketplace_id:
            raise HTTPException(status_code=422, detail="Unknown seller for this product's marketplace")
    if body.variant_id is not None:
        variant = db.get(ProductVariant, body.variant_id)
        if variant is None or variant.product_id != product.id:
            raise HTTPException(status_code=422, detail="Unknown variant for this product")
    if body.scope == "variant" and not product.variants:
        raise HTTPException(status_code=422, detail="This product has no variants")
    alert = PriceAlert(
        product_id=product.id, alert_type=body.alert_type, scope=body.scope, seller_id=body.seller_id,
        variant_id=body.variant_id, target_price=body.target_price, drop_percent=body.drop_percent,
        is_enabled=body.is_enabled, frequency=body.frequency, state={},
    )
    db.add(alert)
    db.flush()
    AlertEngine.seed_state(db, product, alert)
    db.flush()
    db.refresh(alert)
    return alert_out(alert)


@router.get("/{product_id}/alerts", response_model=list[AlertOut])
def list_alerts(product: Product = Depends(get_product), db: Session = Depends(get_db)):
    alerts = db.scalars(select(PriceAlert).where(PriceAlert.product_id == product.id).order_by(PriceAlert.created_at))
    return [alert_out(a) for a in alerts]
