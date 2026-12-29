# M7 — Live RTSP, Privacy Controls, Deployment & Pilot Readiness

**Tech Stack:** Python OpenCV RTSP capture thread, ONNX Runtime (CPU/CUDA), Docker Compose + Caddy local TLS, PostgreSQL retention job, Markdown pilot docs, `pytest`.
**Specs:** [AGENTS.md](../../AGENTS.md) · [GLOSSARY.md](../../GLOSSARY.md) · [LICENSES.md](../../LICENSES.md) · [00-product-brief.md](../00-product-brief.md) · [01-architecture.md](../01-architecture.md) · [02-domain-and-schema.md](../02-domain-and-schema.md) · [03-vision-interfaces.md](../03-vision-interfaces.md)

## Global Constraints

- **Live RTSP backpressure:** Dedicated capture thread feeding bounded `Queue(maxsize=2)` with **drop-oldest** policy so delay never grows unbounded.
- **Credential scrubbing:** Inject RTSP credentials exclusively from `os.environ[camera.credentials_env_key]` inside the worker; scrub passwords from every OpenCV exception, log line, and heartbeat payload.
- **Retention safety:** Scheduled purge removes raw `visit_event`, `dwell_event`, `shelf_observation`, and expired blurred snapshot files older than `store.event_retention_days` (default `30`), while **preserving** `hourly_store_metric`, `hourly_zone_metric`, `shelf_reference`, `sales_*`, and `promotion_suggestion`.
- **No unmeasured capacity claims:** Never claim "supports N cameras per machine" without measured benchmark evidence from the target host hardware.
- **Legal review gate:** Shopper privacy notice ships strictly as a template requiring qualified legal review before real-store deployment.

## Review Focus

1. **Unbounded RTSP queue growth:** Under slow inference, `RtspVideoSource` must drop oldest frames (queue depth never exceeds `maxsize=2`) and increment `frames_dropped`.
2. **Password leaked in reconnect error:** If RTSP open fails with an exception containing `rtsp://user:secret@cam/stream`, the logged error and emitted health message must contain `rtsp://***:***@cam/stream` only.
3. **Retention deleting aggregates or references:** Running retention purge on a store with 60 days of data must delete `>30d` raw events & snapshot files while leaving all `hourly_*_metric`, `shelf_reference`, and `sales_*` rows untouched.
4. **Misleading offline zeros:** Disconnecting RTSP past `offline_grace_sec = 15s` must emit `camera_health(offline)` and increment `unknown_minutes` (never `0` visits or `EMPTY` shelf).
5. **Stale/unverified `LICENSES.md` entries:** Every installed package and model weight in the final Docker images must have a verified permissive licence entry before pilot go-live.

---

## 1. Goal & Scope

- **Goal:** Production-harden ShelfSense for a single-store pilot: live RTSP streaming with exponential backoff reconnect and drop-oldest queueing, configurable 30-day retention purge, ONNX Runtime before/after benchmark CLI, Caddy local TLS reverse proxy, automated privacy/secret audit, shopper notice template, `README.md`, and pilot preflight checklist.
- **Done-when:** RTSP resilience, retention purge, and privacy-audit tests pass; ONNX benchmark tool outputs fresh measured JSON/Markdown results; full Docker Compose stack (including `vision` + Caddy TLS) starts cleanly; `README.md`, shopper notice template, and pilot checklist are complete.

### In Scope
- `RtspVideoSource` with bounded queue, `capture_wall` UTC timestamps, exponential backoff (`1s..30s` + ±20% jitter), env-var credential injection/scrubbing, and `offline_grace_sec = 15s`.
- Configurable retention cleanup job (`python -m backend.services.retention` + daily scheduler hook).
- ONNX Runtime benchmark CLI (`vision/src/vision/benchmark.py`) comparing pre-ONNX/CPU vs. ONNX CPU (and CUDA if present).
- `/deploy/Caddyfile` (local TLS), complete `/deploy/docker-compose.yml` (adding `vision` & `caddy` services), `/deploy/shopper-notice-template.md`, automated privacy/secret hygiene test.
- Complete root `README.md` and `/deploy/pilot-checklist.md`.

