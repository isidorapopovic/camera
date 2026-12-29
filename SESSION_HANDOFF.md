# ShelfSense — Session Handoff (Milestone 0 Complete — Awaiting Approval Before M1)

> **Status:** **Milestone 0 (`M0-vision-cli-spike.md`) implementation, TDD tests, licence audit, and real CPU benchmark are COMPLETE.** Paused at the M0 Stop Gate awaiting explicit human approval before starting **Milestone 1**.

---

## 1. Current State Snapshot

- **Git:**
  - Repo initialized at root (`user.name="ShelfSense Dev"`, `user.email="shelfsense-dev@local.invalid"` local config).
  - Baseline Spec Kit commit on `main`: `b09eb63`.
  - Active branch: **`milestone/m0-vision-spike`** (commits `45b540e`..`91b8ee3` + M0 closeout commit).
  - `.gitignore` excludes `antigravity-skills/`, `.venv/`, `models/`, `*.onnx`, `*.mp4`, `local_clips/`, `.env`, `*.db`, `eval_report*.json`.
- **Completed in M0 (`vision/`):**
  - `vision/pyproject.toml`, `vision/src/vision/models.py`, `vision/src/vision/interfaces.py`
  - `vision/src/vision/analytics/{line_crosser,dwell_tracker,hysteresis}.py`
  - `vision/src/vision/privacy/blur.py` (`PersonBlurFilter`)
  - `vision/src/vision/shelf/reference_v1.py` (`ReferenceCompareV1`)
  - `vision/src/vision/sources/file_source.py` (`FileVideoSource`, drift-free PTS schedule, zero drops)
  - `vision/src/vision/detectors/yolox_onnx.py` (`YoloxOnnxDetector`, Apache-2.0, `CUDAExecutionProvider` → `CPUExecutionProvider` fallback)
  - `vision/src/vision/trackers/bytetrack.py` (in-repo MIT ByteTrack port, `numpy` + `scipy`, zero ReID, ephemeral random `track_session_id`)
  - `vision/src/vision/eval.py` (`python -m vision.eval` CLI harness + `--synthetic-bench`)
  - `vision/tests/` (contract + unit suites + `fakes.py`): **`39 passed in 5.08s`**
  - Reserved empty directories for M1+: `backend/.gitkeep`, `frontend/.gitkeep`, `deploy/.gitkeep`, `tests/.gitkeep`
- **Verified Licences (`LICENSES.md`):**
  - `models/yolox_s.onnx` (`Megvii-BaseDetection/YOLOX` `0.1.1rc0`, 35,858,002 B, SHA-256 `C5C2D13E59AE883E6AF3B45DAEA64AF4833A4951C92D116EC270D9DDBE998063`, **Apache-2.0**).
  - `ByteTrack` algorithm (**MIT**); all 19 `.venv` packages permissive (`MIT`, `Apache-2.0`, `BSD-*`, `PSF-2.0`). `ultralytics` confirmed **absent**.
  - M1 DB drivers locked to pure-permissive **`asyncpg` (Apache-2.0)** + **`pg8000` (BSD-3-Clause)** — zero LGPL `psycopg`.

---

## 2. Measured M0 CPU Benchmark (2026-12-29)

Command: `.\.venv\Scripts\python.exe -m vision.eval --synthetic-bench --detector yolox_s_onnx --model-path models/yolox_s.onnx --person-fps 6.0 --shelf-interval-sec 45 --duration-sec 10 --out eval_report_m0.json`

| Metric | Observed Value |
|---|---|
| Host | `Windows-11-10.0.26300-SP0`, Python `3.13.3`, 12 CPUs, `15.65 GB` RAM |
| Execution Provider | `CPUExecutionProvider` (no GPU detected) |
| `model_load_ms` | `312.27 ms` |
| `frames_processed` / `frames_dropped` | `60` / `0` (`18.455 s` wall) |
| `processing_fps` | **`3.25 FPS`** *(below `6.0 FPS` target on CPU — flag for `YOLOX-Nano` / thread / GPU tuning)* |
| `inference_ms_p50` / `inference_ms_p95` | **`132.39 ms`** / **`878.68 ms`** |
| `peak_memory_rss_mb` | **`229.19 MB`** |
| Real-store accuracy (Brief §5 goals) | **`UNMEASURED — pending consented local retail footage`** |

---

## 3. Locked Decisions Recorded in Specs

