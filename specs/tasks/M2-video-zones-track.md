# M2 — Video Input, Zone Drawing & Tracking

**Tech Stack:** FastAPI, React + TypeScript HTML5 Canvas, Python `/vision` worker (`VideoSource`, `Detector`, `Tracker`, `PrivacyFilter`).
**Specs:** [AGENTS.md](../../AGENTS.md) · [GLOSSARY.md](../../GLOSSARY.md) · [LICENSES.md](../../LICENSES.md) · [01-architecture.md](../01-architecture.md) · [02-domain-and-schema.md](../02-domain-and-schema.md) · [03-vision-interfaces.md](../03-vision-interfaces.md)

## Global Constraints

- Camera RTSP credentials live in env vars (`credentials_env_key`); reject any `source_ref` containing embedded plaintext `user:pass@`.
- Zones persist strictly as normalized `[0.0, 1.0]` coordinates (`entrance_line` = 2 pts + unit `inward_vector`; `aisle`/`shelf` = `>= 3` pts + null `inward_vector`).
- **Every** saved still-frame snapshot must pass through `PrivacyFilter.blur_persons` **before** hitting disk (`/data/media/`).
- Only `owner` role may create/edit/delete cameras, zones, products, and product links (`staff` = read-only `403` on writes).

## Review Focus

1. **Embedded RTSP password in `source_ref`:** `rtsp://admin:secret@192.168.1.5/stream` must fail Pydantic validation (`422`) and never be persisted or echoed in error text.
2. **Invalid polygon / missing inward vector:** Out-of-range coordinates (`> 1.0` or `< 0.0`), fewer than 3 vertices for `aisle`/`shelf`, or `entrance_line` without `inward_vector` must fail validation cleanly (`422`).
3. **Unblurred person saved on snapshot:** Snapshot endpoint must run person detection + `PrivacyFilter.blur_persons` before `imwrite`; write unit test proving person region pixel values differ from raw frame.
4. **Canvas resize coordinate drift:** Drawing a zone at `1280×720` display size and resizing to `640×360` must round-trip identical `[0..1]` coordinates within `±0.002`.
5. **Camera with zero zones:** Vision worker must still start, track people, and emit healthy heartbeats without crashing.

---

## 1. Goal & Scope

- **Goal:** Deliver Camera/Zone/Product CRUD, person-blurred still-frame capture, an interactive normalized `[0..1]` React canvas zone editor, product/category linking, and a live vision worker orchestrator running `VideoSource → Sampler → Detector → Tracker` and posting heartbeats.
- **Done-when:** An `owner` can register a file-backed camera, capture a person-blurred still frame, draw and save `entrance_line`/`aisle`/`shelf` zones on canvas, link products, and observe the vision worker loading those zones and reporting live FPS/CPU/RAM heartbeats to `/api/v1/health`.

### In Scope
- Backend REST CRUD: `/api/v1/cameras`, `/api/v1/zones`, `/api/v1/products`, zone-product links.
- Person-blurred snapshot capture (`POST /api/v1/cameras/{id}/snapshot`) + authenticated media serving (`GET /api/v1/media/{filename}`).
- Vision worker config loader + orchestrator (`vision/src/vision/worker.py`) + `POST /api/v1/ingest/heartbeat` telemetry.
- Frontend **Cameras & Setup** page with HTML5 canvas polygon/line editor, inward arrow toggle, and product linking modal.

### Out of Scope
- Persisting `visit_event`/`dwell_event` or SQLite buffering (M3), shelf reference `full`/`empty` monitoring & alerts (M4), live RTSP exponential backoff hardening (M7).

### Stub/Mock Disclosure Rule
- Clearly note that camera heartbeats work in M2 while visit/dwell event emission and shelf alerts are not yet wired (M3/M4).

## 2. Prerequisites

- **M1 human approval completed** and Docker Compose stack healthy.
- M0 `vision` package installed with verified `Detector`, `Tracker`, `PrivacyFilter`, and `FileVideoSource`.
- Any new frontend/backend dependencies checked in `LICENSES.md` prior to install.

## 3. Concrete File-by-File Tasks

