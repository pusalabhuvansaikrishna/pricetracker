"""Pure parsing functions for Amazon data (Keepa JSON and the public product page).

No network access here so everything is unit-testable with fixtures.
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

from bs4 import BeautifulSoup

from app.models import IN_STOCK, OUT_OF_STOCK, UNKNOWN
from app.money import from_minor_units, to_decimal
from app.providers.amazon.models import (
    KEEPA_CONDITIONS,
    KEEPA_IDX_LIST_PRICE,
    KEEPA_IMAGE_BASE,
    keepa_minutes_to_datetime,
)
from app.providers.base import AccessBlockedError, OfferSnapshot, ParseError, ProductNotFoundError


def amazon_dp_url(asin: str) -> str:
    return f"https://www.amazon.in/dp/{asin}"


def amazon_seller_offer_url(asin: str, seller_id: str | None) -> str:
    if seller_id:
        return f"https://www.amazon.in/dp/{asin}?smid={seller_id}"
    return amazon_dp_url(asin)


# =================================================================== Keepa
class KeepaProductData:
    """Normalised subset of a Keepa product object."""

    def __init__(self, asin, title, brand, image_url, mrp, headline_price, source_updated_at, offers, attributes):
        self.asin: str = asin
        self.title: str = title
        self.brand: str | None = brand
        self.image_url: str | None = image_url
        self.mrp: Decimal | None = mrp
        self.headline_price: Decimal | None = headline_price
        self.source_updated_at: datetime | None = source_updated_at
        self.offers: list[OfferSnapshot] = offers
        self.attributes: dict = attributes

    @property
    def seller_ids(self) -> list[str]:
        return sorted({o.seller_external_id for o in self.offers if o.seller_external_id})


def _keepa_image(product: dict) -> str | None:
    images = product.get("images")
    if isinstance(images, list) and images:
        first = images[0] or {}
        name = first.get("l") or first.get("m")
        if name:
            return KEEPA_IMAGE_BASE + name
    csv = product.get("imagesCSV")
    if csv:
        name = csv.split(",")[0].strip()
        if name:
            return KEEPA_IMAGE_BASE + name
    return None


def _last_pair(csv: list[int] | None) -> tuple[int | None, int | None]:
    """offerCSV = [time, price, shipping, time, price, shipping, ...]."""
    if not csv or len(csv) < 3:
        return None, None
    return csv[-2], csv[-1]


def parse_keepa_offer(asin: str, offer: dict, buy_box_seller: str | None, buy_box_is_fba: bool | None) -> OfferSnapshot:
    price_raw, ship_raw = _last_pair(offer.get("offerCSV"))
    price = from_minor_units(price_raw) if price_raw is not None else None
    # Keepa shipping: 0 = free, -1 = not shippable/unspecified, -2 = unknown
    delivery: Decimal | None
    if ship_raw is None or ship_raw < 0:
        delivery = None
    else:
        delivery = from_minor_units(ship_raw)

    seller_id = offer.get("sellerId")
    condition = KEEPA_CONDITIONS.get(offer.get("condition") or 0, "unknown")
    is_fba = bool(offer.get("isFBA"))
    is_amazon = bool(offer.get("isAmazon"))
    fulfilment = "amazon_retail" if is_amazon else ("fba" if is_fba else "merchant")

    if offer.get("isShippable") is True:
        availability = IN_STOCK
    elif offer.get("isPreorder"):
        availability = UNKNOWN
    elif offer.get("isShippable") is False:
        availability = OUT_OF_STOCK
    else:
        availability = UNKNOWN

    is_featured = bool(
        buy_box_seller
        and seller_id == buy_box_seller
        and condition == "new"
        and (buy_box_is_fba is None or buy_box_is_fba == is_fba)
    )
    details = {
        "keepa_offer_id": offer.get("offerId"),
        "is_prime": bool(offer.get("isPrime")),
        "is_map": bool(offer.get("isMAP")),
        "is_preorder": bool(offer.get("isPreorder")),
        "is_warehouse_deal": bool(offer.get("isWarehouseDeal")),
        "delivery_known": delivery is not None,
        "condition_comment": offer.get("conditionComment"),
    }
    if offer.get("coupon"):
        details["coupon_raw"] = offer.get("coupon")
    stock = offer.get("stockCSV")
    if stock and len(stock) >= 2:
        details["stock"] = stock[-1]

    return OfferSnapshot(
        offer_key=f"{seller_id or 'unknown'}|{condition}|{'fba' if is_fba else 'fbm'}",
        price=price,
        availability=availability,
        delivery_charge=delivery,
        seller_external_id=seller_id,
        seller_name="Amazon" if is_amazon else None,
        condition=condition,
        fulfilment=fulfilment,
        is_featured=is_featured,
        offer_url=amazon_seller_offer_url(asin, seller_id),
        source_updated_at=keepa_minutes_to_datetime(offer.get("lastSeen")),
        details=details,
    )


def parse_keepa_product(payload: dict, asin: str) -> KeepaProductData:
    products = payload.get("products") or []
    product = next((p for p in products if p and p.get("asin", "").upper() == asin), None)
    if product is None:
        raise ProductNotFoundError(f"Keepa returned no product for ASIN {asin}")
    title = (product.get("title") or "").strip()
    if not title:
        # Keepa returns a shell object for ASINs it does not know on this domain.
        raise ProductNotFoundError(f"ASIN {asin} is not known to Keepa on amazon.in")

    stats = product.get("stats") or {}
    current = stats.get("current") or []
    mrp = None
    if len(current) > KEEPA_IDX_LIST_PRICE:
        mrp = from_minor_units(current[KEEPA_IDX_LIST_PRICE])
    buy_box_price = from_minor_units(stats.get("buyBoxPrice")) if stats.get("buyBoxPrice") is not None else None
    buy_box_seller = stats.get("buyBoxSellerId") or None
    buy_box_is_fba = stats.get("buyBoxIsFBA") if "buyBoxIsFBA" in stats else None

    raw_offers = product.get("offers") or []
    live_order = product.get("liveOffersOrder")
    if isinstance(live_order, list) and live_order:
        selected = [raw_offers[i] for i in live_order if isinstance(i, int) and 0 <= i < len(raw_offers)]
    else:
        selected = list(raw_offers)

    offers: list[OfferSnapshot] = []
    seen: set[str] = set()
    for raw in selected:
        if not raw:
            continue
        snap = parse_keepa_offer(asin, raw, buy_box_seller, buy_box_is_fba)
        if snap.offer_key in seen:  # keep the first (Keepa orders live offers by price)
            continue
        seen.add(snap.offer_key)
        if mrp is not None:
            snap.mrp = mrp
        offers.append(snap)

    attributes = {
        k: product.get(k)
        for k in ("manufacturer", "model", "productGroup", "partNumber", "color", "size")
        if product.get(k)
    }
    return KeepaProductData(
        asin=asin,
        title=title,
        brand=(product.get("brand") or None),
        image_url=_keepa_image(product),
        mrp=mrp,
        headline_price=buy_box_price,
        source_updated_at=keepa_minutes_to_datetime(product.get("lastUpdate")),
        offers=offers,
        attributes=attributes,
    )


# =================================================================== Public page (featured offer only)
CAPTCHA_MARKERS = (
    "validatecaptcha",
    "type the characters you see in this image",
    "enter the characters you see below",
    "api-services-support@amazon.com",
    "to discuss automated access to amazon data",
)


class AmazonPageData:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    title: str
    brand: str | None
    image_url: str | None
    price: Decimal | None
    mrp: Decimal | None
    availability: str
    availability_text: str | None
    seller_name: str | None
    seller_id: str | None
    fulfilment: str | None
    delivery_charge: Decimal | None


def _text(el) -> str:
    return " ".join(el.get_text(" ", strip=True).split()) if el else ""


def _first_price(soup, selectors) -> Decimal | None:
    for sel in selectors:
        for el in soup.select(sel):
            raw = el.get("value") if el.name == "input" else _text(el)
            price = to_decimal(raw)
            if price is not None and price > 0:
                return price
    return None


def _price_from_whole_fraction(soup, container_sel: str) -> Decimal | None:
    el = soup.select_one(container_sel)
    if not el:
        return None
    whole = el.select_one(".a-price-whole")
    if not whole:
        return None
    w = re.sub(r"[^\d]", "", whole.get_text())
    frac_el = el.select_one(".a-price-fraction")
    f = re.sub(r"[^\d]", "", frac_el.get_text()) if frac_el else ""
    return to_decimal(f"{w}.{f or '00'}") if w else None


def parse_amazon_page(html: str) -> AmazonPageData:
    lowered = html[:200000].lower()
    if any(m in lowered for m in CAPTCHA_MARKERS):
        raise AccessBlockedError(
            "Amazon returned a CAPTCHA / robot check. The tracker does not bypass it; "
            "configure KEEPA_API_KEY for reliable Amazon data."
        )
    soup = BeautifulSoup(html, "lxml")
    title = _text(soup.select_one("#productTitle"))
    title = title.replace("\u200b", "").strip()
    if not title:
        raise ParseError("Could not find the product title on the Amazon page (layout changed or page blocked).")

    byline = _text(soup.select_one("#bylineInfo"))
    brand = None
    if byline:
        m = re.match(r"(?:Visit the\s+)?(.+?)(?:\s+Store)?$", byline.replace("Brand:", "").strip())
        brand = m.group(1).strip() if m else byline

    img = soup.select_one("#landingImage")
    image_url = None
    if img:
        image_url = img.get("data-old-hires") or img.get("src")

    avail_text = _text(soup.select_one("#availability")) or None
    if avail_text:
        lt = avail_text.lower()
        if "currently unavailable" in lt or "out of stock" in lt:
            availability = OUT_OF_STOCK
        elif "in stock" in lt or "left in stock" in lt or "usually dispatched" in lt or "available" in lt:
            availability = IN_STOCK
        else:
            availability = UNKNOWN
    else:
        availability = UNKNOWN

    price = _first_price(soup, ['input[name="items[0.base][customerVisiblePrice][amount]"]'])
    if price is None:
        price = _price_from_whole_fraction(soup, "#corePriceDisplay_desktop_feature_div .priceToPay")
    if price is None:
        price = _first_price(
            soup,
            [
                "#corePriceDisplay_desktop_feature_div .priceToPay .a-offscreen",
                "#corePrice_feature_div .a-price:not(.a-text-price) .a-offscreen",
                "#apex_desktop .a-price:not(.a-text-price) .a-offscreen",
                "#priceblock_dealprice",
                "#priceblock_ourprice",
            ],
        )
    mrp = _first_price(
        soup,
        [
            "#corePriceDisplay_desktop_feature_div .basisPrice .a-offscreen",
            "#corePrice_feature_div .a-text-price[data-a-strike='true'] .a-offscreen",
            "#apex_desktop .a-text-price[data-a-strike='true'] .a-offscreen",
        ],
    )

    seller_name = _text(soup.select_one("#sellerProfileTriggerId")) or None
    if not seller_name:
        merchant = soup.select_one(
            "#merchantInfoFeature_feature_div .offer-display-feature-text-message, "
            "[offer-display-feature-name='desktop-merchant-info'] .offer-display-feature-text-message"
        )
        seller_name = _text(merchant) or None
    seller_input = soup.select_one("input#merchantID")
    seller_id = (seller_input.get("value") or None) if seller_input else None

    fulfiller = _text(
        soup.select_one(
            "#fulfillerInfoFeature_feature_div .offer-display-feature-text-message, "
            "[offer-display-feature-name='desktop-fulfiller-info'] .offer-display-feature-text-message"
        )
    )
    fulfilment = None
    if fulfiller:
        fulfilment = "fba" if fulfiller.lower().startswith("amazon") else "merchant"
        if seller_name and seller_name.lower().startswith("amazon") and fulfilment == "fba":
            fulfilment = "amazon_retail"

    delivery_charge: Decimal | None = None
    d = soup.select_one("#mir-layout-DELIVERY_BLOCK [data-csa-c-delivery-price], [data-csa-c-delivery-price]")
    if d is not None:
        raw = (d.get("data-csa-c-delivery-price") or "").strip()
        if raw.upper() == "FREE":
            delivery_charge = Decimal("0.00")
        elif raw:
            delivery_charge = to_decimal(raw)

    if price is None and availability == IN_STOCK:
        raise ParseError(
            "Amazon page reports the item in stock but no price could be located (layout changed)."
        )

    return AmazonPageData(
        title=title,
        brand=brand,
        image_url=image_url,
        price=price,
        mrp=mrp,
        availability=availability if price is not None or availability == OUT_OF_STOCK else UNKNOWN,
        availability_text=avail_text,
        seller_name=seller_name,
        seller_id=seller_id,
        fulfilment=fulfilment,
        delivery_charge=delivery_charge,
    )
