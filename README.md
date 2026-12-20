# Price Tracker

A personal price tracker for **Amazon India** and **Myntra**.

Paste a product link and the tracker will:
- detect the marketplace from the link;
- fetch the product, its seller offers and its sizes;
- register the product, ignoring duplicate registrations;
- monitor the product on the server at the interval you choose (minimum 60 s);
- keep a full price history and show it as charts;
- email you when your alert conditions are met.

```
frontend/  Next.js (App Router, TypeScript, Tailwind, Recharts, lucide-react)
backend/   FastAPI + SQLAlchemy 2 + Alembic + APScheduler (API and monitoring scheduler)
           PostgreSQL in Docker; SQLite for local development and tests
```

See [PLAN.md](PLAN.md) for the assessment, architecture, data-source evaluation and milestone status.

---

## Data sources and their limits

| Marketplace | Source | What is tracked | Requirements |
|---|---|---|---|
| Amazon India | **Keepa API** (`AMAZON_DATA_SOURCE=keepa`, or `auto` when a key is set) | **All live seller offers** Keepa knows for the ASIN: seller, price, shipping, condition, FBA / merchant, Keepa "last seen" time | A paid Keepa subscription. Put your key in `KEEPA_API_KEY`. |
| Amazon India | Public product page (`auto` without a key, or `page`) | **Featured (Buy Box) offer only**: price, MRP, seller, fulfilment, delivery | None. Fragile: Amazon may show a CAPTCHA or change its markup. Those checks are recorded as failures and are never bypassed. |
| Myntra | Public product page (embedded product data, with JSON-LD as a fallback) | **Every size** and every seller Myntra lists for that size: price, MRP, stock | None |

The UI always shows which source and coverage apply to a product. When a product uses the featured-offer-only source, the app never claims to track all sellers.

**Freshness.** A 1-minute schedule does not make a source refresh every minute. Each observation stores two times: when we checked, and the source's own timestamp where one exists (for example, Keepa's `lastSeen`).

**Keepa cost.** Each check with `offers=20` costs about 13 Keepa tokens. When tokens run out, checks are *deferred* until Keepa's refill time rather than counted as failures. Choose intervals that fit your token plan.

> **Not yet verified live:** the Keepa integration was built from Keepa's published API model and is unit-tested against mocked responses. It has not been run against a real key. Run one product with your key before relying on it.

---

## Quick start (Docker)

```bash
cp .env.example .env        # set POSTGRES_PASSWORD; optionally KEEPA_API_KEY and the SMTP settings
docker compose up -d --build
```

- Frontend: http://localhost:3000
- API docs (Swagger): http://localhost:8000/docs

The services are:
- **db**: PostgreSQL 17 with a persistent `pgdata` volume and a health check.
- **backend**: runs `alembic upgrade head` on start, then the API and the monitoring scheduler in the same process. It has a health check (`/api/health`) and restarts automatically (`restart: unless-stopped`).
- **frontend**: Next.js standalone server. It proxies `/api/*` to `BACKEND_URL`, which is read at runtime.

Restarting the frontend does not affect monitoring. Restarting the backend resumes every active product from the database: overdue checks run straight away, and leases held by a crashed process expire.

Ports are bound to `127.0.0.1`. The app has **no authentication**, so do not expose it to the internet without putting it behind an authenticating reverse proxy.

## Automatic image builds (GitHub Actions → GHCR)

`.github/workflows/build-and-push.yml` builds both images on every push and publishes them to GitHub Container Registry:

```
ghcr.io/<owner>/<repository>-frontend
ghcr.io/<owner>/<repository>-backend
```

| Tag | When |
|---|---|
| `latest` | pushes to the default branch |
| `sha-<commit sha>` | every push |
| `<branch>` | every branch push |
| `1.2.3`, `1.2` | pushing a git tag such as `v1.2.3` |

- **Authentication.** The workflow uses the built-in `GITHUB_TOKEN`, so there are no secrets to configure.
- **Pull requests.** Pull requests build both images to catch broken Dockerfiles, but never push them.
- **Independent builds.** The frontend and backend build in parallel, so a failure in one does not hide the result of the other.
- **Caching.** Layers are cached in the GitHub Actions cache, so rebuilds only redo the changed layers.

**First-time setup.** New GHCR packages are **private** by default. To pull without logging in, open the package on GitHub, go to *Package settings*, and set it to *Public*. To keep it private, log in on the machine that pulls the image:

```bash
echo <a GitHub personal access token with read:packages> | docker login ghcr.io -u <your-github-username> --password-stdin
docker pull ghcr.io/<owner>/<repository>-backend:latest
docker pull ghcr.io/<owner>/<repository>-frontend:latest
```

## Local development (without Docker)

Backend (Python 3.13):

```bash
cd backend
python -m venv ../.venv && ../.venv/Scripts/pip install -r requirements-dev.txt   # Windows paths; use bin/ on Linux/macOS
../.venv/Scripts/alembic upgrade head          # creates ./data/pricetracker.db (SQLite)
../.venv/Scripts/uvicorn app.main:create_app --factory --port 8000
```

Frontend (Node 24):

```bash
cd frontend
npm install
BACKEND_URL=http://localhost:8000 npm run dev   # http://localhost:3000
```

## Configuration

