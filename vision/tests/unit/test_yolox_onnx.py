from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from vision.detectors.yolox_onnx import YoloxOnnxDetector, decode_yolox_outputs, letterbox_preprocess
from vision.models import Frame

MODEL_PATH = Path(__file__).resolve().parents[3] / "models" / "yolox_s.onnx"
TINY_MODEL_PATH = Path(__file__).resolve().parents[3] / "models" / "yolox_tiny.onnx"


def test_letterbox_preprocess_shapes_and_ratio() -> None:
    img = np.zeros((360, 640, 3), dtype=np.uint8)
    blob, ratio = letterbox_preprocess(img, input_size=(640, 640))
    assert blob.shape == (1, 3, 640, 640)
    assert blob.dtype == np.float32
    assert ratio == pytest.approx(1.0)


def test_decode_yolox_filters_person_only_and_normalizes_boxes() -> None:
    # Build synthetic raw output matching YOLOX 640x640 (8400 anchors, 85 cols: cx,cy,w,h,obj,80 classes)
    outputs = np.zeros((1, 8400, 85), dtype=np.float32)
    # Put one high-score PERSON (class 0) near anchor (grid_x=20, grid_y=20, stride=8 -> center 160,160)
    idx_person = 20 * 80 + 20
    outputs[0, idx_person, 0:4] = [0.0, 0.0, np.log(80.0 / 8.0), np.log(160.0 / 8.0)]
    outputs[0, idx_person, 4] = 0.95  # obj
    outputs[0, idx_person, 5] = 0.90  # class 0 (person)
    # Put one high-score NON-PERSON (class 2 car) elsewhere
    idx_car = 10 * 80 + 10
    outputs[0, idx_car, 0:4] = [0.0, 0.0, np.log(100.0 / 8.0), np.log(100.0 / 8.0)]
    outputs[0, idx_car, 4] = 0.95
    outputs[0, idx_car, 7] = 0.95  # class 2 (car)

    dets = decode_yolox_outputs(
        outputs,
        orig_w=640,
        orig_h=640,
        ratio=1.0,
        input_size=(640, 640),
        conf_threshold=0.35,
        nms_threshold=0.45,
        p6=False,
    )
    assert len(dets) == 1
    assert dets[0].class_name == "person"
    assert dets[0].class_id == 0
    assert 0.0 <= dets[0].bbox_norm.x1 < dets[0].bbox_norm.x2 <= 1.0
    assert 0.0 <= dets[0].bbox_norm.y1 < dets[0].bbox_norm.y2 <= 1.0


@pytest.mark.skipif(not MODEL_PATH.exists(), reason="models/yolox_s.onnx not downloaded")
def test_yolox_onnx_cpu_smoke_loads_and_runs() -> None:
    detector = YoloxOnnxDetector(model_path=MODEL_PATH, conf_threshold=0.35, nms_threshold=0.45)
    detector.warmup()
    assert detector.license_id == "Apache-2.0"
    assert detector.execution_provider in {"CPUExecutionProvider", "CUDAExecutionProvider"}
    frame = Frame(
        frame_index=0,
        timestamp_utc=datetime.now(tz=timezone.utc),
        pts_ms=0,
        width=640,
        height=480,
        image_bgr=np.full((480, 640, 3), 128, dtype=np.uint8),
        source_clock_type="video_pts",
    )
    dets = detector.detect(frame)
    assert isinstance(dets, list)
    detector.close()


def test_decode_yolox_416_input_size() -> None:
    # 416x416 across strides [8,16,32]: 52^2 + 26^2 + 13^2 = 2704 + 676 + 169 = 3549
    outputs = np.zeros((1, 3549, 85), dtype=np.float32)
    idx_person = 10 * 52 + 10
    outputs[0, idx_person, 0:4] = [0.0, 0.0, np.log(60.0 / 8.0), np.log(120.0 / 8.0)]
    outputs[0, idx_person, 4] = 0.92
    outputs[0, idx_person, 5] = 0.88

    dets = decode_yolox_outputs(
        outputs,
        orig_w=640,
        orig_h=360,
        ratio=416.0 / 640.0,
        input_size=(416, 416),
        conf_threshold=0.35,
        nms_threshold=0.45,
        p6=False,
    )
    assert len(dets) == 1
    assert dets[0].class_name == "person"


@pytest.mark.skipif(not TINY_MODEL_PATH.exists(), reason="models/yolox_tiny.onnx not downloaded")
def test_yolox_onnx_session_options_threads_and_auto_input_size() -> None:
    detector = YoloxOnnxDetector(
        model_path=TINY_MODEL_PATH,
        input_size=None,
        intra_op_num_threads=4,
        inter_op_num_threads=1,
    )
    detector.warmup()
    assert detector.input_size == (416, 416)
    assert detector.intra_op_num_threads == 4
    assert detector.inter_op_num_threads == 1
    frame = Frame(
        frame_index=0,
        timestamp_utc=datetime.now(tz=timezone.utc),
        pts_ms=0,
        width=640,
        height=360,
        image_bgr=np.full((360, 640, 3), 120, dtype=np.uint8),
        source_clock_type="video_pts",
    )
    assert isinstance(detector.detect(frame), list)
    detector.close()
