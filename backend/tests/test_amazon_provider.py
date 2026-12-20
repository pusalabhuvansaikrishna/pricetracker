import json
from decimal import Decimal

import httpx
import pytest

from app.models import IN_STOCK, OUT_OF_STOCK, UNKNOWN
from app.providers.amazon import AmazonIndiaProvider
from app.providers.amazon.models import keepa_minutes_to_datetime
from app.providers.amazon.parser import parse_amazon_page, parse_keepa_product
from app.providers.base import (
    COVERAGE_ALL_OFFERS,
    COVERAGE_FEATURED_ONLY,
    AccessBlockedError,
    ParseError,
    ProductNotFoundError,
    ProviderConfigurationError,
    RateLimitedError,
)
from app.providers.http import SafeHttpClient
from tests.conftest import fixture_text


def keepa_payload():
    return json.loads(fixture_text("keepa_product_multi_seller.json"))


def test_keepa_time_conversion():
    assert keepa_minutes_to_datetime(0) is None
    assert keepa_minutes_to_datetime(21564000 * 0 + 1).year == 2011


def test_keepa_multi_seller_parsing():
    data = parse_keepa_product(keepa_payload(), "B0TESTASIN")
    assert data.title == "Acme Wireless Earbuds Pro (Black)"
    assert data.brand == "Acme"
    assert data.image_url == "https://m.media-amazon.com/images/I/71abcDEF12L.jpg"
    assert data.mrp == Decimal("2999.00")
    assert data.headline_price == Decimal("1999.00")
    assert len(data.offers) == 5
    by_seller = {o.seller_external_id: o for o in data.offers}

    cheap = by_seller["A1SELLERCHEAP"]
    assert cheap.price == Decimal("1999.00")  # latest pair in offerCSV, not the older 2099
    assert cheap.delivery_charge == Decimal("0.00")
    assert cheap.effective_price == Decimal("1999.00")
    assert cheap.is_featured and cheap.fulfilment == "fba" and cheap.is_eligible

    ship = by_seller["A2SELLERSHIP"]
    assert ship.price == Decimal("1950.00")
    assert ship.delivery_charge == Decimal("99.00")
    assert ship.effective_price == Decimal("2049.00")  # cheaper item price, but dearer once delivered
    assert not ship.is_featured and ship.fulfilment == "merchant"

    amazon = by_seller["AT1AMAZONRETAIL"]
    assert amazon.seller_name == "Amazon" and amazon.fulfilment == "amazon_retail"

    used = by_seller["A3USEDSELLER"]
    assert used.condition == "used_good"
    assert used.delivery_charge is None  # -1 = unspecified, never treated as free
    assert not used.is_eligible  # used offers are excluded from eligible statistics

    oos = by_seller["A4OOSSELLER"]
    assert oos.availability == OUT_OF_STOCK and not oos.is_eligible
    assert oos.delivery_charge is None


def test_keepa_live_offers_order_filters_stale_offers():
    payload = keepa_payload()
    payload["products"][0]["liveOffersOrder"] = [1, 0]
    data = parse_keepa_product(payload, "B0TESTASIN")
    assert [o.seller_external_id for o in data.offers] == ["A2SELLERSHIP", "A1SELLERCHEAP"]


def test_keepa_unknown_asin_is_not_found():
    payload = {"products": [{"asin": "B0TESTASIN", "title": None, "offers": None}]}
    with pytest.raises(ProductNotFoundError):
        parse_keepa_product(payload, "B0TESTASIN")
    with pytest.raises(ProductNotFoundError):
        parse_keepa_product({"products": []}, "B0TESTASIN")


def _keepa_transport(product_status=200, product_body=None):
    calls = []

    def handler(request: httpx.Request):
        calls.append(request)
        assert request.url.params["domain"] == "10"
        if request.url.path == "/product":
            return httpx.Response(product_status, json=product_body if product_body is not None else keepa_payload())
        if request.url.path == "/seller":
            return httpx.Response(200, json=json.loads(fixture_text("keepa_sellers.json")))
        return httpx.Response(404)

    return httpx.MockTransport(handler), calls


def test_keepa_provider_end_to_end_with_seller_names():
    transport, calls = _keepa_transport()
    http = SafeHttpClient(user_agent="t", transport=transport, sleep=lambda s: None)
    p = AmazonIndiaProvider(http, data_source="auto", keepa_api_key="secret-key")
    assert p.capabilities().offer_coverage == COVERAGE_ALL_OFFERS
    snap = p.fetch(p.identity_for("B0TESTASIN"))
    names = {o.seller_external_id: o.seller_name for o in snap.offers}
    assert names["A1SELLERCHEAP"] == "Cheap Electronics Hub"
    assert names["A4OOSSELLER"] is None  # unknown name stays unknown (not invented)
    assert any("seller names" in w for w in snap.warnings)
    assert snap.availability == IN_STOCK
    product_call = calls[0]
    assert product_call.url.params["offers"] == "20"
    assert product_call.url.params["only-live-offers"] == "1"
    # seller names are cached: a second fetch does not call /seller again
    p.fetch(p.identity_for("B0TESTASIN"))
    assert sum(1 for c in calls if c.url.path == "/seller") == 1


