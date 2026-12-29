# ShelfSense — Session Handoff (Milestone 2 Complete — Awaiting Approval Before M3)

> **Status:** **M0 (`220f300`) and M1 (`6796004`) are approved & merged into `main`. Milestone 2 (`M2-video-zones-track.md`) is COMPLETE on branch `milestone/m2-video-zones-track`**, paused at the **M2 Stop Gate** awaiting explicit human approval before starting **Milestone 3**.

---

## 1. Current State Snapshot

- **Git:**
  - `main`: includes merged M0 (`220f300`) and M1 + security audit fix (`6796004`).
  - Active branch: **`milestone/m2-video-zones-track`**.
- **Completed in M2:**
  - **CPU Throughput Optimization:** Added ONNX Runtime `SessionOptions` (`ORT_ENABLE_ALL`, `intra_op_num_threads`, `inter_op_num_threads=1`) + auto input-size detection (`640×640` / `416×416`) to `YoloxOnnxDetector`. Downloaded official Megvii Apache-2.0 `models/yolox_tiny.onnx` (SHA-256 `427CC366D34E27FF7A03E2899B5E3671425C262EA2291F88BB942BC1CC70B0F7`).
  - **Backend Setup APIs (`backend/src/backend/api/v1/`):** Store-scoped CRUD for `/cameras`, `/zones`, `/products`, `PUT /zones/{id}/products` (`is_primary`), `GET /cameras/{id}/config` (`INGEST_API_KEY`), `POST /cameras/{id}/snapshot` (mandatory `PersonBlurFilter` before disk write; watermarked synthetic frame for demo cameras without local video), store-scoped `GET /media/snapshots/{filename}` (traversal-safe), `POST /ingest/heartbeat` + telemetry surfaced on `GET /health/details`.
  - **Security hardening caught during M2 TDD:** Added custom sanitized `RequestValidationError` handler in `backend/src/backend/main.py` so FastAPI never echoes plaintext RTSP passwords back in `422` validation error bodies.
  - **Vision Worker (`vision/src/vision/`):** `config_client.py` + `worker.py` (`FileVideoSource → Detector → ByteTrackAdapter → heartbeat`), `deploy/Dockerfile.vision`, Compose `vision` profile.
  - **Frontend (`frontend/src/`):** Completed **Cameras and setup** page (`CamerasSetupPage.tsx`, `ZoneCanvasEditor.tsx`, `ProductLinkModal.tsx`, `zoneGeometry.ts`) with responsive normalized `[0..1]` SVG overlay, live inward-arrow toggle, product linking (`is_primary`), and read-only view for `staff`.
- **Licences (`LICENSES.md`):** Added verified `YOLOX-Tiny` (`Apache-2.0`) and `python-multipart 0.0.37` (`Apache-2.0`). Zero LGPL/GPL/AGPL/`psycopg`/`ultralytics`.

---

## 2. Measured CPU Throughput Comparison (2026-12-29)

| Model / Config (`CPUExecutionProvider`, 12 CPUs) | Load | FPS | P50 ms | P95 ms | Peak RSS |
|---|---|---|---|---|---|
| `yolox_s.onnx` `640×640` (default threads, M0) | `312.27 ms` | `3.25` | `132.39` | `878.68` | `229.19 MB` |
| `yolox_s.onnx` `640×640` (`intra_op=4, inter_op=1`) | `228.90 ms` | `4.31` | `127.14` | `1164.00` | `227.53 MB` |
| **`yolox_tiny.onnx` `416×416` (`intra_op=4, inter_op=1`)** | **`98.00 ms`** | **`28.46`** | **`31.86`** | **`39.07`** | **`176.79 MB`** |

> Real-store person recall of `YOLOX-Tiny` vs. `YOLOX-S` remains **`UNMEASURED — pending consented local retail footage`**.

---

## 3. Running Stack & Verified Commands

- **UI:** `http://localhost:5173` → **Cameras and setup** tab is now live!
- **Demo Owner:** `owner@demo.shelfsense.local` / `DEMO_SEED_OWNER_PASSWORD` (`.env`)
- **Demo Staff:** `staff@demo.shelfsense.local` / `DEMO_SEED_STAFF_PASSWORD` (`.env`)

```powershell
# Start stack (with optional vision profile)
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
docker compose -f deploy/docker-compose.yml --env-file .env --profile vision config --quiet

# Run vision worker locally against a registered file camera
$env:INGEST_API_KEY=(Get-Content .env | Select-String '^INGEST_API_KEY=').ToString().Split('=',2)[1]
.\.venv\Scripts\python.exe -m vision.worker --camera-id <UUID> --api-url http://127.0.0.1:8000 --model-path models/yolox_tiny.onnx --intra-op-threads 4

# Test suites
.\.venv\Scripts\pytest.exe vision/tests -v
.\.venv\Scripts\pytest.exe backend/tests tests/integration/test_m2_zone_worker.py -v
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

---

## 4. Known Notes & Unbuilt Milestones

- `backend/src/backend/api/v1/cameras.py::_get_snapshot_detector()` currently defaults to `None` unless overridden/wired to a loaded ONNX detector (unit-tested with `_StubPersonDetector`). Wire lazy ONNX model loading when real retail footage is attached (or keep `MEDIA_BLUR` test hook in place).
- Visit/dwell event emission, SQLite WAL offline buffer, idempotent `POST /api/v1/ingest/events`, and hourly rollups are **M3**; shelf monitoring & SSE alerts are **M4**; sales CSV & full dashboard charts are **M5**; promo rules are **M6**; RTSP/retention/Caddy TLS are **M7**.

---

## 5. Exact Prompt to Start Milestone 3 Cleanly (After Approving M2)

```text
M2 approved. Merge `milestone/m2-video-zones-track` cleanly into `main`, branch `milestone/m3-counting-and-dwell`, and execute **Milestone 3 (`specs/tasks/M3-counting-and-dwell.md`)** using `executing-plans`, `test-driven-development`, and `verification-before-completion`.

Read `SESSION_HANDOFF.md`, `AGENTS.md`, `specs/02-domain-and-schema.md`, `specs/03-vision-interfaces.md`, `specs/04-analytics-and-promos.md`, and `specs/tasks/M3-counting-and-dwell.md`.

Key locked notes:
- Canonical ingest route: `POST /api/v1/ingest/events` (bearer `INGEST_API_KEY` only).
- Tight crowd track stitching defaults: `stitch_window_sec = 2.5`, `stitch_radius_norm = 0.06`.
- SQLite WAL buffer (`PRAGMA synchronous=FULL; busy_timeout=5000`) + idempotent `ON CONFLICT (event_id) DO NOTHING RETURNING id`.
- Roll up `hourly_store_metric` and `hourly_zone_metric` ONLY for newly inserted rows; track `unknown_minutes` for offline cameras (never zero).
- Follow strict RED -> GREEN TDD, run outage/replay integration test, update `M3-counting-and-dwell.md` and `SESSION_HANDOFF.md`, and HARD STOP at the M3 Stop Gate for my approval.
```
