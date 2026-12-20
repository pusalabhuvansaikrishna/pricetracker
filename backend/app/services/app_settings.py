"""Settings that can be edited from the UI.

Precedence for each editable field: value saved from the Settings page > environment variable >
built-in default. Removing a saved value falls back to the environment again.

Secrets (SMTP password, Keepa key) are encrypted with Fernet before they are written to the
database and are never returned by the API; the UI only learns whether a secret is set. The key
comes from SETTINGS_ENCRYPTION_KEY or, when unset, is generated once into DATA_DIR/settings.key.
If the key is lost, saved secrets cannot be decrypted: they are reported as unreadable and the
environment value (if any) is used until the secret is entered again.

Infrastructure settings (database URL, CORS, scheduler sizing, ...) stay environment-only because
they are needed before the database is reachable or require a restart anyway.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr, ValidationError
from sqlalchemy import select

from app.config import Settings
from app.models import AppSetting

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class FieldSpec:
    name: str
    section: str
    label: str
    kind: str  # text | email | emails | int | bool | choice | url | secret | time | timezone
    help: str = ""
    choices: tuple[str, ...] = ()

    @property
    def secret(self) -> bool:
        return self.kind == "secret"


FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("smtp_host", "email", "SMTP server", "text", "smtp.gmail.com for Gmail."),
    FieldSpec("smtp_port", "email", "SMTP port", "int", "587 (STARTTLS) or 465 (SSL)."),
    FieldSpec("smtp_use_starttls", "email", "Use STARTTLS", "bool", "Keep on for port 587."),
    FieldSpec("smtp_username", "email", "SMTP username", "email", "Your full Gmail address."),
    FieldSpec("smtp_password", "email", "SMTP password", "secret",
              "For Gmail, a 16-character App Password (needs 2-Step Verification), not your account password."),
    FieldSpec("email_from", "email", "From address", "email", "Usually the same Gmail address."),
    FieldSpec("email_to", "email", "Default recipients", "emails",
              "Used for products that have no alert emails of their own. Comma-separated."),
    FieldSpec("amazon_data_source", "amazon", "Amazon data source", "choice",
              "auto uses Keepa when a key is set, otherwise the public product page (featured offer only).",
              ("auto", "keepa", "page")),
    FieldSpec("keepa_api_key", "amazon", "Keepa API key", "secret",
              "Needed for all-seller Amazon offers. Each product check uses Keepa tokens."),
    FieldSpec("daily_summary_enabled", "summary", "Send a daily summary", "bool",
              "One email a day with what changed on every tracked product."),
    FieldSpec("daily_summary_time", "summary", "Send at", "time", "24-hour time, in the timezone below."),
    FieldSpec("daily_summary_timezone", "summary", "Timezone", "timezone", "For example Asia/Kolkata, Europe/London, UTC."),
    FieldSpec("daily_summary_recipients", "summary", "Summary recipients", "emails",
              "Comma-separated. Leave empty to use the default recipients."),
    FieldSpec("public_app_url", "general", "App URL", "url", "Base URL used for links in alert emails."),
)
FIELD_MAP = {f.name: f for f in FIELDS}
AMAZON_FIELDS = {"amazon_data_source", "keepa_api_key"}


class SettingsValidationError(ValueError):
    pass


class SecretBox:
    def __init__(self, settings: Settings):
        self._fernet = Fernet(self._load_key(settings))

    @staticmethod
    def _load_key(settings: Settings) -> bytes:
        if settings.settings_encryption_key:
            return settings.settings_encryption_key.get_secret_value().encode()
        path = Path(settings.data_dir) / "settings.key"
        if path.exists():
            return path.read_bytes().strip()
        path.parent.mkdir(parents=True, exist_ok=True)
        key = Fernet.generate_key()
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:  # created concurrently
            return path.read_bytes().strip()
        with os.fdopen(fd, "wb") as fh:
            fh.write(key)
        log.info("generated settings encryption key at %s", path)
        return key

    def encrypt(self, plain: str) -> str:
        return self._fernet.encrypt(plain.encode()).decode()

    def decrypt(self, token: str) -> str:
        return self._fernet.decrypt(token.encode()).decode()


class SettingsStore:
    def __init__(self, base: Settings, session_factory):
        self.base = base  # environment / defaults
        self.session_factory = session_factory
        self._box: SecretBox | None = None

    @property
    def box(self) -> SecretBox:
        if self._box is None:
            self._box = SecretBox(self.base)
        return self._box

    # ------------------------------------------------------------------ reading
    def _rows(self) -> dict[str, AppSetting]:
        with self.session_factory() as db:
            rows = list(db.scalars(select(AppSetting)))
            db.expunge_all()
        return {r.key: r for r in rows if r.key in FIELD_MAP}

    def _decode(self, row: AppSetting):
        if row.is_secret:
            return self.box.decrypt(row.value)
        return json.loads(row.value)

    def saved_values(self) -> tuple[dict, set[str]]:
        """Returns (decoded overrides, names of saved secrets that could not be decrypted)."""
        values, unreadable = {}, set()
        for name, row in self._rows().items():
            try:
                values[name] = self._decode(row)
            except (InvalidToken, ValueError):
                unreadable.add(name)
                log.warning("saved setting %s could not be decrypted; using the environment value", name)
        return values, unreadable

    def build(self, overrides: dict) -> Settings:
        data = {name: getattr(self.base, name) for name in Settings.model_fields}
        data.update(overrides)
        try:
            return Settings(_env_file=None, **data)
        except ValidationError as exc:
            msg = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            raise SettingsValidationError(msg) from exc

    def effective(self) -> Settings:
        values, _ = self.saved_values()
        try:
            return self.build(values)
        except SettingsValidationError:
            log.exception("saved settings are invalid; falling back to environment values")
            return self.base

    def describe(self, effective: Settings) -> list[dict]:
        rows = self._rows()
        _, unreadable = self.saved_values()
        out = []
        for f in FIELDS:
            saved = f.name in rows and f.name not in unreadable
            from_env = f.name in self.base.model_fields_set
            raw = getattr(effective, f.name)
            item = {
                "name": f.name, "section": f.section, "label": f.label, "kind": f.kind, "help": f.help,
                "choices": list(f.choices),
                "source": "app" if saved else ("env" if from_env else "default"),
                "env_value_present": from_env,
                "unreadable": f.name in unreadable,
            }
            if f.secret:
                item["is_set"] = bool(raw)
                item["value"] = None  # never returned
            else:
                item["is_set"] = raw not in (None, "")
                item["value"] = raw
            out.append(item)
        return out

    # ------------------------------------------------------------------ writing
    def save(self, changes: dict) -> Settings:
        """changes: {name: value} to save, {name: None} to remove the saved value.
        Validates the resulting configuration before writing anything."""
        unknown = set(changes) - set(FIELD_MAP)
        if unknown:
            raise SettingsValidationError(f"Not editable here: {', '.join(sorted(unknown))}")
        current, _ = self.saved_values()
        merged = {k: v for k, v in current.items()}
        for name, value in changes.items():
            if value is None:
                merged.pop(name, None)
            else:
                merged[name] = value
        # Gmail shows App Passwords in groups of four; the spaces are not part of the password.
        host = str(merged.get("smtp_host", self.base.smtp_host) or "")
        if isinstance(merged.get("smtp_password"), str) and host.lower().endswith(("gmail.com", "googlemail.com")):
            merged["smtp_password"] = "".join(merged["smtp_password"].split())
        new = self.build(merged)  # raises SettingsValidationError

        with self.session_factory() as db:
            for name in changes:
                row = db.get(AppSetting, name)
                if name not in merged:
                    if row is not None:
                        db.delete(row)
                    continue
                spec = FIELD_MAP[name]
                value = merged[name]
                if isinstance(value, SecretStr):
                    value = value.get_secret_value()
                stored = self.box.encrypt(str(value)) if spec.secret else json.dumps(value)
                if row is None:
                    db.add(AppSetting(key=name, value=stored, is_secret=spec.secret))
                else:
                    row.value, row.is_secret = stored, spec.secret
            db.commit()
        return new
