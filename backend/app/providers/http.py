"""Shared, safe HTTP client for providers.

- hard timeouts and a maximum response size
- retries with exponential backoff for transient failures only
- per-host minimum spacing between requests (politeness / rate limiting)
- redirects are followed manually and only to explicitly allowed hosts
"""
from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Callable, Iterable
from urllib.parse import urljoin, urlsplit

import httpx

from app.providers.base import AccessBlockedError, ProductNotFoundError, ProviderNetworkError, RateLimitedError

log = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5


class HostSpacer:
    """Enforces a minimum delay between requests to the same host (thread-safe)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self._lock = threading.Lock()
        self._next_allowed: dict[str, float] = {}
        self._clock = clock
        self._sleep = sleep

    def wait(self, host: str, spacing: float) -> None:
        if spacing <= 0:
            return
        with self._lock:
            now = self._clock()
            slot = max(now, self._next_allowed.get(host, 0.0))
            self._next_allowed[host] = slot + spacing
        delay = slot - now
        if delay > 0:
            self._sleep(delay)


class SafeHttpClient:
    def __init__(
        self,
        *,
        user_agent: str,
        timeout: float = 20.0,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
        spacer: HostSpacer | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(10.0, timeout)),
            follow_redirects=False,
            headers={
                "User-Agent": user_agent,
                "Accept-Language": "en-IN,en;q=0.9",
            },
            transport=transport,
        )
        self.max_retries = max_retries
        self.spacer = spacer or HostSpacer()
        self._sleep = sleep

    def close(self) -> None:
        self._client.close()

    def get(
        self,
        url: str,
        *,
        allowed_hosts: Iterable[str],
        params: dict | None = None,
        headers: dict | None = None,
        min_spacing: float = 0.0,
        accept_status: Iterable[int] = (200,),
    ) -> httpx.Response:
        """GET with retries; raises provider errors for non-accepted statuses."""
        allowed = {h.lower() for h in allowed_hosts}
        accept = set(accept_status)
        attempt = 0
        while True:
            try:
                resp = self._get_following_redirects(url, allowed, params, headers, min_spacing)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt < self.max_retries:
                    self._backoff(attempt)
                    attempt += 1
                    continue
                raise ProviderNetworkError(f"Network error contacting {urlsplit(url).hostname}: {exc}") from exc

            if resp.status_code in accept:
                return resp
            if resp.status_code == 404:
                raise ProductNotFoundError(f"Source returned 404 for {urlsplit(str(resp.url)).path}")
            if resp.status_code == 429:
                retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
                raise RateLimitedError("Source rate limit reached (HTTP 429)", retry_after=retry_after)
            if resp.status_code in (401, 403):
                raise AccessBlockedError(f"Source refused access (HTTP {resp.status_code})")
            if resp.status_code >= 500 and attempt < self.max_retries:
                self._backoff(attempt)
                attempt += 1
                continue
            raise ProviderNetworkError(f"Unexpected HTTP {resp.status_code} from {urlsplit(url).hostname}")

    def resolve_redirects(self, url: str, *, allowed_hosts: Iterable[str]) -> str:
        """Follow redirects (only within allowed hosts) and return the final URL without fetching bodies."""
        allowed = {h.lower() for h in allowed_hosts}
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            _check_host(current, allowed)
            try:
                resp = self._client.head(current)
                if resp.status_code in (405, 501):
                    resp = self._client.get(current)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise ProviderNetworkError(f"Could not resolve short link: {exc}") from exc
            if resp.is_redirect and "location" in resp.headers:
                current = urljoin(current, resp.headers["location"])
                continue
            return current
        raise ProviderNetworkError("Too many redirects while resolving link")

    # ------------------------------------------------------------ internals
    def _get_following_redirects(self, url, allowed, params, headers, min_spacing) -> httpx.Response:
        current = url
        for hop in range(MAX_REDIRECTS + 1):
            host = _check_host(current, allowed)
            self.spacer.wait(host, min_spacing)
            with self._client.stream(
                "GET", current, params=params if hop == 0 else None, headers=headers
            ) as resp:
                if resp.is_redirect and "location" in resp.headers:
                    current = urljoin(str(resp.url), resp.headers["location"])
                    continue
                body = bytearray()
                for chunk in resp.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ProviderNetworkError("Response too large")
                # Body is already decoded: drop encoding/length headers so httpx does not decode twice.
                headers = [
                    (k, v) for k, v in resp.headers.multi_items()
                    if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")
                ]
                return httpx.Response(
                    status_code=resp.status_code,
                    headers=headers,
                    content=bytes(body),
                    request=resp.request,
                )
        raise ProviderNetworkError("Too many redirects")

    def _backoff(self, attempt: int) -> None:
        delay = min(8.0, 0.5 * (2**attempt)) + random.uniform(0, 0.25)
        self._sleep(delay)


def _check_host(url: str, allowed: set[str]) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or host not in allowed:
        raise AccessBlockedError(f"Refusing to follow request to non-allowed host {host or url!r}")
    return host


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None
