"""Myntra India provider: reads the public product page's embedded data. No login, no CAPTCHA bypass."""
from __future__ import annotations

from urllib.parse import SplitResult

from app.providers.base import (
    COVERAGE_ALL_OFFERS,
    COVERAGE_PRODUCT_PRICE_ONLY,
    InvalidProductUrlError,
    MarketplaceProvider,
    ProductIdentity,
    ProductSnapshot,
    ProviderCapabilities,
)
from app.providers.http import SafeHttpClient
from app.providers.myntra.models import MYNTRA_HOSTS, MYNTRA_SHORT_HOSTS, STYLE_ID_RE, myntra_product_url
from app.providers.myntra.parser import parse_myntra_page

PDP_CAPS = ProviderCapabilities(
    data_source="myntra_pdp",
    offer_coverage=COVERAGE_ALL_OFFERS,
    supports_multiple_sellers=True,
    supports_variants=True,
    coverage_note=(
        "Prices are read per size from the product page's embedded data, including every seller Myntra lists "
        "for that size. Each colour is a separate Myntra product. Delivery fees depend on your cart and are "
        "not included."
    ),
    freshness_note="Prices are read live from the public product page at check time.",
)
JSONLD_CAPS = ProviderCapabilities(
    data_source="myntra_jsonld",
    offer_coverage=COVERAGE_PRODUCT_PRICE_ONLY,
    supports_multiple_sellers=False,
    supports_variants=False,
    coverage_note="Only the product-level price from structured data was available; sizes were not tracked.",
    freshness_note="Prices are read live from the public product page at check time.",
)


def extract_style_id(parts: SplitResult) -> str | None:
    segments = [s for s in (parts.path or "").split("/") if s]
    # Typical: /<category>/<brand>/<slug>/<styleId>/buy  or  /<styleId>
    if segments and segments[-1].lower() == "buy":
        segments = segments[:-1]
    for seg in reversed(segments):
        if STYLE_ID_RE.match(seg):
            return seg
    return None


class MyntraProvider(MarketplaceProvider):
    code = "myntra"
    name = "Myntra"
    base_url = "https://www.myntra.com"

    def __init__(self, http: SafeHttpClient, *, min_spacing: float = 3.0):
        self._http = http
        self._spacing = min_spacing

    def hosts(self) -> set[str]:
        return set(MYNTRA_HOSTS)

    def canonical_url(self, external_id: str) -> str:
        return myntra_product_url(external_id)

    def short_link_hosts(self) -> set[str]:
        return set(MYNTRA_SHORT_HOSTS)

    def identify(self, url: SplitResult) -> ProductIdentity:
        style_id = extract_style_id(url)
        if not style_id:
            raise InvalidProductUrlError(
                "This Myntra link does not point to a product page (no product/style ID found). "
                "Open the product and copy its URL, e.g. https://www.myntra.com/.../12345678/buy"
            )
        return ProductIdentity(marketplace=self.code, external_id=style_id, canonical_url=myntra_product_url(style_id))

    def capabilities(self) -> ProviderCapabilities:
        return PDP_CAPS

    def fetch(self, identity: ProductIdentity) -> ProductSnapshot:
        resp = self._http.get(
            identity.canonical_url,
            allowed_hosts=MYNTRA_HOSTS,
            headers={"Accept": "text/html,application/xhtml+xml"},
            min_spacing=self._spacing,
        )
        parsed = parse_myntra_page(resp.text, identity.external_id)
        caps = PDP_CAPS if parsed.source == "myntra_pdp" else JSONLD_CAPS
        return ProductSnapshot(
            identity=identity,
            title=parsed.title,
            brand=parsed.brand,
            image_url=parsed.image_url,
            url=parsed.url or identity.canonical_url,
            capabilities=caps,
            color=parsed.color,
            headline_price=parsed.price,
            headline_mrp=parsed.mrp,
            availability=parsed.availability,
            attributes=parsed.attributes,
            offers=parsed.offers,
            variants=parsed.variants,
            source_updated_at=None,
            warnings=parsed.warnings,
        )
