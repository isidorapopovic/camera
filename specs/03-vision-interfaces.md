# 03 — Vision Interfaces, Sampling & Evaluation Harness

This specification defines the exact Python `Protocol` contracts, immutable data structures, frame sampling/queueing rules, Apache-2.0 detector verification checklist, testing pyramid, and Milestone 0 CLI evaluation harness for `/vision`.

All analytics math and hysteresis rules consuming these types are specified in `specs/04-analytics-and-promos.md`.

## 1. Core Data Structures (`vision/src/vision/models.py`)

Target runtime: **Python 3.11+**. All DTOs use `@dataclass(frozen=True, slots=True)` so pipeline stages cannot mutate shared state unexpectedly.

```python
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

import numpy as np
from numpy.typing import NDArray


SourceClockType = Literal["video_pts", "capture_wall"]
SourceType = Literal["file", "rtsp"]
ZoneType = Literal["entrance_line", "aisle", "shelf"]
TrackState = Literal["active", "lost"]


class ShelfState(StrEnum):
    FULL = "full"
    LOW = "low"
    EMPTY = "empty"
    UNKNOWN = "unknown"


class UnknownReason(StrEnum):
    OCCLUDED_BY_PERSON = "occluded_by_person"
    CAMERA_OFFLINE = "camera_offline"
    CAMERA_MOVED = "camera_moved"
    POOR_IMAGE = "poor_image"
    MISSING_REFERENCE = "missing_reference"


@dataclass(frozen=True, slots=True)
class NormalizedPoint:
    x: float  # [0.0, 1.0], origin top-left
    y: float  # [0.0, 1.0], origin top-left


@dataclass(frozen=True, slots=True)
class NormalizedBBox:
    x1: float
    y1: float
    x2: float
    y2: float

    def floor_point(self) -> NormalizedPoint:
        """Bottom-center floor projection clamped to [0.0, 1.0]."""
        cx = min(max((self.x1 + self.x2) * 0.5, 0.0), 1.0)
        by = min(max(self.y2, 0.0), 1.0)
        return NormalizedPoint(x=cx, y=by)

    def area(self) -> float:
        return max(0.0, self.x2 - self.x1) * max(0.0, self.y2 - self.y1)


@dataclass(frozen=True, slots=True)
class Frame:
    frame_index: int
    timestamp_utc: datetime
    pts_ms: int
    width: int
    height: int
    image_bgr: NDArray[np.uint8]  # shape (H, W, 3), BGR uint8
    source_clock_type: SourceClockType


@dataclass(frozen=True, slots=True)
class Detection:
    bbox_norm: NormalizedBBox
    confidence: float
    class_id: int
    class_name: str  # "person" for MVP person detector


@dataclass(frozen=True, slots=True)
class Track:
    track_id: int                 # Tracker-local monotonic integer ID
    track_session_id: UUID        # Random ephemeral UUID (never cross-camera)
    bbox_norm: NormalizedBBox
    floor_point: NormalizedPoint
    confidence: float
    state: TrackState
    age_frames: int
    hits: int


@dataclass(frozen=True, slots=True)
class ZoneConfig:
    zone_id: UUID
    camera_id: UUID
    name: str
    zone_type: ZoneType
    polygon_norm: tuple[NormalizedPoint, ...]
    inward_vector: tuple[float, float] | None = None


@dataclass(frozen=True, slots=True)
class ShelfReferenceBundle:
    zone_id: UUID
    full_image_bgr: NDArray[np.uint8] | None
    empty_image_bgr: NDArray[np.uint8] | None
    full_checksum_sha256: str | None = None
    empty_checksum_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class ShelfCheckResult:
    zone_id: UUID
    observed_at_utc: datetime
    state: ShelfState
    confidence_score: float | None       # None when state == ShelfState.UNKNOWN
    unknown_reason: UnknownReason | None # Required when state == ShelfState.UNKNOWN
    method_version: str                  # e.g., "ref_cmp_v1"
    diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class VideoSourceStats:
    frames_read: int
    frames_dropped: int
    reconnect_attempts: int
    last_frame_age_sec: float | None
    source_clock_type: SourceClockType


@dataclass(frozen=True, slots=True)
class EventEnvelope:
    event_id: UUID
    schema_version: int
    store_id: UUID
    camera_id: UUID
    occurred_at_utc: datetime
    source_clock_type: SourceClockType
    type: Literal["visit_event", "dwell_event", "shelf_observation", "camera_health"]
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class WorkerMetrics:
    camera_id: UUID
    processing_fps: float
    inference_ms_p50: float
    inference_ms_p95: float
    end_to_end_delay_ms: float
    dropped_frames: int
    cpu_pct: float
    memory_rss_mb: float
    buffer_pending_count: int
    execution_provider: str
```

