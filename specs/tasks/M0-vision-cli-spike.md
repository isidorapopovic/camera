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

- [ ] **Step 1: Verify licences and checksums** — read actual `LICENSE` files and release cards for `opencv-python-headless`, `onnxruntime`, `numpy`, `pydantic`, `pytest`, standalone MIT ByteTrack, and Apache-2.0 `YOLOX-S`; compute SHA-256 for any downloaded `.onnx` file; record entries as `Approved` in `LICENSES.md`. Confirm `ultralytics` is NOT listed anywhere.
- [ ] **Step 2: Create `.gitignore`** covering `.env`, `antigravity-skills/`, `*.mp4`, `*.mkv`, `*.avi`, `local_clips/`, `*.db`, `*.sqlite*`, `*.onnx` (or model cache dir), `__pycache__/`, `.pytest_cache/`, `node_modules/`.
- [ ] **Step 3: Create `vision/pyproject.toml`** pinning Python `>=3.11`, minimal deps above, optional `[gpu]` extra for `onnxruntime-gpu`, and `[dev]` extra for `pytest`.
- [ ] **Step 4: Install & verify licence hygiene** — Run `pip install -e ./vision[dev]` and `pip list` (confirm `ultralytics` absent).
- [ ] **Step 5: Commit** — `git add .gitignore LICENSES.md vision/pyproject.toml vision/src/vision/__init__.py && git commit -m "chore(vision): scaffold M0 package and verify licences"`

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

- [ ] **Step 1: Write failing tests** in `vision/tests/contract/test_protocols.py`:
  - `test_bbox_floor_point_clamps_to_unit_square`: bbox `(-0.1, 0.2, 1.2, 1.05)` → `floor_point() == NormalizedPoint(0.55, 1.0)`.
  - `test_fakes_satisfy_runtime_protocols`: `isinstance(fake, Proto)` passes for all 6 Protocols.
- [ ] **Step 2: Run test to verify it fails** — `pytest vision/tests/contract/test_protocols.py -v` (expected: `ModuleNotFoundError`).
- [ ] **Step 3: Implement** `models.py`, `interfaces.py`, and `fakes.py` matching `specs/03-vision-interfaces.md` verbatim.
- [ ] **Step 4: Run test to verify it passes** — `pytest vision/tests/contract/test_protocols.py -v` (expected: PASS).
- [ ] **Step 5: Commit** — `git add vision/src/vision/models.py vision/src/vision/interfaces.py vision/tests/ && git commit -m "feat(vision): add core DTOs, protocols, and test fakes"`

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

- [ ] **Step 1: Write failing tests** covering:
  - `test_inward_and_outward_crossing`, `test_parallel_slide_ignored`, `test_oscillation_debounced_within_3s`, `test_sub_threshold_displacement_ignored`.
  - `test_dwell_thresholds_stop_and_engaged` (`<3s`, `3–14.99s`, `>=15s`), `test_track_id_swap_within_2_5s_and_0_06_radius_stitches_into_one_stop`, `test_swap_outside_window_splits_two_stops`, `test_swap_outside_radius_splits_two_stops`, `test_two_tracks_greedy_nearest_stitch`, `test_eof_flush_emits_pending`, `test_max_dwell_anomaly_flagged`.
- [ ] **Step 2: Run tests to verify red** — `pytest vision/tests/unit/test_line_crosser.py vision/tests/unit/test_dwell_tracker.py -v`.
- [ ] **Step 3: Implement** 2D cross-product intersection + dot-product normal direction + per-`(zone_id, track_session_id)` debounce in `line_crosser.py`, and ray-casting point-in-polygon + `pending_stitch` greedy nearest-neighbor matching in `dwell_tracker.py` per `specs/04-analytics-and-promos.md` §1.
- [ ] **Step 4: Run tests to verify green** — `pytest vision/tests/unit/test_line_crosser.py vision/tests/unit/test_dwell_tracker.py -v`.
- [ ] **Step 5: Commit** — `git commit -m "feat(vision): implement directed line crosser and dwell stitcher"`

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