All settings come from environment variables or `.env`. See [.env.example](.env.example) for the full list. Secrets are never returned by the API or sent to the frontend.

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | SQLAlchemy URL, e.g. `postgresql+psycopg://user:pw@host:5432/db` |
| `AMAZON_DATA_SOURCE` | `auto` \| `keepa` \| `page` |
| `KEEPA_API_KEY`, `KEEPA_OFFERS`, `KEEPA_UPDATE_HOURS` | Keepa settings |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `EMAIL_FROM`, `EMAIL_TO` | Gmail SMTP. Use a Google **App Password** (requires 2-Step Verification). |
| `PUBLIC_APP_URL` | Base URL used for links in alert emails |
| `DEFAULT_INTERVAL_SECONDS`, `SCHEDULER_MAX_WORKERS`, `SCHEDULER_TICK_SECONDS` | Scheduler tuning |
| `AMAZON_PAGE_MIN_SPACING_SECONDS`, `MYNTRA_MIN_SPACING_SECONDS` | Minimum gap between requests to the same marketplace |

## Using it

1. **Add a product.** Paste a link on the Dashboard or the Products page. Messy links work, including tracking parameters, `amzn.in` short links and "Check this out… https://…" share text. You see a preview first: price, sizes, data coverage and any warnings. Choose an interval and confirm. Pasting a product that is already tracked opens the existing product.
2. **Product page.** This page shows:
   - current, all-time and average prices, and the change since the previous observation;
   - an interactive chart for 24H / 7D / 30D / 90D / All, as Overall, By seller or By size;
   - the Amazon seller comparison table, which you can sort and in which the cheapest offer is highlighted;
   - the Myntra size selector, where each size has its own price, sellers and history;
   - monitoring controls and alerts;
   - recent observations and the execution log, which includes failures.
3. **Monitoring.** You can start, pause, resume, stop, check now, change the interval, and choose which price is the product's headline: the cheapest eligible offer, the featured offer, a specific seller or a specific size. Changes take effect without a restart.
4. **Alerts:**
   - target price;
   - percentage drop, measured from the highest price since the alert was created or last fired;
   - cheapest seller changed;
   - seller unavailable;
   - seller available again.

   Each alert emails **once per event**. A target alert re-arms only after the price rises above the target again. Every alert also appears under **Notifications**, together with its delivery status.

### How prices are calculated
- **Eligible offer:** in stock, new condition, with a known price.
- **Effective price:** the price plus delivery, when the source reports delivery. Otherwise it is the item price alone, marked with `*` in the UI.
- The **product-level series** is the lowest eligible effective price at each check.
- **Myntra sizes** are tracked as separate series and are never averaged together.
- **Every successful check stores a row**, even when nothing changed. A failed check stores only an execution-log entry. It never produces a zero price, a fake drop or "unavailable".
- A missing price is stored as `NULL`, never `0`.
- Money uses `Decimal` end to end. The API returns money as exact strings, e.g. `"1299.00"`.

## API

Interactive docs are at `/docs`. The main endpoints:

```
POST   /api/products/preview                 detect + fetch, nothing saved
POST   /api/products                         register (201 created / 200 already tracked)
GET    /api/products?marketplace=&status=&q=&sort=&order=
GET    /api/products/{id}            DELETE /api/products/{id}
GET    /api/products/{id}/offers | variants | statistics | observations | executions
GET    /api/products/{id}/history?range=24h|7d|30d|90d|all&kind=product|offers|variants
GET    /api/products/{id}/offers/{offer_id}/history
GET    /api/products/{id}/variants/{variant_id}/history
POST   /api/products/{id}/monitor/start | pause | resume | stop
PATCH  /api/products/{id}/monitor/config     {interval_seconds>=60, tracking_target, target_seller_id, target_variant_id}
POST   /api/products/{id}/check              run a check now
POST   /api/products/{id}/alerts     GET /api/products/{id}/alerts
PATCH  /api/alerts/{id}              DELETE /api/alerts/{id}
GET    /api/notifications            GET /api/dashboard     GET /api/marketplaces     GET /api/health
```

## Tests

```bash
cd backend
../.venv/Scripts/python -m pytest -q
# against PostgreSQL instead of SQLite:
TEST_DATABASE_URL=postgresql+psycopg://user:pw@localhost:5432/pt_test ../.venv/Scripts/python -m pytest -q
```

There are 118 tests covering:
- URL detection, normalisation and safe short-link resolution;
- the Keepa, Amazon-page and Myntra parsers, using trimmed real page fixtures and a Keepa fixture built from the documented format;
- observations: unchanged prices, increases, decreases, failures, sellers that disappear and sizes that become unavailable;
- statistics;
- the scheduler: the 60 s floor (API, service and DB constraint), dynamic intervals, pause / resume / stop, overlap prevention across instances, backoff, rate-limit deferral and restart recovery;
- alerts and deduplication, and the SMTP flow (mocked);
- the REST API end to end;
- Alembic migrations.

No test calls a live marketplace.

## Adding a marketplace

Implement `MarketplaceProvider` (`backend/app/providers/base.py`): `hosts()`, `identify()`, `canonical_url()`, `capabilities()` and `fetch()`, which returns a `ProductSnapshot` of offers and variants. Then register the provider in `app/container.py`. URL detection, storage, statistics, scheduling, alerts and the UI need no changes.
