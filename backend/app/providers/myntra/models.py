"""Myntra specific constants."""
from __future__ import annotations

import re

MYNTRA_HOSTS = {"myntra.com", "www.myntra.com", "m.myntra.com"}
MYNTRA_SHORT_HOSTS = {"myntr.it"}
STYLE_ID_RE = re.compile(r"^\d{4,12}$")
MYX_RE = re.compile(r"window\.__myx\s*=\s*(\{.*?\})\s*;?\s*</script>", re.S)
LD_JSON_RE = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I)


def myntra_product_url(style_id: str) -> str:
    return f"https://www.myntra.com/{style_id}"
