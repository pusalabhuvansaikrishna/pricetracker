"""ORM models. All timestamps are timezone-aware UTC."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.config import MIN_MONITOR_INTERVAL_SECONDS
from app.db import Base

MONEY = Numeric(12, 2, asdecimal=True)


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """Stores UTC; always returns tz-aware UTC datetimes (SQLite drops tzinfo otherwise)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


# Availability values used everywhere
IN_STOCK = "in_stock"
OUT_OF_STOCK = "out_of_stock"
UNKNOWN = "unknown"


class Marketplace(Base):
    __tablename__ = "marketplaces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    base_url: Mapped[str] = mapped_column(String(255), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)

    products: Mapped[list[Product]] = relationship(back_populates="marketplace")


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("marketplace_id", "external_id", name="uq_product_marketplace_external"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    marketplace_id: Mapped[int] = mapped_column(ForeignKey("marketplaces.id"), nullable=False, index=True)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)  # ASIN / Myntra style id
    title: Mapped[str] = mapped_column(String(1000), nullable=False)
    brand: Mapped[str | None] = mapped_column(String(255))
    image_url: Mapped[str | None] = mapped_column(String(2000))
    url: Mapped[str] = mapped_column(String(2000), nullable=False)  # canonical product URL
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    color: Mapped[str | None] = mapped_column(String(255))
    attributes: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    data_source: Mapped[str] = mapped_column(String(32), nullable=False)
    offer_coverage: Mapped[str] = mapped_column(String(32), nullable=False)
    coverage_note: Mapped[str | None] = mapped_column(Text)
    # Alert recipients for this product; empty = fall back to the EMAIL_TO env var.
    alert_emails: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    marketplace: Mapped[Marketplace] = relationship(back_populates="products", lazy="joined")
    variants: Mapped[list[ProductVariant]] = relationship(
        back_populates="product", cascade="all, delete-orphan", passive_deletes=True
    )
    offers: Mapped[list[SellerOffer]] = relationship(
        back_populates="product", cascade="all, delete-orphan", passive_deletes=True
    )
    monitoring: Mapped[MonitoringConfiguration | None] = relationship(
        back_populates="product", cascade="all, delete-orphan", passive_deletes=True, uselist=False
    )
    alerts: Mapped[list[PriceAlert]] = relationship(
        back_populates="product", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def store_name(self) -> str:
        """Marketplace name, or the shop's own name for "Other store" products (e.g. "PUMA India")."""
        if self.marketplace.code == "web":
            return str((self.attributes or {}).get("site_name") or self.marketplace.name)[:100]
        return self.marketplace.name


class ProductVariant(Base):
    __tablename__ = "product_variants"
    __table_args__ = (UniqueConstraint("product_id", "external_id", name="uq_variant_product_external"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)  # e.g. Myntra skuId
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    size: Mapped[str | None] = mapped_column(String(100))
    color: Mapped[str | None] = mapped_column(String(255))
    attributes: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_available: Mapped[bool | None] = mapped_column(Boolean)  # as of last successful check
    is_listed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)  # present in last response
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)

    product: Mapped[Product] = relationship(back_populates="variants")


