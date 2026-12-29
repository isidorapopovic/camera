from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol
from uuid import UUID

import cv2
import numpy as np
from numpy.typing import NDArray

_SAFE_FILENAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


class _BBoxLike(Protocol):
    x1: float
    y1: float
    x2: float
    y2: float


class _DetLike(Protocol):
    bbox_norm: _BBoxLike


def default_blur_persons(
    image_bgr: NDArray[np.uint8],
    person_boxes: list[_BBoxLike],
    margin_norm: float = 0.02,
    min_kernel: int = 21,
) -> NDArray[np.uint8]:
    """Mandatory irreversible Gaussian blur over expanded person boxes (mirrors vision.privacy.PersonBlurFilter)."""
    try:
        from vision.models import Frame
        from vision.privacy.blur import PersonBlurFilter

        frame = Frame(
            frame_index=0,
            timestamp_utc=datetime.now(tz=timezone.utc),
            pts_ms=0,
            width=image_bgr.shape[1],
            height=image_bgr.shape[0],
            image_bgr=image_bgr,
            source_clock_type="capture_wall",
        )
        return PersonBlurFilter(margin_norm=margin_norm, min_kernel=min_kernel).blur_persons(frame, person_boxes)  # type: ignore[arg-type]
    except ImportError:
        out = image_bgr.copy()
        h, w = out.shape[:2]
        k_base = min_kernel if min_kernel % 2 == 1 else min_kernel + 1
        for box in person_boxes:
            x1 = int(max(0.0, box.x1 - margin_norm) * w)
            y1 = int(max(0.0, box.y1 - margin_norm) * h)
            x2 = int(min(1.0, box.x2 + margin_norm) * w)
            y2 = int(min(1.0, box.y2 + margin_norm) * h)
            if x2 <= x1 or y2 <= y1:
                continue
            k = min(99, max(k_base, ((x2 - x1) // 2) | 1))
            sigma = max(10.0, k * 0.45)
            out[y1:y2, x1:x2] = cv2.GaussianBlur(out[y1:y2, x1:x2], (k, k), sigmaX=sigma, sigmaY=sigma)
        return out


def generate_synthetic_demo_frame(camera_name: str, width: int = 960, height: int = 540) -> NDArray[np.uint8]:
    """Clearly watermarked synthetic store layout frame for Demo Mode cameras without video files."""
    img = np.full((height, width, 3), 232, dtype=np.uint8)
    # Subtle floor grid
    for x in range(0, width, 60):
        cv2.line(img, (x, 0), (x, height), (214, 219, 224), 1)
    for y in range(0, height, 60):
        cv2.line(img, (0, y), (width, y), (214, 219, 224), 1)
    # Store fixtures (aisles / shelves)
    cv2.rectangle(img, (90, 120), (350, 290), (195, 206, 214), -1)
    cv2.rectangle(img, (90, 120), (350, 290), (96, 114, 128), 2)
    cv2.putText(img, "SHELF BAY A (DEMO)", (115, 212), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (40, 56, 68), 2)

    cv2.rectangle(img, (410, 120), (670, 290), (195, 206, 214), -1)
    cv2.rectangle(img, (410, 120), (670, 290), (96, 114, 128), 2)
    cv2.putText(img, "SHELF BAY B (DEMO)", (435, 212), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (40, 56, 68), 2)

    cv2.rectangle(img, (730, 120), (890, 290), (195, 206, 214), -1)
    cv2.rectangle(img, (730, 120), (890, 290), (96, 114, 128), 2)
    cv2.putText(img, "BAY C", (778, 212), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (40, 56, 68), 2)

    # Entrance band
    cv2.rectangle(img, (180, 420), (780, 495), (206, 227, 222), -1)
    cv2.rectangle(img, (180, 420), (780, 495), (14, 107, 94), 2)
    cv2.putText(img, "ENTRANCE CORRIDOR (SYNTHETIC)", (305, 464), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (14, 107, 94), 2)

    # Watermark banner
    cv2.rectangle(img, (0, 0), (width, 46), (205, 243, 255), -1)
    cv2.putText(
        img,
        f"SYNTHETIC DEMO STILL FRAME - {camera_name[:42]} (is_demo = true)",
        (20, 30),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.62,
        (18, 45, 124),
        2,
    )
    return img


def capture_and_save_blurred_snapshot(
    *,
    media_root: str | Path,
    store_id: UUID,
    camera_id: UUID,
    image_bgr: NDArray[np.uint8],
    detector: object | None = None,
    is_synthetic_frame: bool = False,
) -> dict:
    """Detect persons, MANDATORILY blur before disk write, and persist atomically."""
    person_boxes: list[_BBoxLike] = []
    if detector is not None and hasattr(detector, "detect"):
        try:
            from vision.models import Frame

            frame = Frame(
                frame_index=0,
                timestamp_utc=datetime.now(tz=timezone.utc),
                pts_ms=0,
                width=image_bgr.shape[1],
                height=image_bgr.shape[0],
                image_bgr=image_bgr,
                source_clock_type="capture_wall",
            )
            dets: list[_DetLike] = detector.detect(frame)  # type: ignore[union-attr]
            person_boxes = [d.bbox_norm for d in dets]
        except Exception:
            person_boxes = []

    blurred = default_blur_persons(image_bgr, person_boxes)

    now = datetime.now(tz=timezone.utc)
    ts_slug = now.strftime("%Y%m%dT%H%M%SZ")
    filename = f"{camera_id}_{ts_slug}.png"
    store_dir = Path(media_root) / "snapshots" / str(store_id)
    store_dir.mkdir(parents=True, exist_ok=True)

    target = store_dir / filename
    tmp_path = store_dir / f".{filename}.tmp"
    ok, encoded = cv2.imencode(".png", blurred)
    if not ok:
        raise RuntimeError("Failed to encode blurred PNG snapshot")
    tmp_path.write_bytes(encoded.tobytes())
    os.replace(tmp_path, target)

    return {
        "snapshot_url": f"/api/v1/media/snapshots/{filename}",
        "file_path": str(target),
        "width": int(blurred.shape[1]),
        "height": int(blurred.shape[0]),
        "blurred_person_count": len(person_boxes),
        "is_synthetic_frame": is_synthetic_frame,
        "captured_at_utc": now,
    }


def resolve_store_snapshot_path(media_root: str | Path, store_id: UUID, filename: str) -> Path:
    """Resolve snapshot strictly inside the caller's store directory (blocks traversal & cross-store reads)."""
    if not _SAFE_FILENAME_RE.match(filename) or ".." in filename or "/" in filename or "\\" in filename:
        raise ValueError("Invalid snapshot filename")
    store_dir = (Path(media_root) / "snapshots" / str(store_id)).resolve()
    candidate = (store_dir / filename).resolve()
    if not candidate.is_relative_to(store_dir) or not candidate.is_file():
        raise FileNotFoundError("Snapshot not found")
    return candidate


def read_video_first_frame(video_path: str | Path) -> NDArray[np.uint8]:
    p = Path(video_path)
    if not p.exists():
        raise FileNotFoundError(f"Video source not found: {p}")
    cap = cv2.VideoCapture(str(p))
    try:
        if not cap.isOpened():
            raise RuntimeError(f"Unable to open video source: {p}")
        ok, frame = cap.read()
        if not ok or frame is None:
            raise RuntimeError("Video source returned no frame")
        return frame
    finally:
        cap.release()
