from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from vision import eval as eval_mod
from vision.clip_prep import main as clip_prep_main
from vision.models import Detection, Frame, NormalizedBBox
from vision.worker import _resolve_source_path


def _make_checkerboard_mp4(
    path: Path,
    *,
    width: int = 320,
    height: int = 240,
    fps: float = 10.0,
    num_frames: int = 20,
) -> np.ndarray:
    base = np.full((height, width, 3), 200, dtype=np.uint8)
    x1, y1 = int(width * 0.25), int(height * 0.25)
    x2, y2 = int(width * 0.75), int(height * 0.75)
    for y in range(y1, y2, 8):
        for x in range(x1, x2, 8):
            color = (0, 0, 0) if (((x - x1) // 8) + ((y - y1) // 8)) % 2 == 0 else (255, 255, 255)
            base[y : y + 8, x : x + 8] = color

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, fps, (width, height))
    assert writer.isOpened()
    for _ in range(num_frames):
        writer.write(base)
    writer.release()
    return base


class _StubCenterPersonDetector:
    name = "stub_person_detector"
    license_id = "MIT-test"
    execution_provider = "CPUExecutionProvider"

    def warmup(self) -> None:
        return None

    def detect(self, _frame: Frame) -> list[Detection]:
        return [
            Detection(
                bbox_norm=NormalizedBBox(x1=0.25, y1=0.25, x2=0.75, y2=0.75),
                confidence=0.96,
                class_id=0,
                class_name="person",
            )
        ]

    def close(self) -> None:
        return None


def test_clip_prep_metadata_blurred_grid_jpg_and_starter_jsons(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clip = tmp_path / "stock_market.mp4"
    raw = _make_checkerboard_mp4(clip, width=320, height=240, fps=10.0, num_frames=20)
    out_dir = tmp_path / "out"

    rc = clip_prep_main(
        ["--clip", str(clip), "--out-dir", str(out_dir)],
        detector_factory=lambda _model_path, _threads: _StubCenterPersonDetector(),
    )
    assert rc == 0

    stdout = capsys.readouterr().out
    assert "320x240" in stdout
    assert "10.00" in stdout
    assert "20" in stdout
    assert "2.00" in stdout

    grid_jpg = out_dir / "stock_market.grid_blurred.jpg"
    ref_png = out_dir / "stock_market.ref_full_blurred.png"
    zones_json = out_dir / "stock_market.zones.json"
    refs_json = out_dir / "stock_market.refs.json"
    gt_json = out_dir / "stock_market.gt.json"
    for p in (grid_jpg, ref_png, zones_json, refs_json, gt_json):
        assert p.is_file(), f"Missing expected output: {p}"

    # Verify person interior is blurred before disk write on BOTH grid JPG and reference PNG
    inner_raw = raw[80:160, 100:220].astype(np.float32)
    saved_jpg = cv2.imread(str(grid_jpg))
    saved_ref = cv2.imread(str(ref_png))
    assert saved_jpg is not None and saved_ref is not None
    assert saved_jpg[80:160, 100:220].astype(np.float32).std() < inner_raw.std() * 0.5
    assert saved_ref[80:160, 100:220].astype(np.float32).std() < inner_raw.std() * 0.5

    # Verify starter zones stay away from center [0.35..0.65] watermark band
    _cam_id, zones = eval_mod._load_zones(zones_json)
    assert {z.zone_type for z in zones} == {"entrance_line", "aisle", "shelf"}
    for z in zones:
        if z.zone_type in ("aisle", "shelf"):
            xs = [p.x for p in z.polygon_norm]
            ys = [p.y for p in z.polygon_norm]
            assert not (max(xs) > 0.35 and min(xs) < 0.65 and max(ys) > 0.35 and min(ys) < 0.65), (
                f"Zone {z.name} overlaps center watermark band"
            )

    # Verify all 3 JSON skeletons load cleanly through vision.eval
    refs = eval_mod._load_references(refs_json, zones)
    assert len(refs) == 1
    gt = json.loads(gt_json.read_text(encoding="utf-8"))
    report = eval_mod.run_evaluation(
        clip_path=clip,
        zones=zones,
        references=refs,
        gt=gt,
        detector_kind="fake",
        model_path=None,
        person_fps=6.0,
        shelf_interval_sec=45.0,
        is_synthetic_run=True,
    )
    assert "metrics" in report


def test_clip_prep_frame_sec_seeks_to_requested_timestamp(tmp_path: Path) -> None:
    clip = tmp_path / "seek_test.mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(clip), fourcc, 10.0, (160, 120))
    assert writer.isOpened()
    for i in range(20):
        val = 20 if i < 10 else 220
        writer.write(np.full((120, 160, 3), val, dtype=np.uint8))
    writer.release()

    class _NoPersonDet:
        name = "none"
        license_id = "MIT-test"
        execution_provider = "CPUExecutionProvider"

        def warmup(self) -> None:
            return None

        def detect(self, _frame: Frame) -> list[Detection]:
            return []

        def close(self) -> None:
            return None

    out_dir = tmp_path / "seek_out"
    rc = clip_prep_main(
        ["--clip", str(clip), "--frame-sec", "1.0", "--out-dir", str(out_dir)],
        detector_factory=lambda _model_path, _threads: _NoPersonDet(),
    )
    assert rc == 0
    ref_img = cv2.imread(str(out_dir / "seek_test.ref_full_blurred.png"))
    assert ref_img is not None
    assert float(ref_img.mean()) > 180.0


def test_clip_prep_fails_closed_when_model_missing(tmp_path: Path) -> None:
    clip = tmp_path / "missing_model_clip.mp4"
    _make_checkerboard_mp4(clip)
    out_dir = tmp_path / "fail_out"
    missing = tmp_path / "does_not_exist.onnx"

    with pytest.raises(SystemExit) as exc:
        clip_prep_main(["--clip", str(clip), "--out-dir", str(out_dir), "--model-path", str(missing)])
    assert exc.value.code != 0
    assert list(out_dir.glob("*.jpg")) == []
    assert list(out_dir.glob("*.png")) == []


def test_eval_writes_markdown_scorecard(tmp_path: Path) -> None:
    clip = tmp_path / "eval_score.mp4"
    _make_checkerboard_mp4(clip, num_frames=10)
    zones = tmp_path / "z.json"
    gt = tmp_path / "gt.json"
    json_out = tmp_path / "rep.json"
    md_out = tmp_path / "scorecard.md"
    zones.write_text(json.dumps({"camera_id": "00000000-0000-0000-0000-000000000001", "zones": []}), encoding="utf-8")
    gt.write_text(
        json.dumps({"clip_id": "eval_score", "clip_start_utc": "2026-12-29T08:00:00Z", "entrances": [], "dwells": [], "shelf_events": []}),
        encoding="utf-8",
    )
    rc = eval_mod.main(
        [
            "--clip",
            str(clip),
            "--zones",
            str(zones),
            "--ground-truth",
            str(gt),
            "--detector",
            "fake",
            "--out",
            str(json_out),
            "--md-out",
            str(md_out),
        ]
    )
    assert rc == 0
    text = md_out.read_text(encoding="utf-8")
    assert "< 10%" in text
    assert ">= 90%" in text
    assert ">= 80%" in text
    assert "UNMEASURED" in text


def test_worker_resolves_docker_local_clips_path_and_override(tmp_path: Path) -> None:
    clips_dir = tmp_path / "local_clips"
    clips_dir.mkdir()
    mapped_clip = clips_dir / "aisle.mp4"
    mapped_clip.write_bytes(b"fake")
    override_clip = tmp_path / "override.mp4"
    override_clip.write_bytes(b"override")

    assert _resolve_source_path("/app/local_clips/aisle.mp4", local_clips_root=clips_dir) == mapped_clip
    assert _resolve_source_path("/app/local_clips/aisle.mp4", clip_override=override_clip, local_clips_root=clips_dir) == override_clip
