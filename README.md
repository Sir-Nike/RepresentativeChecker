# RepresentativeChecker

A full-stack **FastAPI + PostgreSQL** installable Progressive Web App (PWA) for assigning, verifying, and auditing pharmaceutical/medical sales representative sample deliveries — with **3-role RBAC**, **multi-medicine doctor visits**, **cross-manager conflict prevention**, and **device GPS + photo proof verification**.

#### Original Video Demo: https://www.youtube.com/watch?v=uvp1VUVtlhE

## Key Features

- **Three-Role Access Control (`Admin`, `Manager`, `Representative`)**:
  - **Admin**: Manages territories/cities (with coordinates & geofence radii), medicines, doctors (with optional clinic GPS), representatives, and user accounts (`admin`, `manager`, `rep`), plus full operational oversight.
  - **Manager**: Assigns single- or multi-medicine visit requirements, inspects uploaded delivery proofs + GPS telemetry, approves/rejects claims, records manual deliveries, and reviews compliance audits. Restricted from mutating directory entities or user accounts.
  - **Representative**: Views assigned visits filtered by status (`Action needed`, `Pending`, `Approved`), uploads receipt/clinic photo proof (JPG, PNG, WEBP, or PDF up to 5 MB) with automatic device GPS capture, resubmits rejected claims, and tracks personal compliance.
- **Multi-Medicine Doctor Visits & Conflict Prevention**:
  - Assign multiple medicines and sample counts for a single doctor visit in one atomic batch (`POST /api/requirements/batch`).
  - Multiple managers can assign requirements to the same representative without stepping on each other: conflicting `(rep, doctor, medicine, date)` assignments are blocked with a `409 Conflict` warning naming the representative and the assigning manager.
- **Device Geolocation + Proof Verification**:
  - Captures device GPS (`latitude`, `longitude`, `accuracy`) alongside delivery proof via the browser Geolocation API.
  - Verifies on-site presence using Haversine distance against clinic coordinates (2 km radius) or territory center (`radius_km`), with a capped accuracy buffer (`0.5 km`) to prevent spoofing.
  - Surfaces **GPS Verified**, **GPS Out of Range**, and **No GPS** badges with OpenStreetMap links in the Verification Queue.
- **Installable Progressive Web App (PWA)**:
  - Installable directly on Desktop (Chrome/Edge), Android, and iOS home screens (`manifest.webmanifest`, service worker `/sw.js`, standalone app window).
- **Built-in Bug Reporting & Admin Inbox**:
  - Any signed-in user can click **Report a bug** to submit issues with auto-detected platform (`Installed app` vs `Website`), device info, exact description, and optional screenshot or screen recording (up to 25 MB) directly into the self-hosted Admin **Bug reports** inbox.
- **PostgreSQL + Parallelized Backend**:
  - Connection-pooled PostgreSQL 16 (`psycopg` v3 + `psycopg_pool`) with row-level `FOR UPDATE` locking, multi-worker Uvicorn support (`WORKERS`), and parallelized compliance report queries (`asyncio.gather`).
  - Zero-config SQLite fallback for offline local development and fast unit tests.

## Project Structure

```text
├── src/rep_checker/
│   ├── app.py          # FastAPI routes, 3-role RBAC, parallel reports, PWA routes
│   ├── auth.py         # scrypt password hashing, SHA3-256 session hashing, magic-byte checks
│   ├── comparison.py   # Compliance comparison & audit engine
│   ├── config.py       # Environment-based configuration (Postgres/SQLite, pool, workers)
│   ├── db.py           # Pooled PostgreSQL + SQLite repository, migrations, GPS verification
│   ├── db_schema.py    # SQLite and PostgreSQL DDL schema definitions
│   ├── schemas.py      # Pydantic request/response models (single & batch requirements)
│   └── static/         # Responsive PWA frontend (HTML, CSS, JS, manifest, service worker, icons)
├── tests/              # Unit, RBAC, geolocation, PWA, and end-to-end API tests
├── docker-compose.yml  # PostgreSQL 16 + FastAPI + Caddy HTTPS reverse proxy
├── Caddyfile           # Automatic HTTPS reverse proxy configuration
├── render.yaml         # Free Render Blueprint (Docker + DB-backed persistent uploads)
├── .github/workflows/  # Automated CI (ruff, pytest, JS syntax, compose validation)
├── Dockerfile          # Non-root production container
├── pyproject.toml
└── .env.example
```

