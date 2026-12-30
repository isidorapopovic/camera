# ShelfSense — Local Retail CCTV & Shelf Analytics MVP

ShelfSense is a local-only retail foot-traffic and shelf availability analytics system designed to run on **one store computer** via Docker Compose. Video processing stays completely on-premises: only anonymous counts, dwell totals, shelf states, and mandatory person-blurred reference/alert images are persisted.

- **Architecture & runtime boundaries:** [specs/01-architecture.md](specs/01-architecture.md)
- **Product scope & privacy mandates:** [specs/00-product-brief.md](specs/00-product-brief.md)
- **Commercial licence audit register:** [LICENSES.md](LICENSES.md)
- **Store pilot preflight checklist:** [PILOT_CHECKLIST.md](PILOT_CHECKLIST.md)
- **Shopper notice template (legal review required):** [deploy/shopper-notice-template.md](deploy/shopper-notice-template.md)

---

## Core Capabilities (M0–M7)

- **Decoupled Python vision worker (`/vision`):** Apache-2.0 Megvii YOLOX ONNX Runtime detector (`yolox_tiny.onnx` default, `yolox_s.onnx` baseline), in-repo MIT ByteTrack tracker (pure motion/IoU, zero ReID/biometrics), directed entrance line crossing, dwell/track-loss stitching, Shelf v1 reference-image comparison with occlusion guard, mandatory `PersonBlurFilter`, SQLite WAL offline event buffer, and live `RtspVideoSource` (`Queue(maxsize=2)` drop-oldest, `1s..30s` jittered backoff, env-var credential scrubbing, `15s` offline grace).
- **FastAPI backend (`/backend`):** PostgreSQL 16 + Alembic migrations (pure-permissive `pg8000` + `asyncpg` drivers — zero LGPL), Argon2id cookie sessions (`HttpOnly`, `SameSite=Lax`), `owner`/`staff` RBAC, `INGEST_API_KEY` worker isolation, idempotent `/api/v1/ingest/events`, incremental hourly rollups, DB-locked alert hysteresis with store-scoped SSE (`/api/v1/alerts/stream`), idempotent 9-column Sales CSV import, explainable plain-code promotion rules engine, configurable 30-day retention purge job, and secret-redacting JSON logs.
- **React + TypeScript dashboard (`/frontend`):** Live **RAM-only blurred camera wall & Inspector Modal** (with `HUD overlays: ON/OFF` toggle, locked `Person blur: LOCKED ON`, `15s` TTL offline fallback, and `SYNTHETIC DEMO SIMULATION` for `is_demo = true`), zero-dependency SVG trend charts & spatial polygon heatmaps, persistent **SYNTHETIC DEMO MODE** banner when viewing `is_demo = true` data, **Overview**, **Zones and heatmap**, **Shelves and alerts**, **Sales and attention**, **Promotions**, **Cameras and setup**, and **Settings** (including printable/downloadable shopper privacy notice template).
- **Demo & narration tooling (`/scripts`):** Repeatable `1280×720` Playwright walkthrough recorder (`scripts/record_walkthrough.mjs`) and licence-clean isolated `gTTS` English/Serbian narration tool (`scripts/narrate_walkthrough.py`, ducked procedural ambient pad; outputs strictly gitignored in `recordings/`).
- **Single-host deployment (`/deploy`):** Docker Compose stack (`postgres`, `backend`, `frontend`) with optional profiles for `tls` (Caddy local HTTPS with `flush_interval -1` for SSE), `vision` (worker), and `retention` (daily purge loop).

---

## Hardware & Performance Notes

- **CPU by default, GPU optional:** ONNX Runtime automatically selects `CUDAExecutionProvider` if available and falls back to `CPUExecutionProvider`.
- **No camera-capacity promises without target-hardware benchmarking.** Measure your actual store computer before committing to a camera count:

```powershell
# Run ONNX Runtime benchmark on a local clip (or --synthetic for smoke testing)
.\.venv\Scripts\python.exe -m vision.benchmark --synthetic --models models/yolox_s.onnx,models/yolox_tiny.onnx --threads 1,2,4 --runs 30 --out ./benchmark_report.json
```

### Observed Dev Host CPU Baseline (`synthetic_in_memory`, 1280×720, 30 runs)
Host: `Windows-11-10.0.26300-SP0`, `Intel64 Family 6 Model 186 Stepping 3` (`12` logical CPUs), `15.65 GB` RAM, `onnxruntime 1.32.0`, `CPUExecutionProvider` (no GPU):

