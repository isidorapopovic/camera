# M4 — Shelf Monitoring, Alert Lifecycle & Live SSE Stream

**Tech Stack:** Python `/vision` (`ReferenceCompareV1`, `PrivacyFilter`), FastAPI (REST + Server-Sent Events), PostgreSQL (`uq_one_open_shelf_alert`), React + TypeScript (`EventSource`), `pytest`, `vitest`.
**Specs:** [AGENTS.md](../../AGENTS.md) · [GLOSSARY.md](../../GLOSSARY.md) · [00-product-brief.md](../00-product-brief.md) · [01-architecture.md](../01-architecture.md) · [02-domain-and-schema.md](../02-domain-and-schema.md) · [03-vision-interfaces.md](../03-vision-interfaces.md) · [04-analytics-and-promos.md](../04-analytics-and-promos.md)

## Global Constraints

- **Every** saved shelf reference (`full`/`empty`) and optional alert snapshot **must** pass through `PrivacyFilter.blur_persons` prior to writing to `/data/media/`.
- Shelf status is evaluated **only** when unoccluded (`occluded_area / shelf_area <= 0.05` with `+0.02` margin). Occlusion returns `UNKNOWN(occluded_by_person)` and **freezes** hysteresis counters (never resets or advances).
- Moved camera (`inliers < 15` or shift `> 0.05`), dark/blown-out/blurred frames, or missing references emit `UNKNOWN` — **never** `EMPTY`.
- Enforce **at most one open/acknowledged alert per shelf** (`uq_one_open_shelf_alert`).
- SSE updates flow strictly server → browser (no WebSockets), scoped to the authenticated user's `store_id`.

## Review Focus

1. **Occlusion resetting hysteresis:** Two `EMPTY` checks → one `UNKNOWN(occluded_by_person)` → one `EMPTY` check **must** open the alert (counter stayed at `2` during occlusion).
2. **Concurrent duplicate open alerts:** Two simultaneous `EMPTY` events for the same `zone_id` must produce one `alert` row and update `last_confirmed_at_utc` without surfacing a `500` `IntegrityError`.
3. **False-alarm flicker:** Marking an alert `false_alarm` must suppress re-opening same-or-lower severity for `false_alarm_cooldown_sec = 7200s` (while still allowing `shelf_empty` escalation) unless a new shelf reference is saved.
4. **Escalation in place:** An open `shelf_low` alert receiving `N_open` consecutive `EMPTY` checks must escalate to `shelf_empty` (`severity = "empty"`) **in place**, keeping one alert row.
5. **Cross-store SSE leakage / orphaned subscribers:** Disconnecting an `EventSource` client must clean up its queue in the SSE hub; users must never receive events from another `store_id`.

---

## 1. Goal & Scope

- **Goal:** Ship end-to-end shelf availability monitoring: person-blurred `full`/`empty` reference capture, occlusion-safe `shelf_observation` scheduling in the vision worker, backend hysteresis alert state machine (`open`/`acknowledged`/`resolved`/`auto_resolved`/`false_alarm`), and a live SSE **Shelves & Alerts** dashboard page.
- **Done-when:** Capturing `full`/`empty` references, feeding repeated unoccluded `EMPTY` observations opens exactly one alert, live SSE delivers it to the browser without reload, staff actions update status, and `M_close = 2` consecutive `FULL` observations auto-resolve it.

### In Scope
- Shelf reference capture & upload API (`POST /api/v1/zones/{id}/references`, `GET /api/v1/zones/{id}/references`) with mandatory person-blurring and SHA-256 checksums.
- Worker periodic shelf evaluation loop (`shelf_check_interval_sec = 45s`) emitting `shelf_observation` events (plus optional blurred snapshot).
- Backend hysteresis state machine + `GET /api/v1/alerts` + `GET /api/v1/alerts/shelves` + `PATCH /api/v1/alerts/{id}` (`acknowledge`, `resolve`, `false_alarm`) for `owner` and `staff`.
- Store-scoped SSE hub + `GET /api/v1/alerts/stream` with 15s keepalive comments.
- Frontend **Shelves & Alerts** page + `useAlertStream` hook + `ShelfReferenceCapture` component.

### Out of Scope
- Shelf v2 trained classifier (only if v1 misses evaluation targets), CSV sales import & other dashboard pages (M5), promotion suggestions (M6), RTSP backoff hardening (M7).

### Stub/Mock Disclosure Rule
- Clearly document Shelf v1's known sensitivity to extreme lighting/camera movement and surface `unknown_reason` badges explicitly in the UI.

## 2. Prerequisites

- **M3 human approval completed (`f6b744f` on `main`).**
- Working M0 `ReferenceCompareV1` + `PersonBlurFilter`, M2 camera/shelf zone setup, and M3 `/api/v1/ingest/events` pipeline.

