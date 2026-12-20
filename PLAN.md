# Price Tracker — Implementation Plan

_Last updated: 2026-12-20_

## 1. Existing implementation assessment

| Area | Finding |
|---|---|
| Repository contents | `main.py` (PyCharm "Hi, PyCharm" sample), `.idea/`, `.venv/` (Python 3.13, only pip installed). No git history. |
| Backend / frontend / DB | None. No models, endpoints, providers, scheduler, or UI existed. |
| Working functionality to preserve | None beyond the sample script. `main.py` is left untouched. |

Conclusion: the application is built new, using the preferred stack from the brief. Nothing working is replaced.

Tooling on the dev machine: Python 3.13, Node 24, npm 11 and the Docker 27 CLI. The Docker daemon was not running during development.

## 2. Provider capability assessment (verified 2026-12-20)

### Amazon India
| Option | Verified status | Offer coverage | Decision |
|---|---|---|---|
| Product Advertising API 5.0 | Deprecated and switched off in 2026; calls return 403. No new customers. | Featured offer only | Not usable |
| Amazon Creators API (PA-API successor) | Requires an Associates account with qualifying sales. OAuth (LwA) credentials. Rate limits start at 1 req/s. | Featured / Buy Box offer (OffersV2) | Not implemented now. The provider interface is ready for it. |
| **Keepa API** | Live. Paid and token-based. `domain=10` is amazon.in. `offers=N` returns marketplace offers with `sellerId`, `offerCSV` (price and shipping in paise), `condition`, `isFBA`, `isPrime`, `isAmazon`, `isShippable`, `lastSeen`. `/seller` resolves seller names. Offer pages cost extra tokens (about 6 per 10 offers). Returns `tokensLeft` / `refillIn`. | **All marketplace offers Keepa has seen** | **Primary source** (`KEEPA_API_KEY`) |
| Public product page | Reachable with a plain HTTP client, but markup changes between responses (one probe had no price block). May return a CAPTCHA. | Featured offer only | Fallback only. It is clearly labelled `featured_offer_only`, detects CAPTCHAs and never bypasses them. |

`AMAZON_DATA_SOURCE=auto` uses Keepa when a key is configured and otherwise falls back to the page. The API and UI always show which source and coverage apply. The app never claims all sellers are tracked when only the featured offer is available.

### Myntra India
| Option | Verified status | Coverage |
|---|---|---|
| **Embedded `window.__myx.pdpData`** on public product pages | Works without login or CAPTCHA. Contains: style id, name, brand, `price.{mrp,discounted}`, `baseColour`, `sizes[]` (skuId, label, available, `sizeSellerData[]` with per-seller `discountedPrice`, `mrp`, `availableCount`), `sellers[]` (names), media, `flags.outOfStock`. | **Per-size (SKU) × per-seller** |
| JSON-LD `Product` | Present. Gives name, image, sku and offer price. | Single product-level price (fallback) |
| Official API | None public | — |

Myntra does expose several sellers per size (in the probe, size M had three sellers). These are modelled as offers keyed by (size SKU, seller). Each Myntra **style id is a single colour**. Other colours are separate style ids, so they are separate products. Variant = size within a style.

## 3. Architecture

```
backend/                     FastAPI + SQLAlchemy 2 + Alembic + APScheduler
  app/
    config.py                env-based settings (pydantic-settings)
    db.py                    engine / session factory
    models.py                ORM models
    schemas.py               API (Pydantic) schemas
    money.py                 Decimal helpers (no floats for money)
    providers/
      base.py                MarketplaceProvider interface, snapshot dataclasses, errors
      registry.py            provider registry + URL detection (central)
      http.py                safe HTTP client (timeouts, retries, per-host spacing, redirect allow-list)
      amazon/  provider.py parser.py models.py keepa.py
      myntra/  provider.py parser.py models.py
    services/
      registration.py        preview + register (dedup by marketplace + external id)
      tracking.py            run a check → persist offers/variants/observations/execution log
      analytics.py           statistics + history series (Decimal)
      alerts.py              alert evaluation with edge-triggered dedup
      notifier.py            Gmail SMTP sender
      scheduler.py           DB-driven monitoring dispatcher on APScheduler
    api/                     routers (products, monitoring, alerts, notifications, dashboard, meta)
  alembic/                   migrations
  tests/                     pytest, mocked providers, synthetic fixtures modelled on the verified payloads
frontend/                    Next.js App Router + TS + Tailwind + Recharts + lucide-react
docker-compose.yml           postgres + backend (runs migrations) + frontend
```

### Key design decisions
- **The DB is the source of truth for scheduling.** `monitoring_configurations` stores `status`, `interval_seconds` (DB CHECK ≥ 60, plus API validation), `next_run_at` and a lease (`locked_by`, `locked_until`). An APScheduler interval job (the dispatcher, every few seconds, `max_instances=1`) claims due rows with an atomic conditional UPDATE, then runs the checks in a bounded thread pool. This gives:
  - no overlapping checks per product, even across processes or workers;
  - interval changes that take effect immediately (they only update `next_run_at`);
  - restart recovery (stale leases expire, and active configs resume from the DB).
