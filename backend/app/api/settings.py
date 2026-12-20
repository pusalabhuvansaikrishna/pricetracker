"""Settings page API. Secrets are write-only: responses only say whether they are set."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field

from app.api.deps import external_fetch_limit, get_container, get_db
from app.container import Container
from app.providers.amazon.keepa import KeepaClient
from app.providers.base import ProviderError
from app.providers.http import SafeHttpClient
from app.schemas import normalize_emails
from app.services import email_templates
from app.services.app_settings import FIELD_MAP, SettingsValidationError

router = APIRouter(prefix="/api/settings", tags=["settings"])


class SettingsUpdateIn(BaseModel):
    # {name: value} saves a value; {name: null} removes the saved value (environment/default applies again)
    values: dict[str, Any] = Field(default_factory=dict)


class TestEmailIn(BaseModel):
    to: str | None = None


class TestKeepaIn(BaseModel):
    api_key: str | None = Field(default=None, max_length=500)


def _clean(name: str, value: Any) -> Any:
    spec = FIELD_MAP.get(name)
    if spec is None:
        raise ValueError(f"'{name}' cannot be changed from the Settings page")
    if value is None:
        return None
    kind = spec.kind
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{spec.label}: expected true or false")
        return value
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise ValueError(f"{spec.label}: expected a number")
        try:
            n = int(value)
        except ValueError as exc:
            raise ValueError(f"{spec.label}: expected a number") from exc
        if not 1 <= n <= 65535:
            raise ValueError(f"{spec.label}: must be between 1 and 65535")
        return n
    if not isinstance(value, str):
        raise ValueError(f"{spec.label}: expected text")
    v = value.strip()
    if any(c in v for c in "\r\n\0"):
        raise ValueError(f"{spec.label}: must be a single line")
    if len(v) > 500:
        raise ValueError(f"{spec.label}: too long")
    if kind == "secret":
        if not v:
            raise ValueError(f"{spec.label}: enter a value, or remove the saved value instead")
        return v
    if kind == "choice":
        if v not in spec.choices:
            raise ValueError(f"{spec.label}: must be one of {', '.join(spec.choices)}")
        return v
    if kind == "email":
        return ", ".join(normalize_emails([v])) if v else ""
    if kind == "emails":
        return ", ".join(normalize_emails([p for p in v.replace(";", ",").split(",")]))
    if kind in ("time", "timezone"):
        return v  # format checked by Settings validation on save
    if kind == "url":
        if v and not v.lower().startswith(("http://", "https://")):
            raise ValueError(f"{spec.label}: must start with http:// or https://")
        return v.rstrip("/") if v else ""
    return v


def _describe(c: Container) -> dict:
    s = c.settings
    return {
        "fields": c.config.describe(s),
        "status": {
            "email_ready": s.smtp_configured,
            "default_recipients": s.default_recipients,
            "amazon_source": "keepa" if (s.amazon_data_source == "keepa" or (s.amazon_data_source == "auto" and s.keepa_api_key)) else "page",
        },
    }


@router.get("")
def get_settings(c: Container = Depends(get_container)):
    return _describe(c)


@router.put("")
def update_settings(body: SettingsUpdateIn, c: Container = Depends(get_container)):
    try:
        changes = {name: _clean(name, value) for name, value in body.values.items()}
        new = c.config.save(changes)
    except (ValueError, SettingsValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    c.apply_settings(new)
    return _describe(c)


@router.post("/test-email", dependencies=[Depends(external_fetch_limit)])
def test_email(body: TestEmailIn, db: Session = Depends(get_db), c: Container = Depends(get_container)):
    s = c.settings
    if not s.smtp_configured:
        raise HTTPException(status_code=409, detail="Fill in SMTP username, password and From address first.")
    try:
        to = normalize_emails(body.to.replace(";", ",").split(",")) if body.to and body.to.strip() else s.default_recipients
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not to:
        raise HTTPException(status_code=409, detail="Enter a recipient or set Default recipients.")
    product = email_templates.latest_product(db)
    subject, text, html = email_templates.build_test_email(db, product, to, s.public_app_url, example=True)
    try:
        c.alerts.notifier.send(subject, text, to, html=html)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Sending failed: {type(exc).__name__}: {exc}"[:500]) from exc
    return {"sent": True, "recipients": to}


@router.get("/email-preview", response_class=HTMLResponse)
def email_preview(db: Session = Depends(get_db), c: Container = Depends(get_container)):
    """The test email as HTML, for previewing the template without sending anything."""
    _, _, html = email_templates.build_test_email(
        db, email_templates.latest_product(db), c.settings.default_recipients, c.settings.public_app_url, example=True)
    # Shown inside a sandboxed iframe; forbid scripts and plugins even if opened directly.
    return HTMLResponse(html, headers={"Content-Security-Policy": "default-src 'none'; img-src https: http: data:; style-src 'unsafe-inline'; frame-ancestors 'self'"})


@router.get("/summary-preview", response_class=HTMLResponse)
def summary_preview(db: Session = Depends(get_db), c: Container = Depends(get_container)):
    """The daily summary for the last 24 hours, rendered but not sent."""
    from datetime import UTC, datetime

    from app.services import daily_summary

    since, until = daily_summary.window(db, datetime.now(UTC), from_previous=False)
    _, _, html = daily_summary.render(daily_summary.build_summary(db, since, until), c.settings)
    return HTMLResponse(html, headers={"Content-Security-Policy": "default-src 'none'; img-src https: http: data:; style-src 'unsafe-inline'; frame-ancestors 'self'"})


@router.post("/send-summary", dependencies=[Depends(external_fetch_limit)])
def send_summary_now(c: Container = Depends(get_container)):
    """Send the summary for the last 24 hours right away (does not affect the scheduled one)."""
    from app.services import daily_summary
    from app.models import NotificationHistory

    if not c.settings.smtp_configured:
        raise HTTPException(status_code=409, detail="Fill in SMTP username, password and From address first.")
    if not c.settings.summary_recipients:
        raise HTTPException(status_code=409, detail="Set Summary recipients or Default recipients first.")
    nid = daily_summary.send_summary(c.db.session_factory, c.settings, c.alerts.notifier)
    with c.db.session_factory() as db:
        note = db.get(NotificationHistory, nid)
        if note.status != "sent":
            raise HTTPException(status_code=502, detail=note.error or "Sending failed")
        return {"sent": True, "recipients": c.settings.summary_recipients}


@router.post("/test-keepa", dependencies=[Depends(external_fetch_limit)])
def test_keepa(body: TestKeepaIn, c: Container = Depends(get_container)):
    """Checks a Keepa key (the one typed in, or the saved one). Uses no Keepa tokens."""
    key = (body.api_key or "").strip() or (c.settings.keepa_api_key.get_secret_value() if c.settings.keepa_api_key else "")
    if not key:
        raise HTTPException(status_code=409, detail="Enter a Keepa API key first.")
    s = c.settings
    http = c.http or SafeHttpClient(user_agent=s.http_user_agent, timeout=s.http_timeout_seconds, max_retries=1)
    try:
        status = KeepaClient(http, key).token_status()
    except ProviderError as exc:
        if "invalidParameter" in exc.message:
            raise HTTPException(status_code=422, detail="Keepa did not accept this key. Copy the full key from keepa.com/#!api.") from exc
        raise HTTPException(status_code=422 if exc.error_type == "configuration" else 502, detail=exc.message) from exc
    finally:
        if http is not c.http:
            http.close()
    return {
        "valid": True,
        "tokens_left": status.tokens_left if status else None,
        "refill_rate_per_minute": status.refill_rate if status else None,
    }
