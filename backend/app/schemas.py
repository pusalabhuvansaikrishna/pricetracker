"""API schemas. Money is serialised as strings to avoid float rounding (Decimal -> "123.45")."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.config import MIN_MONITOR_INTERVAL_SECONDS

MAX_INTERVAL = 7 * 24 * 3600


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ requests
class UrlIn(BaseModel):
    url: str = Field(min_length=4, max_length=2048)


class RegisterIn(UrlIn):
    interval_seconds: int = Field(default=900, ge=MIN_MONITOR_INTERVAL_SECONDS, le=MAX_INTERVAL)
    start_monitoring: bool = True


class MonitorConfigIn(BaseModel):
    interval_seconds: int | None = Field(default=None, ge=MIN_MONITOR_INTERVAL_SECONDS, le=MAX_INTERVAL)
    tracking_target: Literal["cheapest", "featured", "seller", "variant"] | None = None
    target_seller_id: int | None = None
    target_variant_id: int | None = None


AlertType = Literal["target_price", "percent_drop", "cheapest_seller_change", "seller_unavailable", "seller_available"]
AlertScope = Literal["cheapest", "featured", "seller", "variant"]


class AlertIn(BaseModel):
    alert_type: AlertType
    scope: AlertScope = "cheapest"
    seller_id: int | None = None
    variant_id: int | None = None
    target_price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    drop_percent: Decimal | None = Field(default=None, gt=0, lt=100, max_digits=5, decimal_places=2)
    is_enabled: bool = True

    @model_validator(mode="after")
    def _check(self):
        if self.alert_type == "target_price" and self.target_price is None:
            raise ValueError("target_price is required for target_price alerts")
        if self.alert_type == "percent_drop" and self.drop_percent is None:
            raise ValueError("drop_percent is required for percent_drop alerts")
        if self.alert_type in ("seller_unavailable", "seller_available"):
            if self.seller_id is None:
                raise ValueError("seller_id is required for seller availability alerts")
            self.scope = "seller"
        if self.alert_type == "cheapest_seller_change":
            self.scope = "cheapest"
        if self.scope == "seller" and self.seller_id is None:
            raise ValueError("seller_id is required when scope is 'seller'")
        if self.scope == "variant" and self.variant_id is None:
            raise ValueError("variant_id is required when scope is 'variant'")
        return self


class AlertUpdateIn(BaseModel):
    is_enabled: bool | None = None
    target_price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    drop_percent: Decimal | None = Field(default=None, gt=0, lt=100, max_digits=5, decimal_places=2)


# ------------------------------------------------------------------ responses
class MarketplaceOut(ORM):
    code: str
    name: str


class CapabilitiesOut(BaseModel):
    data_source: str
    offer_coverage: str
    supports_multiple_sellers: bool
    supports_variants: bool
    coverage_note: str
    freshness_note: str


class MarketplaceInfoOut(BaseModel):
    code: str
    name: str
    base_url: str
    example_url: str
    capabilities: CapabilitiesOut


class MonitoringOut(ORM):
    status: str
    interval_seconds: int
    tracking_target: str
    target_seller_id: int | None
    target_variant_id: int | None
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_success_at: datetime | None
    last_status: str | None
    last_error: str | None
    consecutive_failures: int
    success_count: int
    failure_count: int
    is_running: bool = False
    min_interval_seconds: int = MIN_MONITOR_INTERVAL_SECONDS


class PriceSummary(BaseModel):
    current_price: Decimal | None = None
    previous_price: Decimal | None = None
    price_change: Decimal | None = None
    percent_change: Decimal | None = None
    direction: str = "unknown"
    availability: str = "unknown"
    mrp: Decimal | None = None
    discount_percent: Decimal | None = None
    cheapest_seller: str | None = None
    cheapest_variant: str | None = None
    tracked_price: Decimal | None = None
    tracked_label: str | None = None
    historical_min: Decimal | None = None
    historical_max: Decimal | None = None
    last_checked_at: datetime | None = None
    source_updated_at: datetime | None = None
    offers_count: int = 0
    eligible_count: int = 0


class ProductOut(BaseModel):
    id: int
    marketplace: MarketplaceOut
    external_id: str
    title: str
    brand: str | None
    image_url: str | None
    url: str
    color: str | None
    currency: str
    data_source: str
    offer_coverage: str
    coverage_note: str | None
    attributes: dict
    created_at: datetime
    monitoring: MonitoringOut | None
    summary: PriceSummary
    alerts_count: int = 0
    target_reached: bool = False
    has_variants: bool = False


class RegisterOut(BaseModel):
    created: bool
    product: ProductOut


class OfferPreview(BaseModel):
    offer_key: str
    seller_name: str | None
    variant_label: str | None
    price: Decimal | None
    mrp: Decimal | None
    delivery_charge: Decimal | None
    effective_price: Decimal | None
    availability: str
    condition: str | None
    fulfilment: str | None
    is_featured: bool
    is_eligible: bool


class VariantPreview(BaseModel):
    variant_key: str
    label: str
    is_available: bool | None
    lowest_price: Decimal | None


class PreviewOut(BaseModel):
    marketplace: MarketplaceOut
    external_id: str
    canonical_url: str
    title: str
    brand: str | None
    image_url: str | None
    color: str | None
    headline_price: Decimal | None
    headline_mrp: Decimal | None
    discount_percent: Decimal | None
    availability: str
    lowest_eligible_price: Decimal | None
    capabilities: CapabilitiesOut
    offers: list[OfferPreview]
    variants: list[VariantPreview]
    warnings: list[str]
    fetched_at: datetime
    existing_product_id: int | None


class ExecutionOut(ORM):
    id: int
    trigger: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    data_source: str | None
    error_type: str | None
    error_message: str | None
    observations_count: int
    offers_count: int
    source_updated_at: datetime | None
    warnings: list


class AlertOut(ORM):
    id: int
    product_id: int
    alert_type: str
    scope: str
    seller_id: int | None
    seller_name: str | None = None
    variant_id: int | None
    variant_label: str | None = None
    target_price: Decimal | None
    drop_percent: Decimal | None
    is_enabled: bool
    trigger_count: int
    last_triggered_at: datetime | None
    created_at: datetime
    state: dict


class NotificationOut(ORM):
    id: int
    product_id: int | None
    alert_id: int | None
    alert_type: str
    channel: str
    status: str
    product_title: str
    marketplace: str
    seller_name: str | None
    variant_label: str | None
    previous_price: Decimal | None
    new_price: Decimal | None
    price_difference: Decimal | None
    percent_change: Decimal | None
    product_url: str | None
    subject: str
    body: str
    error: str | None
    event_at: datetime
    created_at: datetime
    sent_at: datetime | None


class CheckOut(BaseModel):
    status: str
    execution_id: int | None
    error_type: str | None
    error_message: str | None
    observations: int