### Out of Scope
- Cloud sync, multi-store federation, vendor portal, mobile app, automated legal compliance certification (human legal review required).

### Stub/Mock Disclosure Rule
- Benchmark reports must state exact hardware specs (CPU, RAM, GPU if any) and explicitly mark if a GPU was unavailable or if RTSP stress tests used a simulated local stream rather than physical store CCTV cameras.

## 2. Prerequisites

- **M6 human approval completed.**
- All M0–M6 test suites green.
- `caddy` (Apache-2.0) licence verified in `LICENSES.md` before updating Compose.

## 3. Concrete File-by-File Tasks

### Task 1: Live `RtspVideoSource` with Backoff & Drop-Oldest Queue
**Files:**
- Create: `vision/src/vision/sources/rtsp_source.py`
- Modify: `vision/src/vision/worker.py` (select `RtspVideoSource` when `camera.source_type == "rtsp"`)
- Test: `vision/tests/unit/test_rtsp_source.py`

**Interfaces:**
- `RtspVideoSource(url_template: str, credentials_env_key: str | None, max_queue_size: int = 2, offline_grace_sec: float = 15.0, min_backoff_sec: float = 1.0, max_backoff_sec: float = 30.0, jitter_ratio: float = 0.2)` implementing `VideoSource`.
- `scrub_url_credentials(text: str) -> str` helper masking any `://user:pass@` substring.

- [x] **Step 1: Write failing tests** (using an injectable capture factory — no live network needed):
  - `test_queue_drops_oldest_frame_and_increments_dropped_frames`
  - `test_backoff_grows_exponentially_capped_at_30s_with_jitter`
  - `test_credentials_injected_from_env_and_scrubbed_from_errors`
  - `test_disconnect_past_15s_triggers_offline_status`
- [x] **Step 2: Run tests to verify red** — `pytest vision/tests/unit/test_rtsp_source.py -v`.
- [x] **Step 3: Implement** `rtsp_source.py` and hook into `worker.py`.
- [x] **Step 4: Run tests to verify green**.
- [x] **Step 5: Commit** — `0a26534` (`feat(vision): add resilient RTSP source with drop-oldest queue and backoff`).

### Task 2: Configurable 30-Day Retention Cleanup Job
**Files:**
- Create: `backend/src/backend/services/retention.py`
- Test: `backend/tests/test_retention_purge.py`

**Interfaces:**
- `run_retention_purge(session, media_root: Path, now_utc: datetime | None = None, dry_run: bool = False) -> RetentionReport`
- CLI: `python -m backend.services.retention [--dry-run]`.
- Deletes rows older than `store.event_retention_days` from `visit_event`, `dwell_event`, and `shelf_observation`, plus expired `MEDIA_ROOT/snapshots/` files referenced by purged observations. Never touches `shelf_reference`, `hourly_store_metric`, `hourly_zone_metric`, `sales_*`, or `promotion_suggestion`.

- [x] **Step 1: Write failing tests** verifying:
  - `test_deletes_only_raw_events_and_snapshots_older_than_store_retention_days`
  - `test_preserves_hourly_aggregates_shelf_references_sales_and_promos`
  - `test_dry_run_reports_counts_without_deleting`
  - `test_respects_custom_retention_days_per_store`
- [x] **Step 2: Run tests to verify red**.
- [x] **Step 3: Implement** `retention.py` (using batched deletes so long-running tables stay responsive).
- [x] **Step 4: Run tests to verify green**.
- [x] **Step 5: Commit** — `82e5df3` & `662b85a` (`get_session_factory` CLI fix verified live in Docker).

### Task 3: ONNX Runtime Before/After Benchmark Tool
> **M0 CPU Baseline:** `yolox_s.onnx` (`640×640`, `CPUExecutionProvider`) measured `3.25 FPS`, `132.39 ms` P50, `878.68 ms` P95, `229.19 MB` RSS. Compare `intra_op_num_threads` tuning and Apache-2.0 `yolox_tiny.onnx` / `yolox_nano.onnx` (`416×416`) in this benchmark.
**Files:**
- Create: `vision/src/vision/benchmark.py`
- Test: `vision/tests/unit/test_benchmark_cli.py`

