# ShelfSense — Session Handoff (Milestone 7 Complete — Awaiting Final `main` Release Approval)

> **Status:** **M0 (`220f300`), M1 (`6796004`), M2 (`9e5609a`), M3 (`f6b744f`), M4 (`4670ab3`), M5 (`6fc0295`), and M6 (`6f58c5a` merged) are approved & merged into `main`. Milestone 7 (`M7-rtsp-privacy-pilot.md`) is COMPLETE on branch `milestone/m7-rtsp-privacy-pilot`**, paused at the **final M7 Stop Gate** awaiting explicit human approval before merging to `main` and beginning any real-store pilot.

---

## 1. Current State Snapshot

- **Git:**
  - `main`: includes merged M0–M6.
  - Active branch: **`milestone/m7-rtsp-privacy-pilot`**
  - Commits:
    - `0a26534` — `RtspVideoSource` (`Queue(maxsize=2)` drop-oldest, `1s..30s` jittered exponential backoff, env-var credential injection & error/log scrubbing, `15s` offline grace) + `worker.py` RTSP integration.
    - `82e5df3` — Configurable 30-day retention purge (`backend/services/retention.py`), `deploy/shopper-notice-template.md`, `GET /api/v1/settings/shopper-notice`, and `SettingsPage` notice panel (`Print Notice` + `Download .md`).
    - `a6134fa` — `vision/src/vision/benchmark.py` ONNX Runtime CPU/GPU benchmark CLI + tests.
    - `17e1078` — `deploy/Caddyfile` (`tls internal`, unbuffered SSE `flush_interval -1`), updated `deploy/docker-compose.yml` (`tls`, `vision`, `retention` profiles), `.env.example`, full `LICENSES.md` audit, `tests/integration/test_m7_privacy_audit.py`.
    - `36227ab` — Root `README.md`, `PILOT_CHECKLIST.md`, `deploy/pilot-checklist.md`.
    - `662b85a` — Fix `retention.py` CLI entrypoint to use `get_session_factory()` (caught during live Docker dry-run) + CLI unit test.
    - `03b9206` — Close M2/M4 privacy gap: wire lazy-loaded `YoloxOnnxDetector` (`backend/services/detector_loader.py`, `VISION_MODEL_PATH`, `VISION_INTRA_OP_THREADS=4`) into `_get_snapshot_detector()` and `_get_reference_detector()` with fail-closed `503` enforcement for non-demo stores, read-only `../models:/app/models:ro` mount on `backend`, and 5 new TDD tests.
    - Plus M7 Stop Gate docs/handoff commit.

---

## 2. Fresh Verification Evidence (2026-12-29 — post `03b9206`)

- **`vision/tests`:** `63 passed in 19.73s`
- **`backend/tests` + `tests/integration`:** `93 passed, 12 warnings in 170.10s (0:02:50)`
- **`frontend` tests (`vitest --run`):** `5` files, `18 passed` (`12.03s`)
- **`frontend` build (`tsc -b && vite build`):** exit `0` — `dist/assets/index-DTajrXZg.js 284.64 kB`, `index-CXFfKJx7.css 21.33 kB` (`1.40s`)
- **Docker backend ONNX verification:** `DOCKER_DETECTOR: YoloxOnnxDetector name= yolox_tiny provider= CPUExecutionProvider threads= 4`
- **`npm --prefix frontend audit --omit=dev`:** `found 0 vulnerabilities` (`5` dev-only advisories in `vitest`/`jsdom` documented in `README.md`)
- **Docker Compose (`postgres`, `backend`, `frontend`, `caddy`):**
  - `COMPOSE_CONFIG_EXIT=0` across `--profile tls --profile vision --profile retention`
  - `retention --dry-run`: exit `0`, skips `is_demo` (`stores: []`)
  - `retention --dry-run --include-demo`: exit `0`, inspects `ShelfSense Demo Market` (`retention_days: 30`, `0` raw rows to delete)
  - Caddy local TLS/SSE probe (`https://localhost:8443`): `CADDY_TLS_PROBE_OK=True` (`health` `200`, `/` `200`, `shopper-notice` `200`, `alerts/stream` `200 text/event-stream`, immediate `: connected`)
  - Backend container logs clean (`GET /api/v1/health 200 OK`, zero errors, zero secrets).
- **ONNX Runtime CPU Benchmark (`synthetic_in_memory`, 1280×720, 30 runs; `Intel64 Family 6 Model 186`, `12` logical CPUs, `15.65 GB` RAM, `CPUExecutionProvider`, no GPU):**
  - `yolox_s` 640×640: 1t `3.84 FPS` (P50 `257.60ms`), 2t `7.37 FPS` (P50 `131.33ms`), 4t `7.99 FPS` (P50 `123.60ms`, `164.3 MB` RSS, `2.08x`)
  - `yolox_tiny` 416×416: 1t `15.32 FPS` (P50 `64.52ms`), 2t `25.02 FPS` (P50 `36.27ms`), 4t `28.54 FPS` (P50 `34.61ms`, P95 `42.61ms`, `114.2 MB` RSS, `7.43x`)

---

## 3. Running Stack & Operational Commands

- **Dev UI (HTTP):** `http://localhost:5173`
- **Local TLS UI (HTTPS):** `https://localhost:8443` (self-signed `tls internal` via Caddy)
- **Demo accounts:** `owner@demo.shelfsense.local` / `staff@demo.shelfsense.local` (passwords in local gitignored `.env`).

```powershell
# Start stack with local TLS
docker compose -f deploy/docker-compose.yml --env-file .env --profile tls up -d --build

# Retention dry-run
docker compose -f deploy/docker-compose.yml --env-file .env exec backend python -m backend.services.retention --dry-run

# Backup & restore Postgres
docker compose -f deploy/docker-compose.yml --env-file .env exec -T postgres pg_dump -U shelfsense shelfsense > backup_shelfsense.sql
Get-Content backup_shelfsense.sql | docker compose -f deploy/docker-compose.yml --env-file .env exec -T postgres psql -U shelfsense shelfsense

# Rollback
docker compose -f deploy/docker-compose.yml --env-file .env down
git checkout <previous-verified-commit>
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
```

---

## 4. Pending Real-Store Pilot Items (Do Not Claim Completed)

- **Legal review:** Qualified counsel must review and adapt `deploy/shopper-notice-template.md` before posting signage or processing real shopper video.
- **Physical RTSP & 5 stress tests:** Physical store camera testing (crowds, poor lighting, blocked views, moved/bumped camera, lost internet/API outage) remains pending on-site access.
- **Real-store accuracy:** `UNMEASURED — pending consented local retail footage` (including Shelf v1 vs. v2 decision).
- **Detector fail-closed enforcement (closed in `03b9206`):** `_get_snapshot_detector()` and `_get_reference_detector()` now lazily load `YoloxOnnxDetector` via `VISION_MODEL_PATH` (`intra_op_num_threads=4`) and fail closed with HTTP `503` (zero unblurred bytes written) on non-demo stores when weights are missing or detection fails.
- **Target hardware capacity:** No camera-per-host count may be promised until `python -m vision.benchmark --clip <local_clip>` is measured on the actual store PC.

---

## 5. Final Merge Prompt (After Explicit Approval)

```text
M7 approved. Merge `milestone/m7-rtsp-privacy-pilot` cleanly (`--no-ff`) into `main`, verify `git status` and core tests, and tag the MVP pilot-ready release (e.g., `v0.1.0-mvp`).
```
