# M1 — Foundation, Database, Auth & Demo Data

**Tech Stack:** FastAPI, SQLAlchemy 2.x, Alembic, PostgreSQL 16, `argon2-cffi`, React + TypeScript + Vite, Vitest, Docker Compose.
**Specs:** [AGENTS.md](../../AGENTS.md) · [GLOSSARY.md](../../GLOSSARY.md) · [LICENSES.md](../../LICENSES.md) · [00-product-brief.md](../00-product-brief.md) · [01-architecture.md](../01-architecture.md) · [02-domain-and-schema.md](../02-domain-and-schema.md)

> **Schema Count Note:** The milestone summary referred to "12 models", while `specs/02-domain-and-schema.md` defines **13 core domain tables** (`store`, `user`, `camera`, `zone`, `product`, `zone_product`, `visit_event`, `dwell_event`, `shelf_observation`, `alert`, `sales_transaction`, `sales_line`, `promotion_suggestion`) plus **4 supporting/aggregate tables** (`shelf_reference`, `sales_import_batch`, `hourly_store_metric`, `hourly_zone_metric`) and `user_session` for cookie-backed auth sessions. M1 creates **all** of them in one clean initial Alembic migration so M2–M6 require zero breaking schema rewrites.

## Global Constraints

- Secrets (`POSTGRES_PASSWORD`, `SESSION_SECRET`, `INGEST_API_KEY`, camera creds) supplied via environment variables only; redact from logs, API responses, and commits.
- All timestamps persisted in PostgreSQL as UTC `TIMESTAMPTZ`; store display timezone configured per `store.timezone` (IANA).
- Demo data must carry `is_demo = true` in the DB and display a persistent, unmistakable Demo Mode banner in the UI.
- Commercial licence gate (`LICENSES.md`): verify every backend, frontend, and container dependency before install — including explicit owner decision on `psycopg` v3 (dynamic LGPL-3.0).

## Review Focus

1. **Secret leakage in logs or `/health`:** Database URL password, `SESSION_SECRET`, or `INGEST_API_KEY` must never appear in structured JSON logs or health endpoint responses.
2. **RBAC privilege escalation:** A `staff` session calling `owner`-only endpoints must receive `403 Forbidden`; an unauthenticated call must receive `401 Unauthorized`.
3. **Auth boundary confusion:** Presenting `INGEST_API_KEY` on a human dashboard endpoint must fail (`401`); presenting a human session cookie on `/api/v1/ingest/*` must fail (`401`).
4. **Partial unique index enforcement:** Inserting two `open` (or `acknowledged`) `shelf_empty`/`shelf_low` alerts for the same `zone_id` must raise a DB `IntegrityError`.
5. **Naive timestamp rejection:** Models/API must store UTC-aware `TIMESTAMPTZ` values (no accidental naive local server timestamps).

---

## 1. Goal & Scope

- **Goal:** Stand up the monorepo Docker Compose stack (PostgreSQL, FastAPI, React TS shell), migrate the complete ShelfSense schema via Alembic, implement Argon2id cookie-session RBAC (`owner`/`staff`) + `INGEST_API_KEY` guard, expose `/api/v1/health`, and seed a deterministic `is_demo = true` dataset.
- **Done-when:** `docker compose -f deploy/docker-compose.yml up -d` brings up Postgres, backend, and frontend healthy; Alembic upgrades cleanly from empty DB; auth/RBAC/schema/demo-seed tests pass; logging in as seeded demo `owner` shows the authenticated dashboard shell with a persistent Demo banner.

### In Scope
- `.env.example`, `/deploy/docker-compose.yml`, `/deploy/Dockerfile.backend`, `/deploy/Dockerfile.frontend`.
- `/backend` FastAPI app, secret-redacting JSON logging, SQLAlchemy models + `0001_initial_schema.py` migration.
- Email + Argon2id password login, `HttpOnly`/`SameSite=Lax` DB-backed cookie sessions (`user_session`), RBAC guards, `INGEST_API_KEY` dependency.
- `GET /api/v1/health` and `GET /api/v1/stores/current`.
- Deterministic idempotent Demo Mode CLI seeder (`is_demo = true`, 60–90 days of realistic synthetic patterns).
- `/frontend` Vite + React + TypeScript login screen, navigation shell, and persistent `DemoBanner`.

### Out of Scope
- Live camera CRUD, canvas zone editor, vision worker ingestion, CSV sales upload, charts/heatmaps, promotion engine UI, RTSP, Caddy TLS (scheduled for M2–M7).

