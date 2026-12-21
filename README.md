# Price Tracker

A personal price tracker for **Amazon India**, **Myntra**, **Flipkart**, **Decathlon India** and most other online stores that publish standard product data.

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

**New machine?** Jump to [Run it on another machine](#run-it-on-another-machine-step-by-step). It needs only Docker and one command.

See [PLAN.md](PLAN.md) for the assessment, architecture, data-source evaluation and milestone status.

---

## Data sources and their limits

| Marketplace | Source | What is tracked | Requirements |
|---|---|---|---|
| Amazon India | **Keepa API** (`AMAZON_DATA_SOURCE=keepa`, or `auto` when a key is set) | **All live seller offers** Keepa knows for the ASIN: seller, price, shipping, condition, FBA / merchant, Keepa "last seen" time | A paid Keepa subscription. Put your key in `KEEPA_API_KEY`. |
| Amazon India | Public product page (`auto` without a key, or `page`) | **Featured (Buy Box) offer only**: price, MRP, seller, fulfilment, delivery | None. Fragile: Amazon may show a CAPTCHA or change its markup. Those checks are recorded as failures and are never bypassed. |
| Myntra | Public product page (embedded product data, with JSON-LD as a fallback) | **Every size** and every seller Myntra lists for that size: price, MRP, stock | None |
| Flipkart | Public product page (schema.org JSON-LD) | **Featured offer only**: price, MRP, delivery charge when listed, stock | None. `flipkart.com` product links and `fkrt.it` short links. |
| Decathlon India | Public product page (schema.org JSON-LD) | Product price and stock (variants when the page lists them) | None |
| Any other store ("Other store") | Public product page: schema.org `Product` / `ProductGroup` JSON-LD, falling back to Open Graph `product:price` tags | Price, MRP, stock and per-variant prices when the page publishes them | The page must publish structured price data in **INR**. Only public internet addresses are fetched; redirects to other sites are refused. |

**Other stores: what works and what doesn't** (checked 20 Dec 2026 with a plain request, nothing bypassed):
- **Works:** Flipkart, Decathlon, and brand stores that publish schema.org product data (for example PUMA India). Many Shopify-based Indian D2C brands also publish it.
- **Blocked by the store:** AJIO, Nykaa, Nykaa Fashion, Croma, Reliance Digital, Meesho, Bewakoof, Lenskart and BigBasket answer automated requests with "403 Forbidden". The app reports this clearly and does **not** try to get around it, so these stores can't be tracked.
- **No structured price data:** Tata CLiQ, Snapdeal, JioMart and FirstCry render prices with JavaScript only, so the app says "no product data found".
- **Quick commerce (Blinkit, Zepto, Swiggy Instamart, BigBasket Now, Dunzo):** not supported. Their prices and stock depend on your delivery location and are only available inside a logged-in app session, so there is no public product page to check. Links from these apps are refused with that explanation.

Stores change their sites often; if a store starts blocking or stops publishing price data, checks are recorded as failures (never as a fake price) and the execution log shows why.

The UI always shows which source and coverage apply to a product. When a product uses the featured-offer-only source, the app never claims to track all sellers.

**Freshness.** A 1-minute schedule does not make a source refresh every minute. Each observation stores two times: when we checked, and the source's own timestamp where one exists (for example, Keepa's `lastSeen`).

**Keepa cost.** Each check with `offers=20` costs about 13 Keepa tokens. When tokens run out, checks are *deferred* until Keepa's refill time rather than counted as failures. Choose intervals that fit your token plan.

> **Not yet verified live:** the Keepa integration was built from Keepa's published API model and is unit-tested against mocked responses. It has not been run against a real key. Run one product with your key before relying on it.

---

## Run it on another machine (step by step)

The quickest setup: install Docker, run one command, then finish setup in the browser. You don't need Git, Python, Node.js or a copy of this repository. The app runs from the prebuilt images that GitHub Actions publishes.

**What you need**
- **A 64-bit Intel/AMD computer**: Windows 10/11, macOS or Linux. Apple Silicon Macs also work, through Docker's emulation.
- **About 2 GB of free disk space** and an internet connection.
- **Optional, for email alerts:** a Gmail account with 2-Step Verification turned on.

