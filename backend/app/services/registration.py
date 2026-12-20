"""URL preview and product registration (deduplicated by marketplace + external id)."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import MIN_MONITOR_INTERVAL_SECONDS
from app.models import Marketplace, MonitoringConfiguration, Product
from app.providers.base import ProductSnapshot
from app.providers.registry import DetectionResult, ProviderRegistry
from app.services.tracking import get_or_create_marketplace, record_success


class SnapshotCache:
    """Short-lived cache so "preview then confirm" does not hit the marketplace twice."""

    def __init__(self, ttl_seconds: float = 300.0, max_items: int = 100):
        self.ttl = ttl_seconds
        self.max_items = max_items
        self._data: dict[tuple[str, str], tuple[float, ProductSnapshot]] = {}
        self._lock = threading.Lock()

    def get(self, key: tuple[str, str]) -> ProductSnapshot | None:
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            ts, snap = item
            if time.monotonic() - ts > self.ttl:
                self._data.pop(key, None)
                return None
            return snap

    def put(self, key: tuple[str, str], snap: ProductSnapshot) -> None:
        with self._lock:
            if len(self._data) >= self.max_items:
                oldest = min(self._data, key=lambda k: self._data[k][0])
                self._data.pop(oldest, None)
            self._data[key] = (time.monotonic(), snap)

    def pop(self, key: tuple[str, str]) -> ProductSnapshot | None:
        snap = self.get(key)
        with self._lock:
            self._data.pop(key, None)
        return snap


@dataclass
class PreviewResult:
    detection: DetectionResult
    snapshot: ProductSnapshot
    existing_product_id: int | None


def find_existing(db: Session, marketplace_code: str, external_id: str) -> Product | None:
    return db.scalar(
        select(Product)
        .join(Marketplace)
        .where(Marketplace.code == marketplace_code, Product.external_id == external_id)
    )


def preview(db: Session, registry: ProviderRegistry, cache: SnapshotCache, url: str) -> PreviewResult:
    detection = registry.detect(url)
    key = (detection.identity.marketplace, detection.identity.external_id)
    existing = find_existing(db, *key)
    snap = cache.get(key)
    if snap is None:
        snap = detection.provider.fetch(detection.identity)
        cache.put(key, snap)
    return PreviewResult(detection, snap, existing.id if existing else None)


def validate_interval(seconds: int) -> int:
    if seconds < MIN_MONITOR_INTERVAL_SECONDS:
        raise ValueError(f"Monitoring interval must be at least {MIN_MONITOR_INTERVAL_SECONDS} seconds")
    if seconds > 7 * 24 * 3600:
        raise ValueError("Monitoring interval must be at most 7 days")
    return seconds


def register(
    session_factory,
    registry: ProviderRegistry,
    cache: SnapshotCache,
    url: str,
    *,
    interval_seconds: int,
    start_monitoring: bool = True,
    alert_engine=None,
    alert_emails: list[str] | None = None,
) -> tuple[int, bool]:
    """Returns (product_id, created). Never registers a product whose data could not be fetched."""
    validate_interval(interval_seconds)
    detection = registry.detect(url)
    key = (detection.identity.marketplace, detection.identity.external_id)

    with session_factory() as db:
        existing = find_existing(db, *key)
        if existing is not None:
            return existing.id, False

    snap = cache.pop(key)
    started_at, started_perf = datetime.now(UTC), time.perf_counter()
    if snap is None:
        snap = detection.provider.fetch(detection.identity)  # raises ProviderError -> not registered

    with session_factory() as db:
        try:
            marketplace = get_or_create_marketplace(db, detection.provider)
            caps = snap.capabilities
            product = Product(
                marketplace_id=marketplace.id,
                external_id=detection.identity.external_id,
                title=snap.title[:1000],
                url=snap.url or detection.identity.canonical_url,
                data_source=caps.data_source,
                offer_coverage=caps.offer_coverage,
                coverage_note=caps.coverage_note,
                alert_emails=list(alert_emails or []),
                attributes={},
            )
            db.add(product)
            db.flush()
            now = datetime.now(UTC)
            product.monitoring = MonitoringConfiguration(
                product_id=product.id,
                status="active" if start_monitoring else "stopped",
                interval_seconds=interval_seconds,
                tracking_target="cheapest",
                next_run_at=now + timedelta(seconds=interval_seconds) if start_monitoring else None,
            )
            db.flush()
            db.refresh(product, ["marketplace"])
            execution, observations = record_success(
                db, product, snap, trigger="registration", started_at=started_at, started_perf=started_perf
            )
            if alert_engine is not None:
                alert_engine.evaluate(db, product, execution, observations, snap)
            db.commit()
            return product.id, True
        except IntegrityError:
            # Concurrent registration of the same product: return the winner.
            db.rollback()
            existing = find_existing(db, *key)
            if existing is None:
                raise
            return existing.id, False