### Task 1: Camera, Zone & Product CRUD APIs
**Files:**
- Create: `backend/src/backend/schemas/setup.py`
- Create: `backend/src/backend/api/v1/cameras.py`
- Create: `backend/src/backend/api/v1/zones.py`
- Create: `backend/src/backend/api/v1/products.py`
- Modify: `backend/src/backend/main.py` (mount routers)
- Test: `backend/tests/test_setup_crud.py`

**Interfaces:**
- Produces:
  - `GET/POST /api/v1/cameras`, `GET/PATCH/DELETE /api/v1/cameras/{id}`, `GET /api/v1/cameras/{id}/config` (returns camera + active zones for worker auth via `INGEST_API_KEY`).
  - `GET/POST /api/v1/zones`, `PATCH/DELETE /api/v1/zones/{id}`.
  - `GET/POST /api/v1/products`, `PATCH/DELETE /api/v1/products/{id}`, `PUT /api/v1/zones/{id}/products` (`[{ product_id, is_primary }]`).

- [ ] **Step 1: Write failing tests** in `test_setup_crud.py`:
  - `test_camera_rejects_rtsp_url_with_embedded_password`
  - `test_zone_rejects_out_of_range_coords_and_missing_inward_vector`
  - `test_staff_gets_403_on_camera_zone_product_mutations`
  - `test_zone_product_linking_replaces_and_preserves_is_primary`
- [ ] **Step 2: Run tests to verify red** — `pytest backend/tests/test_setup_crud.py -v`.
- [ ] **Step 3: Implement** Pydantic validators (regex blocking `://[^/@]+:[^/@]+@` in `source_ref`; unit-vector check on `inward_vector`) and CRUD routers.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(backend): add camera, zone, and product CRUD with RBAC and validation"`

### Task 2: Person-Blurred Still-Frame Capture & Authenticated Media Route
**Files:**
- Create: `backend/src/backend/services/media.py`
- Modify: `backend/src/backend/api/v1/cameras.py` (add `POST /{id}/snapshot`)
- Create: `backend/src/backend/api/v1/media.py` (`GET /api/v1/media/{bucket}/{filename}`)
- Test: `backend/tests/test_blurred_snapshot.py`

**Interfaces:**
- Consumes: `Detector`, `PrivacyFilter` (from `/vision` shared import or dedicated helper call), `MEDIA_ROOT`.
- Produces: `POST /api/v1/cameras/{id}/snapshot` → `{ snapshot_url, width, height, blurred_person_count, captured_at_utc }`; path-traversal-safe authenticated image GET endpoint.

- [ ] **Step 1: Write failing tests**:
  - `test_snapshot_blurs_detected_persons_before_writing_disk` (fake detector returning known bbox asserts written PNG region pixels differ from source frame)
  - `test_media_route_blocks_path_traversal_and_unauth_access`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** `media.py` ensuring `PrivacyFilter.blur_persons` runs prior to `cv2.imencode` / atomic file write under `MEDIA_ROOT/snapshots/`; validate resolved path stays strictly inside `MEDIA_ROOT`.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(backend): add mandatory person-blurred camera snapshot capture"`

### Task 3: Vision Worker Orchestrator & Heartbeat Endpoint
> **M0 CPU Note:** `yolox_s.onnx` (`640×640`) measured `3.25 FPS` (`132.39 ms` P50, `878.68 ms` P95) on CPU-only `CPUExecutionProvider`. Expose ONNX Runtime `intra_op_num_threads` config and benchmark Apache-2.0 `yolox_tiny.onnx` / `yolox_nano.onnx` (`416×416`) when tuning live worker cadence.
**Files:**
- Create: `backend/src/backend/api/v1/ingest.py` (`POST /api/v1/ingest/heartbeat` only in M2; `/events` added in M3)
- Create: `vision/src/vision/config_client.py`
- Create: `vision/src/vision/worker.py`
- Test: `vision/tests/unit/test_worker_heartbeat.py`

**Interfaces:**
- Worker CLI: `python -m vision.worker --camera-id <UUID> --api-url http://backend:8000` (reads `INGEST_API_KEY` from env).
- Heartbeat payload matches `WorkerMetrics` (`camera_id`, `processing_fps`, `inference_ms_p50`, `inference_ms_p95`, `end_to_end_delay_ms`, `dropped_frames`, `cpu_pct`, `memory_rss_mb`, `buffer_pending_count`, `execution_provider`, `status`).

