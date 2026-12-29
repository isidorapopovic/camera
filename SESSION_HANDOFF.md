# ShelfSense — Session Handoff (Milestone 4 Complete — Awaiting Approval Before M5)

> **Status:** **M0 (`220f300`), M1 (`6796004`), M2 (`9e5609a`), and M3 (`f6b744f`) are approved & merged into `main`. Milestone 4 (`M4-shelf-and-alerts.md`) is COMPLETE on branch `milestone/m4-shelf-and-alerts`**, paused at the **M4 Stop Gate** awaiting explicit human approval before starting **Milestone 5**.

---

## 1. Current State Snapshot

- **Git:**
  - `main`: includes merged M0–M3 (`f6b744f`).
  - Active branch: **`milestone/m4-shelf-and-alerts`**.
- **Completed in M4:**
  - **Blurred Shelf References & Migration (`284fab8`):** Added `ShelfHysteresisState` + guarded Alembic `0002_shelf_hysteresis_state.py`, generalized `media.py` / `GET /api/v1/media/{bucket}/{filename}` across `snapshots|references|alerts` (mandatory `PersonBlurFilter` + SHA-256 + synthetic demo `full`/`empty` frames), `GET/POST /api/v1/zones/{id}/references` (owner write / staff read), and active `shelf_references` metadata + worker image download endpoint on `/api/v1/cameras/{id}/config`.
  - **Vision Worker Shelf Scheduler (`ca26f11`):** Added `ShelfReferenceMeta` + SHA-256-verified `fetch_shelf_references()` in `config_client.py` and periodic `shelf_check_interval_sec` evaluation loop in `worker.py` (mandatory `PrivacyFilter.blur_persons` on optional alert snapshots when `save_blurred_alert_snapshots` is enabled).
  - **Hysteresis Engine & Alert Lifecycle API (`d9442a2`):** Added `apply_shelf_observation_to_hourly`, DB-locked `SELECT ... FOR UPDATE` hysteresis in `services/alerts.py` (`N_OPEN=3`, `M_CLOSE=2`, short occlusion freeze, `>600s` reset + `camera_degraded`, in-place `LOW -> EMPTY` escalation, `7200s` same-or-lower `false_alarm` cooldown allowing `shelf_empty` escalation, `list_shelves_status` unknown-never-zero), wired `shelf_observation` into `services/ingest.py`, and mounted `GET /api/v1/alerts`, `GET /api/v1/alerts/shelves`, and `PATCH /api/v1/alerts/{id}`.
  - **Store-Scoped SSE Hub (`ccb7580`):** Added thread-safe `AlertSseHub` (`loop.call_soon_threadsafe`, bounded drop-oldest queues) and authenticated `GET /api/v1/alerts/stream` (15s keepalive, cleanup on disconnect).
  - **React `Shelves and alerts` Page (`3ac3173`):** Built `useAlertStream.ts`, `ShelfReferenceCapture.tsx`, and `ShelvesAlertsPage.tsx` (hatched slate `Unknown` badge with explicit reason, live SSE alert feed, blurred crop modal, 1-click **Acknowledge** / **Resolve** / **False alarm** for `owner` and `staff`, owner-only **References** button).
- **No new dependencies added:** Zero LGPL/GPL/AGPL/`psycopg`/`ultralytics`.

---

## 2. Fresh Verification Evidence (2026-12-29)

- **`vision/tests`:** `56 passed in 7.40s`
- **`backend/tests` + `test_m2_zone_worker.py` + `test_m3_offline_recovery.py`:** `53 passed, 10 warnings in 74.24s`
- **`frontend` tests & build:** `11 passed` (`3.95s`); `vite build` → `dist/assets/index-pqSnzCmG.js 255.64 kB` (`734ms`)
- **Docker Compose (`deploy-postgres-1`, `deploy-backend-1`, `deploy-frontend-1` rebuilt & running):**
  - Alembic migration applied: `0001_initial_schema -> 0002_shelf_hysteresis_state`
  - Live Vite proxy SSE probe (`http://localhost:5173`): `REF_FULL: 201`, `REF_EMPTY: 201`, `SSE_CONNECTED_VIA_VITE=True`, received live `alert_updated` (`shelf_empty` `open` → `auto_resolved`), cleaned up probe rows cleanly.