- **Every successful check writes observations**, even when prices are unchanged: one row per offer (`scope=offer`), one per variant (`scope=variant`, the lowest eligible seller for that size) and one product row (`scope=product`, the lowest eligible overall). Failures go only to `monitoring_execution_logs` and never produce price rows.
- A `price` of `NULL` means "no purchasable price" (for example, out of stock). It is never stored as 0. Statistics ignore NULLs.
- **Eligibility.** An offer is eligible when it is in stock, has a known price and is in New condition. The effective price is price + delivery when delivery is known. Otherwise the effective price is the price, and `delivery_known=false` is flagged.
- **Myntra statistics are per variant.** The product-level series is explicitly the "lowest available size price". Averages are never computed across different sizes.
- **Alerts are edge-triggered.** State is stored per alert, and each trigger has a `dedup_key` that is UNIQUE in `notification_history`.
- **Provider politeness.** There is a minimum spacing between requests per host, Keepa token awareness (429 / `refillIn` leads to a deferred retry) and exponential backoff after consecutive failures.

## 4. Database (see `backend/app/models.py`, migration `0001_initial`)
`marketplaces`, `products` (UNIQUE marketplace_id + external_id), `product_variants` (UNIQUE product_id + external_id), `sellers` (UNIQUE marketplace_id + external_id), `seller_offers` (UNIQUE product_id + offer_key), `price_observations` (indexed by product/offer/variant + observed_at), `monitoring_configurations` (1:1 with product), `monitoring_execution_logs`, `price_alerts`, `notification_history` (UNIQUE dedup_key). All timestamps are UTC.

## 5. Milestones

| # | Milestone | Status |
|---|---|---|
| 1 | Assessment & architecture (this file) | ✅ Done |
| 2 | DB models, Alembic migration, provider interface | ✅ Done. The migration is tested with upgrade and downgrade on SQLite. |
| 3 | Amazon provider (Keepa + page fallback) | ✅ Page source **verified live**: price, MRP, seller, FBA and free delivery parsed from a real in-stock product; an out-of-stock product detected correctly. Keepa: parser and client tested against a fixture built from Keepa's documented model. **Not verified live, because no `KEEPA_API_KEY` was available.** |
| 4 | Myntra provider | ✅ **Verified live.** Style 1700944: 5 sizes, 2–3 sellers per size, per-seller prices. Missing products are detected via `pdpData: null`. |
| 5 | Marketplace detection + registration | ✅ Verified live. Messy URLs normalise to one product, and Flipkart was rejected at this stage (it is now supported, see milestone 13). |
| 6 | Observations, seller & variant tracking | ✅ Verified live: 17 rows per Myntra check (11 offers + 5 sizes + 1 product row), stored even when prices are unchanged. |
| 7 | Analytics + history API + charts | ✅ Verified in the browser with headless Edge screenshots. Line colours and tick formatting were fixed after visual review. |
| 8 | Persistent scheduler | ✅ Verified live: about 1 check per minute per product with no errors. Restart test: after killing the backend for 75 s, the restarted process ran the overdue checks immediately. |
| 9 | Email alerts + notification history | ✅ Logic, deduplication and SMTP sequence tested with a mocked SMTP server. **A real Gmail send was not performed, because no credentials were available.** |
| 10 | Frontend dashboard & product details | ✅ Typecheck, lint and production build pass. Pages were rendered against the live backend. |
| 11 | Docker deployment | ⚠️ Dockerfiles and compose written; `docker compose config` validates. **Images were not built or run: the Docker daemon was not running on the dev machine.** PostgreSQL itself has therefore not been exercised; the suite can target it via `TEST_DATABASE_URL`. |
| 12 | Tests, docs, verification | ✅ 118 backend tests pass. README written. |
| 13 | More stores: Flipkart, Decathlon, any store with schema.org data | ✅ Verified live (20 Dec 2026): Flipkart, Decathlon and PUMA India parsed correctly. AJIO, Nykaa, Croma, Meesho and others return 403 and are reported as blocked, not bypassed. Quick-commerce links are refused (location-bound, app-only prices). Private/local addresses refused (SSRF guard). |
| 14 | Stock alerts, daily summary, deal check, CSV export, bulk add | ✅ Unit and API tests. Stock alerts verified live on a Myntra product. **The daily summary email was rendered and previewed, but no real SMTP send was performed.** |

### Bugs found and fixed during verification
- The HTTP client re-decoded already-decompressed bodies, so every gzip response failed. Found in the live test.
- The per-offer "previous price" query matched product-level rows (which also carry `offer_id`).
- Alerts created after registration had no "previous price" in their emails. The previous price now comes from the previous successful observation.
- Plain-dict endpoints serialised `Decimal` as float. They now return exact strings.
- Tailwind v4 omitted theme variables used only from inline styles, which left chart lines and bars uncoloured. Fixed with `@theme static` and explicit hex values for SVG.

## 6. Testing strategy
- Unit tests: URL detection and normalisation, ASIN / style-id extraction, Keepa and Myntra and Amazon-page parsers against synthetic fixtures that mirror the verified payload shapes, Decimal money maths.
- Service tests (SQLite): registration dedup, observation persistence (unchanged, increase, decrease, failure), seller disappearance, variant availability, statistics, alerts and dedup, scheduler claim / lease / interval / pause / resume / stop / restart recovery.
- API tests via FastAPI `TestClient` with a fake provider registry.
- No test depends on live marketplaces.

## 7. Known limitations / external requirements
- **Keepa API key (paid)** is required for multi-seller Amazon tracking. Without it, Amazon uses the featured-offer-only page fallback, which can fail if Amazon serves a CAPTCHA or changes its markup. Failures are recorded and shown in the UI.
- Keepa offer data freshness depends on Keepa. The app stores both our check time and the provider's `lastSeen` / `lastUpdate`.
- A 60-second interval with Keepa offers costs roughly 13 tokens per product per check. The scheduler defers checks when tokens run out instead of failing repeatedly.
- Myntra may change its embedded data format. The parser falls back to JSON-LD (product-level price only) and reports the reduced coverage.
