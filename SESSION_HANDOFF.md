# ShelfSense — Session Handoff (Milestone 1 Complete — Awaiting Approval Before M2)

> **Status:** **Milestone 0 is approved & merged to `main` (`220f300`). Milestone 1 (`M1-foundation-db-auth.md`) is COMPLETE on branch `milestone/m1-foundation-db-auth`**, Docker Compose stack is running healthy locally, and paused at the **M1 Stop Gate** awaiting explicit human approval before starting **Milestone 2**.

---

## 1. Current State Snapshot

- **Git:**
  - `main`: includes merged M0 (`220f300`, `vision/tests` `39 passed in 6.33s`).
  - Active branch: **`milestone/m1-foundation-db-auth`**.
  - `.gitignore` excludes `.env`, `antigravity-skills/`, `.venv/`, `models/`, `*.onnx`, `*.mp4`, `local_clips/`, `*.db`, `node_modules/`, `dist/`.
- **Completed in M1:**
  - `.env.example`, `.dockerignore`, `deploy/Dockerfile.{backend,frontend}`, `deploy/docker-compose.yml` (`postgres:16-alpine`, `backend`, `frontend`).
  - `backend/`: FastAPI `0.170.1`, SQLAlchemy `2.1.10`, Alembic `1.20.1`, **pure-permissive Postgres drivers (`asyncpg` Apache-2.0 + `pg8000` BSD-3-Clause — zero LGPL `psycopg`)**, `argon2-cffi` (`Argon2id`) cookie sessions (`user_session`, SHA-256 token hash, `HttpOnly`, `SameSite=Lax`), RBAC (`owner`/`staff`), `INGEST_API_KEY` guard, secret-redacting JSON logger, `GET /api/v1/health`, `GET /api/v1/stores/current`, and deterministic idempotent 60-day `demo_seed` (`is_demo = true`).
  - Schema (`0001_initial_schema.py`): all **13 core domain tables + 4 supporting/aggregate tables + `user_session`** (18 tables total), including partial unique indexes (`uq_one_open_shelf_alert`, `uq_one_open_camera_alert`) and `JSONB(none_as_null=True)` on `Zone.inward_vector`.
  - `frontend/`: React `19.3.1` + TypeScript `5.9.3` + Vite `6.4.6` + Vitest `3.2.7` operational retail console shell (`#10202C` slate rail, `#F3F5F7` canvas, `#0E6B5E` teal accent, persistent high-contrast **SYNTHETIC DEMO MODE** banner, explicit M2–M6 placeholder pages).
- **Verified Licences (`LICENSES.md`):** `BLOCKED_FOUND: []` across all 49 Python packages (`certifi` MPL-2.0 transitive CA bundle noted) and all 12 direct frontend deps (`MIT` / `Apache-2.0`). Zero `psycopg`, `ultralytics`, GPL, AGPL, or LGPL.

---

## 2. Running Stack & Demo Credentials (Local Only)

- **Dashboard UI:** `http://localhost:5173`
- **Backend API & Health:** `http://localhost:8000/api/v1/health` (also proxied at `http://localhost:5173/api/v1/health`)
- **PostgreSQL 16:** `localhost:5432` (db `shelfsense`, test db `shelfsense_test`)
- **Seeded Demo Mode accounts** *(configured in gitignored `.env`, never hardcoded in source)*:
  - **Owner:** `owner@demo.shelfsense.local` / password from `DEMO_SEED_OWNER_PASSWORD` in `.env`
  - **Staff:** `staff@demo.shelfsense.local` / password from `DEMO_SEED_STAFF_PASSWORD` in `.env`

---

## 3. Verified Test & Stack Commands

```powershell
# Start stack (if stopped)
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build

# Run migrations & idempotent Demo Mode seed
docker compose -f deploy/docker-compose.yml --env-file .env exec backend alembic upgrade head
docker compose -f deploy/docker-compose.yml --env-file .env exec backend python -m backend.services.demo_seed --days 60 --seed 42

# Test suites
.\.venv\Scripts\pytest.exe vision/tests -v        # 39 passed
.\.venv\Scripts\pytest.exe backend/tests -v       # 17 passed (needs postgres up on :5432)
npm --prefix frontend test -- --run               # 3 passed
npm --prefix frontend run build                   # dist/ built in 621ms
```

---

## 4. Known Quirks & Unfinished Work

- **`pg8000` SQLSTATE quirk:** Raises `IntegrityError` for `23505` (unique constraint), while wrapping `23514` (CHECK) and `23503` (FK) in `ProgrammingError`. Keep this in mind when mapping DB errors to HTTP `409`/`422` in M2–M5.
- **`JSONB(none_as_null=True)`:** Always set `none_as_null=True` on nullable Postgres `JSONB` columns involved in SQL `IS NULL` CHECK constraints (`Zone.inward_vector`).
- **M0 CPU throughput finding (logged in `specs/03`, `M2`, `M7`):** `yolox_s.onnx` (`640×640`, `CPUExecutionProvider`) measured `3.25 FPS` (`132.39 ms` P50, `878.68 ms` P95). Benchmark `intra_op_num_threads` and Apache-2.0 `yolox_tiny.onnx` / `yolox_nano.onnx` (`416×416`) when wiring the worker in M2/M7.
- **Placeholder / not yet built:** All dashboard views except Login/shell are explicit placeholder stubs (M2–M6). Real-store CV accuracy remains **`UNMEASURED — pending consented local retail footage`**.

---

## 5. Exact Prompt to Start Milestone 2 Cleanly (After Approving M1)

```text
M1 approved. Merge `milestone/m1-foundation-db-auth` into `main`, branch `milestone/m2-video-zones-track`, and execute **Milestone 2 (`specs/tasks/M2-video-zones-track.md`)** using `executing-plans`, `test-driven-development`, and `verification-before-completion`.

Read `SESSION_HANDOFF.md`, `AGENTS.md`, `LICENSES.md`, `specs/01-architecture.md`, `specs/02-domain-and-schema.md`, `specs/03-vision-interfaces.md`, and `specs/tasks/M2-video-zones-track.md`.

Key reminders:
- Enforce owner-only RBAC on camera/zone/product mutations and reject plaintext RTSP passwords in `source_ref`.
- Pass every captured camera snapshot through `PersonBlurFilter.blur_persons` BEFORE writing to `/data/media/`.
- Expose ONNX Runtime `intra_op_num_threads` config and note M0 CPU baseline (3.25 FPS on `yolox_s.onnx`) when wiring `vision.worker`.
- Follow strict RED -> GREEN TDD, run all suites, update `M2-video-zones-track.md` and `SESSION_HANDOFF.md`, and HARD STOP at the M2 Stop Gate for my review.
```
