# M3 — Visitor Counting, Dwell, Offline Buffer & Hourly Aggregates

**Tech Stack:** Python `sqlite3` (WAL mode), `httpx`, FastAPI, PostgreSQL (`ON CONFLICT DO NOTHING` + atomic upsert rollups), `pytest`.
**Specs:** [AGENTS.md](../../AGENTS.md) · [GLOSSARY.md](../../GLOSSARY.md) · [01-architecture.md](../01-architecture.md) · [02-domain-and-schema.md](../02-domain-and-schema.md) · [03-vision-interfaces.md](../03-vision-interfaces.md) · [04-analytics-and-promos.md](../04-analytics-and-promos.md)

> **Canonical Endpoint Note:** Per `specs/01-architecture.md` and `specs/02-domain-and-schema.md`, worker event ingestion is mounted at **`POST /api/v1/ingest/events`** (protected strictly by `Authorization: Bearer <INGEST_API_KEY>`).

## Global Constraints

- Every emitted event carries `event_id` (UUID), `schema_version` (`1`), `store_id`, `camera_id`, `occurred_at_utc`, `source_clock_type`, `type`, and `payload`.
- Retries **never** duplicate raw rows or double-increment hourly aggregate counters.
- `track_session_id` is ephemeral and random per camera run; never persisted across cameras or linked to identity.
- Offline camera periods record `unknown_minutes`, never `0` visits.

## Review Focus

1. **Duplicate batch replay:** Posting the identical batch twice must return the second batch under `duplicates` and leave `hourly_store_metric` / `hourly_zone_metric` unchanged.
2. **Worker EOF / SIGTERM:** Pending `active` or `pending_stitch` dwell sessions must flush cleanly into the SQLite buffer on shutdown.
3. **API outage recovery:** If FastAPI stops for 5+ minutes, events accumulate safely in SQLite WAL (`PRAGMA synchronous=FULL`) and drain in order once FastAPI returns.
4. **SQLite concurrency:** Worker thread calling `enqueue()` while shipper thread calls `dequeue_batch()`/`mark_acked()` must not raise `database is locked`.
5. **Brief occlusion / track ID swap:** Track disappearing for `2.5s` inside a shelf zone and reappearing `0.05` away must emit **one** stitched `dwell_event` (`stitched_segments = 2`), not two stops.

---

## 1. Goal & Scope

- **Goal:** Emit production `visit_event` and `dwell_event` records from the vision worker through a durable SQLite WAL offline buffer to idempotent `POST /api/v1/ingest/events`, incrementally roll them into `hourly_store_metric` and `hourly_zone_metric`, and verify occlusion/outage resilience with automated tests.
- **Done-when:** Offline API outage + duplicate replay integration test passes with exact row counts and zero duplicate increments; unit tests verify oscillation, track-loss stitching, and `unknown_minutes` accounting.

### In Scope
- `SqliteEventBuffer` implementing `EventBuffer` + exponential-backoff HTTP shipper.
- Wiring `LineCrosser` and `DwellTracker` into `vision/src/vision/worker.py`.
- `POST /api/v1/ingest/events` idempotent ingestion service + `hourly_store_metric` / `hourly_zone_metric` incremental upserts.
- Heartbeat-driven `valid_camera_minutes` vs. `unknown_minutes` tracking (including `camera_offline` alert transition on stale heartbeat).

### Out of Scope
- Shelf observation scoring/hysteresis/SSE (M4), Sales CSV import & dashboard charts (M5), promotion engine (M6), live RTSP backoff hardening (M7).

### Stub/Mock Disclosure Rule
- Clearly flag that M3 surfaces counts via API/DB/tests; dashboard trend charts render in M5.

## 2. Prerequisites

- **M2 human approval completed (`9e5609a` on `main`).**
- Working M0 `LineCrosser` & `DwellTracker`, M2 `vision.worker`, and M1 PostgreSQL schema (`visit_event`, `dwell_event`, `hourly_store_metric`, `hourly_zone_metric`).