| Model | Input | Threads | P50 (ms) | P95 (ms) | FPS | Peak RSS (MB) | Speedup vs Baseline |
|---|---|---:|---:|---:|---:|---:|---:|
| `yolox_s` | 640×640 | 1 | 257.60 | 293.13 | 3.84 | 164.3 | 1.00x |
| `yolox_s` | 640×640 | 2 | 131.33 | 161.24 | 7.37 | 164.0 | 1.92x |
| `yolox_s` | 640×640 | 4 | 123.60 | 154.23 | 7.99 | 164.3 | 2.08x |
| `yolox_tiny` | 416×416 | 1 | 64.52 | 76.16 | 15.32 | 113.7 | 3.99x |
| `yolox_tiny` | 416×416 | 2 | 36.27 | 53.12 | 25.02 | 114.2 | 6.52x |
| `yolox_tiny` | 416×416 | 4 | 34.61 | 42.61 | 28.54 | 114.2 | 7.43x |

Real-store visitor count error, shelf recall/precision, and alert latency remain **`UNMEASURED — pending consented local retail footage`**.

---

## Quickstart (Local Store Host / Dev)

1. **Create `.env` from template** and replace all `CHANGE_ME` values:
   ```powershell
   Copy-Item .env.example .env
   ```
   Never commit `.env`, `models/*.onnx`, `local_clips/`, raw `.mp4`, or `*.db` files to Git.

2. **Start core services (`postgres`, `backend`, `frontend`):**
   ```powershell
   docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
   ```

3. **Optional production-like profiles:**
   ```powershell
   # Add Caddy local HTTPS proxy (https://localhost:8443) — set COOKIE_SECURE=true in .env
   docker compose -f deploy/docker-compose.yml --env-file .env --profile tls up -d

   # Add daily retention cleanup service
   docker compose -f deploy/docker-compose.yml --env-file .env --profile retention up -d

   # Add decoupled vision worker (set VISION_CAMERA_ID and any CAM_*_CREDS in .env)
   docker compose -f deploy/docker-compose.yml --env-file .env --profile vision up -d
   ```

4. **Run database migrations & optional Demo Mode seed:**
   ```powershell
   docker compose -f deploy/docker-compose.yml --env-file .env exec backend alembic upgrade head
   docker compose -f deploy/docker-compose.yml --env-file .env exec backend python -m backend.services.demo_seed --days 60 --seed 42
   ```

5. **Open the dashboard:**
   - Dev HTTP: `http://localhost:5173`
   - Local TLS (with `--profile tls`): `https://localhost:8443`
   - Demo credentials: `owner@demo.shelfsense.local` / `staff@demo.shelfsense.local` (passwords configured locally in `.env`).

---

## Tests, Evaluation & Operations

```powershell
# Automated test suites
.\.venv\Scripts\pytest.exe vision/tests -v
.\.venv\Scripts\pytest.exe backend/tests tests/integration tests/security -v
npm --prefix frontend test -- --run
npm --prefix frontend run build
node scripts/security_e2e.mjs
node scripts/ui_chaos_audit.mjs --seed 42 --actions 200

# Ground-truth evaluation harness (against consented local clip + manifest)
.\.venv\Scripts\python.exe -m vision.eval --help

# Retention purge dry-run (preserves hourly aggregates, shelf references, sales & promos)
docker compose -f deploy/docker-compose.yml --env-file .env exec backend python -m backend.services.retention --dry-run

# Validate Compose configuration across all profiles
docker compose -f deploy/docker-compose.yml --env-file .env --profile tls --profile vision --profile retention config --quiet
```

### CI & Security Verification

- **GitHub Actions pipeline (`.github/workflows/ci.yml`):** 5 parallel jobs triggered on `push` to `main` and `pull_request`:
  1. `license-and-hygiene` — asserts zero tracked secrets/forbidden binaries in `git ls-files`, zero banned packages (`ultralytics`, `psycopg*`, biometric libs), zero disallowed copyleft licences, and runs `uvx pip-audit` (`0` Python CVEs).
  2. `vision-tests` — Python `3.13` + `uv`, cached SHA-256-verified `yolox_tiny.onnx` & `yolox_s.onnx`, runs `pytest vision/tests -v`.
  3. `backend-and-security-tests` — `postgres:16-alpine` service container, `alembic upgrade head`, cached `yolox_tiny.onnx`, runs `pytest backend/tests tests/integration tests/security -v`.
  4. `frontend-and-compose` — Node `22`, `npm ci`, `npm audit --omit=dev`, `npm test -- --run`, `npm run build`, and `docker compose config` across `tls`, `vision`, and `retention` profiles.
  5. `browser-security-e2e` — `postgres:16-alpine`, Demo + Sandbox store seeding, uvicorn + production `vite preview`, Playwright Chromium running `node scripts/security_e2e.mjs` (`15/15` checks: uniform `401`/`429`, `HttpOnly`/`SameSite=Lax` cookies, two-tab logout SSE/preview revocation, stored XSS inertness & `0` CSP violations across all 7 pages, `/docs`/`/redoc`/`/openapi.json` `404`, audit-log RBAC/tenant isolation, mass assignment `422`, cross-tenant `404`, and CSRF `403`).
