# M0 — Vision CLI Feasibility Spike

**Tech Stack:** Python 3.11+, `opencv-python-headless`, `onnxruntime` (CPU default, CUDA optional), `numpy`, `pydantic`, standalone MIT ByteTrack, Apache-2.0 `YOLOX-S` (ONNX), `pytest`.
**Specs:** [AGENTS.md](../../AGENTS.md) · [GLOSSARY.md](../../GLOSSARY.md) · [LICENSES.md](../../LICENSES.md) · [00-product-brief.md](../00-product-brief.md) · [01-architecture.md](../01-architecture.md) · [03-vision-interfaces.md](../03-vision-interfaces.md) · [04-analytics-and-promos.md](../04-analytics-and-promos.md)

> **Build Order Override (Technical Design §8):** This milestone runs **before** M1 (DB, auth, dashboard). Computer vision accuracy on recorded video is the highest technical risk; prove person detection, tracking, counting, dwell, and Shelf v1 reference comparison via CLI first.

## Global Constraints

- Local-only video processing; zero raw video uploaded or committed to Git (`*.mp4`, `*.mkv`, `*.avi`, `local_clips/`, `*.db` in `.gitignore`).
- Mandatory `PrivacyFilter.blur_persons` before saving any image to disk.
- Commercial licence gate: verify code **and** weight licences in `LICENSES.md` before installing (`Apache-2.0`, `MIT`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC`, `PSF-2.0`). `ultralytics` (AGPL-3.0) is **blocked**.
- Honest metrics only: treat `< 10%` visitor count error, `>= 90%` empty-shelf recall, `>= 80%` alert precision, and `<= 5 min` alert latency as goals to measure, not guarantees.
- No facial recognition, biometric templates, ReID appearance embeddings, age/gender/emotion, gaze, or theft accusations.

## Review Focus

1. **Line-crossing oscillation / collinear slides:** A person pausing or wobbling on the entrance line must not emit multiple inward visitor counts (`min_cross_distance_norm = 0.02`, `entrance_debounce_sec = 3.0`).
2. **Track ID swap inside a dwell zone:** Brief disappearance and reappearance within `stitch_window_sec = 2.5` and `stitch_radius_norm = 0.06` must resume the same stop instead of double-counting (locked tight bounds).
3. **Person occluding a shelf ROI:** Expanding each person bbox by `occlusion_margin_norm = 0.02` and overlapping `> 0.05` of shelf area must return `UNKNOWN(occluded_by_person)` and **freeze** (never reset or advance) hysteresis counters.
4. **Camera bump / dark / blurred frame:** Homography failure (`inliers < 15` or corner shift `> 0.05`), luminance `< 20` or `> 235`, or Laplacian variance `< 40.0` must emit `UNKNOWN` — never `0` visits or `EMPTY`.
5. **Transitive AGPL/GPL pull:** `pip freeze` / dependency inspection must confirm `ultralytics` and GPL-bundled packages are absent before running benchmarks.

---

## 1. Goal & Scope

- **Goal:** Prove person detection, ByteTrack tracking, directed entrance line counting, dwell with track-loss stitching, Shelf v1 reference comparison, and person-blurring via a standalone CLI evaluation tool on local recorded MP4 video — backed by fake-detection unit tests and verified `LICENSES.md` entries.
- **Done-when:** `pytest vision/tests` passes with zero model weights required, `LICENSES.md` records verified code + weight licences and SHA-256 for installed models/deps, and `python -m vision.eval` outputs a structured JSON metric report (against consented local video if supplied, or clearly labelled synthetic fixture otherwise).

### In Scope
- `/vision` Python package scaffold and root `.gitignore`.
- `LICENSES.md` verification for M0 vision dependencies and `YOLOX-S` (plus `RT-DETR-R18` documented as swap candidate).
- Frozen DTOs, `@runtime_checkable` Protocols (`VideoSource`, `Detector`, `Tracker`, `ShelfChecker`, `PrivacyFilter`, `EventBuffer`), and fake test doubles.
- Analytics modules: `LineCrosser`, `DwellTracker`, `AlertHysteresis`, `PersonBlurFilter`, `ReferenceCompareV1`.
- Real adapters: `FileVideoSource` (deterministic PTS sampling, zero drops), `YoloxOnnxDetector` (CPU/CUDA fallback), `ByteTrackAdapter` (ephemeral random `track_session_id`).
- CLI evaluation harness: `python -m vision.eval` scoring `ground_truth.json`.

### Out of Scope
- PostgreSQL, FastAPI, Docker Compose, login/auth, React dashboard, SQLite offline shipping, live RTSP streams, Shelf v2 trained classifier.

### Stub/Mock Disclosure Rule
- All fake doubles (`FakeVideoSource`, `FakeDetector`, `FakeTracker`, `FakeShelfChecker`) live strictly under `vision/tests/fakes.py`. If no consented local MP4 clip is supplied at M0 exit, explicitly state: *"Measured on synthetic clip fixture only — real-store accuracy not yet measured."*

## 2. Prerequisites

- Python 3.11+ installed locally.
- Explicit user sign-off on `specs/03-vision-interfaces.md` and `specs/04-analytics-and-promos.md`.
- **Optional:** Consented local retail/shelf test clip(s) placed **outside Git** with hand-labelled `ground_truth.json`.
- **`LICENSES.md` entries to verify before install:** `opencv-python-headless`, `onnxruntime` (or `onnxruntime-gpu`), `numpy`, `pydantic`, `pytest`, standalone MIT ByteTrack implementation, and Apache-2.0 `YOLOX-S` code repo + release ONNX/weight file (SHA-256 recorded).

## 3. Concrete File-by-File Tasks

### Task 1: Vision Package Scaffold, `.gitignore` & Licence Gate
**Files:**
- Create: `.gitignore`
- Create: `vision/pyproject.toml`
- Create: `vision/src/vision/__init__.py`
- Modify: `LICENSES.md` (update M0 rows with verified URLs, versions, licences, SHA-256, and dates)

**Interfaces:**
- Produces: Installable editable package `vision` (`pip install -e ./vision[dev]`).

- [x] **Step 1: Verify licences and checksums** — verified `Apache-2.0` (`YOLOX` release `0.1.1rc0`, SHA-256 `C5C2D13E59AE883E6AF3B45DAEA64AF4833A4951C92D116EC270D9DDBE998063`), `MIT` (`ByteTrack`), and all `.venv` wheel licences in `LICENSES.md`. `ultralytics` absent.
- [x] **Step 2: Create `.gitignore`** covering `.env`, `antigravity-skills/`, `*.mp4`, `*.mkv`, `*.avi`, `local_clips/`, `*.db`, `*.sqlite*`, `*.onnx`, `models/`, `__pycache__/`, `.pytest_cache/`, `node_modules/`.
- [x] **Step 3: Create `vision/pyproject.toml`** pinning Python `>=3.11`, minimal deps above, optional `[gpu]` extra for `onnxruntime-gpu`, and `[dev]` extra for `pytest`.
- [x] **Step 4: Install & verify licence hygiene** — installed 19 packages via `uv pip install` into `.venv`; verified `ULTRALYTICS_PRESENT: False`.
- [x] **Step 5: Commit** — committed on `milestone/m0-vision-spike`.

### Task 2: DTOs, Protocols & Fake Test Doubles
**Files:**
- Create: `vision/src/vision/models.py`
- Create: `vision/src/vision/interfaces.py`
- Create: `vision/tests/fakes.py`
- Test: `vision/tests/contract/test_protocols.py`

**Interfaces:**
- Produces exact DTOs & enums from `specs/03-vision-interfaces.md` §1 (`NormalizedPoint`, `NormalizedBBox` with `floor_point()`/`area()`, `Frame`, `Detection`, `Track`, `ZoneConfig`, `ShelfReferenceBundle`, `ShelfState`, `UnknownReason`, `ShelfCheckResult`, `VideoSourceStats`, `EventEnvelope`, `WorkerMetrics`).
- Produces `@runtime_checkable` Protocols from §2 (`VideoSource`, `Detector`, `Tracker`, `ShelfChecker`, `PrivacyFilter`, `EventBuffer`).
- Produces fakes: `FakeVideoSource`, `FakeDetector`, `FakeTracker`, `FakeShelfChecker`, `FakePrivacyFilter`, `InMemoryEventBuffer`.

- [x] **Step 1: Write failing tests** in `vision/tests/contract/test_protocols.py`:
  - `test_bbox_floor_point_clamps_to_unit_square`: bbox `(-0.1, 0.2, 1.2, 1.05)` → `floor_point() == NormalizedPoint(0.55, 1.0)`.
  - `test_fakes_satisfy_runtime_protocols`: `isinstance(fake, Proto)` passes for all 6 Protocols.
- [x] **Step 2: Run test to verify it fails** — `pytest vision/tests -v` (observed `ModuleNotFoundError: No module named 'vision.interfaces'`).
- [x] **Step 3: Implement** `models.py`, `interfaces.py`, and `fakes.py` matching `specs/03-vision-interfaces.md` verbatim.
- [x] **Step 4: Run test to verify it passes** — `.\.venv\Scripts\pytest.exe vision/tests/contract/test_protocols.py -v` (`4 passed in 0.22s`).
- [x] **Step 5: Commit** — committed on `milestone/m0-vision-spike`.

### Task 3: Line Crossing & Dwell Tracking with Track-Loss Stitching
**Files:**
- Create: `vision/src/vision/analytics/__init__.py`
- Create: `vision/src/vision/analytics/line_crosser.py`
- Create: `vision/src/vision/analytics/dwell_tracker.py`
- Test: `vision/tests/unit/test_line_crosser.py`
- Test: `vision/tests/unit/test_dwell_tracker.py`

**Interfaces:**
- Consumes: `Track`, `ZoneConfig`, `NormalizedPoint`.
- Produces:
  - `LineCrosser(min_cross_distance_norm: float = 0.02, entrance_debounce_sec: float = 3.0).process_tracks(tracks: Sequence[Track], zones: Sequence[ZoneConfig], frame_ts_ms: int) -> list[CrossingEvent]`
  - `DwellTracker(dwell_stop_sec: float = 3.0, dwell_engaged_sec: float = 15.0, stitch_window_sec: float = 2.5, stitch_radius_norm: float = 0.06, max_dwell_sec: float = 1800.0, exit_grace_frames: int = 2).update(tracks, zones, frame_ts_ms) -> list[DwellResult]` and `.flush(frame_ts_ms: int) -> list[DwellResult]`.

- [x] **Step 1: Write failing tests** covering:
  - `test_inward_and_outward_crossing`, `test_parallel_slide_ignored`, `test_oscillation_debounced_within_3s`, `test_sub_threshold_displacement_ignored`.
  - `test_dwell_thresholds_stop_and_engaged` (`<3s`, `3–14.99s`, `>=15s`), `test_track_id_swap_within_2_5s_and_0_06_radius_stitches_into_one_stop`, `test_swap_outside_window_splits_two_stops`, `test_swap_outside_radius_splits_two_stops`, `test_two_tracks_greedy_nearest_stitch`, `test_eof_flush_emits_pending`, `test_max_dwell_anomaly_flagged`.
- [x] **Step 2: Run tests to verify red** — confirmed `ModuleNotFoundError: No module named 'vision.analytics'`.
- [x] **Step 3: Implement** 2D cross-product intersection + dot-product normal direction + per-`(zone_id, track_session_id)` debounce in `line_crosser.py`, and ray-casting point-in-polygon + `pending_stitch` greedy nearest-neighbor matching in `dwell_tracker.py` per `specs/04-analytics-and-promos.md` §1.
- [x] **Step 4: Run tests to verify green** — `.\.venv\Scripts\pytest.exe vision/tests/unit/test_line_crosser.py vision/tests/unit/test_dwell_tracker.py -v` (`12 passed in 0.30s`).
- [x] **Step 5: Commit** — committed on `milestone/m0-vision-spike`.

### Task 4: PrivacyFilter, Shelf v1 Checker & Alert Hysteresis
**Files:**
- Create: `vision/src/vision/privacy/__init__.py`
- Create: `vision/src/vision/privacy/blur.py`
- Create: `vision/src/vision/shelf/__init__.py`
- Create: `vision/src/vision/shelf/reference_v1.py`
- Create: `vision/src/vision/analytics/hysteresis.py`
- Test: `vision/tests/unit/test_privacy_blur.py`
- Test: `vision/tests/unit/test_shelf_v1.py`
- Test: `vision/tests/unit/test_hysteresis.py`

**Interfaces:**
- Produces:
  - `PersonBlurFilter(margin_norm: float = 0.02)` implementing `PrivacyFilter`.
  - `ReferenceCompareV1(occlusion_margin_norm=0.02, max_occlusion_ratio=0.05, min_homography_inliers=15, max_camera_shift_norm=0.05, min_luminance=20, max_luminance=235, min_laplacian_var=40.0, full_threshold=0.70, low_threshold=0.30)` implementing `ShelfChecker` (`method_version = "ref_cmp_v1"`).
  - `AlertHysteresis(n_open: int = 3, m_close: int = 2, max_occlusion_freeze_sec: float = 600.0, false_alarm_cooldown_sec: float = 7200.0).update(result: ShelfCheckResult) -> HysteresisTransition`.

- [x] **Step 1: Write failing tests** on synthetic numpy frames (`test_privacy_blur.py`, `test_shelf_v1.py`, `test_hysteresis.py` — including locked prolonged-occlusion counter reset + `camera_degraded` and same-or-lower severity `false_alarm` cooldown).
- [x] **Step 2: Run tests to verify red** — confirmed `ModuleNotFoundError` before implementation.
- [x] **Step 3: Implement** Gaussian blur with proportional kernel, pre-check gates + ORB homography + CLAHE `4×2` sub-grid SSIM/histogram/edge scoring, and hysteresis state machine per `specs/04-analytics-and-promos.md` §2.
- [x] **Step 4: Run tests to verify green** — `.\.venv\Scripts\pytest.exe vision/tests/unit/test_privacy_blur.py vision/tests/unit/test_shelf_v1.py vision/tests/unit/test_hysteresis.py -v` (`14 passed in 0.70s`).
- [x] **Step 5: Commit** — committed on `milestone/m0-vision-spike`.

### Task 5: Real Adapters (`FileVideoSource`, `YoloxOnnxDetector`, `ByteTrackAdapter`)
**Files:**
- Create: `vision/src/vision/sources/__init__.py`
- Create: `vision/src/vision/sources/file_source.py`
- Create: `vision/src/vision/detectors/__init__.py`
- Create: `vision/src/vision/detectors/yolox_onnx.py`
- Create: `vision/src/vision/trackers/__init__.py`
- Create: `vision/src/vision/trackers/bytetrack.py`
- Test: `vision/tests/unit/test_file_source.py`
- Test: `vision/tests/unit/test_bytetrack_adapter.py`

**Interfaces:**
- Produces `FileVideoSource(path: str | Path, clip_start_utc: datetime, target_person_fps: float = 6.0)` (implements `VideoSource`, deterministic PTS sampling, zero frame drops, `source_clock_type="video_pts"`), `YoloxOnnxDetector(model_path: Path, conf_threshold: float = 0.35, nms_threshold: float = 0.45, input_size: tuple[int,int] = (640, 640))` (implements `Detector`, `CUDAExecutionProvider`→`CPUExecutionProvider` fallback, `license_id="Apache-2.0"`), and `ByteTrackAdapter(...)` (implements `Tracker`, generates random UUID `track_session_id` per track).

- [x] **Step 1: Write failing tests** (`test_file_source.py`, `test_bytetrack_adapter.py`, `test_yolox_onnx.py` including real `models/yolox_s.onnx` CPU smoke test).
- [x] **Step 2: Run tests to verify red** — confirmed `ModuleNotFoundError` before implementation (and caught integer ms drift bug on 30 FPS -> 6 FPS sampling).
- [x] **Step 3: Implement** `FileVideoSource` (drift-free PTS schedule, zero drops), `YoloxOnnxDetector` (Megvii `0.1.1rc0` `[1,3,640,640]` -> `[1,8400,85]`, `CUDAExecutionProvider` -> `CPUExecutionProvider` fallback), and in-repo MIT `ByteTrackAdapter` (`numpy` + `scipy`, zero ReID, ephemeral random `track_session_id`).
- [x] **Step 4: Run tests to verify green** — `test_file_source.py` (`1 passed`), `test_bytetrack_adapter.py` (`2 passed`), `test_yolox_onnx.py` (`3 passed`).
- [x] **Step 5: Commit** — committed on `milestone/m0-vision-spike`.

### Task 6: Milestone 0 CLI Evaluation Harness (`python -m vision.eval`)
**Files:**
- Create: `vision/src/vision/eval.py`
- Test: `vision/tests/unit/test_eval_harness.py`

**Interfaces:**
- CLI flags: `--clip`, `--zones`, `--references`, `--ground-truth`, `--detector` (`yolox_s_onnx` | `fake`), `--person-fps` (default `6.0`), `--shelf-interval-sec` (default `45`), `--out`.
- Produces JSON report containing: `visitor_count_error_pct`, `empty_shelf_recall_pct`, `alert_precision_pct`, `alert_latency_sec` (median/max), dwell stop/engaged diagnostics, `execution_provider`, `processing_fps`, `inference_ms_p50`, `inference_ms_p95`, `peak_memory_rss_mb`, `frames_dropped`, `detector_license_id`, `is_synthetic_run`.

- [x] **Step 1: Write failing tests** in `test_eval_harness.py` validating scoring formulas against known synthetic predicted/ground-truth JSON pairs (including zero-count guard `max(gt, 1)` and `±15s` alert precision tolerance).
- [x] **Step 2: Run test to verify red** — confirmed `ModuleNotFoundError: No module named 'vision.eval'`.
- [x] **Step 3: Implement** `eval.py` wiring `FileVideoSource → Detector → Tracker → LineCrosser/DwellTracker + ReferenceCompareV1/AlertHysteresis → scorer` (plus `--synthetic-bench` temp-MP4 CPU benchmark mode).
- [x] **Step 4: Run test to verify green** — full suite `.\.venv\Scripts\pytest.exe vision/tests -v` (`39 passed in 6.16s`).
- [x] **Step 5: Commit** — committed on `milestone/m0-vision-spike`.

## 4. Automated & Manual Verification Commands (Definition of Done)

```powershell
# 1. Confirm no blocked AGPL package installed
pip list | Select-String -Pattern "ultralytics"

# 2. Run full vision unit & contract test suite
pytest vision/tests -v

# 3. Verify synthetic CLI harness end-to-end (always works without real video)
python -m vision.eval --help

# 4. Run evaluation on local consented video (replace paths outside Git)
python -m vision.eval `
  --clip C:\local_clips\store_01.mp4 `
  --zones C:\local_clips\store_01.zones.json `
  --references C:\local_clips\store_01.refs.json `
  --ground-truth C:\local_clips\store_01.gt.json `
  --detector yolox_s_onnx `
  --person-fps 6.0 `
  --shelf-interval-sec 45 `
  --out .\eval_report_m0.json
```

**Manual Checks:**
- Inspect `LICENSES.md`: confirm every installed model/library row has verified licence + SHA-256 + date (zero `TBD` left for installed artifacts).
- Visually inspect any debug blurred image written during testing and confirm faces/bodies are irreversibly blurred.
- Verify `git status` shows no `.mp4`, `.onnx`, `.db`, or unblurred images staged.

## 5. Explicit Stop Gate

Before starting **M1 — Foundation, DB, Auth & Demo Data**:

- [x] Fresh outputs for `pytest vision/tests -v`, `uv pip list` (`ultralytics` absent), and `python -m vision.eval --synthetic-bench` included below.
- [x] Measured metrics reported honestly (`model_load_ms`, `processing_fps`, `inference_ms_p50/p95`, `peak_memory_rss_mb`) — **no camera capacity promised**. Real-store visitor/shelf accuracy explicitly marked `UNMEASURED — pending consented local retail footage`.
- [x] All stubbed/synthetic/unverified components listed explicitly (note `YOLOX-S` hit `3.25 FPS` P50 `132.39 ms` / P95 `878.68 ms` on CPU — `YOLOX-Nano` or thread/GPU tuning flagged to benchmark once real footage arrives).
- [x] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [x] Exact local run instructions provided (including `local_clips/` CLI command).
- [ ] **HARD STOP:** Wait for explicit human approval before starting M1. *(Use `brief` before merging the M0 branch; use `session-handoff` if clearing context.)*

## 6. Observed Verification & CPU Benchmark Results (2026-12-29)

- **Branch:** `milestone/m0-vision-spike` (baseline Spec Kit on `main` at `b09eb63`).
- **Unit & contract suite (`.\.venv\Scripts\pytest.exe vision/tests -v`):** **`39 passed in 5.08s`** (0 failed, 0 skipped; zero model weights required for 38 tests, 1 ONNX smoke test loads `models/yolox_s.onnx`).
- **Licence hygiene (`uv pip list --python .venv\Scripts\python.exe`):** 19 permissive packages installed; **`ultralytics` NOT present**. `models/yolox_s.onnx` (`Apache-2.0`, 35,858,002 B, SHA-256 `C5C2D13E59AE883E6AF3B45DAEA64AF4833A4951C92D116EC270D9DDBE998063`).

| Metric (`--synthetic-bench --detector yolox_s_onnx --duration-sec 10 --person-fps 6.0`) | Observed Value |
|---|---|
| Host | `Windows-11-10.0.26300-SP0`, Python `3.13.3`, 12 CPUs, `15.65 GB` RAM |
| Execution Provider | `CPUExecutionProvider` (no GPU detected) |
| Model Load + Warmup | `312.27 ms` |
| Frames Processed / Dropped | `60` / `0` (`18.455 s` wall time) |
| Processing FPS | **`3.25 FPS`** *(below `6.0 FPS` target on CPU — revisit `YOLOX-Nano`/threads/GPU)* |
| Inference Latency P50 / P95 | **`132.39 ms`** / **`878.68 ms`** |
| Peak RSS Memory | **`229.19 MB`** |
| Real-Store Accuracy (Brief §5) | **`UNMEASURED — pending consented local retail footage`** |