### Stub/Mock Disclosure Rule
- Navigation pages for M2–M6 render explicit placeholder cards stating `"Not implemented yet — scheduled for Milestone MX"`. Demo seed data is flagged `is_demo = true` and visibly bannered.

## 2. Prerequisites

- **M0 human approval completed** (recorded in conversation before starting M1).
- Docker Desktop / Docker Engine with Compose v2, Python 3.11+, Node.js 20+.
- **`LICENSES.md` entries to verify before install:** `fastapi`, `uvicorn`, `sqlalchemy`, `alembic`, `pydantic-settings`, `argon2-cffi`, `psycopg` (explicitly resolve dynamic LGPL-3.0 review), `httpx` (test client), `postgresql` image, `react`, `typescript`, `vite`, `react-router-dom`, `vitest`, `@testing-library/react`.

## 3. Concrete File-by-File Tasks

### Task 1: Environment Template, Licences & Docker Compose
**Files:**
- Modify: `LICENSES.md`
- Create: `.env.example`
- Create: `deploy/docker-compose.yml`
- Create: `deploy/Dockerfile.backend`
- Create: `deploy/Dockerfile.frontend`

**Interfaces:**
- Produces env vars: `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DATABASE_URL`, `SESSION_SECRET`, `INGEST_API_KEY`, `MEDIA_ROOT`, `LOG_LEVEL`, `DEMO_SEED_OWNER_EMAIL`, `DEMO_SEED_OWNER_PASSWORD`, `DEMO_SEED_STAFF_EMAIL`, `DEMO_SEED_STAFF_PASSWORD`.

- [x] **Step 1: Verify & record** backend/frontend/infra licences in `LICENSES.md` (`asyncpg` Apache-2.0, `pg8000` BSD-3-Clause — zero LGPL `psycopg`).
- [x] **Step 2: Write `.env.example`** with clearly marked placeholder strings (no real secrets) and comments warning never to commit `.env`.
- [x] **Step 3: Write `deploy/docker-compose.yml`** defining `postgres` (`postgres:16-alpine`), `backend` (`8000`), and `frontend` (`5173`).
- [x] **Step 4: Validate config** — `docker compose -f deploy/docker-compose.yml --env-file .env.example config --quiet` (`CONFIG_EXIT=0`).
- [x] **Step 5: Commit** — committed (`237df1b`).

### Task 2: Backend Scaffold, Config, Logging & Full Alembic Schema
**Files:**
- Create: `backend/pyproject.toml`
- Create: `backend/src/backend/__init__.py`
- Create: `backend/src/backend/config.py`
- Create: `backend/src/backend/logging.py`
- Create: `backend/src/backend/db/session.py`
- Create: `backend/src/backend/db/models.py`
- Create: `backend/alembic.ini`
- Create: `backend/alembic/env.py`
- Create: `backend/alembic/versions/0001_initial_schema.py`
- Test: `backend/tests/test_schema_constraints.py`

**Interfaces:**
- Produces SQLAlchemy ORM models for all 13 core tables + `shelf_reference`, `sales_import_batch`, `hourly_store_metric`, `hourly_zone_metric`, and `user_session` matching `specs/02-domain-and-schema.md` column types, `CHECK` constraints, indexes, and partial unique indexes (`uq_one_open_shelf_alert`, `uq_one_open_camera_alert`).

- [x] **Step 1: Write failing tests** in `backend/tests/test_schema_constraints.py` (all 18 tables, CHECKs, `uq_one_open_shelf_alert`, duplicate `event_id`s, sales hashes).
- [x] **Step 2: Run tests to verify red** — confirmed `ModuleNotFoundError: No module named 'backend.db'`.
- [x] **Step 3: Implement** `config.py`, secret-redacting JSON `logging.py`, `db/session.py`, `db/models.py` (using `JSONB(none_as_null=True)` on `Zone.inward_vector`), and `0001_initial_schema.py`.
- [x] **Step 4: Run tests to verify green** against real PostgreSQL 16 (`test_schema_constraints.py`: `6/6 passed`).
- [x] **Step 5: Commit** — committed on `milestone/m1-foundation-db-auth`.

### Task 3: Argon2id Authentication, Cookie Sessions & RBAC
**Files:**
- Create: `backend/src/backend/auth/__init__.py`
- Create: `backend/src/backend/auth/security.py`
- Create: `backend/src/backend/auth/dependencies.py`
- Create: `backend/src/backend/api/v1/auth.py`
- Test: `backend/tests/test_auth_rbac.py`

