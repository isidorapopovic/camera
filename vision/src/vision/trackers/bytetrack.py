from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import linear_sum_assignment

from vision.models import Detection, NormalizedBBox, Track


def _bbox_to_xyah(b: NormalizedBBox) -> NDArray[np.float64]:
    w = max(b.x2 - b.x1, 1e-6)
    h = max(b.y2 - b.y1, 1e-6)
    cx = (b.x1 + b.x2) * 0.5
    cy = (b.y1 + b.y2) * 0.5
    return np.array([cx, cy, w / h, h], dtype=np.float64)


def _xyah_to_bbox(xyah: NDArray[np.float64]) -> NormalizedBBox:
    cx, cy, a, h = float(xyah[0]), float(xyah[1]), max(float(xyah[2]), 1e-4), max(float(xyah[3]), 1e-4)
    w = a * h
    return NormalizedBBox(
        x1=float(np.clip(cx - w * 0.5, 0.0, 1.0)),
        y1=float(np.clip(cy - h * 0.5, 0.0, 1.0)),
        x2=float(np.clip(cx + w * 0.5, 0.0, 1.0)),
        y2=float(np.clip(cy + h * 0.5, 0.0, 1.0)),
    )


def _iou_matrix(tracks: Sequence[NormalizedBBox], dets: Sequence[NormalizedBBox]) -> NDArray[np.float64]:
    mat = np.zeros((len(tracks), len(dets)), dtype=np.float64)
    for i, a in enumerate(tracks):
        area_a = a.area()
        for j, b in enumerate(dets):
            xx1 = max(a.x1, b.x1)
            yy1 = max(a.y1, b.y1)
            xx2 = min(a.x2, b.x2)
            yy2 = min(a.y2, b.y2)
            inter = max(0.0, xx2 - xx1) * max(0.0, yy2 - yy1)
            union = area_a + b.area() - inter
            mat[i, j] = inter / union if union > 1e-9 else 0.0
    return mat


class _ConstantVelocityKalman:
    """8-state [cx, cy, a, h, vx, vy, va, vh] linear Kalman filter (MIT ByteTrack motion model)."""

    def __init__(self, xyah: NDArray[np.float64]) -> None:
        self._F = np.eye(8, dtype=np.float64)
        for i in range(4):
            self._F[i, i + 4] = 1.0
        self._H = np.eye(4, 8, dtype=np.float64)
        self._mean = np.zeros(8, dtype=np.float64)
        self._mean[:4] = xyah
        h = max(float(xyah[3]), 1e-3)
        std_pos = [0.05 * h, 0.05 * h, 1e-2, 0.05 * h]
        std_vel = [0.00625 * h, 0.00625 * h, 1e-5, 0.00625 * h]
        self._cov = np.diag(np.square(std_pos + std_vel))

    def predict(self) -> NDArray[np.float64]:
        h = max(float(self._mean[3]), 1e-3)
        std_pos = [0.05 * h, 0.05 * h, 1e-2, 0.05 * h]
        std_vel = [0.00625 * h, 0.00625 * h, 1e-5, 0.00625 * h]
        motion_cov = np.diag(np.square(std_pos + std_vel))
        self._mean = self._F @ self._mean
        self._cov = self._F @ self._cov @ self._F.T + motion_cov
        return self._mean[:4].copy()

    def update(self, xyah: NDArray[np.float64]) -> None:
        h = max(float(self._mean[3]), 1e-3)
        meas_cov = np.diag(np.square([0.05 * h, 0.05 * h, 1e-1, 0.05 * h]))
        proj_mean = self._H @ self._mean
        proj_cov = self._H @ self._cov @ self._H.T + meas_cov
        kalman_gain = self._cov @ self._H.T @ np.linalg.inv(proj_cov)
        innovation = xyah - proj_mean
        self._mean = self._mean + kalman_gain @ innovation
        self._cov = (np.eye(8) - kalman_gain @ self._H) @ self._cov

    @property
    def bbox_norm(self) -> NormalizedBBox:
        return _xyah_to_bbox(self._mean[:4])


@dataclass(slots=True)
class _STrack:
    track_id: int
    track_session_id: UUID
    kf: _ConstantVelocityKalman
    confidence: float
    age_frames: int = 1
    hits: int = 1
    lost_frames: int = 0
    state: str = "active"
    last_frame_index: int = 0
    history: list[int] = field(default_factory=list)


