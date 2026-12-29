# 01 — System Architecture & Build Order

This document defines **how** ShelfSense is built, its runtime boundaries, API/event transport, trade-offs, and the resolved milestone build order.

## 1. Target Monorepo Layout

*(Planned layout — no application directories are created during the Spec Kit pass.)*

```text
shelfsense/
├── AGENTS.md                        # Operating rules, guardrails, context pointers
├── GLOSSARY.md                      # Canonical domain vocabulary
├── LICENSES.md                      # Commercial licence audit register
├── .env.example                     # Safe environment variable template (no secrets)
├── .gitignore                       # Ignores .env, antigravity-skills/, raw video, *.db
├── README.md                        # Setup, run, test, and benchmark commands
├── specs/
│   ├── 00-product-brief.md
│   ├── 01-architecture.md
│   ├── 02-domain-and-schema.md
│   ├── 03-vision-interfaces.md
│   └── 04-analytics-and-promos.md
├── vision/                          # Decoupled Python vision worker + Milestone 0 CLI
│   ├── pyproject.toml
│   ├── src/vision/
│   │   ├── interfaces.py            # VideoSource, Detector, Tracker, ShelfChecker, PrivacyFilter, EventBuffer
│   │   ├── models.py                # Frozen dataclasses & enums
│   │   ├── sources/                 # FileVideoSource, RtspVideoSource
│   │   ├── detectors/               # YoloxOnnxDetector, RtDetrOnnxDetector
│   │   ├── trackers/                # ByteTrackAdapter
│   │   ├── shelf/                   # ReferenceCompareV1
│   │   ├── analytics/               # LineCrosser, DwellTracker, AlertHysteresis
│   │   ├── privacy/                 # PersonBlurFilter
│   │   ├── buffer/                  # SqliteEventBuffer + HTTP shipper
│   │   ├── worker.py                # Runtime orchestrator (one loop per camera)
│   │   └── eval.py                  # CLI evaluation harness (Milestone 0)
│   └── tests/
├── backend/                         # FastAPI + SQLAlchemy + Alembic service
│   ├── pyproject.toml
│   ├── alembic/
│   ├── src/backend/
│   │   ├── main.py
│   │   ├── config.py                # Pydantic settings from env vars
│   │   ├── db/                      # Models, sessions, migrations, retention job
│   │   ├── auth/                    # Argon2id, cookie sessions, RBAC, ingest token
│   │   ├── api/v1/                  # REST routes + /alerts/stream (SSE) + /health
│   │   ├── services/                # Ingest, rollups, CSV import, promo rules, demo seed
│   │   └── sse/                     # In-process alert broadcast hub
│   └── tests/
├── frontend/                        # React + TypeScript + Vite dashboard
│   ├── package.json
│   └── src/
│       ├── api/                     # Typed REST client + EventSource SSE hook
│       ├── components/              # Zone drawer canvas, heatmaps, charts, Demo banner
│       └── pages/                   # Overview, Zones, Shelves, Sales, Promotions, Cameras, Settings
├── deploy/
│   ├── docker-compose.yml           # Single-host deployment (postgres, backend, vision, frontend/proxy)
│   ├── Caddyfile                    # Local TLS termination for LAN/remote access
│   └── Dockerfile.{vision,backend,frontend}
└── tests/                           # Cross-service integration, contract & synthetic E2E tests
```

Note: In this workspace, `antigravity-skills/` is an external skills folder and should be added to `.gitignore` once Git is initialized.

## 2. High-Level Component Architecture