---

## 3. Running Stack & Verified Commands

- **UI:** `http://localhost:5173` → **Shelves and alerts** and **Cameras and setup** tabs are live!
- **Demo Owner:** `owner@demo.shelfsense.local` / `DEMO_SEED_OWNER_PASSWORD` (`.env`)
- **Demo Staff:** `staff@demo.shelfsense.local` / `DEMO_SEED_STAFF_PASSWORD` (`.env`)

```powershell
# Start / migrate stack
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
docker compose -f deploy/docker-compose.yml --env-file .env exec -T backend alembic upgrade head

# Run vision worker locally (includes counting, dwell, SQLite WAL buffer, and shelf checks)
$env:INGEST_API_KEY=(Get-Content .env | Select-String '^INGEST_API_KEY=').ToString().Split('=',2)[1]
.\.venv\Scripts\python.exe -m vision.worker --camera-id <UUID> --api-url http://127.0.0.1:8000 --model-path models/yolox_tiny.onnx --buffer-db local_buffer/events.db --intra-op-threads 4

# Test suites
.\.venv\Scripts\pytest.exe vision/tests -v
.\.venv\Scripts\pytest.exe backend/tests tests/integration/test_m2_zone_worker.py tests/integration/test_m3_offline_recovery.py -v
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

---

## 4. Known Stubs, Limitations & Unbuilt Milestones

- **Shelf v1 caveats:** Reference comparison (`ref_cmp_v1`) is sensitive to extreme lighting shifts and camera movement (returns `Unknown` when misaligned or poorly lit; refresh references after fixture changes).
- **Real-store accuracy:** `UNMEASURED — pending consented local retail footage` (empty-shelf recall >= 90%, alert precision >= 80%, and visitor error < 10% remain targets to measure).
- **Detector hooks (from M2/M4):** `_get_snapshot_detector()` (`cameras.py`) and `_get_reference_detector()` (`shelf_references.py`) default to `None` until wired to lazy ONNX loading for real footage (both unit-tested with stub detectors).
- **Unbuilt milestones:** Sales CSV import & full dashboard pages (`Overview`, `Zones` + heatmap, `Sales`, `Settings`, CSV export) (**M5**), explainable promotion rules (**M6**), live RTSP reconnect, 30-day retention purge, ONNX Runtime benchmark & Caddy TLS / pilot checklist (**M7**).

---

## 5. Exact Prompt to Start Milestone 5 Cleanly (After Approving M4)

```text
M4 approved. Merge `milestone/m4-shelf-and-alerts` cleanly (`--no-ff`) into `main`, branch `milestone/m5-sales-and-dash`, and execute **Milestone 5 (`specs/tasks/M5-sales-and-dash.md`)** using `finishing-a-development-branch`, `executing-plans`, `test-driven-development`, `frontend-design`, and `verification-before-completion`.

Read `SESSION_HANDOFF.md`, `AGENTS.md`, `LICENSES.md`, `specs/02-domain-and-schema.md`, `specs/04-analytics-and-promos.md`, and `specs/tasks/M5-sales-and-dash.md`.

Key locked notes:
- Multi-zone SKU sales attributed to `zone_product.is_primary = TRUE` + shared-SKU badge on secondary zones; store totals sum `sales_line` directly.
- Sales CSV returns: accept negative `quantity` rows; keep atomic rollback on malformed rows + `?dry_run=true`.
- Mandatory disclaimer on zone-level attention vs. units sold ("directional comparison only, not an individual conversion rate").
- Check licences in `LICENSES.md` before installing any charting library.
- Follow strict RED -> GREEN TDD, run full suites + Docker verification, update `M5-sales-and-dash.md` and `SESSION_HANDOFF.md`, and HARD STOP at the M5 Stop Gate.
```