### Step 1: Install Docker

| System | How |
|---|---|
| Windows 10/11 | Install [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/). Accept the WSL 2 option if asked, restart if asked, then open Docker Desktop and wait until it shows **Engine running**. |
| macOS | Install [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/) and open it once. |
| Linux | Install [Docker Engine](https://docs.docker.com/engine/install/) (for example `curl -fsSL https://get.docker.com \| sh`), then run `sudo usermod -aG docker $USER` and log out and back in. |

To check it works, open a terminal (PowerShell on Windows) and run both commands. Each should print a version:

```bash
docker --version
docker compose version
```

### Step 2: Run the installer

**Windows:** open **PowerShell** (not as administrator) and run:
```powershell
irm https://raw.githubusercontent.com/pusalabhuvansaikrishna/pricetracker/main/install.ps1 | iex
```

**Linux / macOS:** open a terminal and run:
```bash
curl -fsSL https://raw.githubusercontent.com/pusalabhuvansaikrishna/pricetracker/main/install.sh | sh
```

The first run downloads the images (a few hundred MB), so it takes a few minutes. It finishes with:

```
==> Price Tracker is running: http://localhost:3000
```

The installer does four things:
1. Creates a `pricetracker` folder in your home directory and downloads [`deploy/compose.yaml`](deploy/compose.yaml) into it.
2. Creates `.env` with a random database password. This happens only the first time, and the file is never overwritten.
3. Pulls the prebuilt images from GitHub Container Registry and starts PostgreSQL, the backend and the frontend.
4. Waits until the app reports healthy, then prints the URL.

### Step 3: Open the app

Go to **http://localhost:3000** in your browser. The containers restart automatically after a reboot, as long as Docker starts with your computer. Docker Desktop has a setting for this.

### Step 4: Set up email alerts

Gmail needs an **App Password**, not your normal password.

1. Turn on [2-Step Verification](https://myaccount.google.com/signinoptions/twosv) for your Google account.
2. Open [App passwords](https://myaccount.google.com/apppasswords), create one named "Price Tracker" and copy the 16-character password. The spaces don't matter.
3. In the app, open **Settings → Email alerts** and fill in:

   | Field | Value |
   |---|---|
   | SMTP username | your Gmail address, e.g. `you@gmail.com` |
   | SMTP password | the 16-character App Password |
   | From address | the same Gmail address |
   | Default recipients | where alerts should go. Comma-separate several addresses. Each product can override this. |

   Leave the SMTP server (`smtp.gmail.com`), port (`587`) and STARTTLS (on) as they are.
4. Click **Save changes**, then **Send test email** and check your inbox (and the spam folder).

Passwords and keys saved here are stored encrypted and never shown again.

### Step 5 (optional): Get all Amazon sellers with Keepa

Without a key, Amazon products track only the featured (Buy Box) offer. Myntra works fully without one.

With a [Keepa](https://keepa.com/#!api) API subscription, paste the key in **Settings → Amazon data**, click **Test the key you typed**, then **Save changes**. Checking a key uses no Keepa tokens.

### Step 6: Track something

On the **Dashboard**:
1. Paste a product link (Amazon.in, Myntra, Flipkart, Decathlon or another store).
2. Check the preview, choose how often to check, and optionally enter alert emails.
3. Click **Confirm & track**.

Then, on the product page, add alerts such as a target price, a percentage drop or a seller coming back in stock. Each alert can email you once, or remind you every hour or every day while it stays true.

### Everyday commands

| Task | Windows (PowerShell) | Linux / macOS |
|---|---|---|
| Update to the newest version (data is kept) | `powershell -ExecutionPolicy Bypass -File $HOME\pricetracker\install.ps1 update` | `sh ~/pricetracker/install.sh update` |
| Stop | `... install.ps1 stop` | `sh ~/pricetracker/install.sh stop` |
| Start again | `... install.ps1 start` | `sh ~/pricetracker/install.sh start` |
| Status / live logs | `... install.ps1 status` / `logs` | `sh ~/pricetracker/install.sh status` / `logs` |
| Uninstall, keeping data | `cd $HOME\pricetracker; docker compose down` | `cd ~/pricetracker && docker compose down` |
| Uninstall and **delete all data** | `cd $HOME\pricetracker; docker compose down -v` | `cd ~/pricetracker && docker compose down -v` |

### Install options

Set these as environment variables before the first install:

| Variable | Purpose | Default |
|---|---|---|
| `PRICETRACKER_PORT` | Web port | `3000` |
| `PRICETRACKER_DIR` | Install folder | `~/pricetracker` |
| `PRICETRACKER_TAG` | Image tag, e.g. `sha-<commit>` to pin a version | `latest` |
| `BIND_ADDRESS` | `127.0.0.1` makes it reachable from this computer only. `0.0.0.0` makes it reachable from other devices on your network. | `127.0.0.1` |

Examples:
- **Linux/macOS:** `curl -fsSL .../install.sh | PRICETRACKER_PORT=8080 sh`
- **Windows:** run `$env:PRICETRACKER_PORT=8080` first, then the `irm ... | iex` command.

After installing, you can change these values in `~/pricetracker/.env`, then run the `update` command.

**Opening it from your phone or another computer:** install with `BIND_ADDRESS=0.0.0.0`, allow the port through the firewall, and open `http://<this-computer's-IP>:3000`. The app has **no login**, so anyone on that network can use it. Only do this on a network you trust, and never expose it directly to the internet.

### Installing without the script

If you'd rather not pipe a script into your shell, download `install.sh` / `install.ps1`, read it, and run it from the file. Or do it by hand:

1. Create a folder and put [`deploy/compose.yaml`](deploy/compose.yaml) in it.
2. Create a `.env` file next to it containing `POSTGRES_PASSWORD=<a long random string>`.
3. Run `docker compose up -d` in that folder.

### Moving to a new machine with your data

Run these in the install folder:

```bash
# old machine
docker compose exec -T db pg_dump -U pricetracker --clean --if-exists pricetracker > backup.sql
# new machine, after installing; copy backup.sql over first
docker compose exec -T db psql -q -U pricetracker pricetracker < backup.sql
docker compose restart backend
```

Products, history, alerts and notifications carry over. Passwords and keys saved on the Settings page are encrypted with a key that stays on the old machine, so enter them again on the new one.

### Troubleshooting

| Problem | Fix |
|---|---|
| "Docker is installed but not running" | Start Docker Desktop and wait for **Engine running**. On Linux, run `sudo systemctl start docker`. |
| "permission denied … docker.sock" (Linux) | Run `sudo usermod -aG docker $USER`, then log out and back in. |
| "port is already allocated" | Something else is using port 3000. Reinstall with `PRICETRACKER_PORT=8080`, or change it in `.env` and run `update`. |
| "running scripts is disabled" (Windows) | Use the `irm … \| iex` command, or run the file with `powershell -ExecutionPolicy Bypass -File install.ps1`. |
| "did not report healthy within 3 minutes" | Run the `logs` command. The backend logs explain database or startup problems. |
| Test email fails with an authentication error | Use an **App Password**, not your Gmail password, and make sure 2-Step Verification is on. |
| Amazon shows only one offer | That's expected without Keepa (see Step 5). |

## Run from source (Docker, for development)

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

## Start it locally with one command (no Docker)

Needs **Python 3.11+** and **Node.js** (LTS). From the project folder:

- **Windows:** double-click `start.bat`, or run `.\start.bat`
- **macOS / Linux:** `./start.sh`

The first run sets everything up: the Python environment, the backend and web packages, the database (SQLite in `backend/data/`) and the web build. That takes a few minutes. Later runs start in a few seconds. The web app is rebuilt only when its code has changed.

The app opens at http://localhost:3000. Press **Ctrl+C** in that window to stop it. Backend logs go to `backend/data/backend.log`.

Options: `-Port 3001 -BackendPort 8001 -NoBrowser -Rebuild` on Windows, or `--port 3001 --backend-port 8001 --no-browser --rebuild` on macOS / Linux.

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

### Settings page (easiest)

Open **Settings** in the app to set up email (Gmail SMTP and App Password, default recipients), the Amazon data source and Keepa key, and the app URL. Changes apply immediately, without a restart. The page has buttons to send a test email and to check a Keepa key; checking a key uses no Keepa tokens.

- **Precedence:** a value saved on the Settings page overrides the environment variable of the same name. **Reset** removes the saved value, so the `.env` value or the default applies again. Each field shows where its current value comes from.
- **Secrets:** the SMTP password and Keepa key are encrypted (Fernet) before they are stored in the database. The API never returns them; the page only shows whether they are set.
- **Encryption key:** taken from `SETTINGS_ENCRYPTION_KEY` if set. Otherwise it is generated once into `DATA_DIR/settings.key` (`backend/data/` locally, or the `backend-data` volume in Docker). If that key is lost, saved secrets can't be decrypted: the page says so, and you enter them again.
- **No login:** the app has no authentication, so anyone who can open it can change these settings. Docker Compose binds it to `127.0.0.1` only; keep it that way, or put it behind authentication before exposing it. Requests that change data are refused when they come from another website.

Infrastructure settings (database URL, CORS, scheduler sizing, request spacing) stay environment-only.

### Environment variables

All settings can also come from environment variables or `.env`. See [.env.example](.env.example) for the full list. Secrets are never returned by the API or sent to the frontend.

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | SQLAlchemy URL, e.g. `postgresql+psycopg://user:pw@host:5432/db` |
| `AMAZON_DATA_SOURCE` | `auto` \| `keepa` \| `page` |
| `KEEPA_API_KEY`, `KEEPA_OFFERS`, `KEEPA_UPDATE_HOURS` | Keepa settings |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `EMAIL_FROM` | Gmail SMTP. Use a Google **App Password** (requires 2-Step Verification). |
| `EMAIL_TO` | Default recipient(s), comma-separated. Used for products that have no alert emails of their own. |
| `PUBLIC_APP_URL` | Base URL used for links in alert emails |
| `DATA_DIR`, `SETTINGS_ENCRYPTION_KEY` | Where the generated encryption key for Settings-page secrets is stored, or an explicit Fernet key |
| `DEFAULT_INTERVAL_SECONDS`, `SCHEDULER_MAX_WORKERS`, `SCHEDULER_TICK_SECONDS` | Scheduler tuning |
| `AMAZON_PAGE_MIN_SPACING_SECONDS`, `MYNTRA_MIN_SPACING_SECONDS` | Minimum gap between requests to the same marketplace |

## Using it

1. **Add a product.** Paste a link on the Dashboard or the Products page. To add many at once, open **Add several links at once** on the Products page and paste up to 15 links, one per line. Messy links work, including tracking parameters, `amzn.in` short links and "Check this out… https://…" share text. You see a preview first: price, sizes, data coverage and any warnings. Choose an interval and confirm. Pasting a product that is already tracked opens the existing product.
2. **Product page.** This page shows:
   - a **Deal check**: whether today's price is the lowest seen, close to the 90-day low, typical or above usual, with the 30-day low, 90-day low, typical (median daily) price and 90-day high. It is based only on prices this app has recorded and says "Gathering data" until there are at least 3 days of history. It also warns when the listed MRP went up without the selling price dropping, a common way to make a discount look bigger;
   - current, all-time and average prices, and the change since the previous observation;
   - an interactive chart for 24H / 7D / 30D / 90D / All, as Overall, By seller or By size;
   - the Amazon seller comparison table, which you can sort and in which the cheapest offer is highlighted;
   - the Myntra size selector, where each size has its own price, sellers and history;
   - monitoring controls and alerts;
   - recent observations and the execution log, which includes failures;
   - **Export CSV**: the full price history (one row per successful check) as a spreadsheet-safe CSV file.
3. **Monitoring.** You can start, pause, resume, stop, check now, change the interval, and choose which price is the product's headline: the cheapest eligible offer, the featured offer, a specific seller or a specific size. Changes take effect without a restart.
4. **Alerts:**
   - target price;
   - percentage drop, measured from the highest price since the alert was created or last fired;
   - cheapest seller changed;
   - seller unavailable;
   - seller available again;
   - **back in stock**: for the whole product (any size) or for specific sizes you pick; one alert per size;
   - **out of stock**: the same, the other way round.

   Each product has its own **alert emails** (set when adding it, editable on the product page, with a "Send test" button). When the list is empty, `EMAIL_TO` is used.

   Each alert has a **frequency**:
   - **Once** (default): it emails once per event. A target alert re-arms only after the price rises above the target again.
   - **Every hour / Every day while true**: after firing, it sends reminders while the condition still holds (price still at or below the target or drop threshold, or the seller still unavailable or available). Reminders stop when the condition clears. They are sent on monitoring checks, so they cannot be more frequent than the check interval. A cheapest-seller change is a one-off event and is always "once".

   Every alert and reminder appears under **Notifications**, together with its recipients and delivery status. Open one to see the email exactly as it was sent.

   **Alert emails** are HTML in the app's dark theme, with a plain-text fallback for clients that don't show HTML. Each email has:
   - the product image, title, marketplace, seller and size;
   - the price now, with the previous price and the change;
   - the average, lowest and highest tracked prices (with dates) and the MRP when the marketplace reports it;
   - buttons for the marketplace product page and the price history in the app.

   Test emails use the same template. Settings has **Preview the email design**, which shows it without sending anything.

5. **Daily summary email (opt-in).** Turn it on under **Settings → Daily summary**, pick a time and time zone (default 08:00 Asia/Kolkata) and, optionally, the recipients (otherwise `EMAIL_TO`). Once a day it sends one email listing every tracked product: price drops first, then increases, products that went out of stock, and unchanged ones, with the change in rupees and percent and a note when a product hit a new all-time low. Settings also has **Send summary now** and **Preview summary**. It is sent once per day at most, even with several app instances.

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
GET    /api/products/{id}/insights               deal check (based on recorded prices only)
GET    /api/products/{id}/history.csv            full price history as CSV
GET    /api/products/{id}/offers/{offer_id}/history
GET    /api/products/{id}/variants/{variant_id}/history
POST   /api/products/{id}/monitor/start | pause | resume | stop
PATCH  /api/products/{id}/monitor/config     {interval_seconds>=60, tracking_target, target_seller_id, target_variant_id}
POST   /api/products/{id}/check              run a check now
POST   /api/products/{id}/alerts     GET /api/products/{id}/alerts
PATCH  /api/alerts/{id}              DELETE /api/alerts/{id}
PATCH  /api/products/{id}            (alert_emails)
GET    /api/settings                 PUT /api/settings   (secrets write-only)
POST   /api/settings/test-email      POST /api/settings/test-keepa
POST   /api/settings/send-summary    GET  /api/settings/summary-preview
POST   /api/products/{id}/test-email
GET    /api/notifications            GET /api/dashboard     GET /api/marketplaces     GET /api/health
```

## Tests

```bash
cd backend
../.venv/Scripts/python -m pytest -q
# against PostgreSQL instead of SQLite:
TEST_DATABASE_URL=postgresql+psycopg://user:pw@localhost:5432/pt_test ../.venv/Scripts/python -m pytest -q
```

The tests cover:
- URL detection, normalisation and safe short-link resolution;
- the Keepa, Amazon-page and Myntra parsers, using trimmed real page fixtures and a Keepa fixture built from the documented format;
- the structured-data parser and the Flipkart, Decathlon and "Other store" providers (real trimmed fixtures), including refusal of private / local addresses, cross-site redirects and quick-commerce links;
- stock alerts, the daily summary and the deal check;
- observations: unchanged prices, increases, decreases, failures, sellers that disappear and sizes that become unavailable;
- statistics;
- the scheduler: the 60 s floor (API, service and DB constraint), dynamic intervals, pause / resume / stop, overlap prevention across instances, backoff, rate-limit deferral and restart recovery;
- alerts and deduplication, and the SMTP flow (mocked);
- the REST API end to end;
- Alembic migrations.

No test calls a live marketplace.

## Adding a marketplace

Implement `MarketplaceProvider` (`backend/app/providers/base.py`): `hosts()`, `identify()`, `canonical_url()`, `capabilities()` and `fetch()`, which returns a `ProductSnapshot` of offers and variants. Then register the provider in `app/container.py`. For a store whose pages publish schema.org JSON-LD, subclass `StructuredStoreProvider` (`app/providers/structured/provider.py`) instead; Flipkart and Decathlon are small subclasses of it. URL detection, storage, statistics, scheduling, alerts and the UI need no changes.