```mermaid
flowchart LR
    Cam["RTSP Camera / MP4 File"] --> VS["VideoSource (bounded queue)"]
    VS --> Sam["Frame Sampler (5-10 FPS / 30-60s shelf)"]
    Sam --> Det["Detector (ONNX Runtime CPU/GPU)"]
    Det --> Trk["Tracker (ByteTrack)"]
    Det --> Shelf["ShelfChecker v1 (unoccluded only)"]
    Trk --> An["Zone & Dwell Analytics"]
    Shelf --> Blur["PrivacyFilter (person blur)"]
    An --> Buf["SQLite Offline Buffer (WAL)"]
    Shelf --> Buf
    Blur --> Media["Local Volume (/data/media)"]
    Buf -->|"POST /api/v1/ingest/events (Bearer token)"| API["FastAPI /api/v1"]
    API --> PG["PostgreSQL (events + hourly aggregates)"]
    API -->|"SSE /api/v1/alerts/stream"| UI["React + TS Dashboard"]
    PG --> API
    Proxy["Caddy / Nginx (Local TLS)"] --> API
    Proxy --> UI
```

### Runtime Isolation

- Everything runs via **Docker Compose on one local store computer**.
- The **vision worker runs in a separate process/container** from FastAPI so an RTSP drop, codec crash, or CPU spike cannot bring down the dashboard, login, or sales tools.
- One worker instance manages one or more camera pipelines in isolated threads/subprocesses with independent heartbeats and queues.

## 3. Data Flow & Pipeline Contracts

### Video Pipeline

`read → sample → detect → track → zone logic / shelf check → privacy blur (only if saving image) → emit event`

- **Person detection & tracking:** 5–10 FPS configurable (default `6.0`).
- **Shelf checks:** Every 30–60 seconds (default `45s`).
- **Live RTSP:** Bounded queue (`maxsize=2`), **drop oldest frame** when congested so end-to-end latency never grows unbounded; capture wall-clock UTC timestamps; exponential backoff reconnect (`1s → 2s → 4s → 8s → 16s → 30s` cap with jitter).
- **Recorded files (MP4/MKV):** Deterministic pull processing every sampled frame (no drops); video PTS timestamps anchored to configured clip start UTC.

Detailed Python interfaces, sampling rules, and model verification checklists live in `specs/03-vision-interfaces.md`.

### Offline Buffering & Idempotent Ingestion

- Events leave the vision worker through a local **SQLite WAL buffer** (`vision_buffer.db`).
- A background shipper posts batches to `POST /api/v1/ingest/events` with exponential backoff when the backend is unavailable.
- Every event carries a globally unique `event_id` (UUID) and `schema_version`; the backend enforces `ON CONFLICT (event_id) DO NOTHING`, returning success so retries are strictly safe.
- Buffer rows are deleted only after a `2xx` acknowledgement; configurable disk cap alerts if the API remains down for an extended period.

## 4. API & Security Design

### Transport & Endpoints

- REST JSON API under `/api/v1`:
  - `/api/v1/auth/*` — login, logout, current user session.
  - `/api/v1/ingest/events` — idempotent batch ingestion (worker bearer token only).
  - `/api/v1/ingest/heartbeat` — camera health telemetry (worker bearer token only).
  - `/api/v1/stores`, `/api/v1/cameras`, `/api/v1/zones`, `/api/v1/products`, `/api/v1/shelf-references`.
  - `/api/v1/analytics/{overview,zones,heatmap,export.csv}` — backed by hourly aggregate tables.
  - `/api/v1/alerts` (`GET`, `PATCH /{id}` for `acknowledge` / `resolve` / `false_alarm`) and **`GET /api/v1/alerts/stream` (SSE)** for one-way live alert updates.
  - `/api/v1/sales/imports` (CSV upload + dry-run validation), `/api/v1/sales/comparison`.
  - `/api/v1/promotions/suggestions` (`GET`, `POST /generate`, `PATCH /{id}` approve/reject).
  - `/api/v1/settings` — retention days, dwell thresholds, operating hours, promo thresholds, demo-mode toggle info.
  - `/api/v1/health` — DB status, last event age, per-camera heartbeat, FPS, latency, CPU, RAM, dropped frames, SQLite buffer depth.

### Authentication & Authorization

