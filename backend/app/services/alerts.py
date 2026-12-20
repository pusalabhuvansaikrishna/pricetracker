"""Alert evaluation with edge-triggered deduplication.

Each alert keeps a small ``state`` dict. A notification is created only on a state transition, never
just because a condition is still true on the next check. Every notification carries a unique
``dedup_key`` (alert id + trigger sequence), enforced by a UNIQUE constraint as a final safety net.

Semantics
- target_price: fires when the tracked price goes from above target (or unknown, the first time) to
  <= target. Re-arms when the price rises above target again.
- percent_drop: fires when the price is at least N% below the reference price. The reference is the
  highest price seen since the alert was created or last fired. After firing, the reference resets to
  the new price.
- cheapest_seller_change: fires when the seller of the cheapest eligible offer changes.
- seller_unavailable / seller_available: fires when the monitored seller's offer changes between
  available and unavailable. Absence counts as unavailable only when the source lists all offers.

Failed checks never reach this module, so they cannot trigger or reset alerts.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    MonitoringExecutionLog,
    NotificationHistory,
    PriceAlert,
    PriceObservation,
    Product,
)
from app.money import percent_change, to_decimal
from app.providers.base import COVERAGE_ALL_OFFERS, ProductSnapshot
from app.services.notifier import EmailNotifier

log = logging.getLogger(__name__)

ALERT_TYPES = ("target_price", "percent_drop", "cheapest_seller_change", "seller_unavailable", "seller_available")
SCOPES = ("cheapest", "featured", "seller", "variant")


@dataclass
class TrackedValue:
    price: Decimal | None  # effective price (incl. delivery when known)
    available: bool | None  # None = unknown
    seller_name: str | None = None
    seller_key: str | None = None
    variant_label: str | None = None


def resolve_tracked_value(
    observations: list[PriceObservation],
    scope: str,
    *,
    seller_id: int | None = None,
    variant_id: int | None = None,
    full_coverage: bool = True,
) -> TrackedValue:
    """Compute the tracked price for a scope from one execution's observations."""
    product_obs = next((o for o in observations if o.scope == "product"), None)
    offer_obs = [o for o in observations if o.scope == "offer"]

    def name_of(o: PriceObservation | None) -> str | None:
        if o is None:
            return None
        if o.seller is not None and o.seller.name:
            return o.seller.name
        return (o.details or {}).get("seller_name")

    if scope == "cheapest":
        if product_obs is None:
            return TrackedValue(None, None)
        price = product_obs.effective_price
        return TrackedValue(
            price=price,
            available=True if price is not None else (False if product_obs.availability == "out_of_stock" else None),
            seller_name=name_of(product_obs),
            seller_key=str(product_obs.seller_id) if product_obs.seller_id else None,
            variant_label=product_obs.variant.label if product_obs.variant else None,
        )
    if scope == "featured":
        featured_id = (product_obs.details or {}).get("featured_offer_id") if product_obs else None
        o = next((x for x in offer_obs if x.offer_id == featured_id), None) if featured_id else None
        if o is None:
            return TrackedValue(None, None)
        return TrackedValue(o.effective_price if o.is_eligible else None, o.is_eligible, name_of(o), str(o.seller_id))
    if scope == "variant":
        o = next((x for x in observations if x.scope == "variant" and x.variant_id == variant_id), None)
        if o is None:
            return TrackedValue(None, False if full_coverage else None)
        return TrackedValue(
            price=o.effective_price,
            available=o.is_eligible if o.availability != "unknown" else None,
            seller_name=name_of(o),
            seller_key=str(o.seller_id) if o.seller_id else None,
            variant_label=o.variant.label if o.variant else None,
        )
    if scope == "seller":
        mine = [x for x in offer_obs if x.seller_id == seller_id and (variant_id is None or x.variant_id == variant_id)]
        eligible = [x for x in mine if x.is_eligible and x.effective_price is not None]
        if eligible:
            best = min(eligible, key=lambda x: x.effective_price)
            return TrackedValue(best.effective_price, True, name_of(best), str(seller_id),
                                best.variant.label if best.variant else None)
        if mine:
            known = any(x.availability != "unknown" for x in mine)
            return TrackedValue(None, False if known else None, name_of(mine[0]), str(seller_id))
        # Seller absent from this response
        return TrackedValue(None, False if full_coverage else None, None, str(seller_id))
    raise ValueError(f"unknown scope {scope}")


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


