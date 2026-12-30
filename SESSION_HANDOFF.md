# ShelfSense — Release Handoff (`v0.4.0-defense-in-depth`)

> **Release Status:** **ALL 8 MILESTONES (M0–M7), LIVE CAMERA WALL, EN/SR DEMO NARRATION, 5-JOB CI, BROWSER-TO-POSTGRES E2E SECURITY, AND DEFENSE-IN-DEPTH STORE-APPLIANCE HARDENING ARE READY FOR `v0.4.0-defense-in-depth`.**  
> Verified baseline: **`219`** unit/integration/security tests (`75` vision + `123` backend/integration/security + `21` frontend), **`15/15`** Playwright Browser Security E2E checks (`0` CSP violations), **`200`-action** UI chaos audit (`PASS`, `0/0/0`), **`0`** `pip-audit` Python CVEs, and **`0`** runtime `npm audit` vulnerabilities.  
> ShelfSense is **software-ready for a single-store pilot**. Live-store deployment remains gated on physical store validation (`PILOT_CHECKLIST.md`) and qualified legal counsel sign-off on `deploy/shopper-notice-template.md`.

---

## 1. Merged Milestone History on `main`

- **M0 — Vision CLI Spike (`220f300`):** Decoupled `/vision` protocols, `LineCrosser`, `DwellTracker`, `AlertHysteresis`, `PersonBlurFilter`, `ReferenceCompareV1`, `FileVideoSource`, `YoloxOnnxDetector`, in-repo MIT `ByteTrackAdapter`, `eval.py`.
- **M1 — Foundation, DB, Auth & Demo Data (`6796004`):** Docker Compose (`postgres:16-alpine`, `backend`, `frontend`), `.env.example`, full Alembic schema (`0001_initial_schema.py`), Argon2id cookie sessions, RBAC (`owner`/`staff`), `INGEST_API_KEY`, secret-redacting JSON logs, deterministic 60-day `demo_seed` (`is_demo = true`).
- **M2 — Video, Zones & Tracking (`9e5609a`):** `yolox_tiny.onnx` throughput option, camera/zone/product CRUD, plaintext RTSP credential rejection, blurred snapshots, `vision.worker`, React **Cameras and setup** zone editor.
- **M3 — Counting, Dwell & Offline Buffer (`f6b744f`):** SQLite WAL `EventBuffer` + `EventShipper`, visit/dwell stitching & anomaly cap, idempotent `POST /api/v1/ingest/events`, incremental hourly aggregates, `unknown_minutes`, offline outage/replay test.
- **M4 — Shelf Monitoring, Alerts & SSE (`4670ab3`):** Blurred shelf references, DB-locked hysteresis (`N_OPEN=3`, `M_CLOSE=2`, `600s` occlusion freeze, `7200s` false-alarm cooldown), partial-unique single open alert per shelf, store-scoped SSE (`/api/v1/alerts/stream`), React **Shelves and alerts** page.
- **M5 — Sales Import & Full Dashboard (`6fc0295`):** Idempotent 9-column Sales CSV importer (`?dry_run=true`, returns, dedup hashes), timezone-aware analytics & zone-level comparison APIs, Settings API, zero-dep SVG charts & heatmaps, **Overview**, **Zones**, **Sales**, **Settings** pages.
- **M6 — Explainable Promotion Engine (`6f58c5a` merged):** Plain-code rules (`FREQUENT_STOCKOUT_NO_PROMO` suppressing `HIGH_DWELL_LOW_SALES`, `QUIET_HOURS_OFFER` excluding `closed_dates`), data/uptime guards, mandatory disclaimer, owner-only approve/reject workflow, React **Promotions** page.
- **M7 — Live RTSP, Privacy, TLS & Pilot Readiness (`3ea897a`):** `RtspVideoSource` (`Queue(maxsize=2)` drop-oldest, `1s..30s` jittered backoff, env-var credential scrubbing, `15s` offline grace), 30-day retention purge (`backend.services.retention`, `is_demo` safety skip), `vision.benchmark` CLI, Caddy local TLS proxy (`flush_interval -1` for SSE), full `LICENSES.md` audit, automated privacy/security audit, shopper notice template + printable UI, fail-closed lazy ONNX person-blur detector (`03b9206`, HTTP `503` on non-demo missing model/error), `README.md`, and `PILOT_CHECKLIST.md`.