class Seller(Base):
    __tablename__ = "sellers"
    __table_args__ = (UniqueConstraint("marketplace_id", "external_id", name="uq_seller_marketplace_external"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    marketplace_id: Mapped[int] = mapped_column(ForeignKey("marketplaces.id"), nullable=False, index=True)
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)


class SellerOffer(Base):
    """A purchasable offer: (seller, condition) for Amazon; (size SKU, seller) for Myntra."""

    __tablename__ = "seller_offers"
    __table_args__ = (UniqueConstraint("product_id", "offer_key", name="uq_offer_product_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    offer_key: Mapped[str] = mapped_column(String(255), nullable=False)
    seller_id: Mapped[int | None] = mapped_column(ForeignKey("sellers.id"), index=True)
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id", ondelete="CASCADE"), index=True)
    condition: Mapped[str | None] = mapped_column(String(64))
    fulfilment: Mapped[str | None] = mapped_column(String(64))
    offer_url: Mapped[str | None] = mapped_column(String(2000))
    is_featured: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_listed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)  # present in last response
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)

    product: Mapped[Product] = relationship(back_populates="offers")
    seller: Mapped[Seller | None] = relationship(lazy="joined")
    variant: Mapped[ProductVariant | None] = relationship(lazy="joined")


class MonitoringExecutionLog(Base):
    __tablename__ = "monitoring_execution_logs"
    __table_args__ = (Index("ix_exec_product_started", "product_id", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    trigger: Mapped[str] = mapped_column(String(32), nullable=False, default="scheduler")  # scheduler|manual|registration
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # success|failed|deferred
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    data_source: Mapped[str | None] = mapped_column(String(32))
    error_type: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    observations_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    offers_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    warnings: Mapped[list] = mapped_column(JSON, nullable=False, default=list)


class PriceObservation(Base):
    """One row per offer / variant / product per successful check (even if unchanged).

    ``price`` NULL means "no purchasable price was offered" (e.g. out of stock), never zero.
    """

    __tablename__ = "price_observations"
    __table_args__ = (
        Index("ix_obs_product_scope_time", "product_id", "scope", "observed_at"),
        Index("ix_obs_offer_time", "offer_id", "observed_at"),
        Index("ix_obs_variant_scope_time", "variant_id", "scope", "observed_at"),
        Index("ix_obs_execution", "execution_id"),
        CheckConstraint("price IS NULL OR price > 0", name="ck_obs_price_positive"),
        CheckConstraint("scope IN ('offer','variant','product')", name="ck_obs_scope"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    execution_id: Mapped[int] = mapped_column(
        ForeignKey("monitoring_execution_logs.id", ondelete="CASCADE"), nullable=False
    )
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    offer_id: Mapped[int | None] = mapped_column(ForeignKey("seller_offers.id", ondelete="CASCADE"))
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id", ondelete="CASCADE"))
    seller_id: Mapped[int | None] = mapped_column(ForeignKey("sellers.id"))
    marketplace_code: Mapped[str] = mapped_column(String(32), nullable=False)
    price: Mapped[Decimal | None] = mapped_column(MONEY)
    mrp: Mapped[Decimal | None] = mapped_column(MONEY)
    delivery_charge: Mapped[Decimal | None] = mapped_column(MONEY)
    effective_price: Mapped[Decimal | None] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    availability: Mapped[str] = mapped_column(String(16), nullable=False, default=UNKNOWN)
    is_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    condition: Mapped[str | None] = mapped_column(String(64))
    data_source: Mapped[str] = mapped_column(String(32), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    source_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    offer: Mapped[SellerOffer | None] = relationship(lazy="joined")
    variant: Mapped[ProductVariant | None] = relationship(lazy="joined")
    seller: Mapped[Seller | None] = relationship(lazy="joined")


class MonitoringConfiguration(Base):
    __tablename__ = "monitoring_configurations"
    __table_args__ = (
        CheckConstraint(f"interval_seconds >= {MIN_MONITOR_INTERVAL_SECONDS}", name="ck_monitor_min_interval"),
        CheckConstraint("status IN ('active','paused','stopped')", name="ck_monitor_status"),
        Index("ix_monitor_due", "status", "next_run_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    # Which price is the product's headline / default alert price
    tracking_target: Mapped[str] = mapped_column(String(16), nullable=False, default="cheapest")
    target_seller_id: Mapped[int | None] = mapped_column(ForeignKey("sellers.id", ondelete="SET NULL"))
    target_variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id", ondelete="SET NULL"))
    next_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_status: Mapped[str | None] = mapped_column(String(16))
    last_error: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    success_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_by: Mapped[str | None] = mapped_column(String(128))
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    product: Mapped[Product] = relationship(back_populates="monitoring")


class PriceAlert(Base):
    __tablename__ = "price_alerts"
    __table_args__ = (
        CheckConstraint(
            "alert_type IN ('target_price','percent_drop','cheapest_seller_change','seller_unavailable','seller_available',"
            "'back_in_stock','out_of_stock')",
            name="ck_alert_type",
        ),
        CheckConstraint("frequency IN ('once','hourly','daily')", name="ck_alert_frequency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    alert_type: Mapped[str] = mapped_column(String(32), nullable=False)
    scope: Mapped[str] = mapped_column(String(16), nullable=False, default="cheapest")  # cheapest|featured|seller|variant
    seller_id: Mapped[int | None] = mapped_column(ForeignKey("sellers.id", ondelete="CASCADE"))
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id", ondelete="CASCADE"))
    target_price: Mapped[Decimal | None] = mapped_column(MONEY)
    drop_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2, asdecimal=True))
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # once = notify on the transition only; hourly/daily = also remind while the condition stays true
    frequency: Mapped[str] = mapped_column(String(16), nullable=False, default="once")
    last_notified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    state: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    trigger_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_triggered_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    product: Mapped[Product] = relationship(back_populates="alerts")
    seller: Mapped[Seller | None] = relationship(lazy="joined")
    variant: Mapped[ProductVariant | None] = relationship(lazy="joined")


class AppSetting(Base):
    """A setting saved from the Settings page. Overrides the environment value of the same name.
    Secret values are stored encrypted (Fernet) and never returned by the API."""
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)


class NotificationHistory(Base):
    __tablename__ = "notification_history"
    __table_args__ = (Index("ix_notification_created", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), index=True)
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("price_alerts.id", ondelete="SET NULL"))
    dedup_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    alert_type: Mapped[str] = mapped_column(String(32), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default="email")
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # pending|sent|failed|not_configured
    recipients: Mapped[str | None] = mapped_column(Text)  # comma-separated, resolved at creation time
    is_reminder: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    product_title: Mapped[str] = mapped_column(String(1000), nullable=False)
    marketplace: Mapped[str] = mapped_column(String(100), nullable=False)
    seller_name: Mapped[str | None] = mapped_column(String(500))
    variant_label: Mapped[str | None] = mapped_column(String(255))
    previous_price: Mapped[Decimal | None] = mapped_column(MONEY)
    new_price: Mapped[Decimal | None] = mapped_column(MONEY)
    price_difference: Mapped[Decimal | None] = mapped_column(MONEY)
    percent_change: Mapped[Decimal | None] = mapped_column(Numeric(7, 2, asdecimal=True))
    product_url: Mapped[str | None] = mapped_column(String(2000))
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    body_html: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    event_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