## Quick Start

### Option 1: Docker Compose with PostgreSQL 16 + HTTPS Reverse Proxy (Recommended)

```bash
cp .env.example .env   # keep or customize credentials; SECURE_COOKIES=true by default
docker compose up --build -d
```

Open **`https://localhost`** (served via Caddy HTTPS reverse proxy with `SECURE_COOKIES=true` and HSTS enabled; accept the local self-signed dev cert on `localhost`, or set `SITE_ADDRESS=your.domain.com` in `.env` for automatic Let's Encrypt) and sign in with the default admin account (`shreenikethchess@gmail.com` / `Hello123!`, or your `.env` credentials).

### Option 2: Free Cloud Deploy (Render + Neon — No Credit Card)

1. Create a free PostgreSQL database at **Neon** (`neon.tech`, GitHub sign-in, no card required) and copy its `postgresql://...` connection string.
2. In **Render** (`render.com`, GitHub sign-in, no card required), choose **New → Blueprint** and select this repository (`render.yaml`).
3. Paste your Neon `DATABASE_URL` when prompted and deploy. Render provides automatic HTTPS (`SECURE_COOKIES=true`), and `UPLOAD_STORAGE=db` stores proof photos and bug attachments directly in PostgreSQL so uploads persist across free-tier restarts and redeploys.

### Option 3: Local Development (Python + Virtualenv)

```bash
uv venv
source .venv/bin/activate
uv pip install -e ".[dev]"

# With PostgreSQL:
export DATABASE_URL="postgresql://repchecker:repchecker@localhost:5432/repchecker"
export WORKERS=2
rep-checker

# Or with local SQLite (zero external setup):
rep-checker
```

## Installing as an App (PWA)

- **Desktop (Chrome / Edge / Brave)**: Open the site, click **Install app** in the sidebar (or the install icon in the address bar).
- **Android (Chrome)**: Tap **Install app** in the sidebar or **⋮ → Add to Home screen**.
- **iOS (Safari)**: Tap **Share → Add to Home Screen → Add**.

## Running Tests & Linter

```bash
pytest -v
ruff check .
```

To run the full browser E2E suite (Playwright + Chromium, including offline Service Worker & server-down tests):

```bash
uv pip install -e ".[dev,e2e]"
playwright install chromium
pytest -v -m e2e
```

## Configuration

| Environment Variable | Default | Description |
| --- | --- | --- |
| `DATABASE_URL` | `data/rep_checker.db` | PostgreSQL URL (`postgresql://...`) or local SQLite path |
| `DB_POOL_MIN` / `DB_POOL_MAX` | `2` / `20` | PostgreSQL connection pool sizing per worker |
| `WORKERS` | `1` (`2` in Compose) | Uvicorn worker processes (multi-worker enabled with PostgreSQL) |
| `UPLOAD_DIR` | `data/uploads` | Directory for uploaded delivery proofs when `UPLOAD_STORAGE=local` |
| `UPLOAD_STORAGE` | `local` (`db` in `render.yaml`) | `local` (filesystem) or `db` (store uploads inside PostgreSQL/SQLite for ephemeral PaaS) |
| `ADMIN_EMAIL` | `shreenikethchess@gmail.com` | Initial admin email (created on first startup) |
| `ADMIN_PASSWORD` | `Hello123!` | Initial admin password (`sync: false` in `render.yaml` — change in production!) |
| `SESSION_TTL_HOURS` | `24` | Session lifetime in hours |
| `SECURE_COOKIES` | `false` | Set `true` behind HTTPS to enforce `Secure` cookies and HSTS |
| `HOST` / `PORT` | `0.0.0.0` / `8000` | Server bind address and port |

## Security & Hardening

- **Password & Session Security**: Memory-hard `scrypt` (`N=32768, r=8, p=1`) with 256-bit salts, constant-time verification (including dummy-hash timing-oracle protection), and 256-bit session tokens stored as **SHA3-256** hashes.
- **Distributed Rate Limiting**: Database-backed brute-force protection across all workers and restarts (`login_attempts`).
- **Upload & API Hardening**: Bounded 64 KB chunked upload streaming (5 MB cap), magic-byte signature verification (JPG, PNG, WEBP, PDF), `Content-Security-Policy: sandbox` on served proof files, path-traversal guards, non-root Docker user, and strict security headers (`CSP`, `Permissions-Policy: geolocation=(self)`, `X-Frame-Options: DENY`, `HSTS`).