## 2. Python `Protocol` Interfaces (`vision/src/vision/interfaces.py`)

Using `@runtime_checkable` `typing.Protocol` keeps adapters decoupled from inheritance and makes fake test doubles trivial (no model weights required in unit tests).

```python
from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable
from uuid import UUID

import numpy as np
from numpy.typing import NDArray

from vision.models import (
    Detection,
    EventEnvelope,
    Frame,
    NormalizedBBox,
    ShelfCheckResult,
    ShelfReferenceBundle,
    SourceType,
    Track,
    VideoSourceStats,
    ZoneConfig,
)


@runtime_checkable
class VideoSource(Protocol):
    @property
    def source_type(self) -> SourceType: ...

    @property
    def native_fps(self) -> float: ...

    @property
    def is_connected(self) -> bool: ...

    def open(self) -> None: ...

    def read(self) -> Frame | None:
        """Return next frame, or None at clean EOF (files) / graceful stop."""
        ...

    def stats(self) -> VideoSourceStats: ...

    def close(self) -> None: ...


@runtime_checkable
class Detector(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def license_id(self) -> str:
        """Verified SPDX licence string recorded in LICENSES.md (e.g., 'Apache-2.0')."""
        ...

    @property
    def execution_provider(self) -> str:
        """Active runtime provider (e.g., 'CPUExecutionProvider', 'CUDAExecutionProvider')."""
        ...

    def warmup(self) -> None: ...

    def detect(self, frame: Frame) -> list[Detection]:
        """Return person detections in normalized [0.0, 1.0] coordinates."""
        ...

    def close(self) -> None: ...


@runtime_checkable
class Tracker(Protocol):
    def update(
        self,
        detections: Sequence[Detection],
        frame_ts_ms: int,
        frame_index: int,
    ) -> list[Track]: ...

    def reset(self) -> None: ...


@runtime_checkable
class ShelfChecker(Protocol):
    @property
    def method_name(self) -> str: ...

    @property
    def method_version(self) -> str: ...

    def evaluate(
        self,
        frame: Frame,
        zone: ZoneConfig,
        reference: ShelfReferenceBundle,
        person_boxes: Sequence[NormalizedBBox],
    ) -> ShelfCheckResult:
        """Evaluate one shelf region. Must return UNKNOWN when occluded or degraded."""
        ...


@runtime_checkable
class PrivacyFilter(Protocol):
    def blur_persons(
        self,
        frame: Frame,
        person_boxes: Sequence[NormalizedBBox],
    ) -> NDArray[np.uint8]:
        """Return a copy of frame.image_bgr with all expanded person boxes irreversibly blurred."""
        ...


@runtime_checkable
class EventBuffer(Protocol):
    def enqueue(self, event: EventEnvelope) -> None: ...

    def dequeue_batch(self, limit: int = 100) -> list[EventEnvelope]: ...

    def mark_acked(self, event_ids: Sequence[UUID]) -> None: ...

    def mark_failed(self, event_ids: Sequence[UUID], error: str) -> None: ...

    def pending_count(self) -> int: ...

    def close(self) -> None: ...
```

### Interface Invariants

- `Detector.detect` filters to `person` class only and applies NMS before returning normalized boxes.
- `Tracker.update` assigns a fresh random UUID (`track_session_id`) per newly confirmed `track_id` inside one run; calling `reset()` discards all mappings.
- `PrivacyFilter.blur_persons` runs **before** any `cv2.imwrite` / PNG / JPEG encoding for shelf references or optional alert snapshots. Default expansion margin: `+2%` normalized around each box, kernel scaled proportionally to box width (strong Gaussian or pixelation).
- `EventBuffer` persists to SQLite in `WAL` mode (`PRAGMA synchronous=FULL` for durability) so power loss does not drop unshipped events.

## 3. Frame Sampling & Queueing Rules