All 7 edge cases are recorded in `specs/04-analytics-and-promos.md` §6:
1. Multi-zone SKU sales: `zone_product.is_primary = TRUE` + UI shared-SKU badge on secondary zones.
2. Sales CSV returns: accept negative `quantity` (subtract returns); atomic batch rollback + `?dry_run=true`.
3. Long shelf occlusion (`> 600s`): transition to `UNKNOWN`, **reset** pending open/close counters, emit `camera_degraded`.
4. False-alarm cooldown (`7200s`): suppress same-or-lower severity for 2h (`shelf_low` false alarm still allows `shelf_empty` escalation).
5. Holidays / closed days: `closed_dates` (`YYYY-MM-DD` array inside `store.open_hours_json`).
6. Crowd track stitching: tight defaults **`stitch_window_sec = 2.5`**, **`stitch_radius_norm = 0.06`**.
7. Alert snapshots: **ON by default** only after mandatory `PersonBlurFilter.blur_persons`, configurable OFF in Settings, 30-day retention purge.

---

## 4. How to Run Milestone 0 Right Now

```powershell
# Run full deterministic unit & contract suite (+ YOLOX CPU smoke test)
.\.venv\Scripts\pytest.exe vision/tests -v

# Re-run real YOLOX-S CPU synthetic benchmark (deletes temp MP4 automatically)
.\.venv\Scripts\python.exe -m vision.eval `
  --synthetic-bench `
  --detector yolox_s_onnx `
  --model-path models/yolox_s.onnx `
  --person-fps 6.0 `
  --shelf-interval-sec 45 `
  --duration-sec 10 `
  --out eval_report_m0.json

# Run against consented local retail footage (keep clips in gitignored local_clips/)
.\.venv\Scripts\python.exe -m vision.eval `
  --clip local_clips\store_01.mp4 `
  --zones local_clips\store_01.zones.json `
  --references local_clips\store_01.refs.json `
  --ground-truth local_clips\store_01.gt.json `
  --detector yolox_s_onnx `
  --model-path models/yolox_s.onnx `
  --person-fps 6.0 `
  --shelf-interval-sec 45 `
  --out eval_report_local.json
```

---

## 5. Unimplemented, Mocked & Unverified Items

- **Unmeasured (real data needed):** Visitor count error (`<10%` goal), empty-shelf recall (`>=90%` goal), alert precision (`>=80%` goal), empty-shelf alert latency (`<=5 min` goal), and performance under crowds/poor lighting/occlusion/moved cameras — no consented retail video attached yet.
- **CPU throughput finding:** `YOLOX-S` hit `3.25 FPS` (`132.39 ms` P50, `878.68 ms` P95) vs `target_person_fps = 6.0`. Benchmark `YOLOX-Nano`, ONNX Runtime `intra_op_num_threads`, or GPU before pilot deployment.
- **Mocked / test-only doubles:** `FakeVideoSource`, `FakeDetector`, `FakeTracker`, `FakeShelfChecker`, `FakePrivacyFilter`, `InMemoryEventBuffer` (`vision/tests/fakes.py`), and `_NullFakeDetector` (`--detector fake`).
- **Not yet built (M1–M7):** FastAPI backend, PostgreSQL schema/migrations, Docker Compose, auth/RBAC, Demo Mode seeder, React dashboard, SQLite offline buffer, SSE alerts, CSV sales import, promo engine, RTSP source, Caddy TLS, retention purge.

---

## 6. Exact Prompt to Start Milestone 1 Cleanly (After Approving M0)

```text
M0 approved. Start **Milestone 1 (`specs/tasks/M1-foundation-db-auth.md`)** using `executing-plans`, `test-driven-development`, and `verification-before-completion`.

Read `AGENTS.md`, `SESSION_HANDOFF.md`, `LICENSES.md`, `specs/01-architecture.md`, `specs/02-domain-and-schema.md`, and `specs/tasks/M1-foundation-db-auth.md`.

Key locked notes:
- Merge or branch cleanly from `milestone/m0-vision-spike` -> `milestone/m1-foundation-db-auth`.
- Use pure-permissive Postgres drivers (`asyncpg` Apache-2.0 + `pg8000` BSD-3-Clause for Alembic) — zero LGPL `psycopg`.
- Migrate all 13 core domain tables + 4 supporting/aggregate tables + `user_session` in `0001_initial_schema.py`.
- Follow strict RED -> GREEN TDD, verify licences in `LICENSES.md` before installing backend/frontend deps, update `M1-foundation-db-auth.md` and `SESSION_HANDOFF.md`, and HARD STOP at the M1 Stop Gate for my review.
```
