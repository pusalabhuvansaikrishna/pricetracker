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
- back_in_stock / out_of_stock: the same transition for one size (scope "variant") or for the whole
  product (scope "cheapest": available = at least one eligible offer in any size).
  Availability alerts take their starting state from the latest check when they are created, so a
  restock between creating the alert and the next check is not missed.

Reminder frequency
- once (default): only the transition above sends an email.
- hourly / daily: after an alert fires, it stays "active" while its condition still holds, and a
  reminder is sent on a successful check when at least the period has passed since the last email.
  The condition holds while: target_price -> price <= target; percent_drop -> price is still at or
  below the threshold that fired; seller_unavailable / out_of_stock -> still unavailable;
  seller_available / back_in_stock -> still available. cheapest_seller_change is a one-off event and never sends reminders.
  An unknown value neither clears the active state nor sends a reminder. Reminders can only be sent
  when a check runs, so the actual cadence is also bounded by the monitoring interval.

Recipients are the product's ``alert_emails``; when empty, the EMAIL_TO env var is used.

Failed checks never reach this module, so they cannot trigger or reset alerts.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
from app.services import email_templates
from app.services.notifier import EmailNotifier

log = logging.getLogger(__name__)

ALERT_TYPES = ("target_price", "percent_drop", "cheapest_seller_change", "seller_unavailable", "seller_available",
               "back_in_stock", "out_of_stock")