| Concern | Recorded File (`source_type = "file"`) | Live Stream (`source_type = "rtsp"`) |
|---|---|---|
| Pull model | Deterministic single-threaded read | Dedicated capture thread → bounded `queue.Queue(maxsize=2)` (configurable `1–4`) |
| Backpressure | **Never drop frames.** Every sampled frame is processed. | **Drop oldest frame** when queue is full; increment `frames_dropped`. Latency stays bounded. |
| Person-tracking cadence | Configurable `target_person_fps` (`5.0–10.0`, default `6.0`). Sample when `pts_ms - last_person_pts_ms >= 1000 / target_person_fps`. | Same `target_person_fps` (`5.0–10.0`, default `6.0`), gated by monotonic wall clock. |
| Shelf-check cadence | Configurable `shelf_check_interval_sec` (`30–60`, default `45`). Trigger when `pts_ms - last_shelf_pts_ms >= interval * 1000`. | Same `shelf_check_interval_sec` (`30–60`, default `45`), gated by monotonic clock. |
| Timestamp source | `source_clock_type = "video_pts"` (`clip_start_utc + timedelta(milliseconds=pts_ms)`). | `source_clock_type = "capture_wall"` (UTC time at frame capture). |
| Reconnection | N/A (clean EOF finalizes pending dwell sessions and flushes buffer). | Exponential backoff `1s, 2s, 4s, 8s, 16s, 30s` cap + ±20% jitter. Emit `camera_health` (`offline`) after `offline_grace_sec = 15s`. |

### Sampling Verification Note

Verify during Milestone 0 that `6.0 FPS` maintains stable ByteTrack associations for typical walking speeds (~1.2–1.5 m/s). If fast crossings skip past the entrance line or fragment tracks, measure `5`, `6`, `8`, and `10 FPS` side-by-side and record the exact trade-off (count error vs. CPU ms/frame).

> **M0 CPU Benchmark Finding (2026-12-29):** On the 12-core CPU-only Windows host (`CPUExecutionProvider`, `models/yolox_s.onnx` `640×640`), end-to-end throughput measured **`3.25 FPS`** (`132.39 ms` P50, **`878.68 ms` P95 tail**, `229.19 MB` RSS). When wiring the worker in M2/M7, benchmark ONNX Runtime `intra_op_num_threads` tuning and Apache-2.0 `yolox_tiny.onnx` / `yolox_nano.onnx` (`416×416`) alongside `yolox_s.onnx`.

## 4. Candidate Apache-2.0 Detector & Weight Verification

| Candidate | Source Family | Code Licence | Weight Licence | Typical CPU Profile | Role in ShelfSense |
|---|---|---|---|---|---|
| **`YOLOX-S`** | Megvii-BaseDetection/YOLOX | Apache-2.0 (verify repo) | Verify release `.pth`/`.onnx` | Balanced speed & accuracy | **Milestone 0 default candidate** |
| **`YOLOX-Nano`** | Megvii-BaseDetection/YOLOX | Apache-2.0 (verify repo) | Verify release `.pth`/`.onnx` | Fastest / smallest on weak CPU | Low-CPU fallback if `YOLOX-S` misses FPS budget |
| **`RT-DETR-R18` / `RT-DETRv2-R18`** | PaddleDetection / PekingU HuggingFace | Apache-2.0 (verify repo) | Verify model card | Heavier on CPU; strong in crowds/occlusion | Swap candidate if `YOLOX-S` misses crowded count target |
| `ultralytics` YOLOv8 / v11 / RT-DETR | Ultralytics | **AGPL-3.0** | **AGPL-3.0** | — | **Blocked** — do not install or bundle |

### Pre-Install & Pre-ONNX Verification Checklist

Every detector candidate must clear all steps before entering Milestone 0 benchmarks:

1. **Code licence check:** Read the upstream `LICENSE` file; confirm `Apache-2.0` / `MIT` / `BSD`.
2. **Weight licence check:** Read the exact release page / HuggingFace model card for the `.pth` or `.onnx` weight file; confirm commercial use is permitted.
3. **Training-data check:** Note dataset source (e.g., COCO-pretrained) and confirm no non-commercial restriction attaches to the distributed weights.
4. **Checksum & registration:** Record exact source URL, version tag, SHA-256 checksum, and attribution notes in `LICENSES.md`.
5. **ONNX export & parity check:** Export model to ONNX (`opset >= 17`, fixed input shape e.g. `640×640`), run numerical parity check against PyTorch/source output on 5 synthetic/non-identifiable images (IoU / score diff tolerance documented).
6. **Execution provider fallback:** Configure ONNX Runtime session with provider priority:
   ```python
   providers = (
       ["CUDAExecutionProvider", "CPUExecutionProvider"]
       if cuda_available
       else ["CPUExecutionProvider"]
   )
   ```
   Log the actual active provider (`session.get_providers()[0]`) in startup logs and `WorkerMetrics.execution_provider`.
7. **Mandatory before/after benchmark:** Measure PyTorch vs. ONNX Runtime on identical clip(s) and hardware: record `CPU model`, `RAM`, `GPU (if any)`, `resolution`, `target_person_fps`, `inference_ms_p50`, `inference_ms_p95`, `processing_fps`, `memory_rss_mb`, and `visitor_count_error_pct`.

## 5. Testing Pyramid & Evaluation Harness

