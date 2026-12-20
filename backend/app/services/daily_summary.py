"""Daily summary email: what changed on every tracked product since the previous summary.

Sent at most once per local calendar day (NotificationHistory.dedup_key = "summary:<date>", UNIQUE),
so restarts or several backend instances never send it twice. If the app is down at the scheduled
time, the summary goes out once it is running again that day. Figures use the product-level series
(the lowest eligible price across offers and sizes), the same as the product page.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from html import escape
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import MonitoringExecutionLog, NotificationHistory, PriceObservation, Product
from app.money import percent_change
from app.services import email_templates as T

log = logging.getLogger(__name__)

SUMMARY_TYPE = "daily_summary"
MAX_WINDOW = timedelta(days=7)


@dataclass
class ProductChange:
    product: Product
    start_price: Decimal | None
    end_price: Decimal | None
    low: Decimal | None
    high: Decimal | None
    difference: Decimal | None
    percent: Decimal | None
    status: str                      # dropped | increased | unchanged | unavailable | no_data
    new_all_time_low: bool = False
    stock_change: str | None = None  # "back_in_stock" | "out_of_stock"
    checks_ok: int = 0
    checks_failed: int = 0
    alerts_fired: int = 0


@dataclass
class Summary:
    since: datetime
    until: datetime
    items: list[ProductChange] = field(default_factory=list)

    def count(self, status: str) -> int:
        return sum(1 for i in self.items if i.status == status)


def _price_obs(db: Session, product_id: int, *where):
    return select(PriceObservation).where(
        PriceObservation.product_id == product_id, PriceObservation.scope == "product", *where)


def product_change(db: Session, product: Product, since: datetime, until: datetime) -> ProductChange:
    in_window = list(db.scalars(
        _price_obs(db, product.id, PriceObservation.observed_at > since, PriceObservation.observed_at <= until)
        .order_by(PriceObservation.observed_at, PriceObservation.id)))
    before = db.scalar(
        _price_obs(db, product.id, PriceObservation.observed_at <= since)
        .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc()).limit(1))
    start_obs = before or (in_window[0] if in_window else None)
    end_obs = in_window[-1] if in_window else before

    start_price = start_obs.effective_price if start_obs else None
    end_price = end_obs.effective_price if end_obs else None
    window_prices = [o.effective_price for o in in_window if o.effective_price is not None]
    low = min(window_prices) if window_prices else None
    high = max(window_prices) if window_prices else None

    prev_min = db.scalar(select(func.min(PriceObservation.effective_price)).where(
        PriceObservation.product_id == product.id, PriceObservation.scope == "product",
        PriceObservation.observed_at <= since))
    new_low = low is not None and prev_min is not None and low < prev_min

    stock_change = None
    if start_obs is not None and end_obs is not None and start_obs is not end_obs:
        was = start_obs.effective_price is not None
        now = end_obs.effective_price is not None
        if was and not now and end_obs.availability == "out_of_stock":
            stock_change = "out_of_stock"
        elif not was and now:
            stock_change = "back_in_stock"

    diff = (end_price - start_price) if end_price is not None and start_price is not None else None
    if not in_window and before is None:
        status = "no_data"
    elif end_price is None:
        status = "unavailable"
    elif diff is None or diff == 0:
        status = "unchanged"
    else:
        status = "dropped" if diff < 0 else "increased"

    checks = dict(db.execute(
        select(MonitoringExecutionLog.status, func.count())
        .where(MonitoringExecutionLog.product_id == product.id, MonitoringExecutionLog.started_at > since,
               MonitoringExecutionLog.started_at <= until)
        .group_by(MonitoringExecutionLog.status)).all())
    alerts = db.scalar(select(func.count(NotificationHistory.id)).where(
        NotificationHistory.product_id == product.id, NotificationHistory.alert_type != SUMMARY_TYPE,
        NotificationHistory.created_at > since, NotificationHistory.created_at <= until)) or 0

    return ProductChange(
        product=product, start_price=start_price, end_price=end_price, low=low, high=high, difference=diff,
        percent=percent_change(start_price, end_price) if diff else (Decimal("0") if diff == 0 else None),
        status=status, new_all_time_low=new_low, stock_change=stock_change,
        checks_ok=checks.get("success", 0), checks_failed=checks.get("failed", 0), alerts_fired=alerts,
    )


ORDER = {"dropped": 0, "increased": 1, "unavailable": 2, "unchanged": 3, "no_data": 4}


def build_summary(db: Session, since: datetime, until: datetime) -> Summary:
    products = list(db.scalars(select(Product).order_by(Product.created_at)))
    items = [product_change(db, p, since, until) for p in products]
    items.sort(key=lambda i: (ORDER[i.status], i.percent if i.percent is not None else Decimal(0), i.product.id))
    return Summary(since=since, until=until, items=items)


def previous_summary_time(db: Session) -> datetime | None:
    return db.scalar(select(func.max(NotificationHistory.event_at)).where(
        NotificationHistory.alert_type == SUMMARY_TYPE, NotificationHistory.status == "sent"))


def window(db: Session, until: datetime, *, from_previous: bool) -> tuple[datetime, datetime]:
    """Scheduled summaries cover the time since the previous sent summary (so a missed day is not
    lost, capped at 7 days); manual ones cover the last 24 hours."""
    since = until - timedelta(days=1)
    if from_previous:
        prev = previous_summary_time(db)
        if prev is not None:
            prev = prev if prev.tzinfo else prev.replace(tzinfo=UTC)
            if timedelta(0) < until - prev <= MAX_WINDOW:
                since = prev
    return since, until


# ------------------------------------------------------------------ rendering
STATUS_BADGE = {
    "dropped": ("▼ Dropped", "down"),
    "increased": ("▲ Increased", "up"),
    "unchanged": ("No change", "neutral"),
    "unavailable": ("Unavailable", "warn"),
    "no_data": ("No data yet", "neutral"),
}


def _headline(s: Summary) -> str:
    parts = []
    for status, word in (("dropped", "dropped"), ("increased", "went up"), ("unchanged", "unchanged")):
        n = s.count(status)
        if n:
            parts.append(f"{n} {word}")
    return ", ".join(parts) or "No price data yet"


def render(s: Summary, settings: Settings) -> tuple[str, str, str]:
    tz = ZoneInfo(settings.daily_summary_timezone)
    day = s.until.astimezone(tz).strftime("%d %b %Y")
    base = settings.public_app_url.rstrip("/")
    subject = f"[Price Tracker] Daily summary {day}: {_headline(s)}"
    period = (f"{s.since.astimezone(tz).strftime('%d %b, %H:%M')} – {s.until.astimezone(tz).strftime('%d %b, %H:%M')}"
              f" ({settings.daily_summary_timezone})")

    # ---------------------------------------------------------------- plain text
    lines = [f"Daily summary — {day}", period, "",
             f"Dropped: {s.count('dropped')}   Increased: {s.count('increased')}   "
             f"Unchanged: {s.count('unchanged')}   Unavailable: {s.count('unavailable')}", ""]
    for i in s.items:
        change = ""
        if i.difference:
            change = f"  {'▼' if i.difference < 0 else '▲'} {T.money(abs(i.difference))} ({i.percent:+}%)"
        lines.append(f"- {i.product.title[:90]}")
        lines.append(f"  {i.product.marketplace.name}: {T.money(i.end_price) if i.end_price is not None else 'unavailable'}"
                     f" (was {T.money(i.start_price)}){change}")
        notes = _notes(i)
        if notes:
            lines.append("  " + " · ".join(notes))
        lines.append(f"  {base}/products/{i.product.id}")
    lines += ["", "Prices are the lowest available offer (across sellers and sizes) at each check.",
              f"Turn this summary off in Settings: {base}/settings"]
    text = "\n".join(lines)

    # ---------------------------------------------------------------- HTML
    tiles = "".join(
        f'<td width="25%" align="center" style="padding:12px 6px;">'
        f'<div style="font-size:22px;font-weight:700;color:{color};">{s.count(st)}</div>'
        f'<div style="font-size:11px;color:{T.INK_3};text-transform:uppercase;letter-spacing:.06em;margin-top:2px;">{label}</div></td>'
        for st, label, color in (("dropped", "Dropped", T.DOWN), ("increased", "Increased", T.UP),
                                 ("unchanged", "Unchanged", T.INK), ("unavailable", "Unavailable", T.WARN))
    )
    rows = "".join(_row_html(i, base) for i in s.items) or (
        f'<tr><td style="padding:16px;color:{T.INK_3};font-size:13px;">No products are being tracked.</td></tr>')
    body = (
        f'<tr><td style="padding:0 28px 16px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'border="0" bgcolor="{T.SURFACE_2}" style="background:{T.SURFACE_2};border:1px solid {T.LINE};border-radius:12px;">'
        f'<tr>{tiles}</tr></table></td></tr>'
        f'<tr><td style="padding:0 28px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
        f'{rows}</table></td></tr>'
    )
    html = T.render_html(T.EmailContent(
        eyebrow="Daily summary", tone="info", headline=_headline(s).capitalize(),
        intro=f"Changes across your {len(s.items)} tracked product{'s' if len(s.items) != 1 else ''} · {period}",
        preheader=subject, primary_cta=("Open Price Tracker", base),
        footnote="Prices are the lowest available offer (across sellers and sizes) at each check. "
                 "You can turn this summary off or change its time in Settings.",
        event_at=s.until, extra_rows_html=body,
    ), settings.public_app_url)
    return subject, text, html


def _notes(i: ProductChange) -> list[str]:
    notes = []
    if i.new_all_time_low:
        notes.append("New all-time low")
    if i.stock_change == "back_in_stock":
        notes.append("Back in stock")
    elif i.stock_change == "out_of_stock":
        notes.append("Went out of stock")
    if i.low is not None and i.high is not None and i.low != i.high:
        notes.append(f"Range {T.money(i.low)} – {T.money(i.high)}")
    if i.alerts_fired:
        notes.append(f"{i.alerts_fired} alert{'s' if i.alerts_fired != 1 else ''} sent")
    if i.checks_failed:
        notes.append(f"{i.checks_failed} failed check{'s' if i.checks_failed != 1 else ''}")
    if not i.checks_ok and i.status != "no_data":
        notes.append("Not checked in this period")
    return notes


def _row_html(i: ProductChange, base: str) -> str:
    p = i.product
    label, tone = STATUS_BADGE[i.status]
    img = T._safe_url(p.image_url)
    img_html = (f'<img src="{img}" width="44" height="44" alt="" style="display:block;width:44px;height:44px;'
                f'object-fit:contain;border-radius:8px;background:#ffffff;">') if img else ""
    link = T._safe_url(f"{base}/products/{p.id}")
    price = T.money(i.end_price) if i.end_price is not None else "—"
    change = ""
    if i.difference:
        color = T.DOWN if i.difference < 0 else T.UP
        change = (f'<div style="font-size:12px;color:{color};margin-top:2px;">'
                  f'{"▼" if i.difference < 0 else "▲"} {escape(T.money(abs(i.difference)))} ({i.percent:+}%)</div>')
    elif i.start_price is not None and i.status == "unchanged":
        change = f'<div style="font-size:12px;color:{T.INK_3};margin-top:2px;">same as before</div>'
    notes = _notes(i)
    notes_html = (f'<div style="font-size:11px;color:{T.INK_3};margin-top:4px;">{escape(" · ".join(notes))}</div>'
                  if notes else "")
    title = escape(p.title[:110])
    title_html = (f'<a href="{link}" target="_blank" rel="noopener" style="color:{T.INK};text-decoration:none;">{title}</a>'
                  if link else title)
    return (
        f'<tr><td style="padding:12px 0;border-bottom:1px solid {T.LINE};">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td width="56" valign="top">{img_html}</td>'
        f'<td valign="top" style="padding-right:10px;">'
        f'<div style="font-size:11px;color:{T.INK_3};">{escape(p.marketplace.name)}</div>'
        f'<div style="font-size:13px;line-height:18px;font-weight:600;color:{T.INK};margin-top:2px;">{title_html}</div>'
        f'<div style="margin-top:6px;">{T._badge(label, tone)}</div>{notes_html}</td>'
        f'<td valign="top" align="right" style="white-space:nowrap;">'
        f'<div style="font-size:16px;font-weight:700;color:{T.INK};">{escape(price)}</div>'
        + (f'<div style="font-size:12px;color:{T.INK_3};text-decoration:line-through;">{escape(T.money(i.start_price))}</div>'
           if i.difference else "")
        + f'{change}</td></tr></table></td></tr>'
    )


# ------------------------------------------------------------------ sending
def due(settings: Settings, now: datetime) -> str | None:
    """Local date string if today's summary time has passed, else None."""
    if not settings.daily_summary_enabled:
        return None
    local = now.astimezone(ZoneInfo(settings.daily_summary_timezone))
    hh, mm = map(int, settings.daily_summary_time.split(":"))
    if (local.hour, local.minute) < (hh, mm):
        return None
    return local.date().isoformat()