| Principal | Mechanism | Notes |
|---|---|---|
| Human users (`owner`, `staff`) | Email + password (`Argon2id`) + `HttpOnly`, `SameSite=Lax`, `Secure` cookie-backed session stored in Postgres | `owner`: full access (setup, CSV import, promo approval, settings, retention). `staff`: read dashboard, view/acknowledge/resolve/mark false alarm on shelf alerts. |
| Vision worker | Static secret token in `Authorization: Bearer <INGEST_API_KEY>` (env var) | Scoped exclusively to `/api/v1/ingest/*`; rejected on user endpoints; never logged. |
| Remote browser access | Caddy/Nginx local TLS proxy in `/deploy` | Plain HTTP allowed only on localhost dev loop. |

### Camera Credential Handling

- Camera records store `source_ref` (URL without embedded password, or file path) plus `credentials_env_key` (name of the env var holding `user:pass` or full RTSP URI).
- Credentials are injected strictly inside the vision worker at stream-open time and scrubbed from exception messages and logs.

### Media Volume & Retention

- `/data/media` holds **only** person-blurred shelf references and optional blurred alert snapshots (never raw video).
- A daily scheduled backend job purges detailed events (`visit_event`, `dwell_event`, `shelf_observation`) and expired alert snapshots older than `store.event_retention_days` (default `30`), while preserving anonymized hourly aggregates and sales data.

## 5. Observability & Performance Discipline

- **Structured JSON logs** across `/vision` and `/backend` with `timestamp_utc`, `level`, `service`, `camera_id`, `event`, and latency fields (automatic secret redaction filter).
- **Vision telemetry emitted on heartbeat:** `processing_fps`, `inference_ms_p50`, `inference_ms_p95`, `end_to_end_delay_ms`, `dropped_frames`, `cpu_pct`, `memory_rss_mb`, `buffer_pending_count`, `execution_provider`.
- **Health degradation rule:** Missing heartbeat past `offline_grace_sec` transitions camera status to `offline` and records `unknown` intervals — never zero traffic or empty shelves.
- **Benchmarking rule:** Do not publish or promise maximum camera count per machine before running measured benchmarks on the target store hardware.

## 6. Architectural Trade-Off Analysis

| Decision | Choice | Rejected Alternative | Trade-Off & When to Revisit |
|---|---|---|---|
| Deployment topology | Single store host (Docker Compose) | Cloud-hosted video pipeline | Keeps video local, removes bandwidth/cloud cost, works offline. Revisit only if multi-store central reporting is added (sync anonymized aggregates only, never raw video). |
| Event bus / buffering | SQLite WAL offline buffer + REST batch POST | Kafka / RabbitMQ / Redis Streams | Zero extra ops overhead for one store; durable across API restarts. Revisit if ingest exceeds hundreds of cameras per site. |
| Service granularity | 1 vision worker + 1 FastAPI monolith + Postgres | Microservices | Simple to run, debug, and upgrade on store hardware. Revisit only with independent teams or massive scale. |
| Live UI updates | REST `/api/v1` + SSE | WebSockets | Updates flow strictly server → browser, so SSE is simpler, proxy-friendly, and auto-reconnects. Revisit only if bidirectional real-time control (e.g., live PTZ) is added. |
| Shelf detection v1 | Reference-image alignment & comparison | Custom trained classifier (v2) | Works immediately with 2 reference images and zero training dataset; sensitive to lighting/camera bumps. Promote to Shelf v2 classifier only if v1 misses evaluation targets. |
| Promotion logic | Plain-code explainable rules | ML forecasting | Transparent to owners, requires zero historical training data. Revisit forecasting only after months of clean, seasonal data. |
| Inference runtime | ONNX Runtime (`CPU` default, `CUDA` if present) | PyTorch-only runtime | Smaller container image, faster CPU inference, portable swap between YOLOX and RT-DETR. Benchmark before and after ONNX export. |
| Analytics queries | Hourly aggregate tables | On-the-fly scans of raw events | Fast monthly/seasonal charts and survives 30-day raw-event retention purges. Costs one upsert step per ingested batch/import. |