---

## 2. Final Verification Evidence on `main` (2026-12-29)

- **`vision/tests`:** `63 passed in 10.36s`
- **`backend/tests` + `tests/integration`:** `93 passed, 12 warnings in 153.67s (0:02:33)` (includes `test_m2_zone_worker.py`, `test_m3_offline_recovery.py`, `test_m6_demo_promos.py`, `test_m7_privacy_audit.py`, and fail-closed `503` / real `yolox_tiny.onnx` blur tests)
- **`frontend` tests (`vitest --run`):** `5` test files, `18 passed` (`6.85s`)
- **`frontend` production build (`tsc -b && vite build`):** exit `0` — `dist/assets/index-DTajrXZg.js 284.64 kB`, `index-CXFfKJx7.css 21.33 kB` (`2.00s`)
- **`docker compose config` (`tls`, `vision`, `retention` profiles):** `COMPOSE_CONFIG_EXIT=0`
- **Live Docker checks (prior to merge, identical tree):**
  - Backend ONNX load: `DOCKER_DETECTOR: YoloxOnnxDetector name= yolox_tiny provider= CPUExecutionProvider threads= 4`
  - Caddy local TLS/SSE (`https://localhost:8443`): `CADDY_TLS_PROBE_OK=True` (`health` `200`, `/` `200`, `shopper-notice` `200`, `alerts/stream` `200 text/event-stream`, immediate `: connected`)
  - Retention dry-run: skips `is_demo` by default (`stores: []`); `--include-demo` exits `0`
- **Dependency & licence audit:** `npm --prefix frontend audit --omit=dev` → **`0 vulnerabilities`** (`5` dev-only advisories in `vitest`/`jsdom` documented in `README.md`); zero `AGPL`/`GPL`/`LGPL`/`SSPL`/`ultralytics` packages in `LICENSES.md` (`certifi` MPL-2.0 unmodified CA bundle noted).
- **Dev Host ONNX CPU Benchmark (`synthetic_in_memory`, 1280×720, 30 runs; `Intel64 Family 6 Model 186`, `12` logical CPUs, `15.65 GB` RAM, `CPUExecutionProvider`, no GPU):**
  - `yolox_s` 640×640: 1t `3.84 FPS` (P50 `257.60ms`), 2t `7.37 FPS` (P50 `131.33ms`), 4t `7.99 FPS` (P50 `123.60ms`, `164.3 MB` RSS)
  - `yolox_tiny` 416×416: 1t `15.32 FPS` (P50 `64.52ms`), 2t `25.02 FPS` (P50 `36.27ms`), 4t `28.54 FPS` (P50 `34.61ms`, P95 `42.61ms`, `114.2 MB` RSS, `7.43x`)

---

## 3. Operational Commands

- **Dev UI (HTTP):** `http://localhost:5173`
- **Local TLS UI (HTTPS):** `https://localhost:8443` (Caddy `tls internal`)
- **Demo accounts:** `owner@demo.shelfsense.local` / `staff@demo.shelfsense.local` (passwords in local gitignored `.env`).

```powershell
# Start stack with local TLS (set COOKIE_SECURE=true in .env for HTTPS-only browser use)
docker compose -f deploy/docker-compose.yml --env-file .env --profile tls up -d --build

# Retention dry-run
docker compose -f deploy/docker-compose.yml --env-file .env exec backend python -m backend.services.retention --dry-run

# Backup & restore Postgres
docker compose -f deploy/docker-compose.yml --env-file .env exec -T postgres pg_dump -U shelfsense shelfsense > backup_shelfsense.sql
Get-Content backup_shelfsense.sql | docker compose -f deploy/docker-compose.yml --env-file .env exec -T postgres psql -U shelfsense shelfsense

# Rollback to previous tag/commit
docker compose -f deploy/docker-compose.yml --env-file .env down
git checkout <previous-verified-commit>
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
```

