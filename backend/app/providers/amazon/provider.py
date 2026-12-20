"""Amazon India provider.

Data sources (selected by AMAZON_DATA_SOURCE):
- ``keepa``: Keepa API — all live marketplace offers Keepa knows for the ASIN (multi-seller).
- ``page``: public amazon.in product page — featured (Buy Box) offer ONLY. Fragile; CAPTCHAs are
  reported as failures and never bypassed.
- ``auto``: keepa when KEEPA_API_KEY is set, otherwise page.
"""
from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import SplitResult, parse_qs

from app.models import UNKNOWN
from app.providers.amazon.keepa import KeepaClient
from app.providers.amazon.models import AMAZON_IN_HOSTS, AMAZON_SHORT_HOSTS, ASIN_PATH_PATTERNS, ASIN_RE
from app.providers.amazon.parser import (
    amazon_dp_url,
    amazon_seller_offer_url,
    parse_amazon_page,
    parse_keepa_product,
)
from app.providers.base import (
    COVERAGE_ALL_OFFERS,
    COVERAGE_FEATURED_ONLY,
    AccessBlockedError,
    InvalidProductUrlError,
    MarketplaceProvider,
    OfferSnapshot,
    ProductIdentity,
    ProductSnapshot,
    ProviderCapabilities,
    ProviderConfigurationError,
)
from app.providers.http import SafeHttpClient

KEEPA_CAPS = ProviderCapabilities(
    data_source="keepa",
    offer_coverage=COVERAGE_ALL_OFFERS,
    supports_multiple_sellers=True,
    supports_variants=False,
    coverage_note=(
        "Seller offers come from the Keepa API (live marketplace offers Keepa has collected for this ASIN, "
        "up to the configured offer limit). Offers Keepa has not seen are not included."
    ),
    freshness_note=(
        "Keepa refreshes product data on its own schedule; each offer shows Keepa's 'last seen' time. "
        "Checking more often than Keepa refreshes repeats the same values."
    ),
)
PAGE_CAPS = ProviderCapabilities(
    data_source="amazon_page",
    offer_coverage=COVERAGE_FEATURED_ONLY,
    supports_multiple_sellers=False,
    supports_variants=False,
    coverage_note=(
        "Only the featured (Buy Box) offer shown on the public product page is tracked. Other sellers are NOT "
        "tracked. Configure KEEPA_API_KEY to track all seller offers."
    ),
    freshness_note="Prices are read from the public page at check time. Amazon may block automated requests; "
    "such checks are recorded as failures.",
)


def extract_asin(parts: SplitResult) -> str | None:
    path = parts.path or ""
    for pat in ASIN_PATH_PATTERNS:
        m = pat.search(path if path.endswith("/") else path + "/")
        if m:
            cand = m.group(1).upper()
            if ASIN_RE.match(cand):
                return cand
    qs = parse_qs(parts.query)
    for key in ("asin", "ASIN", "pd_rd_i"):
        for v in qs.get(key, []):
            if ASIN_RE.match(v.upper()):
                return v.upper()
    return None


