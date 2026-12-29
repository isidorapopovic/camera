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
3. **False-alarm flicker:** Marking an alert `false_alarm` must suppress re-opening for `false_alarm_cooldown_sec = 7200s` unless a new shelf reference is saved.
4. **Escalation in place:** An open `shelf_low` alert receiving `N_open` consecutive `EMPTY` checks must escalate to `shelf_empty` (`severity = "empty"`) **in place**, keeping one alert row.
5. **Cross-store SSE leakage / orphaned subscribers:** Disconnecting an `EventSource` client must clean up its queue in the SSE hub; users must never receive events from another `store_id`.

---

## 1. Goal & Scope

- **Goal:** Ship end-to-end shelf availability monitoring: person-blurred `full`/`empty` reference capture, occlusion-safe `shelf_observation` scheduling in the vision worker, backend hysteresis alert state machine (`open`/`acknowledged`/`resolved`/`auto_resolved`/`false_alarm`), and a live SSE **Shelves & Alerts** dashboard page.
- **Done-when:** Capturing `full`/`empty` references, feeding repeated unoccluded `EMPTY` observations opens exactly one alert, live SSE delivers it to the browser without reload, staff actions update status, and `M_close = 2` consecutive `FULL` observations auto-resolve it.

### In Scope
- Shelf reference capture & upload API (`POST /api/v1/zones/{id}/references`, `GET /api/v1/zones/{id}/references`) with mandatory person-blurring and SHA-256 checksums.
- Worker periodic shelf evaluation loop (`shelf_check_interval_sec = 45s`) emitting `shelf_observation` events (plus optional blurred snapshot).
- Backend hysteresis state machine + `GET /api/v1/alerts` + `PATCH /api/v1/alerts/{id}` (`acknowledge`, `resolve`, `false_alarm`) for `owner` and `staff`.
- Store-scoped SSE hub + `GET /api/v1/alerts/stream` with 15s keepalive comments.
- Frontend **Shelves & Alerts** page + `useAlertStream` hook + `ShelfReferenceCapture` component.

### Out of Scope
- Shelf v2 trained classifier (only if v1 misses evaluation targets), CSV sales import & other dashboard pages (M5), promotion suggestions (M6), RTSP backoff hardening (M7).

### Stub/Mock Disclosure Rule
- Clearly document Shelf v1's known sensitivity to extreme lighting/camera movement and surface `unknown_reason` badges explicitly in the UI.

## 2. Prerequisites

- **M3 human approval completed.**
- Working M0 `ReferenceCompareV1` + `PersonBlurFilter`, M2 camera/shelf zone setup, and M3 `/api/v1/ingest/events` pipeline.

## 3. Concrete File-by-File Tasks

### Task 1: Person-Blurred Shelf Reference Capture API
**Files:**
- Create: `backend/src/backend/services/shelf_references.py`
- Create: `backend/src/backend/api/v1/shelf_references.py`
- Modify: `backend/src/backend/api/v1/cameras.py` (include active shelf reference metadata & checksums in `/config`)
- Test: `backend/tests/test_shelf_references.py`

**Interfaces:**
- `POST /api/v1/zones/{zone_id}/references` (`owner` only): accepts `reference_type` (`full` | `empty`) and either triggers live camera frame grab or accepts uploaded still image.
- Runs `Detector` + `PrivacyFilter.blur_persons` **before** saving under `MEDIA_ROOT/references/`, computes `checksum_sha256`, deactivates prior active reference of same type in one DB transaction, and clears any active `false_alarm` cooldown for that shelf.

- [ ] **Step 1: Write failing tests**:
  - `test_reference_rejects_non_shelf_zone_type` (`entrance_line`/`aisle` → `422`)
  - `test_reference_blurs_person_before_disk_write`
  - `test_new_reference_deactivates_previous_and_records_sha256`
  - `test_staff_gets_403_uploading_reference`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** `shelf_references.py` and router; expose active reference URLs + checksums on `GET /api/v1/cameras/{id}/config`.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(backend): add person-blurred full/empty shelf reference capture API"`

### Task 2: Worker Periodic Shelf-Check Scheduler
**Files:**
- Modify: `vision/src/vision/worker.py`
- Modify: `vision/src/vision/config_client.py` (download & SHA-256-verify active `ShelfReferenceBundle` images)
- Test: `vision/tests/unit/test_worker_shelf_loop.py`

**Interfaces:**
- Runs `ReferenceCompareV1.evaluate(frame, zone, reference, person_boxes)` every `shelf_check_interval_sec` (default `45s`) using PTS (files) or monotonic clock (live).
- Emits `EventEnvelope(type="shelf_observation", payload={ zone_id, observed_at_utc, state, confidence_score, unknown_reason, method_version, blurred_snapshot_path })`.

- [ ] **Step 1: Write failing tests** using `FakeVideoSource`, `FakeDetector`, and `FakeShelfChecker`:
  - `test_shelf_check_runs_on_configured_interval_not_every_person_frame`
  - `test_occluded_shelf_emits_unknown_with_reason_and_null_confidence`
  - `test_missing_reference_emits_unknown_missing_reference`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** reference bundle caching and shelf scheduler inside `worker.py`. Respect configurable `save_blurred_alert_snapshots` flag (pass through `PrivacyFilter.blur_persons` whenever enabled).
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(vision): schedule occlusion-safe shelf checks in vision worker"`