## 7. Resolved Build Order (Milestone 0 → Milestone 7)

> **Conflict resolution (Project Brief §13 vs. Technical Design §8):**
> Project Brief §13 listed project scaffolding/DB/login as Milestone 1, whereas Technical Design §8 requires proving counting and shelf checks on recorded video via CLI *first* because computer-vision accuracy is the highest technical risk. **Resolution:** Introduce **Milestone 0 (Vision CLI Feasibility Spike)** ahead of Milestone 1, report measured results, obtain human approval, then proceed sequentially through Milestones 1–7.

| Milestone | Scope | Exit Gate / Required Evidence |
|---|---|---|
| **M0 — Vision CLI Spike** | `vision` package interfaces (`VideoSource`, `Detector`, `Tracker`, `ShelfChecker`, `PrivacyFilter`), licence check of YOLOX-S/RT-DETR in `LICENSES.md`, CLI evaluation harness on recorded MP4 clip(s). | Fresh CLI output reporting visitor count error, shelf recall/precision/latency, CPU vs ONNX FPS/RAM, and verified `LICENSES.md` entries. No login or UI yet. |
| **M1 — Foundation, DB, Auth & Demo Data** | Monorepo scaffold, Docker Compose (Postgres, backend, frontend shell), Alembic schema (`specs/02-domain-and-schema.md`), Argon2id login (`owner`/`staff`), `/api/v1/health`, deterministic `is_demo` seed script. | Passing unit/integration tests, working login & demo-bannered dashboard shell, exact setup/run commands. |
| **M2 — Video Input, Zone Drawing & Tracking** | Camera setup UI, still-frame normalized `[0..1]` zone drawer (`entrance_line`, `aisle`, `shelf`), product linking, person-blurred shelf reference capture, live worker tracking loop. | Tests for geometry & person-blurring; verified blurred references saved to `/data/media`; camera config persisted. |
| **M3 — Visitor Counting & Dwell** | Directed line crossing with debounce, dwell sessions with track-loss stitching, SQLite buffer + idempotent `/api/v1/ingest/events`, hourly aggregates. | Unit tests with fake detections covering oscillation, brief track loss, and idempotent retries; re-run CLI eval comparison. |
| **M4 — Shelf Monitoring & Alerts** | Homography alignment check, occlusion guard, Shelf v1 scoring, hysteresis state machine, single-open-alert constraint, SSE live alerts, `acknowledge`/`resolve`/`false_alarm` UI actions. | Tests covering occlusion freeze, camera-move `unknown`, hysteresis open/close, and auto-resolve on restock; live SSE update demonstrated. |
| **M5 — Sales CSV Import & Dashboard** | 9-column CSV validation/dry-run/atomic import, duplicate prevention hashes, zone attention-vs-sales join (with disclaimer), all dashboard views (Overview, Zones heatmap, Shelves, Sales), date filters, CSV export. | Unit/integration tests for malformed CSV, duplicates, and timezone boundaries; end-to-end demo data verification. |
| **M6 — Promotion Suggestions** | Plain-code rules engine (`FREQUENT_STOCKOUT_NO_PROMO`, `HIGH_DWELL_LOW_SALES`, `QUIET_HOURS_OFFER`), minimum-data guards, evidence payload, owner approve/reject workflow, Promotions page. | Unit tests for thresholds, suppression precedence, insufficient-data guard, and disclaimer presence. |
| **M7 — Live RTSP, Privacy, Deploy & Pilot** | RTSP exponential backoff, 30-day retention purge job, credential redaction check, Caddy local TLS, Docker Compose production-like dry run, structured logs, shopper-notice legal-review checklist, pilot checklist. | Stress-test report (crowds, lighting, occlusion, moved camera, API outage), verified retention purge, clean deploy walkthrough. |
