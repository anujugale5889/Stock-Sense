<div align="center">
<a id="stock-sense"></a>

<br />

<img src="public/logos/emerald-dark.png" alt="STOCK SENSE Logo" width="104" />

<h1>STOCK SENSE</h1>

<p>
  <strong>Medicine Supply Intelligence</strong><br />
  <sub>Predict Shortages &nbsp;·&nbsp; Prevent Wastage &nbsp;·&nbsp; Ensure Clinical Availability</sub>
</p>

<p>
  <img src="https://img.shields.io/badge/React-19-0f172a?style=flat-square&logo=react&logoColor=10b981" alt="React 19" />
  <img src="https://img.shields.io/badge/TypeScript-5.7-0f172a?style=flat-square&logo=typescript&logoColor=10b981" alt="TypeScript 5.7" />
  <img src="https://img.shields.io/badge/Vite-8-0f172a?style=flat-square&logo=vite&logoColor=10b981" alt="Vite 8" />
  <img src="https://img.shields.io/badge/Tailwind%20CSS-v4-0f172a?style=flat-square&logo=tailwindcss&logoColor=10b981" alt="Tailwind CSS v4" />
  <img src="https://img.shields.io/badge/FastAPI-Python%203.12-0f172a?style=flat-square&logo=fastapi&logoColor=10b981" alt="FastAPI Python 3.12" />
  <img src="https://img.shields.io/badge/SQLite-Alembic%200003-0f172a?style=flat-square&logo=sqlite&logoColor=10b981" alt="SQLite Alembic 0003" />
  <img src="https://img.shields.io/badge/Pytest-54%20Passed-065f46?style=flat-square" alt="54 Pytest Tests Passed" />
</p>

<p>
  <a href="#overview">Overview</a> &nbsp;·&nbsp;
  <a href="#workspaces">Workspaces</a> &nbsp;·&nbsp;
  <a href="#architecture">Architecture</a> &nbsp;·&nbsp;
  <a href="#data-pipeline--forecasting-methodology">Methodology</a> &nbsp;·&nbsp;
  <a href="#security--production-limitations">Security</a> &nbsp;·&nbsp;
  <a href="#quick-start">Quick Start</a> &nbsp;·&nbsp;
  <a href="#verification--testing">Verification</a>
</p>

<br />

</div>

---

## Overview

Primary health centres and regional medical depots operate under tight supply margins where inventory tools routinely break down in three critical ways:

1. **Demand Censoring Blindness** — Standard averages treat days with zero or rationed dispensing during a stockout as low patient demand, systematically under-ordering future replenishment.
2. **Batch & Expiry Opacity** — Aggregate counts hide quarantined, expired, and short-dated lots that distort usable stock on hand and block safe inter-facility transfers.
3. **Unaccountable Automation** — Black-box forecasts and unguarded auto-reordering risk silent stock movements or false confidence when historical data goes stale or lacks sufficient evidence.

**STOCK SENSE** unifies real operational batch ledgers, conservative demand estimation, episode-level root-cause attribution, FEFO (First-Expired, First-Out) expiry monitoring, and human-authorized procurement and redistribution inside one fast, dark/light workspace.

---

## Workspaces

Eight operational workspaces backed directly by live FastAPI endpoints ([router.py](backend/app/api/router.py)) and a unified client ([client.ts](src/api/client.ts)) that validates response shapes and reports export failures, paired with Command Palette navigation (`Ctrl/Cmd + K`), first-time display-name personalization, and four curated visual themes:

| Workspace | Operational Capabilities | Primary Endpoints |
| :--- | :--- | :--- |
| **Overview** | Time-aware operator greeting, network stock KPIs, active shortage watchlist, recent workspace activity, and snapshot freshness notices. | `GET /api/dashboard/overview`<br />`GET /api/dashboard/snapshot-status` |
| **Inventory** | Facility & medicine stock balances, FEFO lot visibility, immutable historical records, transaction ledger history, and controlled stock receipt entry. | `GET /api/inventory`<br />`GET /api/batches`<br />`GET /api/inventory/transactions`<br />`POST /api/inventory/receive` |
| **Demand Forecast** | Operational trailing 28-day baseline estimates, censoring-aware observation eligibility, adjustable horizon, `insufficient_evidence` guards, and staleness warnings. Historical ML backtests compare NumPy ridge regression with the baseline using chronological splits. | `GET /api/consumption`<br />`GET /api/forecast`<br />`GET /api/forecast/backtest` |
| **Stockout Intelligence** | Facility × medicine shortage risk watchlist, days-of-stock cover indicators, and historical episode attribution captured strictly at episode opening (`open_start`). | `GET /api/stockouts` |
| **Expiry Intelligence** | Quarantined, expired, 30-day, and 60-day batch cohorts with human inspection timestamp logging (`review`) that never auto-modifies stock counts. | `GET /api/expiry`<br />`POST /api/expiry/batches/{batch_id}/review` |
| **Procurement Planner** | Two-stage depot-earmarked replenishment drafts (`confirm_submit: true`), supplier PO tracking, and donor-safe inter-facility transfer authorization/rejection. | `GET /api/procurement/recommendations`<br />`GET/POST/PATCH/DELETE /api/procurement/drafts`<br />`GET /api/purchase-orders`<br />`GET /api/redistribution/recommendations`<br />`POST /api/transfers/{recommend, authorise, reject}` |
| **Reports** | Live operational summaries across 7 dataset views and formula-injection-protected UTF-8 CSV downloads (`=`, `+`, `-`, `@`, `\t`, `\r` neutralized). | `GET /api/reports/summary`<br />`GET /api/reports/export`<br />`GET /api/activity` |
| **Settings** | Local display-name preferences, 4 theme modes (`Emerald Dark`, `Emerald Light`, `Ice Blue Dark`, `Ice Blue Light`), session notification controls, and safe runtime metadata. | `GET /api/settings/info` |

---

## Architecture

```mermaid
flowchart LR
    UI["React 19 + TypeScript SPA<br/>8 Workspaces · Tailwind CSS v4"] -->|HTTPS / Fetch| MW["FastAPI Middleware<br/>CORS · Security Headers · 256 KB Limit<br/>In-Memory Rate Limiter · Operator Key"]
    MW --> API["Operational Routers & Services<br/>Overview · Inventory · Forecast · Stockouts<br/>Expiry · Procurement · Transfers · Reports"]
    API -->|NullPool SQLAlchemy 2| DB[("SQLite Ledger<br/>stock_sense.db<br/>Alembic 0003")]
    PIPE["Pipeline CLI<br/>verify · inspect · initialize"] -->|Online Backup &amp; Hashes| BAK[("Pre-Migration Backups<br/>backend/data/backups/")]
    PIPE -.->|Strict Isolation| GT[("Isolated Ground Truth CSV<br/>10,800 Synthetic Rows<br/>Never Exposed to API")]

    style UI fill:#0b1313,stroke:#10b981,color:#e2e8f0
    style MW fill:#0b1313,stroke:#14b8a6,color:#e2e8f0
    style API fill:#0b1313,stroke:#10b981,color:#e2e8f0
    style DB fill:#071110,stroke:#10b981,color:#e2e8f0
    style PIPE fill:#0b1313,stroke:#38bdf8,color:#e2e8f0
    style BAK fill:#0b1313,stroke:#64748b,color:#e2e8f0
    style GT fill:#1f1215,stroke:#f43f5e,color:#fecdd3
```

### Technology Stack