---

## 4. Mandatory Gates Before Live-Store Deployment (PENDING)

- [ ] **Legal review & signage:** Qualified counsel must review and adapt `deploy/shopper-notice-template.md` and approve entrance signage placement.
- [ ] **Secret rotation & TLS:** Replace all `CHANGE_ME` values in store `.env`, configure per-camera `CAM_*_CREDS`, and set `COOKIE_SECURE=true`.
- [ ] **On-site physical stress tests (`PILOT_CHECKLIST.md`):** Validate crowds, poor lighting, blocked views, moved/bumped camera, and lost internet / API outage on real CCTV feeds.
- [ ] **Real-store accuracy & Shelf v1 vs. v2 decision:** `UNMEASURED — pending consented local retail footage`.
- [ ] **Target-host capacity benchmark:** Run `python -m vision.benchmark --clip <local_clip>` on the actual store PC before committing to a camera count.

---

## 5. Security, Chaos & CI Audit Findings Fixed (`chore/ci-and-chaos-audit`, 2026-12-29)

1. **Vacuous route-auth audit (`test_m7_privacy_audit.py`):** FastAPI `0.170.1` wraps included routers in `_IncludedRouter`, so flat `isinstance(route, APIRoute)` checked `0` routes. Fixed via recursive `_iter_api_routes()` + `assert checked_count >= 40`.
2. **Non-finite `inward_vector` / `polygon_norm` bypass (`schemas/setup.py`):** `[1e309, 0.0]` bypassed `<= 1e-9` and caused HTTP `500` in Postgres JSONB insert. Fixed with explicit `math.isfinite()` guards.
3. **Malformed / overflow date filters (`services/analytics_queries.py`):** `?from=' OR 1=1 --` and `?to=9999-12-31` returned HTTP `500`. Fixed to return clean `HTTP 422`.
4. **Leading-whitespace CSV formula bypass (`services/analytics_queries.py`):** `" =1+1"` bypassed leading-character check in `escape_csv_cell`. Fixed with `lstrip(" ")`.
5. **Concurrent double-`PATCH` race (`services/alerts.py`, `api/v1/promotions.py`):** Simultaneous alert resolve / promo approve returned `[200, 200]`. Fixed with `.with_for_update()` → deterministic `[200, 409]`.

**Verified on unified `main` (`v0.2.0-live-wall-ci`, 2026-12-29):**
- `pytest vision/tests -v`: `75 passed in 15.70s`
- `pytest backend/tests tests/integration tests/security -v`: `104 passed, 27 warnings in 155.24s` (includes 7-actor / 100%-route coverage across all 51 `/api/v1/*` routes, live-preview cross-tenant `404`, and corrupt/oversized JPEG fuzz checks)
- `npm --prefix frontend test -- --run`: `6 files / 21 passed` (`9.69s`), `vite build` exit `0` (`999ms`), `npm audit --omit=dev`: `0 vulnerabilities`
- `docker compose --env-file .env -f deploy/docker-compose.yml up -d --build backend frontend`: both rebuilt and healthy
- `node scripts/ui_chaos_audit.mjs --seed 42 --actions 200`: `PASS` (`60.5s`, `1419` `2xx`, `30` `3xx`, `31` expected `4xx`, `pageErrors=0`, `consoleErrors=0`, `http5xx=0`, `leakedTraces=0`, `staffSaveHidden=true`; report in gitignored `recordings/chaos_audit_report.json`)

---

## 6. End-to-End Browser, Proxy & API Security Hardening (`feat/security-e2e-suite`, 2026-12-30)