Following a fast-bottom, high-confidence pyramid:

| Layer | What It Tests | Doubles / Dependencies | Location |
|---|---|---|---|
| **Unit tests** (fast, many) | `NormalizedBBox.floor_point`, line crossing, debounce, dwell stitching, Shelf v1 occlusion/homography guards, hysteresis counters, `PrivacyFilter` pixel modification, `EventBuffer` WAL retry/dedup | `FakeVideoSource`, `FakeDetector`, `FakeTracker`, `FakeShelfChecker` — **zero model weights loaded** | `vision/tests/unit/` |
| **Contract tests** | `EventEnvelope` JSON matches `specs/02-domain-and-schema.md`; protocol conformance (`isinstance(obj, Detector)`) | Pydantic schema validation | `vision/tests/contract/` |
| **Integration tests** | Worker loop → SQLite buffer → FastAPI test instance (simulated API outage, duplicate replay idempotency) | Synthetic frames + FastAPI `TestClient` / temp Postgres | `tests/integration/` |
| **Evaluation CLI (M0+)** | End-to-end accuracy & latency against hand-labelled consented clips | Real detector/tracker/shelf v1 on local gitignored video | `vision/src/vision/eval.py` |

### Milestone 0 CLI Evaluation Harness (`python -m vision.eval`)

```bash
python -m vision.eval \
  --clip /local-outside-git/clips/store_01.mp4 \
  --zones /local-outside-git/clips/store_01.zones.json \
  --references /local-outside-git/clips/store_01.refs.json \
  --ground-truth /local-outside-git/clips/store_01.gt.json \
  --detector yolox_s_onnx \
  --person-fps 6.0 \
  --shelf-interval-sec 45 \
  --out ./eval_report.json
```

#### Ground-Truth Manifest Schema (`ground_truth.json`)

```json
{
  "clip_id": "store_01_morning",
  "clip_start_utc": "2026-12-20T08:00:00Z",
  "duration_sec": 900,
  "scenario_tags": ["normal_lighting", "moderate_crowd"],
  "entrances": [
    { "t_sec": 12.4, "zone_name": "main_entrance", "direction": "inward" }
  ],
  "dwells": [
    { "zone_name": "beverage_aisle", "start_sec": 18.0, "end_sec": 39.5, "label": "engaged" }
  ],
  "shelf_events": [
    {
      "zone_name": "soda_shelf_top",
      "becomes_empty_sec": 180.0,
      "restocked_sec": 540.0,
      "occluded_windows": [[210.0, 228.0]]
    }
  ]
}
```

*(An equivalent flat CSV loader may also be accepted with columns `record_type,zone_name,start_sec,end_sec,direction,label`.)*

#### Scoring Formulas (Mapped to `specs/00-product-brief.md` §5 Targets)

- **Visitor count error (%):**
  $$\text{visitor\_count\_error\_pct} = \frac{|\text{pred\_inward} - \text{gt\_inward}|}{\max(\text{gt\_inward}, 1)} \times 100$$
  Target (goal): `< 10%`.
- **Empty-shelf event recall (%):**
  A ground-truth empty window `[becomes_empty_sec, restocked_sec]` counts as detected if at least one `shelf_empty` alert opens during `[becomes_empty_sec, restocked_sec]`.
  $$\text{empty\_shelf\_recall\_pct} = \frac{\text{detected\_gt\_events}}{\max(\text{total\_gt\_events}, 1)} \times 100$$
  Target (goal): `>= 90%`.
- **Alert precision (%):**
  A predicted `shelf_empty` alert counts as a true positive if its `opened_at` falls inside an unlabelled-free ground-truth empty window (with `±15s` annotation tolerance).
  $$\text{alert\_precision\_pct} = \frac{\text{tp\_alerts}}{\max(\text{total\_pred\_alerts}, 1)} \times 100$$
  Target (goal): `>= 80%`.
- **Empty-shelf alert latency (sec):**
  For each true-positive alert, `opened_sec - first_unoccluded_empty_sec`. Report **median and max** across events.
  Target (goal): `<= 300s` (5 minutes).
- **Dwell diagnostics:** Total stop count error (`>=3s`), engaged count error (`>=15s`), and total dwell seconds MAPE (reported for tuning `stitch_window_sec` and `stitch_radius_norm`).
- **Privacy guarantee in Git:** Raw MP4/MKV clips, extracted frames, and unblurred reference photos live strictly outside Git (enforced via `.gitignore`: `*.mp4`, `*.mkv`, `*.avi`, `local_clips/`, `*.db`). Only synthetic unit-test fixtures and anonymous metric JSON reports may be committed.