def send_summary(session_factory, settings: Settings, notifier, now: datetime | None = None, *,
                 dedup_key: str | None = None) -> int | None:
    """Build, record and send a summary. Returns the NotificationHistory id, or None if another
    run already claimed this dedup key. A scheduled summary uses dedup_key 'summary:<date>'."""
    now = now or datetime.now(UTC)
    key = dedup_key or f"summary:manual:{now.isoformat()}"
    with session_factory() as db:
        since, until = window(db, now, from_previous=dedup_key is not None)
        summary = build_summary(db, since, until)
        subject, text, html = render(summary, settings)
        to = settings.summary_recipients
        if not settings.smtp_configured:
            status, error = "not_configured", "Email is not configured (SMTP_USERNAME / SMTP_PASSWORD / EMAIL_FROM)."
        elif not to:
            status, error = "not_configured", "No recipient: set Summary recipients or Default recipients in Settings."
        else:
            status, error = "pending", None
        note = NotificationHistory(
            dedup_key=key, alert_type=SUMMARY_TYPE, status=status, recipients=", ".join(to) or None,
            product_title=f"Daily summary — {len(summary.items)} products", marketplace="All",
            subject=subject[:500], body=text, body_html=html, event_at=until, error=error,
        )
        db.add(note)
        try:
            db.commit()  # claims the key; a concurrent run fails here and sends nothing
        except IntegrityError:
            db.rollback()
            return None
        nid = note.id
    if status != "pending":
        return nid
    with session_factory() as db:
        note = db.get(NotificationHistory, nid)
        try:
            notifier.send(subject, text, to, html=html)
            note.status, note.sent_at, note.error = "sent", datetime.now(UTC), None
        except Exception as exc:  # noqa: BLE001
            log.warning("daily summary send failed: %s", type(exc).__name__)
            note.status, note.error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
        db.commit()
    return nid


def maybe_send(session_factory, settings: Settings, notifier, now: datetime | None = None) -> int | None:
    """Called every minute by the scheduler."""
    now = now or datetime.now(UTC)
    day = due(settings, now)
    if day is None:
        return None
    key = f"summary:{day}"
    with session_factory() as db:
        if db.scalar(select(NotificationHistory.id).where(NotificationHistory.dedup_key == key)) is not None:
            return None
        if db.scalar(select(func.count(Product.id))) == 0:
            return None  # nothing to summarise
    nid = send_summary(session_factory, settings, notifier, now, dedup_key=key)
    if nid is not None:
        log.info("daily summary %s recorded (notification %s)", day, nid)
    return nid
