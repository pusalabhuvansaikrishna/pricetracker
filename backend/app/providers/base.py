"""Marketplace provider interface.

The core application only talks to providers through ``MarketplaceProvider`` and the snapshot
dataclasses below. Adding a marketplace means implementing one more provider and registering it.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import SplitResult

from app.models import IN_STOCK, OUT_OF_STOCK, UNKNOWN

AVAILABILITY_VALUES = {IN_STOCK, OUT_OF_STOCK, UNKNOWN}

# Offer coverage disclosed to the user
COVERAGE_ALL_OFFERS = "all_offers"  # every marketplace offer the source exposes
COVERAGE_FEATURED_ONLY = "featured_offer_only"  # only the featured / Buy Box offer
COVERAGE_PRODUCT_PRICE_ONLY = "product_price_only"  # a single product-level price, no seller/variant split


# ---------------------------------------------------------------- errors
class ProviderError(Exception):
    """Base class for provider failures. ``error_type`` is stored in execution logs."""

    error_type = "provider_error"
    retryable = True

    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.message = message
        self.retry_after = retry_after


class UnsupportedMarketplaceError(ProviderError):
    error_type = "unsupported_marketplace"
    retryable = False


class InvalidProductUrlError(ProviderError):
    error_type = "invalid_url"
    retryable = False


class ProviderConfigurationError(ProviderError):
    error_type = "configuration"
    retryable = False


class ProductNotFoundError(ProviderError):
    error_type = "not_found"
    retryable = False


class AccessBlockedError(ProviderError):
    """The source refused access (CAPTCHA, 403, bot wall). We never try to bypass it."""

    error_type = "access_blocked"


class RateLimitedError(ProviderError):
    error_type = "rate_limited"


class ProviderNetworkError(ProviderError):
    error_type = "network"


class ParseError(ProviderError):
    error_type = "parse_error"


# ---------------------------------------------------------------- data
@dataclass(frozen=True)
class ProductIdentity:
    marketplace: str  # provider code, e.g. "amazon_in"
    external_id: str  # ASIN / style id
    canonical_url: str


@dataclass(frozen=True)
class ProviderCapabilities:
    data_source: str
    offer_coverage: str
    supports_multiple_sellers: bool
    supports_variants: bool
    coverage_note: str
    freshness_note: str


@dataclass
class VariantSnapshot:
    variant_key: str
    label: str
    size: str | None = None
    color: str | None = None
    is_available: bool | None = None
    sort_order: int = 0
    attributes: dict = field(default_factory=dict)


@dataclass
class OfferSnapshot:
    offer_key: str
    price: Decimal | None
    availability: str = UNKNOWN
    mrp: Decimal | None = None
    delivery_charge: Decimal | None = None  # None = unknown, Decimal(0) = free
    seller_external_id: str | None = None
    seller_name: str | None = None
    variant_key: str | None = None
    condition: str | None = None  # "new", "used_good", ...
    fulfilment: str | None = None  # "amazon" (FBA), "merchant", "myntra", ...
    is_featured: bool = False
    offer_url: str | None = None
    source_updated_at: datetime | None = None
    details: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.availability not in AVAILABILITY_VALUES:
            raise ValueError(f"invalid availability {self.availability!r}")
        if self.price is not None and self.price <= 0:
            # A zero/negative price is never a real offer price; treat as unknown.
            self.price = None

    @property
    def is_new_condition(self) -> bool:
        return self.condition in (None, "new")

    @property
    def effective_price(self) -> Decimal | None:
        if self.price is None:
            return None
        if self.delivery_charge is None:
            return self.price
        return self.price + self.delivery_charge

    @property
    def is_eligible(self) -> bool:
        """Eligible = purchasable now, new condition, known price."""
        return self.price is not None and self.availability == IN_STOCK and self.is_new_condition


@dataclass
class ProductSnapshot:
    identity: ProductIdentity
    title: str
    capabilities: ProviderCapabilities
    url: str
    brand: str | None = None
    image_url: str | None = None
    currency: str = "INR"
    color: str | None = None
    headline_price: Decimal | None = None  # price as displayed by the marketplace
    headline_mrp: Decimal | None = None
    availability: str = UNKNOWN
    attributes: dict = field(default_factory=dict)
    offers: list[OfferSnapshot] = field(default_factory=list)
    variants: list[VariantSnapshot] = field(default_factory=list)
    source_updated_at: datetime | None = None
    fetched_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    warnings: list[str] = field(default_factory=list)

    @property
    def eligible_offers(self) -> list[OfferSnapshot]:
        return [o for o in self.offers if o.is_eligible]


# ---------------------------------------------------------------- interface
class MarketplaceProvider(ABC):
    code: str
    name: str
    base_url: str
    currency: str = "INR"

    @abstractmethod
    def hosts(self) -> set[str]:
        """Exact host names (lower-case) of this marketplace's product pages."""

    def matches_host(self, host: str) -> bool:
        return host in self.hosts()

    def short_link_hosts(self) -> set[str]:
        """Hosts of URL shorteners that redirect to this marketplace."""
        return set()

    @abstractmethod
    def canonical_url(self, external_id: str) -> str:
        """Canonical product URL for a stored external id."""

    def identity_for(self, external_id: str, url: str | None = None) -> ProductIdentity:
        """Identity for a stored product. ``url`` is the saved product URL (used by providers whose
        external id cannot be turned back into a URL)."""
        return ProductIdentity(marketplace=self.code, external_id=external_id, canonical_url=self.canonical_url(external_id))

    @abstractmethod
    def identify(self, url: SplitResult) -> ProductIdentity:
        """Extract the product identity from a parsed, validated URL. Raises InvalidProductUrlError."""

    @abstractmethod
    def capabilities(self) -> ProviderCapabilities:
        """Describe the active data source and its coverage honestly."""

    @abstractmethod
    def fetch(self, identity: ProductIdentity) -> ProductSnapshot:
        """Retrieve current product, offer and variant data. Raises ProviderError subclasses."""

    def close(self) -> None:  # pragma: no cover - optional
        pass