- **Defense-in-depth store-appliance controls (`v0.4.0-defense-in-depth`):** Hidden OpenAPI/Swagger (`ENABLE_API_DOCS=false` → `404`), fail-closed `APP_ENV=production|pilot` secret validator (`>=32` chars, zero weak placeholders), strict `script-src 'self'` CSP + `Permissions-Policy` + HSTS (Caddy `:8443`), PNG/JPEG magic-byte & header pixel-bomb guard (`<=4096×4096`, `<=16 MP`), `0003_security_audit_log` trail (`GET /api/v1/settings/audit-logs`, owner-only), and non-root (`USER shelfsense` `10001` / `USER node`) `read_only: true` + `cap_drop: ["ALL"]` containers with `no-new-privileges:true`, memory/PID limits, and loopback-only DB/API ports.
- **Measured local verification (`v0.4.0-defense-in-depth`, 2026-12-30):**
  - `vision/tests`: **`75 passed`** (`14.73s`)
  - `backend/tests` + `tests/integration` + `tests/security`: **`123 passed`** (`97` backend/integration [`94` + `3` in `test_demo_seed.py`] + `26` security covering 7-actor / 52-route RBAC & tenant matrix, live-preview isolation, fuzz/traversal/race suite, `429` rate-limiting, `ALLOWED_VIDEO_DIR`/SSRF jail, ASGI `Origin` CSRF, `extra="forbid"`, `413` caps, HTTPS `Secure` cookies, logout revocation, hidden OpenAPI, secret validator, CSP, 16 MP image-bomb guard, audit log, and container runtime hardening)
  - `frontend`: **`6 files / 21 passed`** (`7.74s`), `vite build` exit `0` (`1.64s`), `npm audit --omit=dev`: **`0 vulnerabilities`** (`219` unit/integration/security tests total)
  - `uvx pip-audit --path .venv/Lib/site-packages --skip-editable --desc off`: **`No known vulnerabilities found`** (`0` Python CVEs)
  - `docker compose ... --profile tls --profile vision --profile retention config --quiet`: exit `0`
  - Playwright Browser Security E2E (`scripts/security_e2e.mjs` on rebuilt hardened Docker stack + Caddy TLS `:8443`): **`PASS (15/15)`** (`cspViolations=0`, `/docs`/`/redoc`/`/openapi.json` `404` on `:8443`, `audit.owner_reads_events` `total=7`, `auditLeaked=0`, `hsts=true`, `secure=true` on `:8443`)
  - Playwright UI chaos audit (`scripts/ui_chaos_audit.mjs --seed 42 --actions 200`): **`PASS`** (`65.5s`, `537` `2xx`, `11` `3xx`, `29` expected `4xx`, `pageErrors=0`, `consoleErrors=0`, `http5xx=0`, `leakedTraces=0`, `staffSaveHidden=true`)

### Backup, Restore & Rollback

```powershell
# Backup Postgres volume to a local dump
docker compose -f deploy/docker-compose.yml --env-file .env exec -T postgres pg_dump -U shelfsense shelfsense > backup_shelfsense.sql

# Restore Postgres dump
Get-Content backup_shelfsense.sql | docker compose -f deploy/docker-compose.yml --env-file .env exec -T postgres psql -U shelfsense shelfsense

# Rollback Compose containers to previous commit/tag
docker compose -f deploy/docker-compose.yml --env-file .env down
git checkout <previous-verified-commit>
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
```

---

## Privacy, Security & Dependency Hygiene

- **Hard scope line:** Anonymous counting, dwell, and shelf-state analytics only — zero facial recognition, individual identification, biometrics, age/gender/emotion inference, gaze tracking, or theft accusations.
- **Mandatory person-blurring:** Every saved shelf reference and optional alert verification crop passes through `PersonBlurFilter` / `default_blur_persons` before hitting disk.
- **Retention:** `backend.services.retention` deletes raw `visit_event`, `dwell_event`, `shelf_observation`, and expired snapshot/alert files older than `store.event_retention_days` (default `30`) while preserving anonymous hourly aggregates, shelf references, sales records, and promotion suggestions. Demo stores (`is_demo = true`) are skipped unless `--include-demo` is passed.
- **Frontend `npm audit` note (2026-12-29):** Runtime bundle (`npm --prefix frontend audit --omit=dev`) reports **`0 vulnerabilities`**. Full audit reports 5 **dev-only** transitive advisories (`vitest`, `@vitest/mocker`, `tinypool`, `jsdom`, `parse5`) whose fixes require breaking major upgrades (`vitest@5.1.2`, `jsdom@31.3.0`); they do not ship in the built frontend bundle.
- **Commercial licences:** See [LICENSES.md](LICENSES.md). Zero `AGPL`, `GPL`, `LGPL`, `SSPL`, or `ultralytics` packages are installed.
