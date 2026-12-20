from __future__ import annotations

import os
from collections import deque
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app.config import Settings
from app.db import Base, Database
from app.models import IN_STOCK, OUT_OF_STOCK
from app.providers.amazon import AmazonIndiaProvider
from app.providers.base import (
    COVERAGE_ALL_OFFERS,
    COVERAGE_FEATURED_ONLY,
    OfferSnapshot,
    ProductIdentity,
    ProductSnapshot,
    ProviderCapabilities,
    VariantSnapshot,
)
from app.providers.myntra import MyntraProvider
from app.providers.registry import ProviderRegistry

FIXTURES = Path(__file__).parent / "fixtures"

# keep tests hermetic regardless of a developer's .env
for var in ("KEEPA_API_KEY", "SMTP_USERNAME", "SMTP_PASSWORD", "EMAIL_FROM", "EMAIL_TO", "DATABASE_URL",
            "SMTP_HOST", "SMTP_PORT", "SMTP_USE_STARTTLS", "AMAZON_DATA_SOURCE", "PUBLIC_APP_URL",
            "SETTINGS_ENCRYPTION_KEY", "DATA_DIR"):
    os.environ.pop(var, None)


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def D(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.01"))


AMAZON_CAPS = ProviderCapabilities("keepa", COVERAGE_ALL_OFFERS, True, False, "all offers", "fresh")
AMAZON_FEATURED_CAPS = ProviderCapabilities("amazon_page", COVERAGE_FEATURED_ONLY, False, False, "featured only", "live")
MYNTRA_CAPS = ProviderCapabilities("myntra_pdp", COVERAGE_ALL_OFFERS, True, True, "per size", "live")


def amazon_offer(seller: str, price, delivery=0, *, name=None, availability=IN_STOCK, condition="new", featured=False):
    return OfferSnapshot(
        offer_key=f"{seller}|{condition}|fbm",
        price=D(price) if price is not None else None,
        delivery_charge=D(delivery) if delivery is not None else None,
        availability=availability,
        seller_external_id=seller,
        seller_name=name or f"Seller {seller}",
        condition=condition,
        fulfilment="merchant",
        is_featured=featured,
        mrp=D(3000),
    )


def amazon_snapshot(asin="B0TESTASIN", offers=None, caps=AMAZON_CAPS, at: datetime | None = None) -> ProductSnapshot:
    snap = ProductSnapshot(
        identity=ProductIdentity("amazon_in", asin, f"https://www.amazon.in/dp/{asin}"),
        title="Acme Earbuds",
        brand="Acme",
        url=f"https://www.amazon.in/dp/{asin}",
        capabilities=caps,
        offers=list(offers or []),
        headline_mrp=D(3000),
        availability=IN_STOCK if any(o.is_eligible for o in (offers or [])) else OUT_OF_STOCK,
    )
    if at is not None:
        snap.fetched_at = at
    return snap


def myntra_snapshot(style="1700944", sizes=None, at: datetime | None = None) -> ProductSnapshot:
    """sizes: {"S": [(seller, price, count)], ...}"""
    sizes = sizes if sizes is not None else {"S": [("1", 259, 5)], "M": [("1", 259, 3), ("2", 299, 2)]}
    variants, offers = [], []
    for i, (label, rows) in enumerate(sizes.items()):
        sku = f"sku-{label}"
        avail = any(c > 0 for _, _, c in rows)
        variants.append(VariantSnapshot(sku, label, size=label, color="Yellow", is_available=avail, sort_order=i))
        for seller, price, count in rows:
            offers.append(OfferSnapshot(
                offer_key=f"{sku}|{seller}", price=D(price), mrp=D(699), availability=IN_STOCK if count > 0 else OUT_OF_STOCK,
                seller_external_id=seller, seller_name=f"Myntra Seller {seller}", variant_key=sku, condition="new",
                fulfilment="myntra", details={"available_count": count},
            ))
    snap = ProductSnapshot(
        identity=ProductIdentity("myntra", style, f"https://www.myntra.com/{style}"),
        title="HRX T-shirt", brand="HRX", url=f"https://www.myntra.com/{style}", capabilities=MYNTRA_CAPS,
        color="Yellow", variants=variants, offers=offers, headline_mrp=D(699),
        availability=IN_STOCK if any(o.is_eligible for o in offers) else OUT_OF_STOCK,
    )
    if at is not None:
        snap.fetched_at = at
    return snap


class ScriptedMixin:
    """Real URL identification; fetch() returns queued snapshots / raises queued errors."""

    def _init_script(self):
        self.queue: deque = deque()
        self.calls = 0
        self.default = None

    def push(self, *items):
        self.queue.extend(items)

    def fetch(self, identity):
        self.calls += 1
        item = self.queue.popleft() if self.queue else self.default
        if item is None:
            raise AssertionError("no scripted response queued")
        if callable(item) and not isinstance(item, ProductSnapshot):
            item = item(identity)
        if isinstance(item, BaseException):
            raise item
        return item


class ScriptedAmazon(ScriptedMixin, AmazonIndiaProvider):
    def __init__(self):
        super().__init__(http=None, data_source="page")
        self._init_script()

    def capabilities(self):
        return AMAZON_CAPS


class ScriptedMyntra(ScriptedMixin, MyntraProvider):
    def __init__(self):
        super().__init__(http=None)
        self._init_script()


# Set TEST_DATABASE_URL (e.g. postgresql+psycopg://user:pw@localhost:5432/pt_test) to run the suite on PostgreSQL.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=TEST_DATABASE_URL or f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        data_dir=str(tmp_path / "data"),
        scheduler_enabled=False,
        scheduler_tick_seconds=1,
        scheduler_max_workers=2,
    )


@pytest.fixture
def database(settings) -> Database:
    db = Database(settings.database_url)
    Base.metadata.drop_all(db.engine)
    Base.metadata.create_all(db.engine)
    yield db
    if TEST_DATABASE_URL:
        Base.metadata.drop_all(db.engine)
    db.engine.dispose()


@pytest.fixture
def amazon() -> ScriptedAmazon:
    return ScriptedAmazon()


@pytest.fixture
def myntra() -> ScriptedMyntra:
    return ScriptedMyntra()


@pytest.fixture
def registry(amazon, myntra) -> ProviderRegistry:
    return ProviderRegistry([amazon, myntra], http=None, resolve_short_urls=False)


@pytest.fixture
def container(settings, database, registry):
    from app.container import build_container

    c = build_container(settings, registry=registry, database=database)
    from app.services.tracking import ensure_marketplaces

    with database.session_factory() as s:
        ensure_marketplaces(s, registry)
        s.commit()
    yield c
    c.close()


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    from app.api.deps import external_fetch_limit

    external_fetch_limit.reset()
    yield
