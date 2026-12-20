"""HTML email templates in the app's dark palette.

Email clients ignore <style> blocks and modern CSS inconsistently, so the markup is table-based with
inline styles and bgcolor attributes. Every dynamic value is HTML-escaped; links are only emitted for
http(s) URLs. A plain-text version is always sent alongside (multipart/alternative).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from html import escape

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import MonitoringExecutionLog, PriceObservation, Product

# Palette (mirrors frontend/src/app/globals.css)
BG = "#0a0a0b"
SURFACE = "#121214"
SURFACE_2 = "#18181b"
SURFACE_3 = "#202024"
LINE = "#26262b"
LINE_STRONG = "#34343a"
INK = "#ededef"
INK_2 = "#a1a1aa"
INK_3 = "#71717a"
DOWN = "#34d399"
UP = "#f87171"
WARN = "#fbbf24"
INFO = "#7ab4f5"
TONES = {
    "down": (DOWN, "#0f2a22"),
    "up": (UP, "#2e1515"),
    "warn": (WARN, "#2e2610"),
    "info": (INFO, "#132235"),
    "neutral": (INK_2, SURFACE_3),
}
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"


def money(v: Decimal | None) -> str:
    return f"₹{v:,.2f}" if v is not None else "—"


def short_date(dt: datetime | None) -> str:
    return dt.astimezone(UTC).strftime("%d %b %Y") if dt else ""


def _safe_url(url: str | None) -> str | None:
    if url and url.lower().startswith(("https://", "http://")):
        return escape(url, quote=True)
    return None


@dataclass
class PriceFacts:
    """Product-level figures (lowest eligible price across offers/sizes) for the email."""
    current: Decimal | None = None
    mrp: Decimal | None = None
    lowest: Decimal | None = None
    lowest_at: datetime | None = None
    highest: Decimal | None = None
    highest_at: datetime | None = None
    average: Decimal | None = None
    tracked_since: datetime | None = None
    observations: int = 0


def price_facts(db: Session, product: Product) -> PriceFacts:
    from app.services.analytics import product_statistics  # local import: analytics imports models only

    stats = product_statistics(db, product)
    hist, change = stats["historical"], stats["change"]
    latest_exec = db.scalar(
        select(MonitoringExecutionLog.id)
        .where(MonitoringExecutionLog.product_id == product.id, MonitoringExecutionLog.status == "success")
        .order_by(MonitoringExecutionLog.started_at.desc(), MonitoringExecutionLog.id.desc()).limit(1)
    )
    mrp = None
    if latest_exec is not None:
        mrp = db.scalar(select(PriceObservation.mrp).where(
            PriceObservation.execution_id == latest_exec, PriceObservation.scope == "product"))
    return PriceFacts(
        current=change["current"], mrp=mrp,
        lowest=hist.get("min"), lowest_at=hist.get("min_at"),
        highest=hist.get("max"), highest_at=hist.get("max_at"),
        average=hist.get("avg"), tracked_since=product.created_at, observations=hist.get("count") or 0,
    )


@dataclass
class ProductCard:
    title: str
    marketplace: str
    url: str | None
    image_url: str | None = None
    brand: str | None = None
    seller: str | None = None
    variant: str | None = None


@dataclass
class EmailContent:
    eyebrow: str                     # small label above the headline, e.g. "Target price reached"
    headline: str
    tone: str = "info"               # down | up | warn | info | neutral
    intro: str | None = None
    preheader: str | None = None     # inbox preview text
    product: ProductCard | None = None
    price: Decimal | None = None     # the tracked price that triggered the alert
    price_label: str = "Current price"
    previous_price: Decimal | None = None
    difference: Decimal | None = None
    percent: Decimal | None = None
    facts: PriceFacts | None = None
    details: list[tuple[str, str]] = field(default_factory=list)  # extra label/value rows
    primary_cta: tuple[str, str] | None = None    # (label, url)
    secondary_cta: tuple[str, str] | None = None
    footnote: str | None = None
    event_at: datetime | None = None
    extra_rows_html: str = ""  # trusted, pre-escaped <tr> rows inserted before the buttons


def _badge(text: str, tone: str) -> str:
    fg, bg = TONES.get(tone, TONES["neutral"])
    return (f'<span style="display:inline-block;padding:3px 8px;border-radius:6px;background:{bg};color:{fg};'
            f'font-size:12px;font-weight:600;line-height:16px;">{escape(text)}</span>')


def _button(label: str, url: str, primary: bool) -> str:
    href = _safe_url(url)
    if not href:
        return ""
    bg, fg, border = (INK, BG, INK) if primary else (SURFACE_2, INK, LINE_STRONG)
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="display:inline-table;margin:0 8px 8px 0;">'
        f'<tr><td bgcolor="{bg}" style="border-radius:8px;border:1px solid {border};">'
        f'<a href="{href}" target="_blank" rel="noopener" style="display:inline-block;padding:11px 18px;font-family:{FONT};'
        f'font-size:14px;font-weight:600;color:{fg};text-decoration:none;border-radius:8px;">{escape(label)}</a>'
        f'</td></tr></table>'
    )


def _stat(label: str, value: str, sub: str = "", color: str = INK) -> str:
    sub_html = f'<div style="font-size:11px;color:{INK_3};margin-top:2px;">{escape(sub)}</div>' if sub else ""
    return (
        f'<td width="50%" valign="top" style="padding:12px 14px;">'
        f'<div style="font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:{INK_3};">{escape(label)}</div>'
        f'<div style="font-size:18px;font-weight:700;color:{color};margin-top:4px;">{escape(value)}</div>'
        f'{sub_html}</td>'
    )


def render_html(c: EmailContent, app_url: str) -> str:
    accent, _ = TONES.get(c.tone, TONES["info"])
    parts: list[str] = []

    # ------------------------------------------------------------------ product card
    if c.product:
        p = c.product
        img = _safe_url(p.image_url)
        img_cell = (
            f'<td width="96" valign="top" style="padding-right:16px;">'
            f'<img src="{img}" width="96" height="96" alt="" style="display:block;width:96px;height:96px;object-fit:contain;'
            f'border-radius:10px;background:#ffffff;border:1px solid {LINE};"></td>'
        ) if img else ""
        meta = " · ".join(escape(x) for x in [p.marketplace, p.brand] if x)
        extra = " · ".join(escape(x) for x in [f"Seller: {p.seller}" if p.seller else None,
                                                f"Size: {p.variant}" if p.variant else None] if x)
        title_url = _safe_url(p.url)
        title = escape(p.title)
        title_html = (f'<a href="{title_url}" target="_blank" rel="noopener" style="color:{INK};text-decoration:none;">{title}</a>'
                      if title_url else title)
        parts.append(
            f'<tr><td style="padding:0 28px 20px;">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{SURFACE_2}" '
            f'style="background:{SURFACE_2};border:1px solid {LINE};border-radius:12px;"><tr><td style="padding:16px;">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>{img_cell}'
            f'<td valign="top"><div style="font-size:12px;color:{INK_3};">{meta}</div>'
            f'<div style="font-size:15px;line-height:21px;font-weight:600;color:{INK};margin-top:4px;">{title_html}</div>'
            + (f'<div style="font-size:12px;color:{INK_2};margin-top:6px;">{extra}</div>' if extra else "")
            + '</td></tr></table></td></tr></table></td></tr>'
        )

    # ------------------------------------------------------------------ headline price
    if c.price is not None or c.previous_price is not None:
        change = ""
        if c.difference is not None and c.difference != 0:
            down = c.difference < 0
            arrow, tone = ("▼", "down") if down else ("▲", "up")
            pct = f" ({c.percent:+}%)" if c.percent is not None else ""
            change = _badge(f"{arrow} {money(abs(c.difference))}{pct}", tone)
        prev = (f'<span style="font-size:15px;color:{INK_3};text-decoration:line-through;margin-left:10px;">'
                f'{escape(money(c.previous_price))}</span>') if c.previous_price is not None and c.previous_price != c.price else ""
        price_text = money(c.price) if c.price is not None else "Unavailable"
        parts.append(
            f'<tr><td style="padding:0 28px 20px;">'
            f'<div style="font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:{INK_3};">{escape(c.price_label)}</div>'
            f'<div style="margin-top:4px;"><span style="font-size:32px;line-height:38px;font-weight:700;color:{INK};'
            f'letter-spacing:-.02em;">{escape(price_text)}</span>{prev}</div>'
            + (f'<div style="margin-top:8px;">{change}</div>' if change else "")
            + '</td></tr>'
        )

    # ------------------------------------------------------------------ stats grid
    f = c.facts
    if f is not None and (f.lowest is not None or f.highest is not None or f.mrp is not None):
        first = (_stat("Average", money(f.average), f"over {f.observations} checks")
                 if c.price is not None and f.current == c.price and f.average is not None
                 else _stat("Lowest offer now", money(f.current)))
        cells = [
            first,
            _stat("Lowest", money(f.lowest), short_date(f.lowest_at), DOWN if f.lowest is not None else INK),
            _stat("Highest", money(f.highest), short_date(f.highest_at), UP if f.highest is not None else INK),
            _stat("MRP", money(f.mrp), "list price") if f.mrp is not None else
            _stat("Checks", str(f.observations), "successful"),
        ]
        divider = f'<tr><td colspan="2" height="1" bgcolor="{LINE}" style="font-size:0;line-height:0;">&nbsp;</td></tr>'
        grid = f"<tr>{cells[0]}{cells[1]}</tr>{divider}<tr>{cells[2]}{cells[3]}</tr>"
        since = f"Tracked since {short_date(f.tracked_since)} · {f.observations} successful checks" if f.tracked_since else ""
        parts.append(
            f'<tr><td style="padding:0 28px 8px;">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{SURFACE_2}" '
            f'style="background:{SURFACE_2};border:1px solid {LINE};border-radius:12px;">{grid}</table>'
            f'<div style="font-size:11px;color:{INK_3};margin-top:8px;">{escape(since)}'
            f'{" · " if since else ""}Lowest/highest are the cheapest available offer at each check.</div>'
            f'</td></tr>'
        )

    # ------------------------------------------------------------------ detail rows
    if c.details:
        rows = "".join(
            f'<tr><td style="padding:7px 0;font-size:13px;color:{INK_3};border-bottom:1px solid {LINE};" width="40%">{escape(k)}</td>'
            f'<td style="padding:7px 0;font-size:13px;color:{INK};border-bottom:1px solid {LINE};text-align:right;">{escape(v)}</td></tr>'
            for k, v in c.details
        )
        parts.append(f'<tr><td style="padding:12px 28px 8px;"><table role="presentation" width="100%" cellpadding="0" '
                     f'cellspacing="0" border="0">{rows}</table></td></tr>')

    if c.extra_rows_html:
        parts.append(c.extra_rows_html)

    # ------------------------------------------------------------------ buttons
    buttons = "".join(b for b in [
        _button(*c.primary_cta, primary=True) if c.primary_cta else "",
        _button(*c.secondary_cta, primary=False) if c.secondary_cta else "",
    ] if b)
    if buttons:
        parts.append(f'<tr><td style="padding:16px 28px 8px;">{buttons}</td></tr>')

    if c.footnote:
        parts.append(f'<tr><td style="padding:8px 28px 0;font-size:12px;line-height:18px;color:{INK_3};">{escape(c.footnote)}</td></tr>')

    intro = (f'<div style="font-size:14px;line-height:21px;color:{INK_2};margin-top:8px;">{escape(c.intro)}</div>'
             if c.intro else "")
    when = f" · {c.event_at.astimezone(UTC).strftime('%d %b %Y, %H:%M UTC')}" if c.event_at else ""
    app_href = _safe_url(app_url)
    app_link = (f'<a href="{app_href}" style="color:{INK_2};text-decoration:underline;">Open Price Tracker</a>'
                if app_href else "Price Tracker")
    preheader = escape(c.preheader or c.headline)

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><meta name="supported-color-schemes" content="dark">
<title>{escape(c.headline)}</title></head>
<body style="margin:0;padding:0;background:{BG};" bgcolor="{BG}">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:{BG};">{preheader}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{BG}" style="background:{BG};">
<tr><td align="center" style="padding:28px 12px;">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px;font-family:{FONT};">
  <tr><td style="padding:0 4px 16px;">
    <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
      <td width="28" height="28" align="center" valign="middle" bgcolor="{SURFACE_2}"
          style="border:1px solid {LINE_STRONG};border-radius:8px;font-size:14px;line-height:28px;color:#338ced;">&#9650;</td>
      <td style="padding-left:10px;font-size:15px;font-weight:600;color:{INK};">Price Tracker</td>
    </tr></table>
  </td></tr>
  <tr><td bgcolor="{SURFACE}" style="background:{SURFACE};border:1px solid {LINE};border-radius:16px;overflow:hidden;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
      <tr><td height="4" bgcolor="{accent}" style="background:{accent};font-size:0;line-height:0;">&nbsp;</td></tr>
      <tr><td style="padding:24px 28px 20px;">
        {_badge(c.eyebrow, c.tone)}
        <div style="font-size:22px;line-height:29px;font-weight:700;color:{INK};margin-top:12px;letter-spacing:-.01em;">{escape(c.headline)}</div>
        {intro}
      </td></tr>
      {"".join(parts)}
      <tr><td style="padding:20px 28px 24px;"></td></tr>
    </table>
  </td></tr>
  <tr><td style="padding:16px 4px 0;font-size:11px;line-height:17px;color:{INK_3};">
    Sent by your Price Tracker{escape(when)}. Prices include delivery charges only where the data source reports them.
    <br>{app_link} to change alerts or recipients.
  </td></tr>
</table>
</td></tr></table>
</body></html>"""


