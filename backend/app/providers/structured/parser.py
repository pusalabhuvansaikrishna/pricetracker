"""Parse schema.org Product data (JSON-LD, with Open Graph product meta as a fallback).

Many stores publish this for search engines, which makes it a stable, public and legitimate source:
the same data Google Shopping reads. Only what the page states is used; nothing is inferred. Prices
are accepted only in INR, and a missing/zero price is "unknown", never 0.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from html import unescape

from app.providers.base import IN_STOCK, OUT_OF_STOCK, UNKNOWN

_LD_RE = re.compile(r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.S | re.I)
_META_RE = re.compile(r"<meta\s+[^>]*>", re.I)
_ATTR_RE = re.compile(r"""([a-zA-Z_:.-]+)\s*=\s*("([^"]*)"|'([^']*)')""")
_BLOCK_MARKERS = re.compile(r"are you a human|verify you are human|captcha-container|g-recaptcha|cf-challenge|"
                            r"access denied|robot check|pardon our interruption|unusual traffic", re.I)

AVAILABILITY = {
    "instock": IN_STOCK, "limitedavailability": IN_STOCK, "onlineonly": IN_STOCK, "instoreonly": UNKNOWN,
    "outofstock": OUT_OF_STOCK, "soldout": OUT_OF_STOCK, "discontinued": OUT_OF_STOCK,
    "preorder": UNKNOWN, "presale": UNKNOWN, "backorder": UNKNOWN, "madetoorder": UNKNOWN,
}
CONDITION = {"newcondition": "new", "usedcondition": "used", "refurbishedcondition": "refurbished",
             "damagedcondition": "damaged"}


@dataclass
class ParsedOffer:
    price: Decimal | None
    availability: str = UNKNOWN
    condition: str | None = None
    delivery_charge: Decimal | None = None
    seller_name: str | None = None
    sku: str | None = None
    variant_label: str | None = None
    size: str | None = None
    color: str | None = None
    url: str | None = None


@dataclass
class StructuredProduct:
    title: str
    brand: str | None = None
    image_url: str | None = None
    sku: str | None = None
    color: str | None = None
    url: str | None = None
    site_name: str | None = None
    list_price: Decimal | None = None
    offers: list[ParsedOffer] = field(default_factory=list)
    source: str = "jsonld"            # jsonld | opengraph
    warnings: list[str] = field(default_factory=list)

    @property
    def has_variants(self) -> bool:
        return len({o.variant_label for o in self.offers if o.variant_label}) > 1


def looks_blocked(html: str) -> bool:
    return bool(_BLOCK_MARKERS.search(html[:200_000]))


def _money(v) -> Decimal | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        d = Decimal(str(v))
    else:
        s = re.sub(r"[^\d.]", "", str(v).replace(",", ""))
        if not s or s.count(".") > 1:
            return None
        try:
            d = Decimal(s)
        except InvalidOperation:
            return None
    d = d.quantize(Decimal("0.01"))
    return d if d > 0 else None


def _text(v) -> str | None:
    if isinstance(v, dict):
        v = v.get("name") or v.get("@id")
    if isinstance(v, list):
        v = v[0] if v else None
    if v is None:
        return None
    s = unescape(str(v)).strip()
    return s or None


def _image(v) -> str | None:
    if isinstance(v, list):
        v = v[0] if v else None
    if isinstance(v, dict):
        v = v.get("url") or v.get("contentUrl")
    s = _text(v)
    return s if s and s.lower().startswith(("https://", "http://")) else None


def _types(node: dict) -> set[str]:
    t = node.get("@type")
    t = t if isinstance(t, list) else [t]
    return {str(x).rsplit("/", 1)[-1] for x in t if x}


def _enum(v, table: dict) -> str | None:
    s = _text(v)
    if not s:
        return None
    return table.get(s.rsplit("/", 1)[-1].lower())


def _walk(data):
    """Yield every dict node in a JSON-LD document (handles @graph and nesting)."""
    stack = [data]
    while stack:
        d = stack.pop()
        if isinstance(d, list):
            stack.extend(d)
        elif isinstance(d, dict):
            yield d
            for k in ("@graph", "mainEntity", "itemListElement"):
                if k in d:
                    stack.append(d[k])


def _json_blocks(html: str) -> list:
    out = []
    for raw in _LD_RE.findall(html):
        raw = raw.strip()
        if raw.startswith("<!--"):
            raw = raw.strip("<!->")
        try:
            out.append(json.loads(raw))
        except ValueError:
            try:  # some sites leave raw control characters inside strings
                out.append(json.loads(re.sub(r"[\x00-\x1f]", " ", raw)))
            except ValueError:
                continue
    return out


def _offers_of(node: dict) -> list[dict]:
    o = node.get("offers")
    if o is None:
        return []
    items = o if isinstance(o, list) else [o]
    flat: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        if "AggregateOffer" in _types(it) and isinstance(it.get("offers"), list):
            flat.extend(x for x in it["offers"] if isinstance(x, dict))
        else:
            flat.append(it)
    return flat