class AmazonIndiaProvider(MarketplaceProvider):
    code = "amazon_in"
    name = "Amazon India"
    base_url = "https://www.amazon.in"

    def __init__(
        self,
        http: SafeHttpClient,
        *,
        data_source: str = "auto",
        keepa_api_key: str | None = None,
        keepa_offers: int = 20,
        keepa_update_hours: int = 1,
        page_min_spacing: float = 10.0,
    ):
        self._http = http
        if data_source == "auto":
            data_source = "keepa" if keepa_api_key else "page"
        if data_source == "keepa" and not keepa_api_key:
            raise ProviderConfigurationError("AMAZON_DATA_SOURCE=keepa requires KEEPA_API_KEY")
        self.data_source = data_source
        self._keepa = (
            KeepaClient(http, keepa_api_key, offers=keepa_offers, update_hours=keepa_update_hours)
            if data_source == "keepa"
            else None
        )
        self._page_spacing = page_min_spacing

    # ---------------------------------------------------------------- identity
    def hosts(self) -> set[str]:
        return set(AMAZON_IN_HOSTS)

    def canonical_url(self, external_id: str) -> str:
        return amazon_dp_url(external_id)

    def short_link_hosts(self) -> set[str]:
        return set(AMAZON_SHORT_HOSTS)

    def identify(self, url: SplitResult) -> ProductIdentity:
        asin = extract_asin(url)
        if not asin:
            raise InvalidProductUrlError(
                "This Amazon India link does not contain a product ID (ASIN). "
                "Open the product page and copy its URL (it usually contains /dp/XXXXXXXXXX)."
            )
        return ProductIdentity(marketplace=self.code, external_id=asin, canonical_url=amazon_dp_url(asin))

    def capabilities(self) -> ProviderCapabilities:
        return KEEPA_CAPS if self.data_source == "keepa" else PAGE_CAPS

    # ---------------------------------------------------------------- fetch
    def fetch(self, identity: ProductIdentity) -> ProductSnapshot:
        if self._keepa is not None:
            return self._fetch_keepa(identity)
        return self._fetch_page(identity)

    def _fetch_keepa(self, identity: ProductIdentity) -> ProductSnapshot:
        asin = identity.external_id
        payload = self._keepa.product(asin)
        data = parse_keepa_product(payload, asin)
        names = self._keepa.seller_names(data.seller_ids) if data.seller_ids else {}
        warnings: list[str] = []
        for offer in data.offers:
            if offer.seller_name is None and offer.seller_external_id:
                offer.seller_name = names.get(offer.seller_external_id)
        if any(o.seller_name is None for o in data.offers):
            warnings.append("Some seller names could not be resolved; the seller ID is shown instead.")
        if any(o.delivery_charge is None for o in data.offers):
            warnings.append("Delivery charges are unknown for some offers; their effective price excludes delivery.")
        if not data.offers:
            warnings.append("Keepa reports no live offers for this ASIN.")
        availability = "in_stock" if any(o.is_eligible for o in data.offers) else (
            "out_of_stock" if data.offers or payload.get("products") else UNKNOWN
        )
        tokens = self._keepa.last_tokens
        attrs = dict(data.attributes)
        if tokens and tokens.tokens_left is not None:
            attrs["keepa_tokens_left"] = tokens.tokens_left
        return ProductSnapshot(
            identity=identity,
            title=data.title,
            brand=data.brand,
            image_url=data.image_url,
            url=identity.canonical_url,
            capabilities=self.capabilities(),
            headline_price=data.headline_price,
            headline_mrp=data.mrp,
            availability=availability,
            attributes={"asin": asin, **attrs},
            offers=data.offers,
            source_updated_at=data.source_updated_at,
            warnings=warnings,
        )

    def _fetch_page(self, identity: ProductIdentity) -> ProductSnapshot:
        asin = identity.external_id
        resp = self._http.get(
            identity.canonical_url,
            allowed_hosts=AMAZON_IN_HOSTS,
            headers={"Accept": "text/html,application/xhtml+xml"},
            min_spacing=self._page_spacing,
            accept_status=(200, 503),
        )
        if resp.status_code == 503:
            raise AccessBlockedError("Amazon returned HTTP 503 (automated traffic is being throttled)")
        page = parse_amazon_page(resp.text)
        offer = OfferSnapshot(
            offer_key=f"featured|{page.seller_id or (page.seller_name or 'unknown').lower()}",
            price=page.price,
            availability=page.availability,
            mrp=page.mrp,
            delivery_charge=page.delivery_charge,
            seller_external_id=page.seller_id or (f"name:{page.seller_name}" if page.seller_name else None),
            seller_name=page.seller_name,
            condition="new",
            fulfilment=page.fulfilment,
            is_featured=True,
            offer_url=amazon_seller_offer_url(asin, page.seller_id),
            source_updated_at=datetime.now(UTC),
            details={"availability_text": page.availability_text, "delivery_known": page.delivery_charge is not None},
        )
        warnings = ["Featured offer only: other sellers are not visible from the public page."]
        offers = [offer] if (page.price is not None or page.seller_name or page.availability != UNKNOWN) else []
        return ProductSnapshot(
            identity=identity,
            title=page.title,
            brand=page.brand,
            image_url=page.image_url,
            url=identity.canonical_url,
            capabilities=self.capabilities(),
            headline_price=page.price,
            headline_mrp=page.mrp,
            availability=page.availability,
            attributes={"asin": asin},
            offers=offers,
            source_updated_at=None,
            warnings=warnings,
        )