| Layer | Technology | Implementation Details |
| :--- | :--- | :--- |
| **Frontend** | React 19, TypeScript 5.7, Vite 8.1.7, Tailwind CSS v4 | Strict TSX typing, custom SVG telemetry charts ([Chart.tsx](src/Chart.tsx)), hash workspace routing, error boundaries, and `@tailwindcss/vite`. |
| **Backend** | Python 3.12, FastAPI, Pydantic v2 (`extra="forbid"`) | Typed response schemas ([schemas/](backend/app/schemas)), structured JSON error handlers, and modular service layer ([services/](backend/app/services)). |
| **Database** | SQLite, SQLAlchemy 2, Alembic | `NullPool` concurrency safety ([session.py](backend/app/db/session.py)), `0003_operational_inventory_ledger` schema, `PRAGMA foreign_keys=ON`, and optional `?mode=ro` + `PRAGMA query_only=ON`. |
| **Data Engine** | NumPy 2, Pandas 2 | Deterministic 450-day network simulation (`5` facilities, `6` medicines, `3` suppliers), baseline fingerprinting, and AST-verified ground-truth isolation. |
| **Toolchain** | Node 22, pnpm 10.34.3, `oxfmt`, Pytest 8 | Managed runtime versions in [.mise.toml](.mise.toml); full disposable-SQLite backend test suite ([tests/](backend/tests)). |

---

## Data Pipeline & Forecasting Methodology

### Deterministic Supply Simulation & Baseline Verification
- **450-Day Operational Snapshot**: Terminates at operational snapshot date `2026-06-26` with `13,500` immutable `daily_consumption` rows across 11 operational SQLite tables (`facilities`, `medicines`, `suppliers`, `inventory_batches`, `inventory_transactions`, `purchase_orders`, `stock_transfers`, `daily_consumption`, `stockout_events`, `procurement_draft_items`, `activity_logs`).
- **Dual-Layer Pipeline Verification** ([pipeline.py](backend/app/data_gen/pipeline.py)): `python -m app.data_gen.pipeline verify` uses strict `?mode=ro` connections to confirm immutable baseline SHA-256 parity (`eb498e9e...` operational baseline fingerprint; `cb5a836f...` simulation fingerprint) while allowing live operational additions (such as submitted drafts, inventory receipts, batch reviews, and audit logs) checked via integrity and foreign-key constraints.
- **Strict Ground-Truth Isolation**: Synthetic latent demand and unmet units (`10,800` rows in `backend/data/ground_truth/synthetic_ground_truth.csv`) remain strictly outside database tables, operational schemas, forecasting modules, and API outputs, enforced continuously by AST and signature inspection tests.

### Conservative Baseline Demand Estimation
- **Operational Eligibility Heuristics**: Evaluates trailing 28-day PHC dispensing rates while excluding district depots (zero direct dispensing), days with `usable_closing_stock <= 0`, active `StockoutEvent` intervals, and post-stockout boundary days.
- **Residual Censoring Honesty**: Results are explicitly labeled as **operational baseline estimates** rather than true latent demand, returning `accuracy_evaluated: false`, `is_stale_snapshot` staleness warnings past `2026-06-26`, and `"insufficient_evidence"` whenever fewer than 3 eligible observations exist.
- **Historical ML Backtest** (`GET /api/forecast/backtest`): A deterministic NumPy ridge-regression model uses eligible lag-1/2/7 dispensing, a lagged 7-observation mean, and weekday seasonality. Per medicine/facility series with at least 30 eligible observations, the oldest 80% is training data and the newest 20% is a rolling one-step test period; forecasts are evaluated against the operational trailing 28-calendar-day eligible mean. ML and baseline metrics use the same paired test dates, with the paired observation count returned explicitly. MAPE excludes and counts zero-demand targets. Results are labeled **HISTORICAL BACKTEST ON SIMULATED DATA** and are not real-world clinical or hospital validation. This read-only endpoint does not access or modify ground-truth artifacts or historical records.
- **Dated Incoming Supply**: Purchase orders are credited only when their expected delivery date precedes estimated depletion. Transfers require an authorization and dispatch timestamp; arrival is estimated from destination transit days, and overdue, late, same-day, and unverified units do not reduce shortage risk. Cancellation/rejection timestamps and transfer arrival timestamps are not stored, so historical state for those transitions cannot be reconstructed; explanations call out this limitation.
- **Point-in-Time Stockout Attribution**: Episodes attribute root causes (`supplier_delay`, `under_order`, `expiry_quarantine`, `demand_spike`, `insufficient_evidence`) strictly using state observable at episode opening (`open_start`), preventing future-data leakage.

