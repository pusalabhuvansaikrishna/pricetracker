"""Amazon / Keepa specific constants and small data models."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

AMAZON_IN_HOSTS = {"amazon.in", "www.amazon.in", "m.amazon.in", "smile.amazon.in"}
AMAZON_SHORT_HOSTS = {"amzn.in", "amzn.to", "amzn.eu", "a.co"}
OTHER_AMAZON_SUFFIXES = (
    "amazon.com", "amazon.co.uk", "amazon.de", "amazon.fr", "amazon.it", "amazon.es", "amazon.ca",
    "amazon.co.jp", "amazon.com.au", "amazon.ae", "amazon.sa", "amazon.sg", "amazon.nl", "amazon.com.br",
    "amazon.com.mx", "amazon.se", "amazon.pl", "amazon.com.tr", "amazon.eg", "amazon.com.be",
)

ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")
# Path patterns that carry an ASIN (case-insensitive path, ASIN upper-cased afterwards)
ASIN_PATH_PATTERNS = [
    re.compile(r"/dp/(?:product/)?([A-Za-z0-9]{10})(?:[/?]|$)"),
    re.compile(r"/gp/product/(?:glance/)?([A-Za-z0-9]{10})(?:[/?]|$)"),
    re.compile(r"/gp/aw/d/([A-Za-z0-9]{10})(?:[/?]|$)"),
    re.compile(r"/gp/offer-listing/([A-Za-z0-9]{10})(?:[/?]|$)"),
    re.compile(r"/exec/obidos/(?:tg/detail/-/|ASIN/)([A-Za-z0-9]{10})(?:[/?]|$)"),
    re.compile(r"/o/ASIN/([A-Za-z0-9]{10})(?:[/?]|$)"),
    re.compile(r"/product-reviews/([A-Za-z0-9]{10})(?:[/?]|$)"),
]

KEEPA_DOMAIN_IN = 10
KEEPA_API_BASE = "https://api.keepa.com"
KEEPA_HOSTS = {"api.keepa.com"}
KEEPA_IMAGE_BASE = "https://m.media-amazon.com/images/I/"
# Keepa CSV indices used from stats.current
KEEPA_IDX_AMAZON = 0
KEEPA_IDX_NEW = 1
KEEPA_IDX_LIST_PRICE = 4

KEEPA_CONDITIONS = {
    0: "unknown",
    1: "new",
    2: "used_like_new",
    3: "used_very_good",
    4: "used_good",
    5: "used_acceptable",
    6: "refurbished",
    7: "collectible_like_new",
    8: "collectible_very_good",
    9: "collectible_good",
    10: "collectible_acceptable",
}


def keepa_minutes_to_datetime(value: int | None) -> datetime | None:
    """Keepa time = minutes since 2011-01-01 (unix minutes - 21564000)."""
    if value is None or value <= 0:
        return None
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(minutes=value + 21564000)


@dataclass(frozen=True)
class KeepaTokenStatus:
    tokens_left: int | None
    refill_in_ms: int | None
    refill_rate: int | None