## 3. Concrete File-by-File Tasks

### Task 1: SQLite WAL Offline Buffer & Exponential-Backoff Shipper
**Files:**
- Create: `vision/src/vision/buffer/__init__.py`
- Create: `vision/src/vision/buffer/sqlite_buffer.py`
- Create: `vision/src/vision/buffer/shipper.py`
- Test: `vision/tests/unit/test_sqlite_buffer.py`

**Interfaces:**
- `SqliteEventBuffer(db_path: Path, max_rows: int = 500_000)` implementing `EventBuffer` (`enqueue`, `dequeue_batch`, `mark_acked`, `mark_failed`, `pending_count`, `close`) with `PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA busy_timeout=5000;`.
- `EventShipper(buffer: EventBuffer, api_url: str, ingest_api_key: str, batch_size: int = 100, min_backoff_sec: float = 1.0, max_backoff_sec: float = 30.0)`.

- [x] **Step 1: Write failing tests** in `test_sqlite_buffer.py`:
  - `test_events_survive_reopen` (close & re-instantiate DB)
  - `test_duplicate_event_id_enqueue_is_idempotent`
  - `test_concurrent_enqueue_and_dequeue_no_lock_errors`
  - `test_shipper_backs_off_on_500_and_acks_accepted_plus_duplicates` (verifies `1.0s -> 2.0s` doubling)
  - `test_shipper_preserves_rejected_events_without_blocking_new_events`
- [x] **Step 2: Run tests to verify red** (`ModuleNotFoundError: No module named 'vision.buffer'`).
- [x] **Step 3: Implement** `sqlite_buffer.py` and `shipper.py` (uses `httpx.Client` with `Authorization: Bearer <key>`; deletes rows only on `2xx` ack for `accepted` + `duplicates`).
- [x] **Step 4: Run tests to verify green** (`5 passed in 1.27s`).
- [x] **Step 5: Commit** — `f53ea83` (`feat(vision): implement durable SQLite WAL event buffer and HTTP shipper`).

### Task 2: Wire `LineCrosser` & `DwellTracker` into Vision Worker
**Files:**
- Modify: `vision/src/vision/worker.py`
- Modify: `deploy/docker-compose.yml` (`buffer_data:/data/buffer` + `VISION_BUFFER_PATH`)
- Test: `vision/tests/unit/test_worker_events.py`

**Interfaces:**
- Consumes store thresholds (`dwell_stop_sec`, `dwell_engaged_sec`) from `GET /api/v1/cameras/{id}/config`.
- Produces `EventEnvelope` records (`visit_event` and `dwell_event`) enqueued into `EventBuffer`; registers `SIGTERM`/`SIGINT` handler calling `dwell_tracker.flush()` before exit.

- [x] **Step 1: Write failing tests** using `FakeVideoSource` + `FakeDetector` + scripted `Tracker` + `InMemoryEventBuffer`:
  - `test_worker_emits_visit_and_stitched_dwell_envelopes_matching_schema`
  - `test_worker_flushes_open_dwell_on_eof`
  - `test_worker_flushes_open_dwell_on_stop_event`
  - `test_worker_caps_anomalous_dwell_at_1800s`
  - `test_all_event_envelopes_carry_uuid_and_schema_version_1_and_survive_heartbeat_outage`
- [x] **Step 2: Run tests to verify red** (`5 failed` — unexpected keyword argument `event_buffer`).
- [x] **Step 3: Implement** analytics wiring and graceful flush in `worker.py` (`stitch_window_sec=2.5`, `stitch_radius_norm=0.06`, `max_dwell_sec=1800.0`).
- [x] **Step 4: Run tests to verify green** (`52 passed in 5.20s` across full `vision/tests`).
- [x] **Step 5: Commit** — `193d9a9` (`feat(vision): emit visit and dwell events via offline buffer`).