**Interfaces:**
- CLI: `python -m vision.benchmark --clip <path> --runs 100 --providers cpu,cuda --out ./benchmark_report.json`
- Records exact host metadata (`os`, `cpu_model`, `cpu_count`, `ram_gb`, `onnxruntime_version`, `active_provider`), `inference_ms_p50/p95`, `processing_fps`, `peak_memory_rss_mb`, `frames_dropped`, and optional comparison delta between baseline and ONNX Runtime.

- [x] **Step 1: Write failing unit test** validating report schema & percentile calculations with fake detector timings.
- [x] **Step 2: Run test to verify red**.
- [x] **Step 3: Implement** `benchmark.py` and run freshly against available hardware (record actual observed output — no estimates).
- [x] **Step 4: Run test to verify green**.
- [x] **Step 5: Commit** — `a6134fa` (`feat(vision): add ONNX Runtime CPU/GPU benchmark CLI`).

### Task 4: Caddy Local TLS, Complete Compose, Shopper Notice & Privacy Audit
**Files:**
- Modify: `LICENSES.md` (verify `caddy`)
- Create: `deploy/Caddyfile`
- Modify: `deploy/docker-compose.yml` (add `vision` worker, `caddy` TLS proxy, optional `retention` cron/service, shared `media_data` volume)
- Create: `deploy/shopper-notice-template.md` (sourced from `specs/00-product-brief.md` §4 with prominent **Legal Review Required** header)
- Create: `tests/integration/test_m7_privacy_audit.py`

- [x] **Step 1: Write automated privacy/secret audit test** scanning tracked repo files (excluding `antigravity-skills/` and test fixtures) for accidental `.mp4`/`.onnx`/`.db`/`.env` files, plaintext `rtsp://user:pass@` URLs, or `ultralytics` imports.
- [x] **Step 2: Write `deploy/Caddyfile`** terminating local TLS (`tls internal` default, configurable domain/cert) and proxying `/api/` + SSE (`flush_interval -1`) to `backend:8000` and `/` to `frontend`.
- [x] **Step 3: Update `deploy/docker-compose.yml`** and `deploy/shopper-notice-template.md`.
- [x] **Step 4: Run `docker compose config` & privacy audit test**.
- [x] **Step 5: Commit** — `17e1078` (`feat(deploy): add Caddy local TLS, retention service, licence audit, and privacy tests`).

### Task 5: Root `README.md` & Store Pilot Preflight Checklist
**Files:**
- Create: `README.md`
- Create: `deploy/pilot-checklist.md`

- [x] **Step 1: Write `README.md`** covering: overview, architecture diagram link (`specs/01-architecture.md`), hardware note (CPU default, GPU optional — link to benchmark tool, zero unmeasured camera claims), quickstart (`cp .env.example .env`, Docker Compose up, migrate, demo seed), running unit/integration/eval/benchmark tests, privacy summary, and `LICENSES.md` notice.
- [x] **Step 2: Write `deploy/pilot-checklist.md`** containing checkboxes for all 5 mandatory stress tests from Brief §5 (**crowds**, **poor lighting**, **blocked views**, **moved camera**, **lost internet/API outage**), signage placement + **legal counsel review sign-off**, credential rotation from `.env`, backup/restore test of Postgres volume, and retention purge dry-run. *(Canonical file at root `PILOT_CHECKLIST.md` with pointer at `deploy/pilot-checklist.md`.)*
- [x] **Step 3: Commit** — `36227ab` (`docs: add README and store pilot preflight checklist`).

## 4. Automated & Manual Verification Commands (Definition of Done)

```powershell
# 1. Full test suites across repo
pytest vision/tests backend/tests tests/integration -v
npm --prefix frontend test -- --run
npm --prefix frontend run build

# 2. Retention purge dry-run check
docker compose -f deploy/docker-compose.yml exec backend python -m backend.services.retention --dry-run

# 3. Validate hardened Compose stack
docker compose -f deploy/docker-compose.yml config

# 4. Run ONNX Runtime benchmark on host (record exact output)
python -m vision.benchmark --help
```

