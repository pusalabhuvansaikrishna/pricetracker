"""Minimal Keepa API client (product + seller endpoints) for amazon.in.

The API key is sent as a query parameter, so request URLs are never logged and error messages
never include them.
"""
from __future__ import annotations

import logging
import threading
from collections import OrderedDict

from app.providers.amazon.models import KEEPA_API_BASE, KEEPA_DOMAIN_IN, KEEPA_HOSTS, KeepaTokenStatus
from app.providers.base import (
    AccessBlockedError,
    ProviderConfigurationError,
    ProviderError,
    ProviderNetworkError,
    RateLimitedError,
)
from app.providers.http import SafeHttpClient

log = logging.getLogger(__name__)


class KeepaClient:
    def __init__(self, http: SafeHttpClient, api_key: str, *, offers: int = 20, update_hours: int = 1):
        if not api_key:
            raise ProviderConfigurationError("KEEPA_API_KEY is not configured")
        self._http = http
        self._key = api_key
        self.offers = offers
        self.update_hours = update_hours
        self.last_tokens: KeepaTokenStatus | None = None
        self._seller_cache: OrderedDict[str, str | None] = OrderedDict()
        self._lock = threading.Lock()

    def _call(self, path: str, params: dict, *, with_domain: bool = True) -> dict:
        base = {"key": self._key, "domain": KEEPA_DOMAIN_IN} if with_domain else {"key": self._key}
        resp = self._http.get(
            f"{KEEPA_API_BASE}/{path}",
            params={**base, **params},
            allowed_hosts=KEEPA_HOSTS,
            accept_status=(200, 400, 401, 402, 403, 429),
        )
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderNetworkError("Keepa returned a non-JSON response") from exc
        self.last_tokens = KeepaTokenStatus(
            tokens_left=data.get("tokensLeft"), refill_in_ms=data.get("refillIn"), refill_rate=data.get("refillRate")
        )
        err = data.get("error") or {}
        if resp.status_code == 429:
            refill = (data.get("refillIn") or 60000) / 1000
            raise RateLimitedError(
                f"Keepa tokens exhausted (tokens left: {data.get('tokensLeft')}); refill in {refill:.0f}s",
                retry_after=refill,
            )
        if resp.status_code in (401, 403):
            raise ProviderConfigurationError("Keepa rejected the API key (check KEEPA_API_KEY)")
        if resp.status_code == 402:
            raise ProviderConfigurationError("Keepa: payment required — the key is not valid or its subscription has no API access")
        if resp.status_code == 400 or err:
            raise ProviderError(f"Keepa error: {err.get('type', 'bad_request')}: {err.get('message', '')}".strip())
        return data

    def token_status(self) -> KeepaTokenStatus | None:
        """Validate the key and read the token balance. The token endpoint consumes no tokens."""
        self._call("token", {}, with_domain=False)
        return self.last_tokens

    def product(self, asin: str) -> dict:
        return self._call(
            "product",
            {
                "asin": asin,
                "offers": self.offers,
                "only-live-offers": 1,
                "stats": 1,
                "history": 0,
                "update": self.update_hours,
            },
        )

    def seller_names(self, seller_ids: list[str]) -> dict[str, str | None]:
        """Resolve seller ids to names (1 token per seller). Cached in-process."""
        with self._lock:
            missing = [s for s in seller_ids if s not in self._seller_cache]
        if missing:
            try:
                data = self._call("seller", {"seller": ",".join(missing[:100])})
                sellers = data.get("sellers") or {}
                with self._lock:
                    for sid in missing[:100]:
                        info = sellers.get(sid) or {}
                        self._seller_cache[sid] = info.get("sellerName") or None
                        while len(self._seller_cache) > 5000:
                            self._seller_cache.popitem(last=False)
            except (RateLimitedError, ProviderNetworkError, AccessBlockedError, ProviderError) as exc:
                # Names are cosmetic; never fail the price check because of them.
                log.warning("keepa seller lookup failed: %s", exc)
        with self._lock:
            return {s: self._seller_cache.get(s) for s in seller_ids}