### Task 3: Idempotent `POST /api/v1/ingest/events` Endpoint
**Files:**
- Create: `backend/src/backend/schemas/ingest.py`
- Create: `backend/src/backend/services/ingest.py`
- Modify: `backend/src/backend/api/v1/ingest.py`
- Modify: `backend/src/backend/logging.py` (fixed `uvicorn.access` 5-tuple formatting bug from M2)
- Test: `backend/tests/test_ingest_idempotency.py`

**Interfaces:**
- `POST /api/v1/ingest/events` (`require_ingest_key`) accepts `{ "schema_version": 1, "events": [EventEnvelope, ...] }`.
- Returns `200 OK`: `{ "accepted": [uuid...], "duplicates": [uuid...], "rejected": [{ "event_id", "reason" }] }`.
- Rejects unsupported `schema_version` cleanly.

- [x] **Step 1: Write failing tests**:
  - `test_first_ingest_accepts_and_second_replay_marks_duplicate`
  - `test_unknown_schema_version_rejected_without_aborting_valid_events`
  - `test_missing_or_wrong_ingest_key_returns_401`
  - `test_event_camera_store_mismatch_rejected`
  - `test_uvicorn_access_log_redacts_secrets_without_unpack_error`
- [x] **Step 2: Run tests to verify red** (`4 failed` 404, `1 passed` logging test).
- [x] **Step 3: Implement** `schemas/ingest.py`, `services/ingest.py` using `INSERT ... ON CONFLICT (event_id) DO NOTHING RETURNING id` inside per-event savepoints, and route handler in `api/v1/ingest.py`.
- [x] **Step 4: Run tests to verify green** (`5 passed in 5.35s`).
- [x] **Step 5: Commit** — `3f3f62e` (logging fix + `.gitignore`) and `d60e424` (`feat(backend): add idempotent /api/v1/ingest/events endpoint`).

### Task 4: Incremental Hourly Aggregate Rollups & Unknown-Minutes Tracking
**Files:**
- Create: `backend/src/backend/services/aggregates.py`
- Modify: `backend/src/backend/services/ingest.py` (trigger rollups **only** when `RETURNING id` is non-empty)
- Modify: `backend/src/backend/api/v1/ingest.py` (minute accounting + camera health alert sync)
- Modify: `backend/src/backend/schemas/setup.py` (optional `reported_minutes` on `HeartbeatIn`)
- Test: `backend/tests/test_hourly_aggregates.py`

**Interfaces:**
- `apply_visit_to_hourly(db, ...)` → upserts `hourly_store_metric` (`visits_inward`/`visits_outward`).
- `apply_dwell_to_hourly(db, ...)` → upserts `hourly_zone_metric` (`stops_count`, `engaged_count`, `total_dwell_sec`).
- `record_camera_minute(db, ...)` → increments `valid_camera_minutes` or `unknown_minutes`.
- `sync_camera_health_alert(db, ...)` / `mark_stale_cameras_offline(db, ...)`.
- Uses UTC hour bucket (`truncate_to_utc_hour`) so DST transitions never merge distinct UTC hours.

- [x] **Step 1: Write failing tests**:
  - `test_duplicate_event_does_not_double_count_hourly_metrics`
  - `test_non_stop_dwell_under_3s_does_not_increment_stops_count`
  - `test_offline_heartbeat_increments_unknown_minutes_never_visits`
  - `test_stale_camera_sweep_marks_offline_and_records_unknown`
  - `test_utc_hour_truncation_keeps_dst_hours_distinct`
- [x] **Step 2: Run tests to verify red** (`5 failed`).
- [x] **Step 3: Implement** PostgreSQL `INSERT ... ON CONFLICT (...) DO UPDATE` rollups in `aggregates.py` and hook into `ingest.py` and heartbeat route.
- [x] **Step 4: Run tests to verify green** (`10 passed in 6.47s` with `test_ingest_idempotency.py`).
- [x] **Step 5: Commit** — `061acac` (`feat(backend): add incremental hourly aggregate rollups with unknown tracking`).

