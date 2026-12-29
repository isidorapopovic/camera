from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
from numpy.typing import NDArray

from vision.models import Detection, Frame, NormalizedBBox

_PERSON_CLASS_ID = 0


def letterbox_preprocess(
    image_bgr: NDArray[np.uint8],
    input_size: tuple[int, int] = (640, 640),
) -> tuple[NDArray[np.float32], float]:
    """Megvii YOLOX letterbox preprocessing: BGR [0..255] float32 padded with 114.0."""
    target_h, target_w = input_size
    padded = np.full((target_h, target_w, 3), 114, dtype=np.uint8)
    h, w = image_bgr.shape[:2]
    ratio = min(target_h / max(h, 1), target_w / max(w, 1))
    new_w = max(1, int(w * ratio))
    new_h = max(1, int(h * ratio))
    resized = cv2.resize(image_bgr, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    padded[:new_h, :new_w] = resized
    chw = padded.transpose((2, 0, 1)).astype(np.float32)
    return np.expand_dims(chw, axis=0), float(ratio)


def _build_grids_and_strides(
    input_size: tuple[int, int],
    strides: tuple[int, ...],
) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    grids: list[NDArray[np.float32]] = []
    expanded_strides: list[NDArray[np.float32]] = []
    in_h, in_w = input_size
    for stride in strides:
        hsize = in_h // stride
        wsize = in_w // stride
        yv, xv = np.meshgrid(np.arange(hsize), np.arange(wsize), indexing="ij")
        grid = np.stack((xv, yv), axis=2).reshape(1, -1, 2).astype(np.float32)
        grids.append(grid)
        expanded_strides.append(np.full((1, grid.shape[1], 1), stride, dtype=np.float32))
    return np.concatenate(grids, axis=1), np.concatenate(expanded_strides, axis=1)


def _nms_xyxy(
    boxes: NDArray[np.float32],
    scores: NDArray[np.float32],
    iou_threshold: float,
) -> list[int]:
    if len(boxes) == 0:
        return []
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[i] + areas[order[1:]] - inter
        iou = np.where(union > 1e-6, inter / union, 0.0)
        inds = np.where(iou <= iou_threshold)[0]
        order = order[inds + 1]
    return keep


def decode_yolox_outputs(
    raw_output: NDArray[np.float32],
    orig_w: int,
    orig_h: int,
    ratio: float,
    input_size: tuple[int, int] = (640, 640),
    conf_threshold: float = 0.35,
    nms_threshold: float = 0.45,
    p6: bool = False,
) -> list[Detection]:
    """Decode Megvii YOLOX ONNX output [1, 8400, 85] into normalized person detections."""
    strides = (8, 16, 32, 64) if p6 else (8, 16, 32)
    grids, expanded_strides = _build_grids_and_strides(input_size, strides)

    preds = raw_output.copy()
    preds[..., :2] = (preds[..., :2] + grids) * expanded_strides
    preds[..., 2:4] = np.exp(np.clip(preds[..., 2:4], -10.0, 10.0)) * expanded_strides

    det = preds[0]
    obj_scores = det[:, 4]
    cls_scores = det[:, 5:]
    cls_ids = cls_scores.argmax(axis=1)
    cls_conf = cls_scores[np.arange(len(det)), cls_ids]
    scores = obj_scores * cls_conf

    # Filter strictly to COCO class 0 ("person") above confidence threshold.
    mask = (cls_ids == _PERSON_CLASS_ID) & (scores >= conf_threshold)
    if not np.any(mask):
        return []

    filtered_boxes = det[mask, :4]
    filtered_scores = scores[mask]
    cx, cy, bw, bh = filtered_boxes[:, 0], filtered_boxes[:, 1], filtered_boxes[:, 2], filtered_boxes[:, 3]
    inv_ratio = 1.0 / max(ratio, 1e-6)
    xyxy = np.stack(
        (
            (cx - bw * 0.5) * inv_ratio,
            (cy - bh * 0.5) * inv_ratio,
            (cx + bw * 0.5) * inv_ratio,
            (cy + bh * 0.5) * inv_ratio,
        ),
        axis=1,
    ).astype(np.float32)

    keep = _nms_xyxy(xyxy, filtered_scores.astype(np.float32), nms_threshold)
    results: list[Detection] = []
    for idx in keep:
        x1 = float(np.clip(xyxy[idx, 0] / max(orig_w, 1), 0.0, 1.0))
        y1 = float(np.clip(xyxy[idx, 1] / max(orig_h, 1), 0.0, 1.0))
        x2 = float(np.clip(xyxy[idx, 2] / max(orig_w, 1), 0.0, 1.0))
        y2 = float(np.clip(xyxy[idx, 3] / max(orig_h, 1), 0.0, 1.0))
        if x2 <= x1 or y2 <= y1:
            continue
        results.append(
            Detection(
                bbox_norm=NormalizedBBox(x1=x1, y1=y1, x2=x2, y2=y2),
                confidence=float(filtered_scores[idx]),
                class_id=_PERSON_CLASS_ID,
                class_name="person",
            )
        )
    return results


class YoloxOnnxDetector:
    """Apache-2.0 Megvii YOLOX ONNX Runtime person detector (CUDA -> CPU fallback)."""

    def __init__(
        self,
        model_path: str | Path,
        conf_threshold: float = 0.35,
        nms_threshold: float = 0.45,
        input_size: tuple[int, int] | None = None,
        p6: bool = False,
        intra_op_num_threads: int | None = None,
        inter_op_num_threads: int = 1,
        model_name: str | None = None,
    ) -> None:
        self._model_path = Path(model_path)
        self._conf_threshold = conf_threshold
        self._nms_threshold = nms_threshold
        self._input_size = input_size
        self._p6 = p6
        self._intra_op_num_threads = intra_op_num_threads
        self._inter_op_num_threads = inter_op_num_threads
        self._model_name = model_name or self._model_path.stem
        self._session: ort.InferenceSession | None = None
        self._input_name: str = "images"
        self._execution_provider: str = "uninitialized"

    @property
    def name(self) -> str:
        return self._model_name

    @property
    def input_size(self) -> tuple[int, int]:
        return self._input_size or (640, 640)

    @property
    def intra_op_num_threads(self) -> int | None:
        return self._intra_op_num_threads

    @property
    def inter_op_num_threads(self) -> int:
        return self._inter_op_num_threads

    @property
    def license_id(self) -> str:
        return "Apache-2.0"

    @property
    def execution_provider(self) -> str:
        return self._execution_provider

    def warmup(self) -> None:
        if not self._model_path.exists():
            raise FileNotFoundError(f"ONNX model not found: {self._model_path}")
        available = set(ort.get_available_providers())
        providers = (
            ["CUDAExecutionProvider", "CPUExecutionProvider"]
            if "CUDAExecutionProvider" in available
            else ["CPUExecutionProvider"]
        )
        sess_opts = ort.SessionOptions()
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        sess_opts.inter_op_num_threads = self._inter_op_num_threads
        if self._intra_op_num_threads is not None and self._intra_op_num_threads > 0:
            sess_opts.intra_op_num_threads = self._intra_op_num_threads

        sess = ort.InferenceSession(str(self._model_path), sess_options=sess_opts, providers=providers)
        self._session = sess
        inp = sess.get_inputs()[0]
        self._input_name = inp.name
        if self._input_size is None:
            shape = inp.shape
            if len(shape) == 4 and isinstance(shape[2], int) and isinstance(shape[3], int):
                self._input_size = (shape[2], shape[3])
            else:
                self._input_size = (640, 640)
        active = sess.get_providers()
        self._execution_provider = active[0] if active else "CPUExecutionProvider"

        # Single warmup pass stabilizes first-frame latency measurements.
        dummy = np.full((1, 3, self._input_size[0], self._input_size[1]), 114.0, dtype=np.float32)
        sess.run(None, {self._input_name: dummy})

    def detect(self, frame: Frame) -> list[Detection]:
        if self._session is None:
            self.warmup()
        assert self._session is not None
        assert self._input_size is not None
        blob, ratio = letterbox_preprocess(frame.image_bgr, self._input_size)
        raw = self._session.run(None, {self._input_name: blob})[0]
        return decode_yolox_outputs(
            raw,
            orig_w=frame.width,
            orig_h=frame.height,
            ratio=ratio,
            input_size=self._input_size,
            conf_threshold=self._conf_threshold,
            nms_threshold=self._nms_threshold,
            p6=self._p6,
        )

    def close(self) -> None:
        self._session = None
