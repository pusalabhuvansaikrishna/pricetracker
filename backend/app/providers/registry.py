"""Provider registry and the central marketplace URL detection service."""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

from app.providers.amazon.models import OTHER_AMAZON_SUFFIXES
from app.providers.base import (
    InvalidProductUrlError,
    MarketplaceProvider,
    ProductIdentity,
    ProviderError,
    UnsupportedMarketplaceError,
)
from app.providers.http import SafeHttpClient

MAX_URL_LENGTH = 2048
_SCHEMELESS_RE = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}(/|$)", re.I)
_URL_IN_TEXT_RE = re.compile(r"https?://\S+", re.I)


@dataclass(frozen=True)
class DetectionResult:
    provider: MarketplaceProvider
    identity: ProductIdentity
    input_url: str
    resolved_url: str


def parse_and_validate_url(raw: str) -> SplitResult:
    """Validate user input and return a parsed http(s) URL. Raises InvalidProductUrlError."""
    if raw is None:
        raise InvalidProductUrlError("Please paste a product URL.")
    text = raw.strip()
    if not text:
        raise InvalidProductUrlError("Please paste a product URL.")
    # Share sheets often paste "Check out this product ... https://..." — take the URL part.
    if not text.lower().startswith(("http://", "https://")):
        m = _URL_IN_TEXT_RE.search(text)
        if m:
            text = m.group(0)
        elif _SCHEMELESS_RE.match(text):
            text = "https://" + text
    if len(text) > MAX_URL_LENGTH:
        raise InvalidProductUrlError("The URL is too long.")
    if any(ch.isspace() for ch in text):
        raise InvalidProductUrlError("The URL must not contain spaces.")
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as exc:
        raise InvalidProductUrlError(f"That does not look like a valid URL ({exc}).") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise InvalidProductUrlError("Only http(s) links are supported.")
    if parts.username or parts.password:
        raise InvalidProductUrlError("URLs containing credentials are not accepted.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host or "." not in host:
        raise InvalidProductUrlError("That does not look like a valid web address.")
    try:
        ipaddress.ip_address(host)
        raise InvalidProductUrlError("IP-address URLs are not supported; paste the marketplace product link.")
    except ValueError:
        pass
    if port not in (None, 80, 443):
        raise InvalidProductUrlError("Non-standard ports are not supported.")
    try:
        host.encode("idna")
    except UnicodeError as exc:
        raise InvalidProductUrlError("Invalid domain name.") from exc
    return SplitResult("https", host, parts.path or "/", parts.query, "")


class ProviderRegistry:
    def __init__(
        self,
        providers: list[MarketplaceProvider],
        http: SafeHttpClient | None = None,
        resolve_short_urls: bool = True,
        fallback: MarketplaceProvider | None = None,
    ):
        self._providers = {p.code: p for p in providers}
        # Tried last, after dedicated providers and short-link resolution (e.g. "Other store").
        self._fallback = fallback
        self._http = http
        self._resolve_short = resolve_short_urls

    def all(self) -> list[MarketplaceProvider]:
        return list(self._providers.values()) + ([self._fallback] if self._fallback else [])

    def get(self, code: str) -> MarketplaceProvider:
        if self._fallback is not None and code == self._fallback.code:
            return self._fallback
        try:
            return self._providers[code]
        except KeyError as exc:
            raise UnsupportedMarketplaceError(f"No provider registered for marketplace {code!r}") from exc

    def _provider_for_host(self, host: str) -> MarketplaceProvider | None:
        return next((p for p in self._providers.values() if p.matches_host(host)), None)

    def _short_link_provider(self, host: str) -> MarketplaceProvider | None:
        return next((p for p in self._providers.values() if host in p.short_link_hosts()), None)

    def detect(self, raw_url: str) -> DetectionResult:
        parts = parse_and_validate_url(raw_url)
        input_url = parts.geturl()
        host = parts.hostname or ""

        provider = self._provider_for_host(host)
        if provider is None:
            short_provider = self._short_link_provider(host)
            if short_provider is not None:
                if not (self._resolve_short and self._http):
                    raise InvalidProductUrlError("Short links are disabled; paste the full product URL.")
                allowed = set(short_provider.short_link_hosts())
                for p in self._providers.values():
                    allowed |= p.hosts()
                try:
                    final = self._http.resolve_redirects(input_url, allowed_hosts=allowed)
                except ProviderError as exc:
                    raise InvalidProductUrlError(
                        f"Could not safely resolve the short link: {exc.message}"
                    ) from exc
                parts = parse_and_validate_url(final)
                host = parts.hostname or ""
                provider = self._provider_for_host(host)
                if provider is None:
                    raise UnsupportedMarketplaceError(f"The short link points to an unsupported site ({host}).")

        if provider is None and self._fallback is not None and not _is_other_amazon(host) \
                and getattr(self._fallback, "accepts", lambda h: True)(host):
            provider = self._fallback

        if provider is None:
            raise UnsupportedMarketplaceError(_unsupported_message(host, list(self._providers.values())))

        identity = provider.identify(parts)
        return DetectionResult(provider=provider, identity=identity, input_url=input_url, resolved_url=parts.geturl())


def _is_other_amazon(host: str) -> bool:
    bare = host[4:] if host.startswith("www.") else host
    return any(bare == s or bare.endswith("." + s) for s in OTHER_AMAZON_SUFFIXES)


def _unsupported_message(host: str, providers: list[MarketplaceProvider]) -> str:
    supported = ", ".join(p.name for p in providers)
    bare = host[4:] if host.startswith("www.") else host
    if any(bare == s or bare.endswith("." + s) for s in OTHER_AMAZON_SUFFIXES):
        return (f"{host} is not supported — only Amazon India (amazon.in) is supported. "
                f"Supported: {supported} and other online stores that publish product data.")
    return f"Unsupported marketplace ({host}). Supported marketplaces: {supported}."