**Interfaces:**
- Produces:
  - `hash_password(plain: str) -> str`, `verify_password(plain: str, hashed: str) -> bool` (Argon2id).
  - `get_current_user(...) -> User`, `require_role(*roles: str)`, `require_ingest_key(...) -> None` (constant-time `hmac.compare_digest` against `INGEST_API_KEY`).
  - Routes: `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`.

- [x] **Step 1: Write failing tests** in `test_auth_rbac.py`.
- [x] **Step 2: Run tests to verify red** — confirmed `ModuleNotFoundError: No module named 'backend.auth'`.
- [x] **Step 3: Implement** `security.py`, `dependencies.py`, and `api/v1/auth.py` (SHA-256 hashed session token in `user_session`, `HttpOnly`, `SameSite=Lax`, Argon2id).
- [x] **Step 4: Run tests to verify green** (`test_auth_rbac.py`: `5/5 passed`).
- [x] **Step 5: Commit** — committed on `milestone/m1-foundation-db-auth`.

### Task 4: FastAPI App, Health & Store Endpoints
**Files:**
- Create: `backend/src/backend/main.py`
- Create: `backend/src/backend/api/v1/health.py`
- Create: `backend/src/backend/api/v1/stores.py`
- Test: `backend/tests/test_health_and_logging.py`

**Interfaces:**
- `GET /api/v1/health` → `{ status, db_ok, last_event_age_sec, cameras: [...], version }` (public minimal check; no secrets or stack traces).
- `GET /api/v1/stores/current` → authenticated (`owner`/`staff`), returns store profile (`id`, `name`, `timezone`, `event_retention_days`, `dwell_stop_sec`, `dwell_engaged_sec`, `is_demo`).

- [x] **Step 1: Write failing tests** verifying `/api/v1/health`, `/api/v1/stores/current`, and `SecretRedactingFilter`.
- [x] **Step 2: Run tests to verify red**.
- [x] **Step 3: Implement** `main.py`, `health.py`, and `stores.py`.
- [x] **Step 4: Run tests to verify green** (`test_health_and_logging.py`: `3/3 passed`).
- [x] **Step 5: Commit** — committed on `milestone/m1-foundation-db-auth`.

### Task 5: Deterministic Demo Mode Seeder (`is_demo = true`)
**Files:**
- Create: `backend/src/backend/services/demo_seed.py`
- Test: `backend/tests/test_demo_seed.py`

**Interfaces:**
- CLI: `python -m backend.services.demo_seed --days 60 --seed 42`
- Produces 1 demo store (`Europe/Belgrade`, `is_demo=True`), 1 `owner` + 1 `staff` user (passwords from env vars), 2 cameras, 1 `entrance_line` + 3 `aisle` + 3 `shelf` zones, 8 products linked via `zone_product`, 60 days of `hourly_store_metric`, `hourly_zone_metric`, `sales_transaction`/`sales_line`, sample `alert` rows, and 3 engineered patterns:
  1. Frequent-stockout SKU (`>= 3` confirmed `shelf_empty` alerts in 14d).
  2. High-dwell / low-sales zone (`>= 1.5x` median stops, `<= 0.5x` median units/100 stops).
  3. Recurring quiet weekday-hour window (`>= 28d`, `<= 0.5x` mean visits).

- [x] **Step 1: Write failing tests** verifying idempotency, `is_demo=True`, login, and non-demo guard.
- [x] **Step 2: Run tests to verify red**.
- [x] **Step 3: Implement** `demo_seed.py` (60 days, seed 42, `Europe/Belgrade`, `closed_dates`, 3 engineered promo patterns).
- [x] **Step 4: Run tests to verify green** (`test_demo_seed.py`: `3/3 passed`).
- [x] **Step 5: Commit** — committed on `milestone/m1-foundation-db-auth`.

### Task 6: React + TypeScript Dashboard Shell & Demo Banner
**Files:**
- Create: `frontend/package.json`, `frontend/tsconfig.json`, `frontend/vite.config.ts`, `frontend/index.html`
- Create: `frontend/src/main.tsx`, `frontend/src/App.tsx`
- Create: `frontend/src/api/client.ts`
- Create: `frontend/src/components/Layout.tsx`, `frontend/src/components/DemoBanner.tsx`
- Create: `frontend/src/pages/LoginPage.tsx`, `frontend/src/pages/PlaceholderPage.tsx`
- Test: `frontend/src/__tests__/AuthShell.test.tsx`

