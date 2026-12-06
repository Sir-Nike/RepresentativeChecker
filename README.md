# RepresentativeChecker

A FastAPI + SQLite web application for assigning, verifying, and auditing pharmaceutical/medical sales representative sample deliveries.

#### Original Video Demo: https://www.youtube.com/watch?v=uvp1VUVtlhE

## Features

- **Role-Based Login (`Manager` & `Representative`)**: Session-based authentication with `scrypt` password hashing.
- **Representative Portal**:
  - View assigned delivery requirements and their verification status (`Not Submitted`, `Pending Review`, `Approved`, `Rejected`).
  - Claim completed deliveries by uploading proof (JPG, PNG, WEBP photo or PDF receipt, up to 5 MB) with notes.
  - Resubmit proof if a manager rejects a submission, and track personal compliance.
- **Manager Verification & Audit Dashboard**:
  - **Pending Reviews**: Inspect uploaded proof images/PDFs side-by-side with required vs. claimed details; approving a claim automatically logs the verified transaction.
  - **Compliance Reports**: Compares requirements against verified transactions across all doctors (including unvisited doctors), highlighting fulfilled targets, missing deliveries, date mismatches, partial mismatches, and extra deliveries.
  - **Directory & Accounts**: Manage locations, medicines, doctors, representatives, and user accounts.
- **REST API (`/api/*`) & OpenAPI Docs (`/docs`)** + **Docker Deployment**.

## Project Structure

```text
├── src/rep_checker/
│   ├── app.py          # FastAPI routes, RBAC dependencies & static serving
│   ├── auth.py         # scrypt password hashing & session token generation
│   ├── comparison.py   # Compliance comparison logic
│   ├── config.py       # Environment-based configuration
│   ├── db.py           # SQLite schema & CRUD/claims repository
│   ├── schemas.py      # Pydantic request/response models
│   └── static/         # HTML, CSS, and JS frontend (Login, Manager, Rep)
├── tests/              # Unit and end-to-end API tests
├── Dockerfile
├── pyproject.toml
└── .env.example
```

## Local Setup

```bash
# Create a virtual environment and install dependencies
uv venv
source .venv/bin/activate
uv pip install -e ".[dev]"

# Run the web server
rep-checker
# or: uvicorn rep_checker.app:app --reload
```

Open `http://localhost:8000` and sign in with the default manager account (`admin` / `admin123`, configurable via environment variables). From **Directory & Accounts**, add locations, medicines, doctors, and representatives (with their own login credentials).

## Running Tests

```bash
pytest
```

## Configuration

| Environment Variable | Default | Description |
| --- | --- | --- |
| `DATABASE_PATH` | `data/rep_checker.db` | Path to the SQLite database file |
| `UPLOAD_DIR` | `data/uploads` | Directory for uploaded delivery proofs |
| `ADMIN_USERNAME` | `admin` | Initial manager username (created on first startup) |
| `ADMIN_PASSWORD` | `admin123` | Initial manager password (change in production!) |
| `SESSION_TTL_HOURS` | `24` | Session lifetime in hours |
| `SECURE_COOKIES` | `false` | Set `true` behind HTTPS to enforce `Secure` cookies and HSTS |
| `HOST` | `0.0.0.0` | Server bind address |
| `PORT` | `8000` | Server port |

## Security & Post-Quantum Readiness

- **Password Hashing**: Memory-hard `scrypt` (`N=32768, r=8, p=1`) with **256-bit** random salts and **512-bit** derived keys, verified in constant time (`hmac.compare_digest`).
- **Session Security**: **256-bit** CSPRNG tokens (128-bit post-quantum entropy against Grover's algorithm) stored hashed with **SHA3-256** in SQLite so a database leak cannot hijack active sessions.
- **Upload & API Hardening**: Magic-byte signature verification on uploaded proofs (JPG, PNG, WEBP, PDF), 5 MB size cap, login brute-force rate limiting, and strict security headers (`CSP`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, and `HSTS` when `SECURE_COOKIES=true`).
- **Transport (Hybrid PQ-TLS)**: In production, terminate TLS at a reverse proxy (e.g., Caddy, Nginx with OpenSSL 3.5+, Cloudflare, or Fly.io) with **hybrid post-quantum key exchange (`X25519MLKEM768` / ML-KEM-768)** enabled and set `SECURE_COOKIES=true`.

## Docker Deployment

```bash
docker build -t representative-checker .
docker run -p 8000:8000 \
  -e ADMIN_PASSWORD="your-strong-password" \
  -v rep_checker_data:/app/data \
  representative-checker
```
