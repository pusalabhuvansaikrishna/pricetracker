"""Pure parsers for Myntra product pages (embedded ``window.__myx`` data, JSON-LD fallback)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal

from app.models import IN_STOCK, OUT_OF_STOCK, UNKNOWN
from app.money import to_decimal
from app.providers.base import AccessBlockedError, OfferSnapshot, ParseError, ProductNotFoundError, VariantSnapshot
from app.providers.myntra.models import LD_JSON_RE, MYX_RE


@dataclass
class MyntraParsed:
    style_id: str
    title: str
    brand: str | None
    image_url: str | None
    url: str | None
    color: str | None
    price: Decimal | None
    mrp: Decimal | None
    availability: str
    variants: list[VariantSnapshot] = field(default_factory=list)
    offers: list[OfferSnapshot] = field(default_factory=list)
    attributes: dict = field(default_factory=dict)
    source: str = "myntra_pdp"  # myntra_pdp | myntra_jsonld
    warnings: list[str] = field(default_factory=list)


def _clean_url(u: str | None) -> str | None:
    if not u:
        return None
    if u.startswith("http://"):
        u = "https://" + u[len("http://"):]
    return u


def _image(pdp: dict) -> str | None:
    albums = (pdp.get("media") or {}).get("albums") or []
    albums = sorted(albums, key=lambda a: 0 if a.get("name") == "default" else 1)
    for album in albums:
        for img in album.get("images") or []:
            url = img.get("imageURL") or img.get("secureSrc") or img.get("src")
            if url:
                return _clean_url(url.replace("($height)", "1440").replace("($width)", "1080").replace("($qualityPercentage)", "90"))
    return None


def extract_myx(html: str) -> dict | None:
    m = MYX_RE.search(html)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise ParseError(f"Myntra embedded product data is not valid JSON: {exc.msg}") from exc


def extract_ld_product(html: str) -> dict | None:
    for block in LD_JSON_RE.findall(html):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict) and item.get("@type") == "Product":
                return item
    return None


def parse_pdp(pdp: dict, style_id: str) -> MyntraParsed:
    sid = str(pdp.get("id") or "")
    if sid and sid != style_id:
        raise ParseError(f"Myntra returned style {sid} while {style_id} was requested")
    title = (pdp.get("name") or "").strip()
    if not title:
        raise ParseError("Myntra product data has no product name")

    brand_obj = pdp.get("brand")
    brand = brand_obj.get("name") if isinstance(brand_obj, dict) else (brand_obj or None)
    if not brand:
        brand = (pdp.get("analytics") or {}).get("brand")
    price_obj = pdp.get("price") or {}
    mrp = to_decimal(price_obj.get("mrp") if price_obj.get("mrp") is not None else pdp.get("mrp"))
    price = to_decimal(price_obj.get("discounted"))
    if price is None:
        price = mrp  # no discount -> selling price equals MRP (both reported by the source)
    color = pdp.get("baseColour") or None

    seller_names = {
        str(s.get("sellerPartnerId")): (s.get("displayName") or s.get("sellerName"))
        for s in pdp.get("sellers") or []
        if s.get("sellerPartnerId") is not None
    }
    featured_by_sku: dict[str, str] = {}
    for entry in pdp.get("buyButtonSellerOrder") or []:
        sku, seller = str(entry.get("skuId")), str(entry.get("sellerPartnerId"))
        featured_by_sku.setdefault(sku, seller)

    variants: list[VariantSnapshot] = []
    offers: list[OfferSnapshot] = []
    for idx, size in enumerate(pdp.get("sizes") or []):
        sku = size.get("skuId")
        if sku is None:
            continue
        sku = str(sku)
        label = str(size.get("label") or sku)
        seller_rows = size.get("sizeSellerData") or []
        size_available = bool(size.get("available"))
        variant_offers: list[OfferSnapshot] = []
        for row in seller_rows:
            seller_id = str(row.get("sellerPartnerId")) if row.get("sellerPartnerId") is not None else None
            count = row.get("availableCount")
            if count is None:
                count = row.get("sellableInventoryCount")
            if isinstance(count, int):
                avail = IN_STOCK if count > 0 and size_available else OUT_OF_STOCK
            else:
                avail = IN_STOCK if size_available else OUT_OF_STOCK
            row_mrp = to_decimal(row.get("mrp")) or mrp
            row_price = to_decimal(row.get("discountedPrice"))
            if row_price is None:
                row_price = row_mrp
            variant_offers.append(
                OfferSnapshot(
                    offer_key=f"{sku}|{seller_id or 'unknown'}",
                    price=row_price,
                    availability=avail,
                    mrp=row_mrp,
                    delivery_charge=None,  # Myntra delivery fees depend on cart value / membership
                    seller_external_id=seller_id,
                    seller_name=seller_names.get(seller_id) if seller_id else None,
                    variant_key=sku,
                    condition="new",
                    fulfilment="myntra",
                    is_featured=featured_by_sku.get(sku) == seller_id,
                    offer_url=None,
                    details={
                        "available_count": count,
                        "supply_type": row.get("supplyType"),
                        "delivery_known": False,
                    },
                )
            )
        variant_available = any(o.availability == IN_STOCK for o in variant_offers) if variant_offers else size_available
        variants.append(
            VariantSnapshot(
                variant_key=sku,
                label=label,
                size=label,
                color=color,
                is_available=variant_available,
                sort_order=idx,
                attributes={"style_id": str(size.get("styleId") or style_id)},
            )
        )
        offers.extend(variant_offers)

    flags = pdp.get("flags") or {}
    if any(o.availability == IN_STOCK for o in offers):
        availability = IN_STOCK
    elif flags.get("outOfStock") is True or (variants and not any(v.is_available for v in variants)):
        availability = OUT_OF_STOCK
    else:
        availability = UNKNOWN

    analytics = pdp.get("analytics") or {}
    attributes = {
        "style_id": style_id,
        "article_type": analytics.get("articleType"),
        "gender": analytics.get("gender"),
        "category": analytics.get("masterCategory"),
        "sub_category": analytics.get("subCategory"),
        "other_colours": [
            {"style_id": str(c.get("styleId")), "label": c.get("label"), "url": f"https://www.myntra.com/{c.get('url')}"}
            for c in (pdp.get("colours") or [])
            if c.get("styleId") and str(c.get("styleId")) != style_id
        ][:20],
    }
    warnings: list[str] = []
    if not variants:
        warnings.append("Myntra did not provide size-level data for this product; only the product price is tracked.")
    landing = pdp.get("landingPageUrl")
    return MyntraParsed(
        style_id=style_id,
        title=title,
        brand=brand,
        image_url=_image(pdp),
        url=f"https://www.myntra.com/{landing.lstrip('/')}" if landing else None,
        color=color,
        price=price,
        mrp=mrp,
        availability=availability,
        variants=variants,
        offers=offers,
        attributes={k: v for k, v in attributes.items() if v},
        warnings=warnings,
    )


def parse_ld_product(ld: dict, style_id: str) -> MyntraParsed:
    sku = str(ld.get("sku") or ld.get("mpn") or "")
    if sku and sku != style_id:
        raise ParseError(f"Myntra JSON-LD describes style {sku}, expected {style_id}")
    title = (ld.get("name") or "").strip()
    if not title:
        raise ParseError("Myntra JSON-LD has no product name")
    offers = ld.get("offers") or {}
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    price = to_decimal(offers.get("price"))
    avail_raw = str(offers.get("availability") or "").lower()
    if "instock" in avail_raw:
        availability = IN_STOCK
    elif "outofstock" in avail_raw or "soldout" in avail_raw:
        availability = OUT_OF_STOCK
    else:
        availability = UNKNOWN
    brand = ld.get("brand")
    brand = brand.get("name") if isinstance(brand, dict) else brand
    image = ld.get("image")
    if isinstance(image, list):
        image = image[0] if image else None
    offer = OfferSnapshot(
        offer_key="product",
        price=price,
        availability=availability if price is not None or availability == OUT_OF_STOCK else UNKNOWN,
        condition="new",
        fulfilment="myntra",
        is_featured=True,
        details={"delivery_known": False},
    )
    return MyntraParsed(
        style_id=style_id,
        title=title,
        brand=brand or None,
        image_url=_clean_url(image),
        url=offers.get("url") or None,
        color=None,
        price=price,
        mrp=None,
        availability=offer.availability,
        offers=[offer] if price is not None or availability != UNKNOWN else [],
        attributes={"style_id": style_id},
        source="myntra_jsonld",
        warnings=[
            "Only the product-level price from structured data (JSON-LD) was available; "
            "size variants and MRP are not tracked for this check."
        ],
    )


def parse_myntra_page(html: str, style_id: str) -> MyntraParsed:
    myx = extract_myx(html)
    if myx is not None:
        pdp = myx.get("pdpData")
        if pdp:
            return parse_pdp(pdp, style_id)
        if "pdpData" in myx:
            raise ProductNotFoundError(f"Myntra has no product with style id {style_id}")
    ld = extract_ld_product(html)
    if ld:
        return parse_ld_product(ld, style_id)
    lowered = html[:50000].lower()
    if "captcha" in lowered and "pdpdata" not in lowered:
        raise AccessBlockedError("Myntra returned a verification page; the tracker does not bypass it.")
    raise ParseError("Could not find product data on the Myntra page (page format may have changed).")