- [ ] **Step 1: Write failing tests**:
  - `test_worker_runs_with_zero_zones_and_emits_heartbeat`
  - `test_heartbeat_requires_ingest_api_key_and_updates_camera_status`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** `config_client.py`, `worker.py` (`VideoSource → Sampler → Detector → Tracker → heartbeat`), and `ingest.py` heartbeat handler.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(vision,backend): wire vision worker pipeline and heartbeat telemetry"`

### Task 4: Frontend Cameras & Setup Page + Normalized Canvas Zone Editor
**Files:**
- Create: `frontend/src/components/ZoneCanvasEditor.tsx`
- Create: `frontend/src/components/ProductLinkModal.tsx`
- Create: `frontend/src/pages/CamerasSetupPage.tsx`
- Modify: `frontend/src/App.tsx` (replace placeholder route)
- Test: `frontend/src/components/__tests__/ZoneCanvasEditor.test.tsx`

**Interfaces:**
- `ZoneCanvasEditor` props: `imageUrl: string`, `zones: Zone[]`, `activeTool: 'entrance_line' | 'aisle' | 'shelf'`, `onSaveZone(payload)`.
- Pure helpers exported for unit testing: `clientToNorm(x, y, rect)`, `normToCanvas(pt, w, h)`, `computeUnitNormal(p1, p2, flip)`.

- [ ] **Step 1: Write failing Vitest tests**:
  - `clientToNorm and normToCanvas round-trip across resized viewports`
  - `computeUnitNormal produces unit-length perpendicular vector and flips sign cleanly`
  - `entrance_line requires exactly 2 points; aisle/shelf require >= 3 points`
- [ ] **Step 2: Run tests to verify red** — `npm --prefix frontend test -- --run`.
- [ ] **Step 3: Implement** canvas editor with draggable vertices, inward-direction arrow preview, zone list/delete, camera form (with `credentials_env_key` field & warning), snapshot button, and product linking modal.
- [ ] **Step 4: Run tests & Vite build**.
- [ ] **Step 5: Commit** — `git commit -m "feat(frontend): build normalized canvas zone editor and camera setup UI"`

### Task 5: M2 Integration Test
**Files:**
- Create: `tests/integration/test_m2_zone_worker.py`

- [ ] **Step 1: Write integration test** exercising: create file camera → capture blurred snapshot → create `entrance_line` + `shelf` zones → link product → worker loads `/config` → runs synthetic frames → posts heartbeat → `/api/v1/health` reports camera `online` with FPS > 0.
- [ ] **Step 2: Run integration test** — `pytest tests/integration/test_m2_zone_worker.py -v`.
- [ ] **Step 3: Commit** — `git commit -m "test(integration): verify M2 camera setup, blurred snapshot, and worker heartbeat"`

## 4. Automated & Manual Verification Commands (Definition of Done)

```powershell
# 1. Backend & vision tests
pytest backend/tests/test_setup_crud.py backend/tests/test_blurred_snapshot.py vision/tests tests/integration/test_m2_zone_worker.py -v

# 2. Frontend tests & build
npm --prefix frontend test -- --run
npm --prefix frontend run build

# 3. Run vision worker against a file camera registered in M2
$env:INGEST_API_KEY="your-local-dev-key"
python -m vision.worker --camera-id <CAMERA_UUID> --api-url http://localhost:8000
```

**Manual Checks:**
- Open **Cameras & Setup** in browser as `owner`: add a file camera, click **Capture Frame**, visually verify any person is blurred, draw an `entrance_line` (flip inward arrow), draw a `shelf` polygon, link a product, reload page and confirm persistence.
- Resize browser window and confirm zone overlays remain aligned to the image.
- Log in as `staff` and verify create/edit/delete controls are disabled or blocked (`403`).

## 5. Explicit Stop Gate

Before starting **M3 — Visitor Counting & Dwell**:

- [ ] Fresh outputs for all pytest, vitest, Vite build, and worker heartbeat probe included.
- [ ] Explicit note confirming raw video is never saved, snapshot blurring is active, and visit/dwell events & shelf alerts are **not yet wired** (M3/M4).
- [ ] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [ ] Exact local run commands provided.
- [ ] **HARD STOP:** Wait for explicit human approval before starting M3.
