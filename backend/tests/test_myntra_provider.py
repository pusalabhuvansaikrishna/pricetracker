import json
import re
from decimal import Decimal

import httpx
import pytest

from app.models import IN_STOCK, OUT_OF_STOCK
from app.providers.base import COVERAGE_PRODUCT_PRICE_ONLY, ParseError, ProductNotFoundError
from app.providers.http import SafeHttpClient
from app.providers.myntra import MyntraProvider
from app.providers.myntra.parser import parse_myntra_page
from tests.conftest import fixture_text

STYLE = "1700944"


def page_with(pdp_mutator):
    html = fixture_text("myntra_pdp.html")
    m = re.search(r"window\.__myx = (\{.*\})</script>", html, re.S)
    data = json.loads(m.group(1))
    pdp_mutator(data["pdpData"])
    return html[: m.start(1)] + json.dumps(data) + html[m.end(1):]


def test_real_fixture_product_info():
    p = parse_myntra_page(fixture_text("myntra_pdp.html"), STYLE)
    assert p.title.startswith("HRX by Hrithik Roshan Men Yellow")
    assert p.brand == "HRX by Hrithik Roshan"
    assert p.color == "Yellow"
    assert p.price == Decimal("259.00") and p.mrp == Decimal("699.00")
    assert p.availability == IN_STOCK
    assert p.image_url.startswith("https://")
    assert p.attributes["article_type"] == "Tshirts"


def test_real_fixture_size_variants_and_per_seller_prices():
    p = parse_myntra_page(fixture_text("myntra_pdp.html"), STYLE)
    assert [v.label for v in p.variants] == ["S", "M", "L", "XL", "XXL"]
    m_offers = [o for o in p.offers if o.variant_key == "12682516"]  # size M
    prices = sorted(o.price for o in m_offers)
    assert prices == [Decimal("259.00"), Decimal("299.00"), Decimal("363.00")]
    assert all(o.variant_key for o in p.offers)  # every price belongs to one size
    featured = [o for o in m_offers if o.is_featured]
    assert len(featured) == 1 and featured[0].price == Decimal("259.00")
    assert featured[0].seller_name == "AMRIT IMPEX PRIVATE LIMITED"
    assert all(o.delivery_charge is None for o in p.offers)  # delivery not reported -> unknown


def test_variant_out_of_stock_is_tracked_independently():
    def mutate(pdp):
        for s in pdp["sizes"]:
            if s["label"] == "XL":
                s["available"] = False
                for row in s["sizeSellerData"]:
                    row["availableCount"] = 0
    p = parse_myntra_page(page_with(mutate), STYLE)
    xl = next(v for v in p.variants if v.label == "XL")
    assert xl.is_available is False
    assert all(o.availability == OUT_OF_STOCK for o in p.offers if o.variant_key == xl.variant_key)
    assert next(v for v in p.variants if v.label == "S").is_available is True
    assert p.availability == IN_STOCK


def test_size_without_seller_data_has_no_fake_offer():
    def mutate(pdp):
        pdp["sizes"][0]["sizeSellerData"] = []
        pdp["sizes"][0]["available"] = False
    p = parse_myntra_page(page_with(mutate), STYLE)
    sku = p.variants[0].variant_key
    assert [o for o in p.offers if o.variant_key == sku] == []
    assert p.variants[0].is_available is False


def test_all_sizes_out_of_stock():
    def mutate(pdp):
        pdp["flags"]["outOfStock"] = True
        for s in pdp["sizes"]:
            s["available"] = False
            s["sizeSellerData"] = []
    p = parse_myntra_page(page_with(mutate), STYLE)
    assert p.availability == OUT_OF_STOCK
    assert p.offers == []


def test_missing_product_is_not_found():
    html = '<script>window.__myx = {"pdpData": null, "pageName": "Pdp"}</script>'
    with pytest.raises(ProductNotFoundError):
        parse_myntra_page(html, STYLE)


def test_style_mismatch_is_rejected():
    with pytest.raises(ParseError):
        parse_myntra_page(fixture_text("myntra_pdp.html"), "999999")


def test_jsonld_fallback_is_product_level_only():
    html = fixture_text("myntra_pdp.html")
    html = re.sub(r"<script>window\.__myx.*?</script>", "", html, flags=re.S)
    p = parse_myntra_page(html, STYLE)
    assert p.source == "myntra_jsonld"
    assert p.price == Decimal("259.00")
    assert p.variants == [] and len(p.offers) == 1 and p.offers[0].variant_key is None
    assert p.warnings


def test_unrecognised_page_is_parse_error():
    with pytest.raises(ParseError):
        parse_myntra_page("<html><body>hello</body></html>", STYLE)


def test_provider_fetch_with_mock_transport():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, text=fixture_text("myntra_pdp.html"))

    http = SafeHttpClient(user_agent="t", transport=httpx.MockTransport(handler), sleep=lambda s: None)
    p = MyntraProvider(http, min_spacing=0.5)
    snap = p.fetch(p.identity_for(STYLE))
    assert seen == ["https://www.myntra.com/1700944"]
    assert snap.capabilities.supports_variants and len(snap.variants) == 5
    assert snap.url.startswith("https://www.myntra.com/tshirts/")


def test_provider_reports_jsonld_coverage():
    html = re.sub(r"<script>window\.__myx.*?</script>", "", fixture_text("myntra_pdp.html"), flags=re.S)
    http = SafeHttpClient(user_agent="t", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=html)),
                          sleep=lambda s: None)
    snap = MyntraProvider(http).fetch(MyntraProvider(http).identity_for(STYLE))
    assert snap.capabilities.offer_coverage == COVERAGE_PRODUCT_PRICE_ONLY