### Human-in-the-Loop Controls
- **No Silent Mutations**: Batch expiry reviews log human inspection timestamps without modifying quantities; purchase draft submissions require explicit `confirm_submit: true`; inter-facility transfer creation and authorization/rejection enforce donor FEFO margins (`7` days) and safety reserves (`14` days) with explicit `confirm: true`.

---

## Security & Production Limitations

### Verified Security Controls
- **Constant-Time Operator Auth**: Supports optional `STOCK_SENSE_OPERATOR_API_KEY` (`Bearer` or `X-Operator-Key` via `hmac.compare_digest` in [security.py](backend/app/core/security.py)) across `POST`/`PATCH`/`DELETE` routes; production startup ([config.py](backend/app/core/config.py)) rejects missing/short keys (`< 32` characters), rejects wildcard CORS origins, and disables Swagger `/docs`, `/redoc`, and `/openapi.json`.
- **HTTP & Request Protections**: Enforces `262,144`-byte (`256 KB`) body size limits (`HTTP 413`), strict explicit CORS origins (`allow_credentials=False`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, strict API `Content-Security-Policy`, and conditional HSTS ([main.py](backend/app/main.py)).
- **Export & Read-Only Safety**: Neutralizes leading `=`, `+`, `-`, `@`, `\t`, and `\r` formula prefixes in CSV exports ([report_service.py](backend/app/services/report_service.py)); enforces SQLite driver-level `?mode=ro` + `PRAGMA query_only=ON` when `STOCK_SENSE_READ_ONLY_MODE=true`.
- **Environment Hygiene**: Only non-secret placeholders appear in [.env.example](.env.example) and [backend/.env.example](backend/.env.example); zero credentials or private keys exist in source files or built client bundles.

### Honest Production Limitations
- **Single Shared Operator Key**: No per-user identity, passwordless/OIDC login, session cookies, or multi-role RBAC exist yet; multi-user authentication must be added before public deployment.
- **Process-Local Rate Limiting**: The built-in sliding-window limiter (`30/min` mutations, `20/min` report exports/summaries, `300/min` reads) stores counters in local Python memory and resets on restart; multi-worker deployments require a shared external store (e.g., Redis).
- **Local Single-Writer Database**: SQLite suits single-node local verification; concurrent high-throughput production hosting should migrate to PostgreSQL with row-level locking.

---

## Quick Start

### 1. Prerequisites
- **Node.js 22+** and **pnpm 10.34.3** (via `corepack enable`) — matches [.mise.toml](.mise.toml)
- **Python 3.12+** with virtual environment support

### 2. Installation & Environment Templates

```powershell
# Frontend dependencies (uses pnpm-lock.yaml)
pnpm install --frozen-lockfile

# Backend Python virtual environment & packages
python -m venv backend\.venv
.\backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt

# Optional environment configuration (placeholders only; never commit .env files)
Copy-Item .env.example .env
Copy-Item backend\.env.example backend\.env
```

### 3. Run Locally

Start the backend API (`http://127.0.0.1:8000`) in one terminal:

```powershell
# Read-only verification mode (blocks writes at SQLite driver level)
$env:STOCK_SENSE_READ_ONLY_MODE='true'
.\backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000

# OR interactive development mode (persists new drafts, receipts, reviews, transfers)
.\backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --reload
```

Start the frontend Vite server (`http://localhost:8443`) in a second terminal:

```powershell
# No API URL defaults to deterministic Demo Mode; data is simulated and remains local.
npm run dev -- --port 8443

# To use a running backend instead, set this before starting Vite:
$env:VITE_API_BASE_URL='http://127.0.0.1:8000'
npm run dev -- --port 8443
```

---

## Verification & Testing

All checks below use disposable SQLite databases for mutations and read-only inspection against `backend/data/stock_sense.db`:

```powershell
# 1. Full backend test suite (API, migrations 0001–0003, simulator, pipeline, security)
Set-Location backend; .\.venv\Scripts\python.exe -m pytest -v

# 2. Read-only database, backup, manifest, and ground-truth integrity verification
Set-Location backend; .\.venv\Scripts\python.exe -m app.data_gen.pipeline verify

# 3. Frontend TypeScript check & production Vite bundle
Set-Location ..; npx tsc --noEmit; npm run build
```

| Verification Check | Latest Verified Result | Scope / Notes |
| :--- | :--- | :--- |
| Backend test suite | **61 passed** (`86.51s`) | Disposable SQLite tests covering migrations, API contracts, date-aware supply, paired backtest evaluation, security middleware, and data isolation. |
| `tsc --noEmit` | **Exit `0`** | Strict TypeScript validation across `src/` and [vite.config.ts](vite.config.ts). |
| `npm run build` | **Exit `0`** (`1.10s`) | Vite 8.1.7 production build (`25 modules`, sourcemaps disabled). |
| Demo Mode browser smoke check | **Passed** | All eight routes loaded with the simulated-data banner; first-run welcome dialog retained focus on Escape, showed validation feedback, and returned focus to main content after submit. |
| `app.data_gen.pipeline verify` | **Not run during this change** | The operational database and ground-truth artifacts were not modified. |
| Dependency audits | **Not run during this change** | No dependencies were installed or changed. |

---

## Brand Assets & Screenshots Status

Genuine theme-matched squircle logos shipped in [public/logos/](public/logos):

<div align="center">

| Emerald Dark | Emerald Light | Ice Blue Dark | Ice Blue Light |
| :---: | :---: | :---: | :---: |
| <img src="public/logos/emerald-dark.png" alt="STOCK SENSE Emerald Dark Logo" width="76" /> | <img src="public/logos/emerald-light.png" alt="STOCK SENSE Emerald Light Logo" width="76" /> | <img src="public/logos/ice-dark.png" alt="STOCK SENSE Ice Blue Dark Logo" width="76" /> | <img src="public/logos/ice-light.png" alt="STOCK SENSE Ice Blue Light Logo" width="76" /> |
| `emerald-dark.png` | `emerald-light.png` | `ice-dark.png` | `ice-light.png` |

</div>

> **Application Screenshots**: Full desktop and mobile workspace screenshots are not yet committed to this repository. Launch the local server (`http://localhost:8443`) to inspect live views across all eight workspaces.

---

## Responsible Use, Project Status & Attribution

- **Responsible-Use Disclaimer**: STOCK SENSE is an operational decision-support prototype built around a synthetic multi-facility supply dataset (`2026-06-26` snapshot). All demand estimates, risk classifications, replenishment recommendations, and transfer suggestions require verification by qualified pharmacy and supply-chain personnel before any clinical or financial action.
- **Project Status**: Core backend APIs, database migrations (`0001`–`0003`), security hardening, frontend workspace integration, custom branding, and automated verification (61 backend tests, TypeScript, production build) are complete locally; production multi-user authentication, shared rate limiting, and operational database migration remain prerequisites for public hosting.
- **Maintainer & Institution**: Authored and maintained by **Anuj Ugale** (independent engineering project; no external institutional affiliation claimed).
- **Copyright**: Copyright © 2026 **Anuj Ugale**. All rights reserved.

---

<div align="center">
  <sub>
    <a href="#stock-sense">Back to Top</a> &nbsp;·&nbsp;
    STOCK SENSE — Medicine Supply Intelligence &nbsp;·&nbsp;
    © 2026 Anuj Ugale
  </sub>
</div>