**Manual Checks:**
- Complete every runnable check in `deploy/pilot-checklist.md` (flag any physical-camera items still pending store install).
- Verify HTTPS access through Caddy local TLS proxy, confirming SSE alerts stream immediately (`flush_interval -1` prevents buffering).
- Verify `git status` and `test_m7_privacy_audit.py` confirm zero secrets, raw video, unblurred images, or AGPL packages.

## 5. Explicit Stop Gate (MVP Pilot Sign-Off)

Before installing ShelfSense in a live store:

- [x] Fresh outputs for full pytest suite, vitest, Vite build, retention dry-run, Compose config, privacy audit, and benchmark report included.
- [x] Measured benchmark results reported honestly with exact hardware specs (no promised camera counts without measurements).
- [x] All pending real-store items flagged clearly (e.g., legal counsel sign-off on `deploy/shopper-notice-template.md`, physical RTSP camera test, Shelf v1 vs. v2 accuracy decision).
- [x] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [x] Exact local deploy, run, backup, and rollback commands provided.
- [x] **HARD STOP:** Software release approved for merge to `main` (2026-12-29); live-store deployment remains gated on physical pilot checklist (`PILOT_CHECKLIST.md`) & legal counsel sign-off (`deploy/shopper-notice-template.md`).

### Observed Verification Results (2026-12-29 — updated after fail-closed ONNX blur fix `03b9206`)
- **`vision/tests`:** `63 passed in 19.73s`
- **`backend/tests` + `tests/integration`:** `93 passed, 12 warnings in 170.10s (0:02:50)` (includes fail-closed `503` missing-model tests, real `yolox_tiny.onnx` blur-spy tests for both snapshots and shelf references, and raising-detector guard)
- **`frontend` tests (`vitest --run`):** `5` files, `18 passed` (`12.03s`)
- **`frontend` build (`tsc -b && vite build`):** exit `0` — `dist/assets/index-DTajrXZg.js 284.64 kB`, `index-CXFfKJx7.css 21.33 kB` (`1.40s`)
- **Docker backend ONNX verification:** `DOCKER_DETECTOR: YoloxOnnxDetector name= yolox_tiny provider= CPUExecutionProvider threads= 4` (`/app/models` mounted read-only in `deploy/docker-compose.yml`, `VISION_MODEL_PATH=/app/models/yolox_tiny.onnx`, `VISION_INTRA_OP_THREADS=4`)
- **`npm --prefix frontend audit --omit=dev`:** `found 0 vulnerabilities` (full audit: `5` dev-only advisories in `vitest`/`@vitest/mocker`/`tinypool`/`jsdom`/`parse5` requiring breaking major upgrades)
- **ONNX Runtime CPU Benchmark (`synthetic_in_memory`, 1280×720, 30 runs; `Windows-11-10.0.26300-SP0`, Intel Family 6 Model 186, `12` logical CPUs, `15.65 GB` RAM, `onnxruntime 1.32.0`, `CPUExecutionProvider`, `gpu_available: false`):**
  - `yolox_s` 640×640: 1t `3.84 FPS` (P50 `257.60ms`, P95 `293.13ms`, `164.3 MB`), 2t `7.37 FPS` (P50 `131.33ms`), 4t `7.99 FPS` (P50 `123.60ms`, `2.08x`)
  - `yolox_tiny` 416×416: 1t `15.32 FPS` (P50 `64.52ms`, P95 `76.16ms`, `113.7 MB`), 2t `25.02 FPS` (P50 `36.27ms`), 4t `28.54 FPS` (P50 `34.61ms`, P95 `42.61ms`, `114.2 MB`, `7.43x`)
- **Docker Compose (`postgres`, `backend`, `frontend`, `caddy`):** `COMPOSE_CONFIG_EXIT=0` across `tls`, `vision`, `retention`; retention `--dry-run` skipped `is_demo` (`stores: []`); `--dry-run --include-demo` reported demo store (`retention_days: 30`, `0` raw rows to delete); Caddy TLS/SSE probe `CADDY_TLS_PROBE_OK=True` (`https://localhost:8443/api/v1/health` `200`, `/` `200`, `/api/v1/settings/shopper-notice` `200`, `/api/v1/alerts/stream` `200 text/event-stream`, immediate `: connected`).
