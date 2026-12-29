# ShelfSense — Post-MVP Release Handoff (`v0.1.0-pilot-ready`)

> **Release Status:** **ALL 8 MILESTONES (M0–M7) ARE APPROVED AND MERGED INTO `main` (`9367f74`, synced with `origin/main`).**  
> **Active Feature / Hardening Branches (awaiting merge approval):**
> - `feat/live-camera-overview` (`b8651dd`) — privacy-safe RAM-only live camera wall, HUD toggle with locked person blur, Inspector Modal, synthetic demo simulation, and repeatable EN/SR narration tool (`scripts/narrate_walkthrough.py`).
> - `chore/ci-and-chaos-audit` (current HEAD) — 4-job GitHub Actions CI, fixed route-auth audit, 7-actor cross-tenant matrix, fuzz/traversal/concurrency suite + 4 real bug fixes, and 200-action Playwright UI chaos stress audit.
>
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

**Verified on `chore/ci-and-chaos-audit`:**
- `pytest vision/tests -v`: `72 passed in 13.51s`
- `pytest backend/tests tests/integration tests/security -v`: `100 passed, 18 warnings in 193.51s`
- `npm --prefix frontend test -- --run`: `5 files / 18 passed` (`8.04s`), `vite build` exit `0` (`3.54s`), `npm audit --omit=dev`: `0 vulnerabilities`
- `docker compose -f deploy/docker-compose.yml --env-file .env.example --profile tls --profile vision --profile retention config --quiet`: exit `0`
- `node scripts/ui_chaos_audit.mjs --seed 42 --actions 200`: `PASS` (`76.3s`, `1288` `2xx`, `150` `3xx`, `29` expected `4xx`, `pageErrors=0`, `consoleErrors=0`, `http5xx=0`, `leakedTraces=0`, `staffSaveHidden=true`; report in gitignored `recordings/chaos_audit_report.json`)
