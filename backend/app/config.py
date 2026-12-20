"""Environment-based configuration. Secrets are only ever read from the environment."""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Hard floor enforced everywhere (API validation, service layer, DB CHECK constraint).
MIN_MONITOR_INTERVAL_SECONDS = 60


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Price Tracker"
    environment: str = "development"
    log_level: str = "INFO"
    log_json: bool = False

    database_url: str = "sqlite:///./data/pricetracker.db"

    # Directory for local state (the auto-generated settings encryption key lives here).
    data_dir: str = "./data"
    # Optional Fernet key for secrets saved from the Settings page. When unset, a key is generated
    # once and stored in DATA_DIR/settings.key (keep that directory on a persistent volume).
    settings_encryption_key: SecretStr | None = None

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    # Scheduler
    scheduler_enabled: bool = True
    scheduler_tick_seconds: int = Field(default=5, ge=1, le=60)
    scheduler_max_workers: int = Field(default=4, ge=1, le=32)
    scheduler_lease_seconds: int = Field(default=300, ge=60)
    scheduler_max_backoff_seconds: int = Field(default=3600, ge=60)
    default_interval_seconds: int = Field(default=900, ge=MIN_MONITOR_INTERVAL_SECONDS)
    execution_log_retention_days: int = Field(default=90, ge=1)

    # HTTP
    http_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    http_max_retries: int = Field(default=2, ge=0, le=5)
    http_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0 Safari/537.36"
    )
    resolve_short_urls: bool = True

    # Amazon
    amazon_data_source: str = "auto"  # auto | keepa | page
    keepa_api_key: SecretStr | None = None
    keepa_offers: int = Field(default=20, ge=20, le=100)
    keepa_update_hours: int = Field(default=1, ge=0, le=72)
    amazon_page_min_spacing_seconds: float = Field(default=10.0, ge=1)

    # Myntra
    myntra_min_spacing_seconds: float = Field(default=3.0, ge=0.5)

    # Email (Gmail SMTP). Never returned by any API.
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_use_starttls: bool = True
    smtp_timeout_seconds: float = 20.0
    email_from: str | None = None
    # Default recipients (comma-separated) for products that have no recipients of their own.
    email_to: str | None = None

    # Daily summary email (off by default; usually switched on from the Settings page)
    daily_summary_enabled: bool = False
    daily_summary_time: str = "08:00"          # HH:MM, local time in daily_summary_timezone
    daily_summary_timezone: str = "Asia/Kolkata"
    daily_summary_recipients: str | None = None  # comma-separated; empty = default recipients (EMAIL_TO)

    # Public base URL of the frontend (used for links in emails)
    public_app_url: str = "http://localhost:3000"

    @field_validator("amazon_data_source")
    @classmethod
    def _check_source(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in {"auto", "keepa", "page"}:
            raise ValueError("AMAZON_DATA_SOURCE must be auto, keepa or page")
        return v

    @field_validator("daily_summary_time")
    @classmethod
    def _check_time(cls, v: str) -> str:
        import re

        v = (v or "").strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("DAILY_SUMMARY_TIME must be HH:MM (24-hour)")
        return v

    @field_validator("daily_summary_timezone")
    @classmethod
    def _check_tz(cls, v: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        v = (v or "").strip()
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown timezone '{v}' (use a name like Asia/Kolkata)") from exc
        return v

    @field_validator("keepa_api_key", "smtp_password", "settings_encryption_key", mode="before")
    @classmethod
    def _empty_secret_is_none(cls, v):
        return None if v in ("", None) else v

    @field_validator("smtp_username", "email_from", "email_to", "daily_summary_recipients", mode="before")
    @classmethod
    def _empty_is_none(cls, v):
        return None if v in ("", None) else v

    @property
    def smtp_configured(self) -> bool:
        """SMTP credentials and sender are present (recipients may come from each product)."""
        return bool(self.smtp_username and self.smtp_password and self.email_from)

    @property
    def default_recipients(self) -> list[str]:
        return [a.strip() for a in (self.email_to or "").split(",") if a.strip()]

    @property
    def summary_recipients(self) -> list[str]:
        own = [a.strip() for a in (self.daily_summary_recipients or "").split(",") if a.strip()]
        return own or self.default_recipients

    @property
    def email_configured(self) -> bool:
        """SMTP is set up and a default recipient exists."""
        return self.smtp_configured and bool(self.default_recipients)


@lru_cache
def get_settings() -> Settings:
    return Settings()
