"""Flipkart, Decathlon and generic "Other store" providers (schema.org product data)."""
import socket
from decimal import Decimal
from urllib.parse import urlsplit

import httpx
import pytest

from app.providers.base import IN_STOCK, OUT_OF_STOCK, AccessBlockedError, InvalidProductUrlError, ParseError, \
    UnsupportedMarketplaceError
from app.providers.http import SafeHttpClient
from app.providers.registry import ProviderRegistry
from app.providers.structured import DecathlonProvider, FlipkartProvider, GenericStoreProvider
from app.providers.structured import provider as structured_provider
from app.providers.structured.parser import parse_structured
from tests.conftest import fixture_text

PRODUCT_GROUP = """<script type="application/ld+json">{"@context":"https://schema.org","@type":"ProductGroup",
 "name":"Linen Shirt","brand":{"@type":"Brand","name":"Acme"},"productGroupID":"LS1","image":"https://cdn.example.in/ls.jpg",
 "hasVariant":[
  {"@type":"Product","sku":"LS1-S","size":"S","offers":{"@type":"Offer","price":"1,499.00","priceCurrency":"INR","availability":"https://schema.org/InStock"}},
  {"@type":"Product","sku":"LS1-M","size":"M","offers":{"@type":"Offer","price":"1499","priceCurrency":"INR","availability":"https://schema.org/OutOfStock"}},
  {"@type":"Product","sku":"LS1-L","size":"L","offers":{"@type":"Offer","price":1399,"priceCurrency":"INR","availability":"InStock"}}
 ]}</script><meta property="og:site_name" content="Acme Store">"""

GRAPH_AGGREGATE = """<script type="application/ld+json">{"@context":"https://schema.org","@graph":[
 {"@type":"WebPage","name":"x"},
 {"@type":"Product","name":"Kettle","offers":{"@type":"AggregateOffer","lowPrice":"899","highPrice":"999","priceCurrency":"INR",
   "availability":"https://schema.org/InStock"}}]}</script>"""

OG_ONLY = """<meta property="og:title" content="Steel Bottle"><meta property="product:price:amount" content="349.00">
<meta property="product:price:currency" content="INR"><meta property="og:image" content="https://cdn.shop.in/b.jpg">"""


def handler_for(pages: dict[str, tuple[int, str]]):
    def handle(request: httpx.Request):
        key = request.url.host + request.url.path
        status, body = pages.get(key, (404, "not found"))
        return httpx.Response(status, text=body, headers={"content-type": "text/html"})
    return handle


def client(pages):
    return SafeHttpClient(user_agent="test", timeout=5, max_retries=0,
                          transport=httpx.MockTransport(handler_for(pages)))


# ------------------------------------------------------------------ parser
def test_parse_flipkart_fixture():
    p = parse_structured(fixture_text("flipkart_product.html"))
    assert p.title == "Samsung Galaxy S25 FE 5G (Jetblack, 128 GB)" and p.brand == "Samsung"
    o = p.offers[0]
    assert o.price == Decimal("49999.00") and o.availability == IN_STOCK and o.condition == "new"
    assert o.delivery_charge == Decimal("0.00")


def test_parse_decathlon_and_puma_fixtures():
    d = parse_structured(fixture_text("decathlon_product.html"))
    assert d.brand == "DECATHLON" and d.offers[0].price == Decimal("24999.00")
    p = parse_structured(fixture_text("puma_product.html"))
    assert p.site_name == "PUMA India" and p.brand == "PUMA" and p.offers[0].price == Decimal("455.00")


def test_parse_product_group_variants():
    p = parse_structured(PRODUCT_GROUP)
    assert p.has_variants and p.site_name == "Acme Store"
    assert [(o.size, o.price, o.availability) for o in p.offers] == [
        ("S", Decimal("1499.00"), IN_STOCK), ("M", Decimal("1499.00"), OUT_OF_STOCK), ("L", Decimal("1399.00"), IN_STOCK)]


def test_parse_graph_aggregate_and_opengraph():
    assert parse_structured(GRAPH_AGGREGATE).offers[0].price == Decimal("899.00")
    og = parse_structured(OG_ONLY)
    assert og.source == "opengraph" and og.offers[0].price == Decimal("349.00")


def test_parse_rejects_foreign_currency_and_zero_price():
    usd = GRAPH_AGGREGATE.replace('"INR"', '"USD"')
    p = parse_structured(usd)
    assert p.offers == [] and "USD" in p.warnings[0]
    zero = GRAPH_AGGREGATE.replace('"lowPrice":"899"', '"lowPrice":"0"')
    assert parse_structured(zero).offers[0].price is None  # never a fake 0 price


def test_no_product_data():
    assert parse_structured("<html><title>Hi</title></html>") is None


# ------------------------------------------------------------------ providers
def test_flipkart_identify_and_fetch():
    fk = FlipkartProvider(client({"www.flipkart.com/product/p/itm90e887b150eea": (200, fixture_text("flipkart_product.html"))}),
                          min_spacing=0)
    ident = fk.identify(urlsplit("https://www.flipkart.com/samsung-x/p/itm90e887b150eea?pid=MOBHQCH6FPTX5FZ2&lid=abc"))
    assert ident.external_id == "itm90e887b150eea:MOBHQCH6FPTX5FZ2"
    assert ident.canonical_url == "https://www.flipkart.com/product/p/itm90e887b150eea?pid=MOBHQCH6FPTX5FZ2"
    snap = fk.fetch(ident)
    assert snap.headline_price == Decimal("49999.00") and snap.capabilities.offer_coverage == "featured_offer_only"
    assert snap.offers[0].effective_price == Decimal("49999.00") and snap.offers[0].is_featured
    with pytest.raises(InvalidProductUrlError):
        fk.identify(urlsplit("https://www.flipkart.com/mobiles/pr?sid=tyy"))