def build_test_email(db: Session, product: Product | None, recipients: list[str], app_url: str,
                     *, example: bool = False) -> tuple[str, str, str]:
    """Test email in the alert template. ``example`` marks a product shown only as a sample."""
    now = datetime.now(UTC)
    base = app_url.rstrip("/")
    to_text = ", ".join(recipients) if recipients else "—"
    if product is None:
        content = EmailContent(
            eyebrow="Test email", tone="info", headline="Email alerts are working",
            intro="This is how your price alerts will look. Add a product to see its prices here.",
            details=[("Recipients", to_text)],
            primary_cta=("Open Price Tracker", base), event_at=now,
        )
        text = f"Email alerts are working.\n\nRecipients: {to_text}\nOpen Price Tracker: {base}\n"
        return "[Price Tracker] Test email", text, render_html(content, app_url)

    facts = price_facts(db, product)
    details_url = f"{base}/products/{product.id}"
    content = EmailContent(
        eyebrow="Test email", tone="info", headline="Email alerts are working",
        intro=("This is how your price alerts will look. The product below is an example from your tracker."
               if example else "Alerts for this product will be sent to these recipients and look like this."),
        preheader=f"Test email — {product.title[:80]}",
        product=ProductCard(title=product.title, marketplace=product.marketplace.name, url=product.url,
                            image_url=product.image_url, brand=product.brand),
        price=facts.current, price_label="Lowest price now",
        facts=facts,
        details=[("Recipients", to_text)],
        primary_cta=(f"View on {product.marketplace.name}", product.url),
        secondary_cta=("Price history", details_url),
        event_at=now,
    )
    text = "\n".join([
        "Email alerts are working.", "",
        f"Product:          {product.title}",
        f"Marketplace:      {product.marketplace.name}",
        f"Lowest price now: {money(facts.current)}",
        f"Lowest tracked:   {money(facts.lowest)}",
        f"Highest tracked:  {money(facts.highest)}",
        *( [f"MRP:              {money(facts.mrp)}"] if facts.mrp is not None else [] ),
        f"Recipients:       {to_text}", "",
        f"Product URL:  {product.url}",
        f"Details:      {details_url}",
    ])
    subject = f"[Price Tracker] Test email — {product.title[:80]}"
    return subject, text, render_html(content, app_url)


def latest_product(db: Session) -> Product | None:
    return db.scalar(select(Product).order_by(Product.created_at.desc(), Product.id.desc()).limit(1))