**Interfaces:**
- Consumes `/api/v1/auth/login`, `/api/v1/auth/logout`, `/api/v1/auth/me`, `/api/v1/stores/current` (with `credentials: "include"`).
- Sidebar links for all 7 pages: Overview, Zones, Shelves & Alerts, Sales, Promotions, Cameras & Setup, Settings (M2–M6 pages labelled `"Coming in Milestone MX"`).

- [x] **Step 1: Write failing Vitest tests** (`AuthShell.test.tsx`).
- [x] **Step 2: Run tests to verify red** — confirmed `Failed to resolve import "../App"`.
- [x] **Step 3: Implement** operational retail console shell (`tokens.css`, `client.ts`, `DemoBanner.tsx`, `Layout.tsx`, `LoginPage.tsx`, `PlaceholderPage.tsx`, `App.tsx`).
- [x] **Step 4: Run tests & production build** — `vitest`: `3 passed in 9.95s`; `vite build`: `built in 621ms`.
- [x] **Step 5: Commit** — committed on `milestone/m1-foundation-db-auth`.

## 4. Automated & Manual Verification Commands (Definition of Done)

```powershell
# 1. Start stack
Copy-Item .env.example .env  # edit placeholder passwords locally (never commit)
docker compose -f deploy/docker-compose.yml up -d --build

# 2. Apply migrations & run idempotent demo seed twice
docker compose -f deploy/docker-compose.yml exec backend alembic upgrade head
docker compose -f deploy/docker-compose.yml exec backend python -m backend.services.demo_seed --days 60 --seed 42
docker compose -f deploy/docker-compose.yml exec backend python -m backend.services.demo_seed --days 60 --seed 42

# 3. Backend tests
pytest backend/tests -v

# 4. Frontend tests & build
npm --prefix frontend test -- --run
npm --prefix frontend run build

# 5. Health probe
Invoke-RestMethod http://localhost:8000/api/v1/health | ConvertTo-Json
```

**Manual Checks:**
- Open `http://localhost:5173`, confirm redirect to Login, sign in as seeded `owner`, confirm persistent **DEMO MODE — Synthetic Data** banner appears, verify logout clears session.
- Inspect backend container logs and confirm zero plaintext passwords or API keys appear.

## 5. Explicit Stop Gate

Before starting **M2 — Video Input, Zone Drawing & Tracking**:

- [x] Fresh outputs for `docker compose config`, Alembic `upgrade head`, double idempotent `demo_seed`, `pytest backend/tests`, `vitest`, `vite build`, and `/api/v1/health` included below.
- [x] Explicit note confirming **all** nav pages except Login/shell are currently placeholder stubs (M2–M6) and all seeded data is `is_demo = true`.
- [x] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [x] Exact local run commands provided.
- [x] **HARD STOP:** Approved by owner on 2026-12-29; merged `milestone/m1-foundation-db-auth` into `main`. *(Next: `milestone/m2-video-zones-track`.)*

## 6. Observed Verification Results (2026-12-29)

- **Backend tests (`.\.venv\Scripts\pytest.exe backend/tests -v` against PostgreSQL 16):** **`17 passed, 4 warnings in 59.06s`** (0 failed).
- **Vision tests (on merged `main`):** **`39 passed in 6.33s`**.
- **Frontend tests & build:** `npm --prefix frontend test -- --run` → **`3 passed in 9.95s`**; `npm --prefix frontend run build` → **`dist/assets/index-DzCtp2vS.js 231.22 kB` (`621ms`)**.
- **Docker Compose stack:** `postgres` (`postgres:16-alpine`, healthy), `backend` (healthy, `db_ok: true`), `frontend` (HTTP `200` on `localhost:5173`).
- **Alembic & double demo seed:** `alembic upgrade head` applied `0001_initial_schema` (all 18 tables); `demo_seed --days 60 --seed 42` ran twice idempotently on store `90591b6e-6e32-5cd3-bc6e-86b7652cc0fb`.
- **Licence audit:** `BLOCKED_FOUND: []` across all 49 Python distributions (`asyncpg` Apache-2.0, `pg8000` BSD-3-Clause, zero `psycopg`/LGPL/GPL/AGPL/`ultralytics`) and all 12 direct frontend packages (`MIT` / `Apache-2.0`).
