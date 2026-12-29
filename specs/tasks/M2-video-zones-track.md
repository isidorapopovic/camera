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

- [x] **Step 1: Write failing tests** in `test_setup_crud.py` (RTSP password rejection w/ zero leak in 422 body, `[0..1]` polygon & unit `inward_vector`, `staff` `403`, cross-store `404`, `zone_product` `is_primary`, worker `/config` bearer key).
- [x] **Step 2: Run tests to verify red** (also caught FastAPI echoing raw `input` in default 422 handler — fixed with sanitized `RequestValidationError` handler in `main.py`).
- [x] **Step 3: Implement** `schemas/setup.py`, `cameras.py`, `zones.py`, and `products.py`.
- [x] **Step 4: Run tests to verify green** (`test_setup_crud.py`: `4/4 passed`).
- [x] **Step 5: Commit** — committed on `milestone/m2-video-zones-track`.

### Task 2: Person-Blurred Still-Frame Capture & Authenticated Media Route
**Files:**
- Create: `backend/src/backend/services/media.py`
- Modify: `backend/src/backend/api/v1/cameras.py` (add `POST /{id}/snapshot`)
- Create: `backend/src/backend/api/v1/media.py` (`GET /api/v1/media/{bucket}/{filename}`)
- Test: `backend/tests/test_blurred_snapshot.py`

**Interfaces:**
- Consumes: `Detector`, `PrivacyFilter` (from `/vision` shared import or dedicated helper call), `MEDIA_ROOT`.
- Produces: `POST /api/v1/cameras/{id}/snapshot` → `{ snapshot_url, width, height, blurred_person_count, captured_at_utc }`; path-traversal-safe authenticated image GET endpoint.

- [x] **Step 1: Write failing tests** (`test_blurred_snapshot.py`: mandatory blur before disk write, traversal/unauth/cross-store `404`, demo watermarked synthetic frame, uploaded PNG detector blur).
- [x] **Step 2: Run tests to verify red**.
- [x] **Step 3: Implement** `services/media.py`, `POST /api/v1/cameras/{id}/snapshot`, and store-scoped `GET /api/v1/media/snapshots/{filename}`.
- [x] **Step 4: Run tests to verify green** (`test_blurred_snapshot.py`: `3/3 passed`).
- [x] **Step 5: Commit** — committed on `milestone/m2-video-zones-track`.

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

- [x] **Step 1: Write failing tests** (`test_worker_heartbeat.py`: zero zones + heartbeat emission).
- [x] **Step 2: Run tests to verify red**.
- [x] **Step 3: Implement** `config_client.py`, `worker.py` (with `SessionOptions` + `yolox_tiny.onnx` default), `api/v1/ingest.py`, `deploy/Dockerfile.vision`, and Compose `vision` profile.
- [x] **Step 4: Run tests to verify green** (`test_worker_heartbeat.py`: `1/1 passed`).
- [x] **Step 5: Commit** — committed on `milestone/m2-video-zones-track`.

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

- [x] **Step 1: Write failing Vitest tests** (`ZoneCanvasEditor.test.tsx`).
- [x] **Step 2: Run tests to verify red** — confirmed `Failed to resolve import "../zoneGeometry"`.
- [x] **Step 3: Implement** `zoneGeometry.ts`, `ZoneCanvasEditor.tsx`, `ProductLinkModal.tsx`, `CamerasSetupPage.tsx`, and wired into `App.tsx`.
- [x] **Step 4: Run tests & Vite build** — `vitest`: `7 passed in 9.29s`; `vite build`: `built in 1.08s`.
- [x] **Step 5: Commit** — committed on `milestone/m2-video-zones-track`.

### Task 5: M2 Integration Test
**Files:**
- Create: `tests/integration/test_m2_zone_worker.py`

- [x] **Step 1: Write integration test** exercising camera → blurred snapshot → normalized zones → product link (`is_primary=True`) → worker `/config` load → synthetic frames → heartbeat → `/api/v1/health/details` reports `online` with `processing_fps > 0`.
- [x] **Step 2: Run integration test** — `test_m2_zone_worker.py` (`1/1 passed`).
- [x] **Step 3: Commit** — committed on `milestone/m2-video-zones-track`.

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

- [x] Fresh outputs for all pytest, vitest, Vite build, CPU FPS comparison, and live Docker snapshot probe included below.
- [x] Explicit note confirming raw video is never saved, snapshot blurring is mandatory, demo camera snapshots are watermarked synthetic frames, and visit/dwell events & shelf alerts are **not yet wired** (M3/M4).
- [x] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [x] Exact local run commands provided.
- [x] **HARD STOP:** Wait for explicit human approval before starting M3.

## 6. Observed Verification & CPU Throughput Comparison (2026-12-29)

| Model / Threading (`CPUExecutionProvider`, 12 CPUs, 15.65 GB RAM) | Load + Warmup | Processing FPS | P50 Latency | P95 Latency | Peak RSS |
|---|---|---|---|---|---|
| `yolox_s.onnx` `640×640` (default threads, M0 baseline) | `312.27 ms` | `3.25 FPS` | `132.39 ms` | `878.68 ms` | `229.19 MB` |
| `yolox_s.onnx` `640×640` (`intra_op=4, inter_op=1`) | `228.90 ms` | `4.31 FPS` | `127.14 ms` | `1164.00 ms` | `227.53 MB` |
| **`yolox_tiny.onnx` `416×416` (`intra_op=4, inter_op=1`)** | **`98.00 ms`** | **`28.46 FPS`** | **`31.86 ms`** | **`39.07 ms`** | **`176.79 MB`** |

> Real-store person recall of `YOLOX-Tiny` vs. `YOLOX-S` remains **`UNMEASURED — pending consented local retail footage`**.

- **Vision tests:** `42 passed` (`41` + `test_worker_heartbeat.py`).
- **Backend tests + M2 integration:** `27 passed` against PostgreSQL 16 (including sanitized 422 validation error test and cross-store media isolation).
- **Frontend tests & build:** `7 passed in 9.29s`; `vite build` → `dist/assets/index-BTdxiTV1.js 245.15 kB` (`1.08s`).
- **Licence additions (`LICENSES.md`):** `YOLOX-Tiny` (`Apache-2.0`, SHA-256 `427CC366D34E27FF7A03E2899B5E3671425C262EA2291F88BB942BC1CC70B0F7`), `python-multipart 0.0.37` (`Apache-2.0`). Zero LGPL/GPL/AGPL/`psycopg`/`ultralytics`.