class ByteTrackAdapter:
    """In-repo MIT ByteTrack port: pure motion + 2-stage IoU association (zero ReID)."""

    def __init__(
        self,
        high_thresh: float = 0.5,
        low_thresh: float = 0.1,
        match_thresh: float = 0.25,
        max_lost_frames: int = 30,
    ) -> None:
        self.high_thresh = high_thresh
        self.low_thresh = low_thresh
        self.match_thresh = match_thresh
        self.max_lost_frames = max_lost_frames
        self._next_id: int = 1
        self._tracks: list[_STrack] = []

    def _assign(
        self,
        track_indices: list[int],
        det_list: Sequence[Detection],
        iou_thresh: float,
    ) -> tuple[list[tuple[int, int]], list[int], list[int]]:
        if not track_indices or not det_list:
            return [], list(track_indices), list(range(len(det_list)))
        track_boxes = [self._tracks[i].kf.bbox_norm for i in track_indices]
        det_boxes = [d.bbox_norm for d in det_list]
        iou = _iou_matrix(track_boxes, det_boxes)
        cost = 1.0 - iou
        rows, cols = linear_sum_assignment(cost)

        matches: list[tuple[int, int]] = []
        matched_t: set[int] = set()
        matched_d: set[int] = set()
        for r, c in zip(rows, cols):
            if iou[r, c] >= iou_thresh:
                matches.append((track_indices[int(r)], int(c)))
                matched_t.add(track_indices[int(r)])
                matched_d.add(int(c))

        unmatched_t = [i for i in track_indices if i not in matched_t]
        unmatched_d = [j for j in range(len(det_list)) if j not in matched_d]
        return matches, unmatched_t, unmatched_d

    def update(
        self,
        detections: Sequence[Detection],
        frame_ts_ms: int,
        frame_index: int,
    ) -> list[Track]:
        # 1. Predict forward for every existing track.
        for tr in self._tracks:
            tr.kf.predict()
            tr.age_frames += 1

        high_dets = [d for d in detections if d.confidence >= self.high_thresh]
        low_dets = [d for d in detections if self.low_thresh <= d.confidence < self.high_thresh]

        # 2. First association: all existing tracks vs. high-confidence detections.
        all_indices = list(range(len(self._tracks)))
        matches_1, unmatched_t, unmatched_high = self._assign(all_indices, high_dets, self.match_thresh)
        for ti, di in matches_1:
            tr = self._tracks[ti]
            det = high_dets[di]
            tr.kf.update(_bbox_to_xyah(det.bbox_norm))
            tr.confidence = det.confidence
            tr.hits += 1
            tr.lost_frames = 0
            tr.state = "active"
            tr.last_frame_index = frame_index

        # 3. Second association: remaining tracks vs. low-confidence detections.
        matches_2, still_unmatched_t, _ = self._assign(unmatched_t, low_dets, iou_thresh=0.4)
        for ti, di in matches_2:
            tr = self._tracks[ti]
            det = low_dets[di]
            tr.kf.update(_bbox_to_xyah(det.bbox_norm))
            tr.confidence = det.confidence
            tr.hits += 1
            tr.lost_frames = 0
            tr.state = "active"
            tr.last_frame_index = frame_index

        # 4. Mark unmatched tracks lost and prune stale tracks.
        for ti in still_unmatched_t:
            tr = self._tracks[ti]
            tr.state = "lost"
            tr.lost_frames += 1
        self._tracks = [tr for tr in self._tracks if tr.lost_frames <= self.max_lost_frames]

        # 5. Spawn new tracks strictly from unmatched high-confidence detections.
        for di in unmatched_high:
            det = high_dets[di]
            self._tracks.append(
                _STrack(
                    track_id=self._next_id,
                    track_session_id=uuid4(),
                    kf=_ConstantVelocityKalman(_bbox_to_xyah(det.bbox_norm)),
                    confidence=det.confidence,
                    last_frame_index=frame_index,
                )
            )
            self._next_id += 1

        # Emit active tracks only.
        output: list[Track] = []
        for tr in self._tracks:
            if tr.state != "active":
                continue
            bbox = tr.kf.bbox_norm
            output.append(
                Track(
                    track_id=tr.track_id,
                    track_session_id=tr.track_session_id,
                    bbox_norm=bbox,
                    floor_point=bbox.floor_point(),
                    confidence=tr.confidence,
                    state="active",
                    age_frames=tr.age_frames,
                    hits=tr.hits,
                )
            )
        return output

    def reset(self) -> None:
        self._tracks.clear()
        self._next_id = 1