### Task 5: Offline Recovery & Occlusion Integration Test
**Files:**
- Create: `tests/integration/test_m3_offline_recovery.py`

- [x] **Step 1: Write integration test** simulating API outage (`503` / unreachable heartbeat) → worker buffers 10 visits + 5 stitched dwells into real temp SQLite WAL file → reopen DB → drain to live FastAPI → replay identical batch a second time → verify Postgres `visit_event`, `dwell_event`, `hourly_store_metric`, and `hourly_zone_metric` match exact expected counts (`10` visits, `5` stitched stops, zero double-counting).
- [x] **Step 2: Run test** — `1 passed in 5.84s`.
- [x] **Step 3: Commit** — `8b21af2` (`test(integration): verify offline SQLite buffering and idempotent replay`).

## 4. Automated & Manual Verification Commands (Definition of Done)

```powershell
# 1. Full unit + integration checks
.\.venv\Scripts\pytest.exe vision/tests -v
.\.venv\Scripts\pytest.exe backend/tests tests/integration/test_m2_zone_worker.py tests/integration/test_m3_offline_recovery.py -v
npm --prefix frontend test -- --run
npm --prefix frontend run build

# 2. Re-run M0 eval on local clip if available to confirm zero accuracy regression
.\.venv\Scripts\python.exe -m vision.eval --help
```

**Manual Checks:**
- Run `vision.worker` against a file camera while `backend` container is paused (`docker compose pause backend`), verify SQLite buffer pending count grows in logs, then unpause (`docker compose unpause backend`) and verify `pending_count` drains to `0` and `hourly_store_metric` updates cleanly.

## 5. Explicit Stop Gate

Before starting **M4 — Shelf Monitoring & Alerts**:

- [x] Fresh pytest outputs, frontend build, and live Docker probe evidence recorded below.
- [x] Honest report of unmeasured real-clip accuracy and explicit note that UI charts are not yet wired (M5) and shelf monitoring is not yet wired (M4).
- [x] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [x] Exact local run commands provided.
- [x] **HARD STOP:** Wait for explicit human approval before starting M4.

## 6. Observed Verification Results (2026-12-29)

- **`vision/tests`:** `52 passed in 8.45s` (`test_sqlite_buffer`: 5, `test_worker_events`: 5, plus all M0/M2 tests).
- **`backend/tests` + `test_m2_zone_worker.py` + `test_m3_offline_recovery.py`:** `38 passed, 8 warnings in 66.93s` against PostgreSQL 16.
- **`frontend` tests & build:** `7 passed` (`4.81s`); `vite build` → `dist/assets/index-BTdxiTV1.js 245.15 kB` (`1.10s`).
- **`python -m vision.eval --help`:** exit `0`.
- **Docker Compose (`--profile vision config --quiet`):** `VISION_PROFILE_EXIT=0`; `deploy-backend` rebuilt and healthy.
- **Live Docker HTTP probe (`http://localhost:8000/api/v1/ingest/events`):**
  - `HEALTH: 200 {'status': 'ok', 'db_ok': True, 'version': '0.1.0'}`
  - `WRONG_KEY: 401`
  - `INGEST_1: 200 {'accepted': ['de5a5449-8fa7-4a83-8ac6-d774fa4bdd64'], 'duplicates': [], 'rejected': []}`
  - `INGEST_2_REPLAY: 200 {'accepted': [], 'duplicates': ['de5a5449-8fa7-4a83-8ac6-d774fa4bdd64'], 'rejected': []}`
  - `PROBE_CLEANUP_DELETED: 1` (removed synthetic probe event & decremented probe counter).
  - Backend access logs formatted cleanly with **zero** `ValueError: not enough values to unpack` errors and zero leaked secrets.
- **Real-store accuracy:** `UNMEASURED — pending consented local retail footage`.