def test_flipkart_bot_check_is_reported_as_blocked():
    fk = FlipkartProvider(client({"www.flipkart.com/product/p/itmabcdefghij1": (200, "<html>Are you a human?</html>")}),
                          min_spacing=0)
    with pytest.raises(AccessBlockedError, match="bot check"):
        fk.fetch(fk.identify(urlsplit("https://www.flipkart.com/x/p/itmabcdefghij1")))


def test_decathlon_identify():
    dec = DecathlonProvider(client({}))
    assert dec.identify(urlsplit("https://www.decathlon.in/p/8937294/cricket-bat")).external_id == "8937294"
    with pytest.raises(InvalidProductUrlError):
        dec.identify(urlsplit("https://www.decathlon.in/sports/cricket"))


def test_generic_store_variants_and_identity():
    gen = GenericStoreProvider(client({"shop.example.in/products/linen-shirt": (200, PRODUCT_GROUP)}),
                               resolve_dns=False, min_spacing=0)
    ident = gen.identify(urlsplit("https://shop.example.in/products/linen-shirt?utm_source=ig&variant=7&fbclid=z"))
    assert ident.canonical_url == "https://shop.example.in/products/linen-shirt?variant=7"  # tracking params dropped
    same = gen.identify(urlsplit("https://shop.example.in/products/linen-shirt?variant=7"))
    assert same.external_id == ident.external_id and len(ident.external_id) <= 64
    snap = gen.fetch(gen.identity_for(ident.external_id, "https://shop.example.in/products/linen-shirt"))
    assert [v.label for v in snap.variants] == ["S", "M", "L"]
    assert [v.is_available for v in snap.variants] == [True, False, True]
    assert snap.headline_price == Decimal("1399.00") and snap.attributes["site_name"] == "Acme Store"
    assert snap.capabilities.supports_variants


def test_generic_store_no_data_and_blocked():
    gen = GenericStoreProvider(client({"a.example.in/p": (200, "<html>plain page</html>"),
                                       "b.example.in/p": (403, "denied")}), resolve_dns=False, min_spacing=0)
    with pytest.raises(ParseError, match="did not publish product price data"):
        gen.fetch(gen.identify(urlsplit("https://a.example.in/p")))
    with pytest.raises(AccessBlockedError, match="blocks automated price checks"):
        gen.fetch(gen.identify(urlsplit("https://b.example.in/p")))


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "fd00::1"])
def test_generic_store_refuses_private_addresses(monkeypatch, ip):
    fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
    monkeypatch.setattr(structured_provider.socket, "getaddrinfo",
                        lambda *a, **k: [(fam, socket.SOCK_STREAM, 6, "", (ip, 443))])
    gen = GenericStoreProvider(client({}))
    with pytest.raises(InvalidProductUrlError, match="not a public website"):
        gen.identify(urlsplit("https://sneaky.example.com/p/1"))


def test_generic_store_redirect_to_other_site_refused():
    def handle(request):
        if request.url.host == "shop.example.in":
            return httpx.Response(302, headers={"location": "https://evil.example.net/p"})
        return httpx.Response(200, text=PRODUCT_GROUP)
    gen = GenericStoreProvider(SafeHttpClient(user_agent="t", timeout=5, max_retries=0, transport=httpx.MockTransport(handle)),
                               resolve_dns=False, min_spacing=0)
    with pytest.raises(AccessBlockedError):
        gen.fetch(gen.identify(urlsplit("https://shop.example.in/p")))


def test_quick_commerce_refused():
    gen = GenericStoreProvider(client({}), resolve_dns=False)
    for url in ("https://blinkit.com/prn/x/prid/1", "https://www.zeptonow.com/pn/x/pvid/1", "https://www.swiggy.com/instamart/item/1"):
        with pytest.raises(UnsupportedMarketplaceError, match="delivery location"):
            gen.identify(urlsplit(url))


# ------------------------------------------------------------------ registry routing
def test_registry_routes_dedicated_then_fallback():
    http = client({})
    reg = ProviderRegistry([FlipkartProvider(http), DecathlonProvider(http)], http, resolve_short_urls=False,
                           fallback=GenericStoreProvider(http, resolve_dns=False))
    assert reg.detect("https://www.flipkart.com/x/p/itm90e887b150eea?pid=MOBHQCH6FPTX5FZ2").provider.code == "flipkart"
    assert reg.detect("https://www.decathlon.in/p/8937294/x").provider.code == "decathlon_in"
    assert reg.detect("https://in.puma.com/in/en/pd/x/054345").provider.code == "web"
    with pytest.raises(UnsupportedMarketplaceError, match="Amazon India"):
        reg.detect("https://www.amazon.com/dp/B000000000")
    assert [p.code for p in reg.all()][-1] == "web"
