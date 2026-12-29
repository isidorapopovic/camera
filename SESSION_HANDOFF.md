# ShelfSense — Session Handoff (Milestone 3 Complete — Awaiting Approval Before M4)

> **Status:** **M0 (`220f300`), M1 (`6796004`), and M2 (`9e5609a`) are approved & merged into `main`. Milestone 3 (`M3-counting-and-dwell.md`) is COMPLETE on branch `milestone/m3-counting-and-dwell`**, paused at the **M3 Stop Gate** awaiting explicit human approval before starting **Milestone 4**.

---

## 1. Current State Snapshot

- **Git:**
  - `main`: includes merged M0 (`220f300`), M1 (`6796004`), and M2 (`9e5609a`).
  - Active branch: **`milestone/m3-counting-and-dwell`**.
- **Completed in M3:**
  - **Logging fix (`3f3f62e`):** Preserved `uvicorn.access` 5-tuple `record.args` in `SecretRedactingFilter` (redacting string elements in place), eliminating the M2 `ValueError: not enough values to unpack` log noise. Added `local_buffer/` to `.gitignore`.
  - **Durable SQLite WAL `EventBuffer` + `EventShipper` (`f53ea83`):** `vision/src/vision/buffer/sqlite_buffer.py` (`PRAGMA journal_mode=WAL; synchronous=FULL; busy_timeout=5000`, `RLock`, bounded `max_rows`, idempotent `event_id` enqueue) and `shipper.py` (exponential backoff `1s -> 30s`, acks `accepted + duplicates`, keeps `rejected` with higher `retry_count` so new events are never head-of-line blocked).
  - **Vision Worker Analytics Wiring (`193d9a9`):** Wired `LineCrosser` + `DwellTracker` (`stitch_window_sec=2.5`, `stitch_radius_norm=0.06`, configurable `dwell_stop_sec`/`dwell_engaged_sec`, `max_dwell_sec=1800.0` anomaly cap) + clean EOF / `SIGTERM` / `SIGINT` open-dwell flush + resilient heartbeat handling into `vision/src/vision/worker.py`; added `buffer_data:/data/buffer` volume & `VISION_BUFFER_PATH` in `deploy/docker-compose.yml`.
  - **Idempotent Event Ingestion (`d60e424`):** `POST /api/v1/ingest/events` protected strictly by `INGEST_API_KEY`, per-event Pydantic validation + savepoints, `schema_version == 1`, camera/store/zone checks, and PostgreSQL `INSERT ... ON CONFLICT (event_id) DO NOTHING RETURNING id`.
  - **Incremental Hourly Rollups & Unknown Tracking (`061acac`):** `backend/src/backend/services/aggregates.py` updates `hourly_store_metric` and `hourly_zone_metric` **only** for newly inserted rows using UTC hour buckets; `/ingest/heartbeat` records `valid_camera_minutes` vs. `unknown_minutes` (never zero visits for offline cameras) and syncs `camera_offline`/`camera_degraded` alerts (+ `mark_stale_cameras_offline` sweep helper).
  - **Outage & Replay Integration Test (`8b21af2`):** `tests/integration/test_m3_offline_recovery.py` proves 10 visits + 5 stitched dwells survive a `503` outage + DB reopen in SQLite WAL, drain cleanly on recovery, and replay identically with zero double-counting.
- **No new dependencies added:** Uses Python stdlib `sqlite3` plus already-audited `LICENSES.md` packages. Zero LGPL/GPL/AGPL/`psycopg`/`ultralytics`.

---

## 2. Fresh Verification Evidence (2026-12-29)

- **`vision/tests`:** `52 passed in 8.45s`
- **`backend/tests` + `test_m2_zone_worker.py` + `test_m3_offline_recovery.py`:** `38 passed, 8 warnings in 66.93s`
- **`frontend` tests & build:** `7 passed` (`4.81s`); `vite build` → `dist/assets/index-BTdxiTV1.js 245.15 kB` (`1.10s`)
- **`vision.eval --help`:** exit `0`
- **Live Docker stack (`deploy-postgres-1`, `deploy-backend-1` rebuilt, `deploy-frontend-1`):**
  - `VISION_PROFILE_EXIT=0`
  - `HEALTH: 200 {'status': 'ok', 'db_ok': True, 'version': '0.1.0'}`
  - `WRONG_KEY: 401`
  - `INGEST_1: 200 {'accepted': ['de5a5449-8fa7-4a83-8ac6-d774fa4bdd64'], 'duplicates': [], 'rejected': []}`
  - `INGEST_2_REPLAY: 200 {'accepted': [], 'duplicates': ['de5a5449-8fa7-4a83-8ac6-d774fa4bdd64'], 'rejected': []}`
  - `PROBE_CLEANUP_DELETED: 1` (cleaned up synthetic probe row & decremented probe counter)
  - Backend logs show clean `uvicorn.access` lines with zero `ValueError` tracebacks and zero leaked secrets.

---

## 3. Running Stack & Verified Commands

- **UI:** `http://localhost:5173` (Demo `owner`: `owner@demo.shelfsense.local`, Demo `staff`: `staff@demo.shelfsense.local`, passwords in local gitignored `.env`).

```powershell
# Start stack (optional vision worker profile)
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
docker compose -f deploy/docker-compose.yml --env-file .env --profile vision config --quiet

# Run vision worker locally with durable SQLite WAL buffer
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

- **Real-store accuracy:** `UNMEASURED — pending consented local retail footage` (synthetic/scripted clips verify math and durability only).
- **Snapshot detector stub (from M2):** `backend/src/backend/api/v1/cameras.py::_get_snapshot_detector()` returns `None` by default until wired to a lazy-loaded ONNX detector for real footage.
- **Unbuilt milestones:** Shelf monitoring & hysteresis + SSE live alerts (**M4**), Sales CSV import & full dashboard trend charts (**M5**), explainable promotion rules (**M6**), live RTSP exponential backoff, 30-day retention purge job, ONNX Runtime benchmark & Caddy TLS / pilot checklist (**M7**).

---

## 5. Exact Prompt to Start Milestone 4 Cleanly (After Approving M3)

```text
M3 approved. Merge `milestone/m3-counting-and-dwell` cleanly (`--no-ff`) into `main`, branch `milestone/m4-shelf-and-alerts`, and execute **Milestone 4 (`specs/tasks/M4-shelf-and-alerts.md`)** using `finishing-a-development-branch`, `executing-plans`, `test-driven-development`, `frontend-design`, and `verification-before-completion`.

Read `SESSION_HANDOFF.md`, `AGENTS.md`, `LICENSES.md`, `specs/02-domain-and-schema.md`, `specs/03-vision-interfaces.md`, `specs/04-analytics-and-promos.md`, and `specs/tasks/M4-shelf-and-alerts.md`.

Key locked notes:
- Long occlusion (`> 600s`): transition to `UNKNOWN`, reset pending open/close hysteresis counters, emit `camera_degraded`.
- False-alarm cooldown (`7200s`): suppress same-or-lower severity (`shelf_low` suppresses `shelf_low` while allowing `shelf_empty` escalation).
- Optional alert snapshots ON by default ONLY after mandatory `PersonBlurFilter.blur_persons`, configurable OFF per store.
- Follow strict RED -> GREEN TDD, run full suites + live Docker SSE/alert probe, update `M4-shelf-and-alerts.md` and `SESSION_HANDOFF.md`, and HARD STOP at the M4 Stop Gate for approval.
```