class AlertEngine:
    def __init__(self, settings: Settings, notifier: EmailNotifier | None = None):
        self.settings = settings
        self.notifier = notifier or EmailNotifier(settings)

    # ------------------------------------------------------------------ evaluation
    def evaluate(
        self,
        db: Session,
        product: Product,
        execution: MonitoringExecutionLog,
        observations: list[PriceObservation],
        snap: ProductSnapshot | None = None,
    ) -> list[int]:
        alerts = list(db.scalars(select(PriceAlert).where(PriceAlert.product_id == product.id, PriceAlert.is_enabled.is_(True))))
        if not alerts:
            return []
        full_coverage = product.offer_coverage == COVERAGE_ALL_OFFERS
        event_at = execution.finished_at or datetime.now(UTC)
        previous_obs = self._previous_observations(db, product.id, execution.id)
        created: list[int] = []
        for alert in alerts:
            kwargs = dict(seller_id=alert.seller_id, variant_id=alert.variant_id, full_coverage=full_coverage)
            value = resolve_tracked_value(observations, alert.scope, **kwargs)
            previous = resolve_tracked_value(previous_obs, alert.scope, **kwargs) if previous_obs else None
            state = dict(alert.state or {})
            if previous is not None and previous.price is not None:
                state["last_price"] = str(previous.price)  # previous successful observation of this scope
            trigger = self._evaluate_one(alert, state, value)
            if value.price is not None:
                state["last_price"] = str(value.price)
            if value.available is not None:
                state["last_available"] = value.available
            if trigger is not None:
                previous_price, new_price = trigger
                alert.trigger_count = (alert.trigger_count or 0) + 1
                alert.last_triggered_at = event_at
                nid = self._create_notification(db, product, alert, value, previous_price, new_price, event_at)
                if nid is not None:
                    created.append(nid)
            alert.state = state
        db.flush()
        return created

    @staticmethod
    def _previous_observations(db: Session, product_id: int, current_execution_id: int) -> list[PriceObservation]:
        prev_exec = db.scalar(
            select(MonitoringExecutionLog.id)
            .where(MonitoringExecutionLog.product_id == product_id, MonitoringExecutionLog.status == "success",
                   MonitoringExecutionLog.id != current_execution_id)
            .order_by(MonitoringExecutionLog.started_at.desc(), MonitoringExecutionLog.id.desc())
            .limit(1)
        )
        if prev_exec is None:
            return []
        return list(db.scalars(select(PriceObservation).where(PriceObservation.execution_id == prev_exec)))

    def _evaluate_one(self, alert: PriceAlert, state: dict, value: TrackedValue):
        """Returns (previous_price, new_price) if the alert fires, else None. Mutates state."""
        last_price = to_decimal(state.get("last_price"))
        t = alert.alert_type
        if t == "target_price":
            if value.price is None or alert.target_price is None:
                return None  # unknown price never changes the arming state
            met = value.price <= alert.target_price
            armed = state.get("armed", True)
            if met and armed:
                state["armed"] = False
                return (last_price, value.price)
            if not met:
                state["armed"] = True
            return None

        if t == "percent_drop":
            if value.price is None or alert.drop_percent is None:
                return None
            ref = to_decimal(state.get("reference_price"))
            if ref is None or value.price > ref:
                state["reference_price"] = str(value.price)
                return None
            threshold = ref * (Decimal(100) - alert.drop_percent) / Decimal(100)
            if value.price <= threshold:
                state["reference_price"] = str(value.price)
                return (ref, value.price)
            return None

        if t == "cheapest_seller_change":
            if value.price is None or value.seller_key is None:
                return None
            prev_key = state.get("seller_key")
            prev_name = state.get("seller_name")
            state["seller_key"], state["seller_name"] = value.seller_key, value.seller_name
            if prev_key is not None and prev_key != value.seller_key:
                state["previous_seller_name"] = prev_name
                return (last_price, value.price)
            return None

        if t in ("seller_unavailable", "seller_available"):
            if value.available is None:
                return None
            prev = state.get("available")
            state["available"] = value.available
            if prev is None:
                return None  # first observation establishes the baseline
            if t == "seller_unavailable" and prev and not value.available:
                return (last_price, None)
            if t == "seller_available" and not prev and value.available:
                return (last_price, value.price)
            return None
        return None

    # ------------------------------------------------------------------ notifications
    def _create_notification(self, db, product, alert, value, previous_price, new_price, event_at) -> int | None:
        diff = (new_price - previous_price) if (new_price is not None and previous_price is not None) else None
        pct = percent_change(previous_price, new_price)
        subject, body = self._compose(product, alert, value, previous_price, new_price, diff, pct, event_at)
        dedup_key = f"alert:{alert.id}:{alert.trigger_count}"
        note = NotificationHistory(
            product_id=product.id,
            alert_id=alert.id,
            dedup_key=dedup_key,
            alert_type=alert.alert_type,
            status="pending" if self.settings.email_configured else "not_configured",
            product_title=product.title[:1000],
            marketplace=product.marketplace.name,
            seller_name=value.seller_name,
            variant_label=value.variant_label,
            previous_price=previous_price,
            new_price=new_price,
            price_difference=diff,
            percent_change=pct,
            product_url=product.url,
            subject=subject[:500],
            body=body,
            event_at=event_at,
            error=None if self.settings.email_configured else "Email is not configured (SMTP_* / EMAIL_* env vars).",
        )
        try:
            with db.begin_nested():
                db.add(note)
        except IntegrityError:
            log.info("duplicate notification suppressed: %s", dedup_key)
            return None
        return note.id

    def _compose(self, product, alert, value, previous_price, new_price, diff, pct, event_at):
        def money(v):
            return f"₹{v:,.2f}" if v is not None else "—"

        headline = {
            "target_price": f"Target price reached: {money(new_price)} (target {money(alert.target_price)})",
            "percent_drop": f"Price dropped {abs(pct) if pct is not None else alert.drop_percent}%: {money(new_price)}",
            "cheapest_seller_change": f"Cheapest seller is now {value.seller_name or 'unknown'}",
            "seller_unavailable": f"Seller offer unavailable: {value.seller_name or (alert.seller.name if alert.seller else 'seller')}",
            "seller_available": f"Seller offer available again: {value.seller_name or (alert.seller.name if alert.seller else 'seller')}",
        }[alert.alert_type]
        subject = f"[Price Tracker] {headline} — {product.title[:80]}"
        lines = [
            headline,
            "",
            f"Product:      {product.title}",
            f"Marketplace:  {product.marketplace.name}",
        ]
        if value.seller_name or alert.seller:
            lines.append(f"Seller:       {value.seller_name or (alert.seller.name if alert.seller else '')}")
        if alert.alert_type == "cheapest_seller_change" and (alert.state or {}).get("seller_name"):
            lines.append(f"Previous cheapest seller: {(alert.state or {}).get('seller_name')}")
        if value.variant_label:
            lines.append(f"Variant:      {value.variant_label}")
        lines += [
            f"Previous price: {money(previous_price)}",
            f"New price:      {money(new_price)}",
            f"Difference:     {money(diff) if diff is not None else '—'}",
            f"Change:         {f'{pct}%' if pct is not None else '—'}",
            f"Product URL:  {product.url}",
            f"Details:      {self.settings.public_app_url.rstrip('/')}/products/{product.id}",
            f"Time:         {_iso(event_at)}",
            "",
            "Prices include delivery charges only where the data source reports them.",
        ]
        return subject, "\n".join(lines)

    def deliver(self, session_factory, notification_ids: list[int]) -> None:
        """Send pending notifications (called after the observation transaction committed)."""
        if not self.settings.email_configured:
            return
        for nid in notification_ids:
            with session_factory() as db:
                note = db.get(NotificationHistory, nid)
                if note is None or note.status != "pending":
                    continue
                try:
                    self.notifier.send(note.subject, note.body)
                    note.status, note.sent_at, note.error = "sent", datetime.now(UTC), None
                except Exception as exc:  # noqa: BLE001
                    log.warning("email send failed for notification %s: %s", nid, type(exc).__name__)
                    note.status, note.error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
                db.commit()

