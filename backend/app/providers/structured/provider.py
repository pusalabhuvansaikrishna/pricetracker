"""Providers built on public schema.org product data.

- FlipkartProvider / DecathlonProvider: dedicated hosts and product-id URLs (dedupe by product id).
- GenericStoreProvider: "Other store" — any public shop page that publishes Product data. Because the
  server fetches a user-supplied address, the host is resolved first and refused unless every address
  is a public internet address (no localhost, private networks, link-local, cloud metadata, ...), and
  redirects may only stay on the same site.

None of these log in, solve CAPTCHAs or use private app APIs. A store that refuses automated requests
(HTTP 403 / bot challenge) is reported as blocked and is not retried around.
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit, urlunsplit

from app.providers.base import (
    COVERAGE_FEATURED_ONLY,
    COVERAGE_PRODUCT_PRICE_ONLY,
    IN_STOCK,
    OUT_OF_STOCK,
    UNKNOWN,
    AccessBlockedError,
    InvalidProductUrlError,
    MarketplaceProvider,
    OfferSnapshot,
    ParseError,
    ProductIdentity,
    ProductSnapshot,
    ProviderCapabilities,
    UnsupportedMarketplaceError,
    VariantSnapshot,
)
from app.providers.http import SafeHttpClient
from app.providers.structured.parser import StructuredProduct, looks_blocked, parse_structured

FRESHNESS = "Prices are read live from the store's public product page at check time."


class StructuredStoreProvider(MarketplaceProvider):
    """Shared fetch + snapshot building. Subclasses define hosts, identity and capabilities."""

    min_spacing: float = 5.0
    data_source = "jsonld"

    def __init__(self, http: SafeHttpClient, *, min_spacing: float | None = None):
        self._http = http
        if min_spacing is not None:
            self.min_spacing = min_spacing

    def allowed_hosts(self, identity: ProductIdentity) -> set[str]:
        return self.hosts()

    def caps_for(self, parsed: StructuredProduct) -> ProviderCapabilities:
        return self.capabilities()

    def fetch(self, identity: ProductIdentity) -> ProductSnapshot:
        try:
            resp = self._http.get(
                identity.canonical_url,
                allowed_hosts=self.allowed_hosts(identity),
                headers={"Accept": "text/html,application/xhtml+xml"},
                min_spacing=self.min_spacing,
            )
        except AccessBlockedError as exc:
            raise AccessBlockedError(
                f"{self.display_name(identity)} refused the request ({exc.message}). This store blocks automated "
                "price checks, so it can't be tracked without bypassing its protection, which this app does not do."
            ) from exc
        html = resp.text
        parsed = parse_structured(html, str(resp.url))
        if parsed is None:
            if looks_blocked(html):
                raise AccessBlockedError(
                    f"{self.display_name(identity)} showed a bot check instead of the product. "
                    "It can't be tracked without bypassing that, which this app does not do.")
            raise ParseError(
                f"{self.display_name(identity)} did not publish product price data on this page "
                "(no schema.org Product information found).")
        return self.snapshot(identity, parsed, str(resp.url))

    def display_name(self, identity: ProductIdentity) -> str:
        return self.name

    def snapshot(self, identity: ProductIdentity, parsed: StructuredProduct, final_url: str) -> ProductSnapshot:
        caps = self.caps_for(parsed)
        offers: list[OfferSnapshot] = []
        variants: list[VariantSnapshot] = []
        if parsed.has_variants:
            seen: dict[str, VariantSnapshot] = {}
            for i, o in enumerate(parsed.offers):
                key = (o.sku or o.variant_label or str(i))[:120]
                if key not in seen:
                    seen[key] = VariantSnapshot(key, (o.variant_label or key)[:255], size=o.size, color=o.color,
                                                is_available=o.availability == IN_STOCK if o.availability != UNKNOWN else None,
                                                sort_order=len(seen))
                offers.append(self._offer(o, f"{key}|{i}", variant_key=key))
            variants = list(seen.values())
        else:
            for i, o in enumerate(parsed.offers[:20]):
                offers.append(self._offer(o, f"listed|{i}", featured=i == 0))
        eligible = [o for o in offers if o.is_eligible]
        cheapest = min(eligible, key=lambda o: o.effective_price) if eligible else None
        if any(o.availability == IN_STOCK for o in offers):
            availability = IN_STOCK
        elif offers and all(o.availability == OUT_OF_STOCK for o in offers):
            availability = OUT_OF_STOCK
        else:
            availability = UNKNOWN
        attributes = {"site_name": parsed.site_name or self.display_name(identity), "data_format": parsed.source}
        return ProductSnapshot(
            identity=identity, title=parsed.title, brand=parsed.brand, image_url=parsed.image_url,
            url=final_url.split("#")[0], capabilities=caps, color=parsed.color,
            headline_price=cheapest.price if cheapest else (offers[0].price if offers else None),
            headline_mrp=parsed.list_price, availability=availability, attributes=attributes,
            offers=offers, variants=variants, warnings=list(parsed.warnings),
        )

    def _offer(self, o, key: str, *, variant_key: str | None = None, featured: bool = False) -> OfferSnapshot:
        return OfferSnapshot(
            offer_key=key[:255], price=o.price, availability=o.availability, delivery_charge=o.delivery_charge,
            seller_external_id=(o.seller_name or None) and re.sub(r"\W+", "-", o.seller_name.lower())[:120],
            seller_name=o.seller_name, variant_key=variant_key, condition=o.condition or "new",
            is_featured=featured, offer_url=o.url,
        )


# ------------------------------------------------------------------ Flipkart
_FK_ITM = re.compile(r"^itm[0-9a-z]{10,20}$", re.I)
_FK_PID = re.compile(r"^[A-Z0-9]{12,20}$")


class FlipkartProvider(StructuredStoreProvider):
    code = "flipkart"
    name = "Flipkart"
    base_url = "https://www.flipkart.com"
    min_spacing = 10.0

    def hosts(self) -> set[str]:
        return {"www.flipkart.com", "flipkart.com", "dl.flipkart.com"}

    def short_link_hosts(self) -> set[str]:
        return {"fkrt.it", "fkrt.cc", "fkrt.co"}

    def canonical_url(self, external_id: str) -> str:
        itm, _, pid = external_id.partition(":")
        return f"https://www.flipkart.com/product/p/{itm}" + (f"?pid={pid}" if pid else "")

    def allowed_hosts(self, identity: ProductIdentity) -> set[str]:
        return {"www.flipkart.com", "flipkart.com"}

    def identify(self, url: SplitResult) -> ProductIdentity:
        segs = [s for s in url.path.split("/") if s]
        itm = next((s for s in segs if _FK_ITM.match(s)), None)
        if itm is None:
            raise InvalidProductUrlError(
                "This Flipkart link does not point to a product page. Open the product and copy its URL "
                "(it contains /p/itm…).")
        pid = dict(parse_qsl(url.query)).get("pid", "")
        ext = itm.lower() + (f":{pid.upper()}" if _FK_PID.match(pid.upper() or "-") else "")
        return ProductIdentity(self.code, ext, self.canonical_url(ext))

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            data_source="flipkart_jsonld", offer_coverage=COVERAGE_FEATURED_ONLY,
            supports_multiple_sellers=False, supports_variants=False,
            coverage_note=("Price, stock and delivery fee of the seller Flipkart shows by default, read from the "
                           "page's public product data. Other sellers' offers, bank offers and coupons are not included. "
                           "Each colour/storage option is a separate Flipkart product."),
            freshness_note=FRESHNESS,
        )


# ------------------------------------------------------------------ Decathlon
_DEC_ID = re.compile(r"^\d{5,12}$")


class DecathlonProvider(StructuredStoreProvider):
    code = "decathlon_in"
    name = "Decathlon"
    base_url = "https://www.decathlon.in"

    def hosts(self) -> set[str]:
        return {"www.decathlon.in", "decathlon.in"}

    def canonical_url(self, external_id: str) -> str:
        return f"https://www.decathlon.in/p/{external_id}"

    def identify(self, url: SplitResult) -> ProductIdentity:
        segs = [s for s in url.path.split("/") if s]
        if len(segs) >= 2 and segs[0] == "p" and _DEC_ID.match(segs[1]):
            return ProductIdentity(self.code, segs[1], self.canonical_url(segs[1]))
        raise InvalidProductUrlError("This Decathlon link is not a product page (expected decathlon.in/p/<id>/…).")

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            data_source="decathlon_jsonld", offer_coverage=COVERAGE_PRODUCT_PRICE_ONLY,
            supports_multiple_sellers=False, supports_variants=True,
            coverage_note="Decathlon's own price and stock from the page's public product data.",
            freshness_note=FRESHNESS,
        )


# ------------------------------------------------------------------ any other store
QUICK_COMMERCE = {
    "blinkit.com": "Blinkit", "zeptonow.com": "Zepto", "zepto.com": "Zepto", "swiggy.com": "Swiggy Instamart",
    "bigbasket.com": "BigBasket", "dunzo.com": "Dunzo",
}
_TRACKING_PARAMS = re.compile(r"^(utm_.*|gclid|fbclid|msclkid|ref|ref_|srsltid|_ga|mc_cid|mc_eid|affid|affExtParam\d*)$", re.I)


def _registrable(host: str) -> str:
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "net", "org", "gov", "ac") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def assert_public_host(host: str) -> None:
    """Refuse hosts that resolve to non-public addresses (SSRF protection)."""
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise InvalidProductUrlError(f"Could not find the website {host}.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise InvalidProductUrlError(f"{host} is not a public website address and can't be tracked.")


def normalise_url(url: SplitResult) -> str:
    query = urlencode([(k, v) for k, v in parse_qsl(url.query, keep_blank_values=False) if not _TRACKING_PARAMS.match(k)])
    path = url.path or "/"
    return urlunsplit(("https", url.hostname or "", path, query, ""))


class GenericStoreProvider(StructuredStoreProvider):
    """Fallback for any public online store that publishes schema.org Product data."""

    code = "web"
    name = "Other store"
    base_url = "https://"
    min_spacing = 5.0

    def __init__(self, http: SafeHttpClient, *, excluded_hosts: set[str] | None = None, resolve_dns: bool = True,
                 min_spacing: float | None = None):
        super().__init__(http, min_spacing=min_spacing)
        self._excluded = excluded_hosts or set()
        self._resolve_dns = resolve_dns

    def hosts(self) -> set[str]:
        return set()  # matched only as the registry's fallback

    def accepts(self, host: str) -> bool:
        return host not in self._excluded

    def canonical_url(self, external_id: str) -> str:
        raise InvalidProductUrlError("Other-store products are fetched from their saved page URL.")

    def identity_for(self, external_id: str, url: str | None = None) -> ProductIdentity:
        if not url:
            raise InvalidProductUrlError("Missing product URL for an other-store product.")
        return ProductIdentity(self.code, external_id, url)

    def identify(self, url: SplitResult) -> ProductIdentity:
        host = url.hostname or ""
        reg = _registrable(host)
        if reg in QUICK_COMMERCE:
            raise UnsupportedMarketplaceError(
                f"{QUICK_COMMERCE[reg]} can't be tracked: quick-commerce prices and stock depend on your delivery "
                "location and are only shown inside their app or a logged-in browser session.")
        if self._resolve_dns:
            assert_public_host(host)
        canonical = normalise_url(url)
        ext = "u" + hashlib.sha256(canonical.encode()).hexdigest()[:40]
        return ProductIdentity(self.code, ext, canonical)

    def allowed_hosts(self, identity: ProductIdentity) -> set[str]:
        host = urlsplit(identity.canonical_url).hostname or ""
        bare = host[4:] if host.startswith("www.") else host
        return {host, bare, f"www.{bare}"}

    def fetch(self, identity: ProductIdentity) -> ProductSnapshot:
        if self._resolve_dns:
            assert_public_host(urlsplit(identity.canonical_url).hostname or "")  # re-check: DNS can change
        return super().fetch(identity)

    def display_name(self, identity: ProductIdentity) -> str:
        host = urlsplit(identity.canonical_url).hostname or "This store"
        return host[4:] if host.startswith("www.") else host

    def caps_for(self, parsed: StructuredProduct) -> ProviderCapabilities:
        return ProviderCapabilities(
            data_source=f"web_{parsed.source}", offer_coverage=COVERAGE_PRODUCT_PRICE_ONLY,
            supports_multiple_sellers=False, supports_variants=parsed.has_variants,
            coverage_note=("Read from the store's public product data (schema.org), i.e. the price the store "
                           "publishes for this page" + (", per size/variant" if parsed.has_variants else "")
                           + ". Coupons, bank offers and cart-level discounts are not included."),
            freshness_note=FRESHNESS,
        )

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            data_source="web_jsonld", offer_coverage=COVERAGE_PRODUCT_PRICE_ONLY, supports_multiple_sellers=False,
            supports_variants=True,
            coverage_note=("Any online store that publishes standard product data (schema.org) on its product pages. "
                           "Stores that block automated requests, and quick-commerce apps, can't be tracked."),
            freshness_note=FRESHNESS,
        )