- [ ] **Step 1: Write failing tests** on synthetic numpy frames:
  - `test_blur_modifies_person_region_and_leaves_original_immutable`.
  - `test_shelf_missing_reference_returns_unknown`, `test_shelf_dark_frame_returns_unknown`, `test_shelf_blurred_frame_returns_unknown`, `test_shelf_person_overlap_above_5pct_returns_occluded`, `test_shelf_shifted_background_returns_camera_moved`, `test_shelf_distinguishes_full_and_empty_synthetic_refs`.
  - `test_hysteresis_requires_3_empty_to_open`, `test_occlusion_freezes_counter_without_reset`, `test_2_full_auto_resolves`, `test_low_escalates_to_empty_in_place`.
- [ ] **Step 2: Run tests to verify red** — `pytest vision/tests/unit/test_privacy_blur.py vision/tests/unit/test_shelf_v1.py vision/tests/unit/test_hysteresis.py -v`.
- [ ] **Step 3: Implement** Gaussian blur with proportional kernel, pre-check gates + ORB/AKAZE homography + CLAHE `4×2` sub-grid SSIM/histogram/edge scoring, and hysteresis state machine per `specs/04-analytics-and-promos.md` §2.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(vision): add person blur, shelf v1 checker, and alert hysteresis"`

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

- [ ] **Step 1: Write failing tests** using a small programmatically generated synthetic OpenCV video (`tmp_path / "synth.mp4"` — deleted after test, never committed) and fake detections fed to `ByteTrackAdapter` verifying `track_session_id` resets on `.reset()` and PTS stride skips frames deterministically.
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** all three adapters strictly behind the M0 Protocols (no detector-specific imports leak into analytics). Log active `execution_provider` at warmup.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(vision): add file source, YOLOX ONNX detector, and ByteTrack adapter"`

### Task 6: Milestone 0 CLI Evaluation Harness (`python -m vision.eval`)
**Files:**
- Create: `vision/src/vision/eval.py`
- Test: `vision/tests/unit/test_eval_harness.py`

**Interfaces:**
- CLI flags: `--clip`, `--zones`, `--references`, `--ground-truth`, `--detector` (`yolox_s_onnx` | `fake`), `--person-fps` (default `6.0`), `--shelf-interval-sec` (default `45`), `--out`.
- Produces JSON report containing: `visitor_count_error_pct`, `empty_shelf_recall_pct`, `alert_precision_pct`, `alert_latency_sec` (median/max), dwell stop/engaged diagnostics, `execution_provider`, `processing_fps`, `inference_ms_p50`, `inference_ms_p95`, `peak_memory_rss_mb`, `frames_dropped`, `detector_license_id`, `is_synthetic_run`.

- [ ] **Step 1: Write failing tests** in `test_eval_harness.py` validating scoring formulas against known synthetic predicted/ground-truth JSON pairs (including zero-count guard `max(gt, 1)` and `±15s` alert precision tolerance).
- [ ] **Step 2: Run test to verify red**.
- [ ] **Step 3: Implement** `eval.py` wiring `FileVideoSource → Detector → Tracker → LineCrosser/DwellTracker + ReferenceCompareV1/AlertHysteresis → scorer`. Support comparing `target_person_fps` values (`5, 6, 8, 10`).
- [ ] **Step 4: Run test to verify green** and run CLI against a local clip (if available outside Git) or `--detector fake` synthetic fixture. Record exact raw JSON output.
- [ ] **Step 5: Commit** — `git commit -m "feat(vision): add M0 CLI evaluation harness and scoring tests"`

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

- [ ] All commands above executed freshly with exact observed stdout/exit codes included in the report.
- [ ] Measured metrics reported honestly (`visitor_count_error_pct`, `empty_shelf_recall_pct`, `alert_precision_pct`, `alert_latency_sec`, `processing_fps`, `inference_ms_p50/p95`, `peak_memory_rss_mb`) compared against Brief §5 goals — never fabricated or promised as camera capacity. If no real clip was provided yet, state that clearly.
- [ ] All stubbed/synthetic/unverified components listed explicitly (including decision whether `YOLOX-S` suffices or `RT-DETR-R18` Apache-2.0 swap is needed for crowds).
- [ ] Plain-English summary (≤5 lines: what works, why, what does not work yet) + 1–3 key code spots (`path:start-end`) shared for human review.
- [ ] Exact local run instructions provided.
- [ ] **HARD STOP:** Wait for explicit human approval before starting M1. *(Use `brief` before merging the M0 branch; use `session-handoff` if clearing context.)*
