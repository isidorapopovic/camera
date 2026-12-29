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

- **M2 human approval completed.**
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

- [ ] **Step 1: Write failing tests** in `test_sqlite_buffer.py`:
  - `test_events_survive_reopen` (close & re-instantiate DB)
  - `test_duplicate_event_id_enqueue_is_idempotent`
  - `test_concurrent_enqueue_and_dequeue_no_lock_errors`
  - `test_shipper_backs_off_on_500_and_acks_accepted_plus_duplicates`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** `sqlite_buffer.py` and `shipper.py` (uses `httpx.Client` with `Authorization: Bearer <key>`; deletes rows only on `2xx` ack for `accepted` + `duplicates`).
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(vision): implement durable SQLite WAL event buffer and HTTP shipper"`

### Task 2: Wire `LineCrosser` & `DwellTracker` into Vision Worker
**Files:**
- Modify: `vision/src/vision/worker.py`
- Test: `vision/tests/unit/test_worker_events.py`

**Interfaces:**
- Consumes store thresholds (`dwell_stop_sec`, `dwell_engaged_sec`) from `GET /api/v1/cameras/{id}/config`.
- Produces `EventEnvelope` records (`visit_event` and `dwell_event`) enqueued into `EventBuffer`; registers `SIGTERM`/`SIGINT` handler calling `dwell_tracker.flush()` before exit.

- [ ] **Step 1: Write failing tests** using `FakeVideoSource` + `FakeDetector` + `FakeTracker` + `InMemoryEventBuffer`:
  - `test_worker_emits_visit_and_stitched_dwell_envelopes_matching_schema`
  - `test_worker_flushes_open_dwell_on_eof`
  - `test_all_event_envelopes_carry_uuid_and_schema_version_1`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** analytics wiring and graceful flush in `worker.py`.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(vision): emit visit and dwell events via offline buffer"`

### Task 3: Idempotent `POST /api/v1/ingest/events` Endpoint
**Files:**
- Create: `backend/src/backend/schemas/ingest.py`
- Create: `backend/src/backend/services/ingest.py`
- Modify: `backend/src/backend/api/v1/ingest.py`
- Test: `backend/tests/test_ingest_idempotency.py`

**Interfaces:**
- `POST /api/v1/ingest/events` (`require_ingest_key`) accepts `{ "schema_version": 1, "events": [EventEnvelope, ...] }`.
- Returns `200 OK`: `{ "accepted": [uuid...], "duplicates": [uuid...], "rejected": [{ "event_id", "reason" }] }`.
- Rejects unsupported `schema_version` cleanly.

- [ ] **Step 1: Write failing tests**:
  - `test_first_ingest_accepts_and_second_replay_marks_duplicate`
  - `test_unknown_schema_version_rejected_without_aborting_valid_events`
  - `test_missing_or_wrong_ingest_key_returns_401`
  - `test_event_camera_store_mismatch_rejected`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** `schemas/ingest.py`, `services/ingest.py` using `INSERT ... ON CONFLICT (event_id) DO NOTHING RETURNING id`, and route handler in `api/v1/ingest.py`.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(backend): add idempotent /api/v1/ingest/events endpoint"`

### Task 4: Incremental Hourly Aggregate Rollups & Unknown-Minutes Tracking
**Files:**
- Create: `backend/src/backend/services/aggregates.py`
- Modify: `backend/src/backend/services/ingest.py` (trigger rollups **only** when `RETURNING id` is non-empty)
- Test: `backend/tests/test_hourly_aggregates.py`

**Interfaces:**
- `apply_visit_to_hourly(session, event)` → upserts `hourly_store_metric` (`visits_inward`/`visits_outward`).
- `apply_dwell_to_hourly(session, event)` → upserts `hourly_zone_metric` (`stops_count`, `engaged_count`, `total_dwell_sec`).
- `record_camera_minute(session, camera_id, bucket_start_utc, is_valid: bool)` → increments `valid_camera_minutes` or `unknown_minutes`.
- Uses UTC hour bucket `date_trunc('hour', ts)` so DST transitions never merge distinct UTC hours.

- [ ] **Step 1: Write failing tests**:
  - `test_duplicate_event_does_not_double_count_hourly_metrics`
  - `test_non_stop_dwell_under_3s_does_not_increment_stops_count`
  - `test_offline_heartbeat_increments_unknown_minutes_never_visits`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** PostgreSQL `INSERT ... ON CONFLICT (...) DO UPDATE` rollups in `aggregates.py` and hook into `ingest.py`.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(backend): add incremental hourly aggregate rollups with unknown tracking"`

### Task 5: Offline Recovery & Occlusion Integration Test
**Files:**
- Create: `tests/integration/test_m3_offline_recovery.py`

- [ ] **Step 1: Write integration test** simulating API outage (503 / stopped endpoint) → worker buffers 10 visits + 5 stitched dwells into real temp SQLite WAL file → API comes up → shipper drains → replay identical SQLite batch a second time → verify Postgres `visit_event`, `dwell_event`, `hourly_store_metric`, and `hourly_zone_metric` match exact expected counts.
- [ ] **Step 2: Run test** — `pytest tests/integration/test_m3_offline_recovery.py -v`.
- [ ] **Step 3: Commit** — `git commit -m "test(integration): verify offline SQLite buffering and idempotent replay"`

## 4. Automated & Manual Verification Commands (Definition of Done)

```powershell
# 1. Full unit + integration checks
pytest vision/tests/unit/test_sqlite_buffer.py vision/tests/unit/test_worker_events.py -v
pytest backend/tests/test_ingest_idempotency.py backend/tests/test_hourly_aggregates.py -v
pytest tests/integration/test_m3_offline_recovery.py -v

# 2. Re-run M0 eval on local clip if available to confirm zero accuracy regression
python -m vision.eval --help
```

**Manual Checks:**
- Run `vision.worker` against a file camera while `backend` container is paused (`docker compose pause backend`), verify SQLite buffer pending count grows in logs, then unpause (`docker compose unpause backend`) and verify `pending_count` drains to `0` and `hourly_store_metric` updates cleanly.

## 5. Explicit Stop Gate

Before starting **M4 — Shelf Monitoring & Alerts**:

- [ ] Fresh pytest outputs and buffer drain log evidence included.
- [ ] Honest report of measured visit/dwell counts vs. ground truth (if real clip tested) and explicit note that UI charts are not yet wired (M5) and shelf monitoring is not yet wired (M4).
- [ ] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [ ] Exact local run commands provided.
- [ ] **HARD STOP:** Wait for explicit human approval before starting M4.