## 3. Concrete File-by-File Tasks

### Task 1: Person-Blurred Shelf Reference Capture API
**Files:**
- Modify: `backend/src/backend/db/models.py` (added `ShelfHysteresisState`)
- Create: `backend/alembic/versions/0002_shelf_hysteresis_state.py`
- Modify: `backend/src/backend/services/media.py` & `backend/src/backend/api/v1/media.py` (`snapshots|references|alerts` buckets)
- Create: `backend/src/backend/schemas/alerts.py`
- Create: `backend/src/backend/services/shelf_references.py`
- Create: `backend/src/backend/api/v1/shelf_references.py`
- Modify: `backend/src/backend/api/v1/cameras.py` (active `shelf_references` metadata + worker image download endpoint)
- Test: `backend/tests/test_shelf_references.py`

- [x] **Step 1: Write failing tests** (`test_reference_rejects_non_shelf_zone_type`, `test_reference_blurs_person_before_disk_write`, `test_new_reference_deactivates_previous_and_records_sha256`, `test_staff_gets_403_uploading_reference`).
- [x] **Step 2: Run tests to verify red** (`ImportError: cannot import name 'ShelfHysteresisState'`).
- [x] **Step 3: Implement** `0002_shelf_hysteresis_state`, generalized blurred media service, `shelf_references` API, and `/cameras/{id}/config` reference listing/download.
- [x] **Step 4: Run tests to verify green** (`13 passed in 11.62s` including `test_blurred_snapshot.py` and `test_schema_constraints.py` Alembic upgrade/downgrade).
- [x] **Step 5: Commit** — `284fab8` (`feat(backend): add person-blurred full/empty shelf reference capture API`).

### Task 2: Worker Periodic Shelf-Check Scheduler
**Files:**
- Modify: `vision/src/vision/worker.py`
- Modify: `vision/src/vision/config_client.py` (`ShelfReferenceMeta` + SHA-256-verified `fetch_shelf_references`)
- Test: `vision/tests/unit/test_worker_shelf_loop.py`

- [x] **Step 1: Write failing tests** (`test_shelf_check_runs_on_configured_interval_not_every_person_frame`, `test_occluded_shelf_emits_unknown_with_reason_and_null_confidence`, `test_missing_reference_emits_unknown_missing_reference`, `test_alert_snapshot_blurred_only_when_store_setting_enabled`).
- [x] **Step 2: Run tests to verify red** (`4 failed` — unexpected keyword argument `shelf_checker`).
- [x] **Step 3: Implement** reference bundle caching and shelf scheduler inside `worker.py` respecting `save_blurred_alert_snapshots` with mandatory `PrivacyFilter.blur_persons`.
- [x] **Step 4: Run tests to verify green** (`56 passed in 7.32s` across full `vision/tests`).
- [x] **Step 5: Commit** — `ca26f11` (`feat(vision): schedule occlusion-safe shelf checks in vision worker`).

### Task 3: Backend Hysteresis Engine & Alert Lifecycle API
**Files:**
- Modify: `backend/src/backend/services/aggregates.py` (`apply_shelf_observation_to_hourly`)
- Create: `backend/src/backend/services/alerts.py`
- Create: `backend/src/backend/api/v1/alerts.py`
- Modify: `backend/src/backend/services/ingest.py` (`shelf_observation` → hourly rollup + `process_shelf_observation`)
- Test: `backend/tests/test_alert_hysteresis.py`

- [x] **Step 1: Write failing tests** (2 EMPTY vs 3rd open, short occlusion freeze + `>600s` reset/`camera_degraded`, in-place `LOW -> EMPTY` escalation + 4th confirm, concurrent thread duplicate guard, 2 FULL auto-resolve, `7200s` same-or-lower `false_alarm` cooldown allowing `shelf_empty` escalation, `camera_moved`, cross-store `404`).
- [x] **Step 2: Run tests to verify red** (`8 failed`).
- [x] **Step 3: Implement** DB-locked `SELECT ... FOR UPDATE` hysteresis in `alerts.py` and `/api/v1/alerts` routes.
- [x] **Step 4: Run tests to verify green** (`8 passed in 10.44s`).
- [x] **Step 5: Commit** — `d9442a2` (`feat(backend): implement shelf alert hysteresis and lifecycle API`).

### Task 4: Store-Scoped SSE Live Alert Hub
**Files:**
- Create: `backend/src/backend/sse/__init__.py`
- Create: `backend/src/backend/sse/hub.py`
- Modify: `backend/src/backend/api/v1/alerts.py` (`GET /api/v1/alerts/stream`)
- Test: `backend/tests/test_sse_alerts.py`