### Task 3: Backend Hysteresis Engine & Alert Lifecycle API
**Files:**
- Create: `backend/src/backend/services/alerts.py`
- Create: `backend/src/backend/api/v1/alerts.py`
- Modify: `backend/src/backend/services/ingest.py` (handle `shelf_observation` → hourly rollup + `process_shelf_observation`)
- Test: `backend/tests/test_alert_hysteresis.py`

**Interfaces:**
- Constants: `N_OPEN = 3`, `M_CLOSE = 2`, `FALSE_ALARM_COOLDOWN_SEC = 7200`, `MAX_OCCLUSION_FREEZE_SEC = 600`.
- Endpoints:
  - `GET /api/v1/alerts?status=&zone_id=&limit=` (`owner`/`staff`)
  - `PATCH /api/v1/alerts/{id}` with `{ "action": "acknowledge" | "resolve" | "false_alarm", "note": "..." }` (`owner`/`staff`).

- [ ] **Step 1: Write failing tests**:
  - `test_2_empty_does_not_open_alert_3rd_opens_one_alert`
  - `test_occlusion_freezes_open_and_close_counters`
  - `test_low_alert_escalates_to_empty_in_place`
  - `test_4th_empty_updates_last_confirmed_without_duplicate`
  - `test_2_full_auto_resolves_open_and_acknowledged_alerts`
  - `test_false_alarm_suppresses_reopen_during_2h_cooldown`
  - `test_camera_moved_opens_camera_degraded_not_shelf_empty`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** `alerts.py` (persisting lightweight per-zone hysteresis state atomically in Postgres or `shelf_zone_state` row/JSON inside a transaction lock `SELECT ... FOR UPDATE`) and `api/v1/alerts.py`.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(backend): implement shelf alert hysteresis and lifecycle API"`

### Task 4: Store-Scoped SSE Live Alert Hub
**Files:**
- Create: `backend/src/backend/sse/__init__.py`
- Create: `backend/src/backend/sse/hub.py`
- Modify: `backend/src/backend/api/v1/alerts.py` (add `GET /api/v1/alerts/stream`)
- Modify: `backend/src/backend/services/alerts.py` (publish event after DB commit)
- Test: `backend/tests/test_sse_alerts.py`

**Interfaces:**
- `GET /api/v1/alerts/stream` (authenticated cookie session): `text/event-stream`, sends `event: alert_updated\ndata: {...}\n\n` scoped strictly to `user.store_id`, plus `: keepalive\n\n` every `15s`.

- [ ] **Step 1: Write failing tests**:
  - `test_sse_requires_authentication`
  - `test_sse_delivers_store_alert_and_isolates_other_store`
  - `test_sse_disconnect_unregisters_subscriber_queue`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** in-process `asyncio.Queue`-based `AlertSseHub` (bounded per-client queue; drops stale if client stalls).
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(backend): add store-scoped SSE live alert stream"`

### Task 5: Frontend Shelves & Alerts Page + Live SSE Hook
**Files:**
- Create: `frontend/src/hooks/useAlertStream.ts`
- Create: `frontend/src/components/ShelfReferenceCapture.tsx`
- Create: `frontend/src/pages/ShelvesAlertsPage.tsx`
- Modify: `frontend/src/App.tsx` (mount real page)
- Test: `frontend/src/pages/__tests__/ShelvesAlertsPage.test.tsx`

**Interfaces:**
- `useAlertStream(onEvent)` opens `EventSource('/api/v1/alerts/stream', { withCredentials: true })` with automatic backoff status badge (`Live` / `Reconnecting`).
- Displays per-shelf current state (`full` / `low` / `empty` / `unknown` + `unknown_reason`), open alerts with **Acknowledge**, **Resolve**, and **False Alarm** buttons, and blurred reference capture modal for `owner`.

- [ ] **Step 1: Write failing Vitest tests**:
  - `renders unknown state badge with occlusion reason (never shows empty)`
  - `SSE alert_updated inserts new open alert card without page refresh`
  - `clicking False Alarm sends PATCH action and updates status`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** `useAlertStream.ts`, `ShelfReferenceCapture.tsx`, and `ShelvesAlertsPage.tsx`.
- [ ] **Step 4: Run tests & Vite build**.
- [ ] **Step 5: Commit** — `git commit -m "feat(frontend): build live SSE Shelves and Alerts page"`

## 4. Automated & Manual Verification Commands (Definition of Done)

```powershell
# 1. Backend & vision tests
pytest vision/tests/unit/test_worker_shelf_loop.py -v
pytest backend/tests/test_shelf_references.py backend/tests/test_alert_hysteresis.py backend/tests/test_sse_alerts.py -v

# 2. Frontend tests & build
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

**Manual Checks:**
- Open **Shelves & Alerts** in one browser tab; trigger 3 `EMPTY` `shelf_observation` events (via worker or authenticated test ingest script) → confirm alert appears live via SSE within seconds; trigger 2 `FULL` observations → confirm status transitions to `auto_resolved`.
- Verify captured `full`/`empty` reference images in `/data/media/references/` have any visible person blurred.
- Verify occluded/moved frames display `Unknown` with explicit reason text, never `Empty`.

## 5. Explicit Stop Gate

Before starting **M5 — Sales Import & Dashboard**:

- [ ] Fresh outputs for pytest, vitest, Vite build, and live SSE demonstration included.
- [ ] Explicit statement of Shelf v1 lighting/camera-move caveats and any unmeasured real-store recall/precision metrics.
- [ ] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [ ] Exact local run commands provided.
- [ ] **HARD STOP:** Wait for explicit human approval before starting M5.