def test_keepa_token_exhaustion_is_rate_limited_with_retry_after():
    transport, _ = _keepa_transport(429, {"tokensLeft": -5, "refillIn": 30000})
    http = SafeHttpClient(user_agent="t", transport=transport, sleep=lambda s: None)
    p = AmazonIndiaProvider(http, data_source="keepa", keepa_api_key="k")
    with pytest.raises(RateLimitedError) as e:
        p.fetch(p.identity_for("B0TESTASIN"))
    assert e.value.retry_after == 30
    assert "k" not in e.value.message.split()  # key never echoed


def test_keepa_bad_key_is_configuration_error():
    transport, _ = _keepa_transport(401, {"error": {"type": "invalidKey"}})
    http = SafeHttpClient(user_agent="t", transport=transport, sleep=lambda s: None)
    p = AmazonIndiaProvider(http, data_source="keepa", keepa_api_key="k")
    with pytest.raises(ProviderConfigurationError):
        p.fetch(p.identity_for("B0TESTASIN"))


def test_keepa_source_requires_key():
    with pytest.raises(ProviderConfigurationError):
        AmazonIndiaProvider(None, data_source="keepa", keepa_api_key=None)


# ---------------------------------------------------------------- public page (featured offer only)
def test_page_parser_in_stock_fixture():
    page = parse_amazon_page(fixture_text("amazon_page_in_stock.html"))
    assert page.title.startswith("Samsung Original Type C to C Cable")
    assert page.brand == "Samsung"
    assert page.price == Decimal("320.00")
    assert page.mrp == Decimal("599.00")
    assert page.availability == IN_STOCK
    assert page.seller_name == "SINGH MOBILE Point"
    assert page.seller_id == "A34C8FH6SVYYBP"
    assert page.fulfilment == "fba"
    assert page.delivery_charge == Decimal("0.00")
    assert page.image_url.startswith("https://m.media-amazon.com/images/I/")


def test_page_parser_unavailable_fixture():
    page = parse_amazon_page(fixture_text("amazon_page_unavailable.html"))
    assert page.availability == OUT_OF_STOCK
    assert page.price is None  # never zero


@pytest.mark.parametrize("marker", ["/errors/validateCaptcha", "Type the characters you see in this image"])
def test_page_captcha_is_reported_not_bypassed(marker):
    with pytest.raises(AccessBlockedError):
        parse_amazon_page(f"<html><body><form action='{marker}'>{marker}</form></body></html>")


def test_page_in_stock_without_price_is_parse_error():
    html = '<html><span id="productTitle">Thing</span><div id="availability">In stock</div></html>'
    with pytest.raises(ParseError):
        parse_amazon_page(html)


def test_page_missing_seller_info_is_tolerated():
    html = ('<html><span id="productTitle">Thing</span><div id="availability">In stock</div>'
            '<input name="items[0.base][customerVisiblePrice][amount]" value="499.0"></html>')
    page = parse_amazon_page(html)
    assert page.price == Decimal("499.00")
    assert page.seller_name is None and page.delivery_charge is None and page.fulfilment is None


def test_page_provider_is_featured_only():
    def handler(request):
        return httpx.Response(200, text=fixture_text("amazon_page_in_stock.html"))

    http = SafeHttpClient(user_agent="t", transport=httpx.MockTransport(handler), sleep=lambda s: None)
    p = AmazonIndiaProvider(http, data_source="auto", keepa_api_key=None, page_min_spacing=1)
    assert p.capabilities().offer_coverage == COVERAGE_FEATURED_ONLY
    snap = p.fetch(p.identity_for("B008FWZ5MS"))
    assert len(snap.offers) == 1 and snap.offers[0].is_featured
    assert snap.offers[0].seller_name == "SINGH MOBILE Point"
    assert any("Featured offer only" in w for w in snap.warnings)


def test_page_provider_503_is_blocked():
    http = SafeHttpClient(user_agent="t", transport=httpx.MockTransport(lambda r: httpx.Response(503)),
                          sleep=lambda s: None, max_retries=0)
    p = AmazonIndiaProvider(http, data_source="page", page_min_spacing=1)
    with pytest.raises(AccessBlockedError):
        p.fetch(p.identity_for("B008FWZ5MS"))


def test_http_retries_transient_errors_then_succeeds():
    attempts = {"n": 0}

    def handler(request):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, text="ok")

    http = SafeHttpClient(user_agent="t", transport=httpx.MockTransport(handler), sleep=lambda s: None, max_retries=2)
    assert http.get("https://www.amazon.in/dp/X", allowed_hosts={"www.amazon.in"}).text == "ok"
    assert attempts["n"] == 3


def test_http_refuses_redirect_to_other_host():
    def handler(request):
        return httpx.Response(302, headers={"location": "https://169.254.169.254/latest"})

    http = SafeHttpClient(user_agent="t", transport=httpx.MockTransport(handler), sleep=lambda s: None)
    with pytest.raises(AccessBlockedError):
        http.get("https://www.amazon.in/dp/X", allowed_hosts={"www.amazon.in"})


def test_unknown_availability_without_price():
    html = '<html><span id="productTitle">Thing</span></html>'
    page = parse_amazon_page(html)
    assert page.availability == UNKNOWN and page.price is None