- [x] **Step 1: Write failing tests** (`test_sse_requires_authentication`, `test_sse_delivers_store_alert_and_isolates_other_store`, `test_sse_disconnect_unregisters_subscriber_queue`).
- [x] **Step 2: Run tests to verify red** (`ModuleNotFoundError: No module named 'backend.sse'`).
- [x] **Step 3: Implement** thread-safe `AlertSseHub` (`loop.call_soon_threadsafe`, bounded drop-oldest queues) and authenticated `GET /api/v1/alerts/stream` with 15s keepalive and disconnect cleanup.
- [x] **Step 4: Run tests to verify green** (`3 passed in 3.39s`).
- [x] **Step 5: Commit** — `ccb7580` (`feat(backend): add store-scoped SSE live alert stream`).

### Task 5: Frontend Shelves & Alerts Page + Live SSE Hook
**Files:**
- Modify: `frontend/src/api/client.ts`
- Create: `frontend/src/hooks/useAlertStream.ts`
- Create: `frontend/src/components/ShelfReferenceCapture.tsx`
- Create: `frontend/src/pages/ShelvesAlertsPage.tsx`
- Modify: `frontend/src/App.tsx`, `frontend/src/styles/tokens.css`
- Test: `frontend/src/pages/__tests__/ShelvesAlertsPage.test.tsx`

- [x] **Step 1: Write failing Vitest tests** (Unknown state badge + occlusion reason, live SSE `alert_updated`, `False alarm` PATCH, `staff` triage vs hidden owner-only `References`).
- [x] **Step 2: Run tests to verify red** (`Failed to resolve import "../ShelvesAlertsPage"`).
- [x] **Step 3: Implement** `useAlertStream.ts`, `ShelfReferenceCapture.tsx`, and `ShelvesAlertsPage.tsx`.
- [x] **Step 4: Run tests & Vite build** (`11 passed in 3.95s`; `vite build` → `255.64 kB` in `734ms`).
- [x] **Step 5: Commit** — `3ac3173` (`feat(frontend): build live SSE Shelves and Alerts page`).

## 4. Automated & Manual Verification Commands (Definition of Done)

```powershell
# 1. Backend & vision tests
.\.venv\Scripts\pytest.exe vision/tests -v
.\.venv\Scripts\pytest.exe backend/tests tests/integration/test_m2_zone_worker.py tests/integration/test_m3_offline_recovery.py -v

# 2. Frontend tests & build
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

**Manual Checks:**
- Open **Shelves and alerts** in `http://localhost:5173`; trigger 3 `EMPTY` `shelf_observation` events → confirm alert appears live via SSE within seconds; trigger 2 `FULL` observations → confirm status transitions to `auto_resolved`.
- Verify captured `full`/`empty` reference images in `/data/media/references/` have any visible person blurred.
- Verify occluded/moved frames display `Unknown` with explicit reason text, never `Empty`.

## 5. Explicit Stop Gate

Before starting **M5 — Sales Import & Dashboard**:

- [x] Fresh outputs for pytest, vitest, Vite build, Alembic `0002` upgrade, and live SSE demonstration via Vite proxy recorded below.
- [x] Explicit statement of Shelf v1 lighting/camera-move caveats and unmeasured real-store recall/precision metrics included.
- [x] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [x] Exact local run commands provided.
- [ ] **HARD STOP:** Wait for explicit human approval before starting M5.

## 6. Observed Verification Results (2026-12-29)

- **`vision/tests`:** `56 passed in 7.40s` (`test_worker_shelf_loop`: `4`, plus all M0/M2/M3 tests).
- **`backend/tests` + `test_m2_zone_worker.py` + `test_m3_offline_recovery.py`:** `53 passed, 10 warnings in 74.24s` against PostgreSQL 16.
- **`frontend` tests & build:** `11 passed` (`3.95s`); `vite build` → `dist/assets/index-pqSnzCmG.js 255.64 kB`, `index-4m2c3u33.css 14.94 kB` (`734ms`).
- **Docker Compose migration & rebuild:** `deploy-backend` + `deploy-frontend` rebuilt and healthy; `alembic upgrade head` applied `0001_initial_schema -> 0002_shelf_hysteresis_state`.
- **Live Docker + Vite Proxy SSE Probe (`http://localhost:5173`):**
  - `TARGET_SHELF: Premium Coffee Shelf camera: Center Aisle & Shelves (Demo)`
  - `REF_FULL: 201 sha_ok= True png= 200 88161`
  - `REF_EMPTY: 201 sha_ok= True png= 200 79179`
  - `SSE_CONNECTED_VIA_VITE=True`
  - `SSE_EVENTS_RECEIVED: 2` (`alert_updated shelf_empty empty open`, `alert_updated shelf_empty empty auto_resolved`)
  - `PROBE_CLEANUP_OK=True` (cleaned up synthetic probe observations, alert, hysteresis state, and decremented probe counters).
- **Real-store accuracy:** `UNMEASURED — pending consented local retail footage`.
