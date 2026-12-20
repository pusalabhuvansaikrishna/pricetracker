"""Monitoring control operations (start / pause / resume / stop / reconfigure)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.config import MIN_MONITOR_INTERVAL_SECONDS
from app.models import MonitoringConfiguration, Product, ProductVariant, Seller

TRACKING_TARGETS = ("cheapest", "featured", "seller", "variant")


class MonitoringStateError(ValueError):
    """Invalid state transition (maps to HTTP 409)."""


def _now() -> datetime:
    return datetime.now(UTC)


def get_or_create_config(db: Session, product: Product, default_interval: int) -> MonitoringConfiguration:
    if product.monitoring is None:
        product.monitoring = MonitoringConfiguration(
            product_id=product.id, status="stopped", interval_seconds=max(default_interval, MIN_MONITOR_INTERVAL_SECONDS)
        )
        db.flush()
    return product.monitoring


def start(cfg: MonitoringConfiguration) -> None:
    """Start (or restart) monitoring with an immediate check."""
    if cfg.status == "active":
        raise MonitoringStateError("Monitoring is already active")
    cfg.status = "active"
    cfg.next_run_at = _now()
    cfg.consecutive_failures = 0


def pause(cfg: MonitoringConfiguration) -> None:
    if cfg.status != "active":
        raise MonitoringStateError("Only active monitoring can be paused")
    cfg.status = "paused"
    cfg.next_run_at = None


def resume(cfg: MonitoringConfiguration) -> None:
    if cfg.status != "paused":
        raise MonitoringStateError("Only paused monitoring can be resumed")
    cfg.status = "active"
    # resume on the original cadence if the slot is still in the future, else check now
    due = (cfg.last_run_at + timedelta(seconds=cfg.interval_seconds)) if cfg.last_run_at else _now()
    cfg.next_run_at = max(due, _now())
    cfg.consecutive_failures = 0


def stop(cfg: MonitoringConfiguration) -> None:
    if cfg.status == "stopped":
        raise MonitoringStateError("Monitoring is already stopped")
    cfg.status = "stopped"
    cfg.next_run_at = None


def update_config(
    db: Session,
    product: Product,
    cfg: MonitoringConfiguration,
    *,
    interval_seconds: int | None = None,
    tracking_target: str | None = None,
    target_seller_id: int | None = None,
    target_variant_id: int | None = None,
) -> None:
    if interval_seconds is not None:
        if interval_seconds < MIN_MONITOR_INTERVAL_SECONDS:
            raise ValueError(f"interval_seconds must be >= {MIN_MONITOR_INTERVAL_SECONDS}")
        cfg.interval_seconds = interval_seconds
        if cfg.status == "active":
            # takes effect immediately: next run = last run + new interval (or now if that is already past)
            base = cfg.last_run_at or _now()
            cfg.next_run_at = max(base + timedelta(seconds=interval_seconds), _now())
    if tracking_target is not None:
        if tracking_target not in TRACKING_TARGETS:
            raise ValueError(f"tracking_target must be one of {', '.join(TRACKING_TARGETS)}")
        if tracking_target == "seller":
            seller = db.get(Seller, target_seller_id) if target_seller_id else None
            if seller is None or seller.marketplace_id != product.marketplace_id:
                raise ValueError("A valid target_seller_id is required when tracking a seller")
        if tracking_target == "variant":
            variant = db.get(ProductVariant, target_variant_id) if target_variant_id else None
            if variant is None or variant.product_id != product.id:
                raise ValueError("A valid target_variant_id is required when tracking a variant")
        cfg.tracking_target = tracking_target
        cfg.target_seller_id = target_seller_id if tracking_target == "seller" else None
        cfg.target_variant_id = target_variant_id if tracking_target == "variant" else None
