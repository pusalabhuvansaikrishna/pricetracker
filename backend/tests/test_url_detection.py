import httpx
import pytest

from app.providers.amazon import AmazonIndiaProvider
from app.providers.base import InvalidProductUrlError, UnsupportedMarketplaceError
from app.providers.http import SafeHttpClient
from app.providers.myntra import MyntraProvider
from app.providers.registry import ProviderRegistry, parse_and_validate_url


@pytest.fixture
def reg(registry):
    return registry


@pytest.mark.parametrize(
    "url,asin",
    [
        ("https://www.amazon.in/dp/B0TESTASIN", "B0TESTASIN"),
        ("https://www.amazon.in/Acme-Earbuds-Black/dp/B0TESTASIN/ref=sr_1_3?keywords=x&th=1", "B0TESTASIN"),
        ("https://amazon.in/gp/product/B0TESTASIN?psc=1", "B0TESTASIN"),
        ("https://m.amazon.in/gp/aw/d/B0TESTASIN", "B0TESTASIN"),
        ("http://www.amazon.in/dp/b0testasin", "B0TESTASIN"),
        ("https://www.amazon.in/gp/offer-listing/0143442295", "0143442295"),
        ("https://www.amazon.in/product-reviews/B0TESTASIN/", "B0TESTASIN"),
        ("https://www.amazon.in/s?k=x&asin=B0TESTASIN", "B0TESTASIN"),
        ("www.amazon.in/dp/B0TESTASIN", "B0TESTASIN"),
        ("  https://www.amazon.in/dp/B0TESTASIN  ", "B0TESTASIN"),
        ("Check this out! https://www.amazon.in/dp/B0TESTASIN?tag=abc", "B0TESTASIN"),
        ("https://WWW.AMAZON.IN/dp/B0TESTASIN", "B0TESTASIN"),
    ],
)
def test_amazon_detection_and_normalization(reg, url, asin):
    d = reg.detect(url)
    assert d.provider.code == "amazon_in"
    assert d.identity.external_id == asin
    assert d.identity.canonical_url == f"https://www.amazon.in/dp/{asin}"


@pytest.mark.parametrize(
    "url,style",
    [
        ("https://www.myntra.com/tshirts/roadster/roadster-men-navy-blue-printed/1700944/buy", "1700944"),
        ("https://www.myntra.com/tshirts/roadster/roadster-men/1700944/buy?utm_source=share", "1700944"),
        ("https://www.myntra.com/1700944", "1700944"),
        ("https://m.myntra.com/shoes/puma/puma-sneakers/22963474", "22963474"),
        ("myntra.com/kurtas/libas/libas-women-kurta/12345678/buy", "12345678"),
    ],
)
def test_myntra_detection(reg, url, style):
    d = reg.detect(url)
    assert d.provider.code == "myntra"
    assert d.identity.external_id == style
    assert d.identity.canonical_url == f"https://www.myntra.com/{style}"


@pytest.mark.parametrize(
    "url,fragment",
    [
        ("https://www.flipkart.com/p/itm123", "Flipkart is not supported"),
        ("https://www.amazon.com/dp/B0TESTASIN", "only Amazon India"),
        ("https://www.amazon.co.uk/dp/B0TESTASIN", "only Amazon India"),
        ("https://example.com/product/1", "Unsupported marketplace"),
        ("https://amazon.in.evil.com/dp/B0TESTASIN", "Unsupported marketplace"),
        ("https://notmyntra.com/1700944", "Unsupported marketplace"),
    ],
)
def test_unsupported_marketplaces(reg, url, fragment):
    with pytest.raises(UnsupportedMarketplaceError) as e:
        reg.detect(url)
    assert fragment in e.value.message


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "not a url",
        "ftp://www.amazon.in/dp/B0TESTASIN",
        "javascript:alert(1)",
        "https://user:pass@www.amazon.in/dp/B0TESTASIN",
        "https://127.0.0.1/dp/B0TESTASIN",
        "https://www.amazon.in:8443/dp/B0TESTASIN",
        "https://www.amazon.in/" + "a" * 2100,
        "https://www.amazon.in/gp/bestsellers",  # no ASIN
        "https://www.myntra.com/men-tshirts",  # listing page, no style id
    ],
)
def test_invalid_urls(reg, url):
    with pytest.raises(InvalidProductUrlError):
        reg.detect(url)


def test_parse_strips_fragment_and_lowercases_host():
    parts = parse_and_validate_url("HTTPS://WWW.Myntra.com/1700944#reviews")
    assert parts.geturl() == "https://www.myntra.com/1700944"


def _redirecting_client(location: str) -> SafeHttpClient:
    def handler(request: httpx.Request):
        if request.url.host == "amzn.in":
            return httpx.Response(301, headers={"location": location})
        return httpx.Response(200, text="ok")

    return SafeHttpClient(user_agent="test", transport=httpx.MockTransport(handler), sleep=lambda s: None)


def test_short_link_resolves_to_amazon():
    http = _redirecting_client("https://www.amazon.in/dp/B0TESTASIN?ref=share")
    reg = ProviderRegistry([AmazonIndiaProvider(http), MyntraProvider(http)], http, resolve_short_urls=True)
    d = reg.detect("https://amzn.in/d/abc123")
    assert d.identity.external_id == "B0TESTASIN"


def test_short_link_to_foreign_host_is_rejected():
    http = _redirecting_client("https://evil.example.com/phish")
    reg = ProviderRegistry([AmazonIndiaProvider(http), MyntraProvider(http)], http, resolve_short_urls=True)
    with pytest.raises(InvalidProductUrlError):
        reg.detect("https://amzn.in/d/abc123")


def test_short_links_disabled(reg):
    with pytest.raises(InvalidProductUrlError):
        reg.detect("https://amzn.in/d/abc123")