def _parse_offer(o: dict, *, variant: dict | None = None) -> tuple[ParsedOffer | None, str | None]:
    """Returns (offer, warning)."""
    spec = o.get("priceSpecification")
    spec = spec[0] if isinstance(spec, list) and spec else spec
    currency = _text(o.get("priceCurrency")) or (_text(spec.get("priceCurrency")) if isinstance(spec, dict) else None)
    price = _money(o.get("price"))
    if price is None and isinstance(spec, dict):
        price = _money(spec.get("price"))
    if price is None and "AggregateOffer" in _types(o):
        price = _money(o.get("lowPrice"))  # lowest offer the store states
    if currency and currency.upper() != "INR":
        return None, f"Skipped an offer priced in {currency} (only INR is supported)."
    delivery = None
    ship = o.get("shippingDetails")
    ship = ship[0] if isinstance(ship, list) and ship else ship
    if isinstance(ship, dict) and isinstance(ship.get("shippingRate"), dict):
        rate = ship["shippingRate"]
        if (_text(rate.get("currency")) or "INR").upper() == "INR" and rate.get("value") is not None:
            try:
                delivery = Decimal(str(rate["value"])).quantize(Decimal("0.01"))
            except InvalidOperation:
                delivery = None
            if delivery is not None and delivery < 0:
                delivery = None
    v = variant or {}
    size = _text(v.get("size"))
    color = _text(v.get("color"))
    label = " / ".join(x for x in (size, color) if x) or (_text(v.get("name")) if variant else None)
    return ParsedOffer(
        price=price,
        availability=_enum(o.get("availability"), AVAILABILITY) or UNKNOWN,
        condition=_enum(o.get("itemCondition"), CONDITION),
        delivery_charge=delivery,
        seller_name=_text(o.get("seller")),
        sku=_text(o.get("sku")) or _text(v.get("sku")),
        variant_label=label,
        size=size,
        color=color,
        url=_text(o.get("url")) or _text(v.get("url")),
    ), None


def _meta(html: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for tag in _META_RE.findall(html[:500_000]):
        attrs = {m.group(1).lower(): unescape(m.group(3) if m.group(3) is not None else m.group(4)) for m in _ATTR_RE.finditer(tag)}
        key = attrs.get("property") or attrs.get("name") or attrs.get("itemprop")
        if key and "content" in attrs and key.lower() not in out:
            out[key.lower()] = attrs["content"].strip()
    return out


def _pick_product(nodes: list[dict], page_url: str | None) -> dict | None:
    products = [n for n in nodes if _types(n) & {"Product", "ProductGroup", "IndividualProduct", "ProductModel"}]
    if not products:
        return None
    groups = [p for p in products if "ProductGroup" in _types(p)]
    if groups:
        return groups[0]
    with_offers = [p for p in products if p.get("offers")]
    if page_url and with_offers:
        path = page_url.split("?")[0].rstrip("/")
        for p in with_offers:
            u = (_text(p.get("url")) or _text(p.get("@id")) or "").split("?")[0].split("#")[0].rstrip("/")
            if u and (u == path or path.endswith(u)):
                return p
    return (with_offers or products)[0]


def parse_structured(html: str, page_url: str | None = None) -> StructuredProduct | None:
    """None when the page has no usable product data."""
    meta = _meta(html)
    nodes = [n for block in _json_blocks(html) for n in _walk(block)]
    node = _pick_product(nodes, page_url)
    site_name = meta.get("og:site_name")

    if node is not None:
        warnings: list[str] = []
        offers: list[ParsedOffer] = []
        variants = node.get("hasVariant") if "ProductGroup" in _types(node) else None
        if isinstance(variants, list) and variants:
            for v in variants:
                if not isinstance(v, dict):
                    continue
                for o in _offers_of(v):
                    po, w = _parse_offer(o, variant=v)
                    if w:
                        warnings.append(w)
                    if po:
                        offers.append(po)
        else:
            for o in _offers_of(node):
                po, w = _parse_offer(o)
                if w:
                    warnings.append(w)
                if po:
                    offers.append(po)
        title = _text(node.get("name")) or meta.get("og:title")
        if not title:
            return None
        return StructuredProduct(
            title=title[:1000], brand=_text(node.get("brand")), image_url=_image(node.get("image")) or meta.get("og:image"),
            sku=_text(node.get("sku")) or _text(node.get("productGroupID")), color=_text(node.get("color")),
            url=_text(node.get("url")), site_name=site_name, offers=offers, source="jsonld",
            warnings=sorted(set(warnings)),
        )

    # Open Graph / product meta fallback (used by some smaller shops)
    amount = meta.get("product:price:amount") or meta.get("og:price:amount")
    title = meta.get("og:title")
    if amount and title:
        currency = (meta.get("product:price:currency") or meta.get("og:price:currency") or "INR").upper()
        if currency != "INR":
            return StructuredProduct(title=title, site_name=site_name, source="opengraph",
                                     warnings=[f"The store's price is in {currency}; only INR is supported."])
        avail = (meta.get("product:availability") or meta.get("og:availability") or "").replace(" ", "").lower()
        return StructuredProduct(
            title=title[:1000], brand=meta.get("product:brand"), image_url=_image(meta.get("og:image")),
            url=meta.get("og:url"), site_name=site_name, source="opengraph",
            offers=[ParsedOffer(price=_money(amount), availability=AVAILABILITY.get(avail, UNKNOWN))],
        )
    return None