BECOMES_AVAILABLE = ("seller_available", "back_in_stock")
BECOMES_UNAVAILABLE = ("seller_unavailable", "out_of_stock")
AVAILABILITY_TYPES = BECOMES_AVAILABLE + BECOMES_UNAVAILABLE
SCOPES = ("cheapest", "featured", "seller", "variant")
FREQUENCIES = ("once", "hourly", "daily")
REMINDER_PERIODS = {"hourly": timedelta(hours=1), "daily": timedelta(days=1)}
# Checks never land exactly on the period boundary; allow a little early so an hourly reminder with
# an hourly check interval is not pushed to every second check.
REMINDER_GRACE = timedelta(minutes=2)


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
            last_price = to_decimal(state.get("last_price"))
            if value.price is not None:
                state["last_price"] = str(value.price)
            if value.available is not None:
                state["last_available"] = value.available
            nid = None
            if trigger is not None:
                previous_price, new_price = trigger
                alert.trigger_count = (alert.trigger_count or 0) + 1
                alert.last_triggered_at = event_at
                state["active"] = alert.alert_type != "cheapest_seller_change"
                state["reminders"] = 0
                nid = self._create_notification(db, product, alert, value, previous_price, new_price, event_at)
            else:
                holds = self._condition_holds(alert, state, value)
                if holds is False:
                    state["active"] = False
                elif holds and state.get("active", (alert.trigger_count or 0) > 0) and self._reminder_due(alert, event_at):
                    state["reminders"] = int(state.get("reminders") or 0) + 1
                    new_price = value.price if alert.alert_type not in BECOMES_UNAVAILABLE else None
                    nid = self._create_notification(db, product, alert, value, last_price, new_price, event_at,
                                                    reminder=state["reminders"])
            if nid is not None:
                alert.last_notified_at = event_at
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
                state["drop_threshold"] = str(threshold)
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

        if t in AVAILABILITY_TYPES:
            if value.available is None:
                return None
            prev = state.get("available")
            state["available"] = value.available
            if prev is None:
                return None  # first observation establishes the baseline
            if t in BECOMES_UNAVAILABLE and prev and not value.available:
                return (last_price, None)
            if t in BECOMES_AVAILABLE and not prev and value.available:
                return (last_price, value.price)
            return None
        return None

    @staticmethod
    def _condition_holds(alert: PriceAlert, state: dict, value: TrackedValue) -> bool | None:
        """Whether a fired alert's condition is still true. None = unknown (leave state unchanged)."""
        t = alert.alert_type
        if t == "target_price":
            if value.price is None or alert.target_price is None:
                return None
            return value.price <= alert.target_price
        if t == "percent_drop":
            threshold = to_decimal(state.get("drop_threshold"))
            if value.price is None or threshold is None:
                return None
            return value.price <= threshold
        if t in BECOMES_UNAVAILABLE:
            return None if value.available is None else not value.available
        if t in BECOMES_AVAILABLE:
            return None if value.available is None else value.available
        return False  # cheapest_seller_change: one-off event

    @staticmethod
    def _reminder_due(alert: PriceAlert, now: datetime) -> bool:
        period = REMINDER_PERIODS.get(alert.frequency or "once")
        if period is None:
            return False
        last = alert.last_notified_at or alert.last_triggered_at
        if last is None:
            return False
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        return now - last >= period - REMINDER_GRACE

    @staticmethod
    def seed_state(db: Session, product: Product, alert: PriceAlert) -> None:
        """Give a new availability alert its starting state from the latest successful check."""
        if alert.alert_type not in AVAILABILITY_TYPES:
            return
        latest = db.scalar(
            select(MonitoringExecutionLog.id)
            .where(MonitoringExecutionLog.product_id == product.id, MonitoringExecutionLog.status == "success")
            .order_by(MonitoringExecutionLog.started_at.desc(), MonitoringExecutionLog.id.desc()).limit(1)
        )
        if latest is None:
            return
        obs = list(db.scalars(select(PriceObservation).where(PriceObservation.execution_id == latest)))
        value = resolve_tracked_value(obs, alert.scope, seller_id=alert.seller_id, variant_id=alert.variant_id,
                                      full_coverage=product.offer_coverage == COVERAGE_ALL_OFFERS)
        if value.available is not None:
            alert.state = {**(alert.state or {}), "available": value.available}

    def recipients_for(self, product: Product) -> list[str]:
        return list(product.alert_emails or []) or self.settings.default_recipients

    # ------------------------------------------------------------------ notifications
    def _create_notification(self, db, product, alert, value, previous_price, new_price, event_at,
                             reminder: int = 0) -> int | None:
        diff = (new_price - previous_price) if (new_price is not None and previous_price is not None) else None
        pct = percent_change(previous_price, new_price)
        subject, body, body_html = self._compose(db, product, alert, value, previous_price, new_price, diff, pct,
                                                 event_at, reminder)
        dedup_key = f"alert:{alert.id}:{alert.trigger_count}" + (f":r{reminder}" if reminder else "")
        recipients = self.recipients_for(product)
        if not self.settings.smtp_configured:
            status, error = "not_configured", "Email is not configured (SMTP_USERNAME / SMTP_PASSWORD / EMAIL_FROM)."
        elif not recipients:
            status, error = "not_configured", "No recipient: add alert emails to this product or set EMAIL_TO."
        else:
            status, error = "pending", None
        note = NotificationHistory(
            product_id=product.id,
            alert_id=alert.id,
            dedup_key=dedup_key,
            alert_type=alert.alert_type,
            status=status,
            recipients=", ".join(recipients) or None,
            is_reminder=bool(reminder),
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
            body_html=body_html,
            event_at=event_at,
            error=error,
        )
        try:
            with db.begin_nested():
                db.add(note)
        except IntegrityError:
            log.info("duplicate notification suppressed: %s", dedup_key)
            return None
        return note.id

    EYEBROW = {
        "target_price": ("Target price reached", "down"),
        "percent_drop": ("Price drop", "down"),
        "cheapest_seller_change": ("Cheapest seller changed", "info"),
        "seller_unavailable": ("Seller unavailable", "up"),
        "seller_available": ("Seller available again", "down"),
        "back_in_stock": ("Back in stock", "down"),
        "out_of_stock": ("Out of stock", "up"),
    }

    def _compose(self, db, product, alert, value, previous_price, new_price, diff, pct, event_at, reminder=0):
        """Returns (subject, plain-text body, HTML body)."""
        money = email_templates.money
        seller_name = value.seller_name or (alert.seller.name if alert.seller else None)
        size = value.variant_label or (alert.variant.label if alert.variant else None)
        what = f"Size {size}" if alert.scope == "variant" and size else "Product"
        headline = {
            "target_price": f"Target price reached: {money(new_price)} (target {money(alert.target_price)})",
            "percent_drop": f"Price dropped {abs(pct) if pct is not None else alert.drop_percent}%: {money(new_price)}",
            "cheapest_seller_change": f"Cheapest seller is now {value.seller_name or 'unknown'}",
            "seller_unavailable": f"Seller offer unavailable: {seller_name or 'seller'}",
            "seller_available": f"Seller offer available again: {seller_name or 'seller'}",
            "back_in_stock": f"{what} back in stock" + (f" at {money(new_price)}" if new_price is not None else ""),
            "out_of_stock": f"{what} out of stock",
        }[alert.alert_type]
        if reminder:
            headline = {
                "target_price": f"Still at or below target: {money(new_price)} (target {money(alert.target_price)})",
                "percent_drop": f"Price is still down: {money(new_price)}",
                "seller_unavailable": f"Seller offer still unavailable: {seller_name or 'seller'}",
                "seller_available": f"Seller offer still available: {seller_name or 'seller'}",
                "back_in_stock": f"{what} still in stock" + (f" at {money(new_price)}" if new_price is not None else ""),
                "out_of_stock": f"{what} still out of stock",
            }.get(alert.alert_type, headline)
        prefix = "[Price Tracker] Reminder: " if reminder else "[Price Tracker] "
        subject = f"{prefix}{headline} — {product.title[:80]}"
        details_url = f"{self.settings.public_app_url.rstrip('/')}/products/{product.id}"
        facts = email_templates.price_facts(db, product)
        previous_seller = (alert.state or {}).get("seller_name") if alert.alert_type == "cheapest_seller_change" else None

        reminder_note = None
        if alert.frequency in REMINDER_PERIODS:
            first = _iso(alert.last_triggered_at) if alert.last_triggered_at else "—"
            reminder_note = (f"You will be reminded {'every hour' if alert.frequency == 'hourly' else 'every day'} while this "
                             f"stays true (first alerted {first}). Change the frequency on the product page to stop reminders.")

        # ---------------------------------------------------------------- plain text
        lines = [headline, "", f"Product:      {product.title}", f"Marketplace:  {product.marketplace.name}"]
        if seller_name:
            lines.append(f"Seller:       {seller_name}")
        if previous_seller:
            lines.append(f"Previous cheapest seller: {previous_seller}")
        if value.variant_label:
            lines.append(f"Variant:      {value.variant_label}")
        lines += [
            f"Previous price: {money(previous_price)}",
            f"New price:      {money(new_price)}",
            f"Difference:     {money(diff) if diff is not None else '—'}",
            f"Change:         {f'{pct}%' if pct is not None else '—'}",
            "",
            f"Current lowest price: {money(facts.current)}",
            f"Lowest tracked:       {money(facts.lowest)}",
            f"Highest tracked:      {money(facts.highest)}",
        ]
        if facts.mrp is not None:
            lines.append(f"MRP:                  {money(facts.mrp)}")
        lines += [
            "",
            f"Product URL:  {product.url}",
            f"Details:      {details_url}",
            f"Time:         {_iso(event_at)}",
            "",
            "Prices include delivery charges only where the data source reports them.",
        ]
        if reminder_note:
            lines.append(reminder_note)

        # ---------------------------------------------------------------- HTML
        eyebrow, tone = self.EYEBROW[alert.alert_type]
        who = seller_name or "The seller"
        html_headline = {
            "target_price": f"{'Still' if reminder else 'Now'} {money(new_price)}, below your target",
            "percent_drop": (f"Still down at {money(new_price)}" if reminder else
                             f"Down {abs(pct)}% to {money(new_price)}" if pct is not None else f"Dropped to {money(new_price)}"),
            "cheapest_seller_change": f"{value.seller_name or 'Another seller'} is now the cheapest",
            "seller_unavailable": f"{who} is {'still ' if reminder else ''}unavailable",
            "seller_available": f"{who} is {'still ' if reminder else ''}available{'' if reminder else ' again'}",
            "back_in_stock": f"{what} is {'still in stock' if reminder else 'back in stock'}",
            "out_of_stock": f"{what} is {'still ' if reminder else ''}out of stock",
        }[alert.alert_type]
        intro = {
            "target_price": f"The price is now at or below your target of {money(alert.target_price)}.",
            "percent_drop": f"The price fell by at least {alert.drop_percent}% from its recent high.",
            "cheapest_seller_change": (f"{value.seller_name or 'Another seller'} now has the cheapest offer"
                                       + (f", replacing {previous_seller}." if previous_seller else ".")),
            "seller_unavailable": f"{seller_name or 'The seller'} no longer has an available offer for this product.",
            "seller_available": f"{seller_name or 'The seller'} has an available offer again.",
            "back_in_stock": (f"Size {size} can be bought again. Sizes often sell out quickly." if alert.scope == "variant" and size
                              else "This product can be bought again."),
            "out_of_stock": (f"Size {size} is no longer available." if alert.scope == "variant" and size
                             else "No size or offer of this product is available right now."),
        }[alert.alert_type]
        details = []
        if alert.alert_type == "target_price":
            details.append(("Your target", money(alert.target_price)))
        if alert.alert_type == "percent_drop":
            details.append(("Drop threshold", f"{alert.drop_percent}%"))
        if previous_seller:
            details.append(("Previous cheapest seller", previous_seller))
        if alert.scope in ("seller", "variant", "featured"):
            details.append(("Tracking", {"seller": "This seller's offer", "variant": "This size",
                                         "featured": "Featured offer"}[alert.scope]))
        html = email_templates.render_html(email_templates.EmailContent(
            eyebrow=f"Reminder · {eyebrow}" if reminder else eyebrow,
            headline=html_headline,
            tone=tone,
            intro=intro,
            preheader=f"{headline} — {product.title[:80]}",
            product=email_templates.ProductCard(
                title=product.title, marketplace=product.marketplace.name, url=product.url,
                image_url=product.image_url, brand=product.brand, seller=seller_name, variant=size,
            ),
            price=new_price,
            price_label="Price now" if new_price is not None else "Offer",
            previous_price=previous_price,
            difference=diff,
            percent=pct,
            facts=facts,
            details=details,
            primary_cta=(f"View on {product.marketplace.name}", product.url),
            secondary_cta=("Price history", details_url),
            footnote=reminder_note,
            event_at=event_at,
        ), self.settings.public_app_url)
        return subject, "\n".join(lines), html

    def deliver(self, session_factory, notification_ids: list[int]) -> None:
        """Send pending notifications (called after the observation transaction committed)."""
        if not self.settings.smtp_configured:
            return
        for nid in notification_ids:
            with session_factory() as db:
                note = db.get(NotificationHistory, nid)
                if note is None or note.status != "pending":
                    continue
                try:
                    to = [a.strip() for a in (note.recipients or "").split(",") if a.strip()]
                    self.notifier.send(note.subject, note.body, to, html=note.body_html)
                    note.status, note.sent_at, note.error = "sent", datetime.now(UTC), None
                except Exception as exc:  # noqa: BLE001
                    log.warning("email send failed for notification %s: %s", nid, type(exc).__name__)
                    note.status, note.error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
                db.commit()