1. **Login Brute-Force Rate Limiting & Uniform Auth Errors (`auth/rate_limit.py`, `api/v1/auth.py`):** Per-account & per-IP sliding-window `LoginRateLimiter` (`429` + `Retry-After`), dummy Argon2 hash verify on unknown emails, uniform `401` payload, env-configurable thresholds.
2. **Camera `source_ref` Path Jail & SSRF Allowlist (`services/media.py`, `schemas/setup.py`, `api/v1/cameras.py`):** File cameras confined to `ALLOWED_VIDEO_DIR` (blocks `/etc/passwd`, `/app/.env`, dotfiles, `..`, symlinks, URI schemes); RTSP cameras allow only `rtsp://`/`rtsps://` (blocks `file://`, `http://`, `gopher://`, `169.254.169.254`, loopback unless opted in, and embedded credentials).
3. **Cookie CSRF (`Origin`/`Referer` + `SameSite=Lax`) & Pure-ASGI Security Headers (`auth/security_middleware.py`, `deploy/Caddyfile`):** Rejects cross-origin/null `Origin` and cross-origin `Referer` mutations (`403`), sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store` on `/api/v1/auth/*`, `/api/v1/media/*`, `/api/v1/alerts/stream`, `/preview.jpg`, `/live.mjpeg`. Live E2E caught duplicated Caddy+FastAPI headers — fixed with `defer` in `deploy/Caddyfile`.
4. **Mass Assignment (`extra="forbid"`) & Zero Secret Echo:** Applied `ConfigDict(extra="forbid")` across all external write Pydantic schemas.
5. **Bounded Upload Size Caps (`413`) & Immediate Logout Stream Revocation:** Chunked `read_upload_bounded` / `read_body_bounded` (`MAX_CSV_UPLOAD_BYTES`, `MAX_IMAGE_UPLOAD_BYTES`, `MAX_PREVIEW_BYTES`), in-memory `SessionRevocationRegistry` checked inside SSE/MJPEG generators, and frontend `401` redirect handler in `api/client.ts` + `App.tsx`.
6. **Verified on `feat/security-e2e-suite`:**
   - `pytest vision/tests -v`: `75 passed in 28.16s`
   - `pytest backend/tests tests/integration -v`: `96 passed, 14 warnings in 370.04s`
   - `pytest tests/security -v`: `15 passed, 33 warnings in 37.99s` (includes 7 tests in `test_e2e_security_flows.py`, plus `X-Forwarded-Proto: https` → `Secure` cookie, Windows drive path & internal Docker service SSRF blocks, and revoked cookie `401` on `/preview.jpg` & `/live.mjpeg`)
   - `npm --prefix frontend test -- --run` & `vite build`: `6 files / 21 passed`, exit `0`
   - `node scripts/security_e2e.mjs`: `PASS (11/11)` against live HTTP `:5173` + Caddy TLS `:8443` (verified `cookies.tls_secure_flag_on_caddy_8443` `httpOnly=true sameSite=Lax secure=true`, single-value Caddy headers, `two_tab_logout` `{"me":401,"sse":401,"prev":401}`, stored XSS inert with `dialogs=0 consoleErrors=0`, mass assignment `422`, cross-tenant `404`, and CSRF `403`)
   - `node scripts/ui_chaos_audit.mjs --seed 42 --actions 200`: `PASS` (`59.6s`, `1363` `2xx`, `90` `3xx`, `31` `4xx`, `pageErrors=0`, `consoleErrors=0`, `http5xx=0`, `leakedTraces=0`, `staffSaveHidden=true`)
   - Remote release gate: GitHub Actions run `52786475826` passed **4/4** on `main` (`aedf7ec`), annotated tag **`v0.2.0-live-wall-ci`** pushed to `origin`.
   - Config hardening note: local `.env` aligned to `.env.example` (`CORS_ORIGINS=http://localhost:5173,https://localhost:8443`) after `security_e2e.mjs` caught `403` on Caddy `:8443` login.

---

## 7. Defense-in-Depth & Store-Appliance Security Pass (`feat/defense-in-depth-v04`, 2026-12-30)

1. **OpenAPI Reconnaissance Disabled by Default (`config.py`, `main.py`, `deploy/Caddyfile`):** `ENABLE_API_DOCS=false` default sets `docs_url=redoc_url=openapi_url=None`; Caddy returns explicit `404` for `/docs*`, `/redoc*`, `/openapi.json`.
2. **Fail-Closed Startup Secret Validator (`config.py`, `main.py`):** Refuses startup (`RuntimeError`, zero secret echo) when `APP_ENV` is `production`/`pilot` and `SESSION_SECRET` or `INGEST_API_KEY` is `<32` chars or contains weak placeholders (`change_me`, `dev-only`, `secret`, `placeholder`, `example`).
3. **Strict CSP, `Permissions-Policy` & HSTS (`security_middleware.py`, `deploy/Caddyfile`, `frontend/vite.config.ts`, `deploy/Dockerfile.frontend`):** Switched `frontend` container to production static bundle (`npm run build` + `npm run preview`, zero inline HMR scripts); single-value CSP (`script-src 'self'`, `frame-ancestors 'none'`, `object-src 'none'`) and `Permissions-Policy` emitted across FastAPI, Vite, and Caddy (`defer` + HSTS on `:8443`).
4. **Image-Bomb / Magic-Byte Guard & Bounded Strings (`services/media.py`, `services/live_preview.py`, `api/v1/auth.py`, `schemas/setup.py`, `api/v1/settings.py`):** Pure-stdlib PNG `IHDR` / JPEG `SOF*` dimension check (`<=4096x4096`, `<=16 MP`) before `cv2.imdecode`; explicit `max_length` caps on `LoginRequest`, `credentials_env_key`, `execution_provider`, and `timezone`.
5. **Security Audit Trail (`0003_security_audit_log.py`, `services/audit.py`, `GET /api/v1/settings/audit-logs`):** Scrubbed audit rows for `auth.login_success`, `auth.login_failed`, `auth.login_rate_limited`, `auth.logout`, `camera.created/updated/deleted`, `settings.updated`, `sales.imported`, and `promotion.decided`. Owner-only, store-scoped, paginated. (Migration `0003` used because `0002_shelf_hysteresis_state.py` already existed.)
6. **Container `cap_drop: ALL` & Read-Only RootFS (`deploy/docker-compose.yml`):** Dropped `ALL` capabilities on all 6 services (minimal documented `cap_add` on `postgres` and `caddy` only); enabled `read_only: true` with bounded `/tmp` tmpfs on `backend`, `vision`, `retention`, and `frontend` (plus 16 MB `tmpfs` at `/app/frontend/node_modules/.vite-temp`).
7. **Supply-Chain CVE Gate & Expanded Browser E2E (`.github/workflows/ci.yml`, `scripts/security_e2e.mjs`):** Added `uvx pip-audit` to `Licence & Git Hygiene Gate` and production `vite preview` to `browser-security-e2e`.
8. **Verified on `feat/defense-in-depth-v04`:**
   - `uvx pip-audit --path .venv/Lib/site-packages --skip-editable --desc off`: `No known vulnerabilities found`
   - `pytest vision/tests -v`: `75 passed in 14.73s`
   - `pytest backend/tests tests/integration -v`: `94 passed` + `test_demo_seed.py` `3 passed in 46.10s` (`97/97`; initial run overlapped Postgres container recreate)
   - `pytest tests/security -v`: `26 passed, 40 warnings in 64.38s`
   - `npm --prefix frontend test -- --run` & `vite build`: `6 files / 21 passed` (`7.74s`), exit `0` (`1.64s`)
   - `node scripts/security_e2e.mjs`: `PASS (15/15)` (`15s`, `cspViolations=0`, `/docs`/`/redoc`/`/openapi.json` `404` on `:8443`, `audit.owner_reads_events` `total=7`, `auditLeaked=0`, `hsts=true`, `secure=true` on `:8443`)
   - `node scripts/ui_chaos_audit.mjs --seed 42 --actions 200`: `PASS` (`65.5s`, `537` `2xx`, `11` `3xx`, `29` `4xx`, `pageErrors=0`, `consoleErrors=0`, `http5xx=0`, `leakedTraces=0`, `staffSaveHidden=true`)
