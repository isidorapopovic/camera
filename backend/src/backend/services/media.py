from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import struct
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Protocol
from urllib.parse import urlsplit
from uuid import UUID

import cv2
import numpy as np
from numpy.typing import NDArray

from backend.config import get_settings
from backend.services.detector_loader import PersonDetectorUnavailableError

_SAFE_FILENAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_EMBEDDED_CREDS_RE = re.compile(r"://[^/\s:@]+:[^/\s@]+@")
_ALLOWED_RTSP_SCHEMES = frozenset({"rtsp", "rtsps"})
_BLOCKED_HOSTNAMES = frozenset({"metadata.google.internal", "metadata.internal"})
_LOOPBACK_HOSTNAMES = frozenset({"localhost", "localhost.localdomain"})
_INTERNAL_SERVICE_HOSTNAMES = frozenset({"postgres", "backend", "frontend", "caddy"})
_WINDOWS_DRIVE_RE = re.compile(r"^[a-zA-Z]:")
ALLOWED_MEDIA_BUCKETS = frozenset({"snapshots", "references", "alerts"})
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_JPEG_SOF_MARKERS = frozenset({
    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
})


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int]:
    """Parse JPEG SOF header width/height without decoding pixels."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise ValueError("Invalid JPEG magic bytes")
    i = 2
    n = len(data)
    while i < n:
        if data[i] != 0xFF:
            i += 1
            continue
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7) or marker == 0x01:
            continue
        if marker == 0xDA:  # Start of Scan — no SOF seen
            break
        if i + 2 > n:
            break
        seg_len = struct.unpack(">H", data[i : i + 2])[0]
        if seg_len < 2 or i + seg_len > n:
            break
        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 7 or i + 7 > n:
                raise ValueError("Malformed JPEG SOF header")
            height, width = struct.unpack(">HH", data[i + 3 : i + 7])
            return width, height
        i += seg_len
    raise ValueError("JPEG header missing image dimensions")


def validate_image_bytes(
    raw: bytes,
    *,
    allowed_formats: set[str] | frozenset[str] = frozenset({"png", "jpeg"}),
    max_width: int = 4096,
    max_height: int = 4096,
    max_pixels: int = 16_000_000,
) -> tuple[str, int, int]:
    """Verify PNG/JPEG magic bytes and header dimensions BEFORE full OpenCV decode (anti image-bomb)."""
    if not raw:
        raise ValueError("Empty image payload")

    fmt: str
    width: int
    height: int
    if raw[:8] == _PNG_SIG:
        fmt = "png"
        if len(raw) < 24 or raw[12:16] != b"IHDR":
            raise ValueError("Malformed PNG header")
        width, height = struct.unpack(">II", raw[16:24])
    elif raw[:2] == b"\xff\xd8" and raw[-2:] == b"\xff\xd9":
        fmt = "jpeg"
        width, height = _parse_jpeg_dimensions(raw)
    else:
        raise ValueError("Unsupported or invalid image magic bytes; only PNG and JPEG are allowed")

    if fmt not in allowed_formats:
        raise ValueError(f"Disallowed image format: {fmt}")
    if width <= 0 or height <= 0:
        raise ValueError("Image dimensions must be positive")
    if width > max_width or height > max_height or (width * height) > max_pixels:
        raise ValueError(f"Image dimensions {width}x{height} exceed safety limit ({max_width}x{max_height}, {max_pixels} px)")
    return fmt, width, height


def _get_allowed_video_base_dir() -> Path:
    configured = Path(get_settings().allowed_video_dir)
    if configured.exists() or configured != Path("/app/local_clips"):
        return configured.resolve()
    repo_fallback = Path(__file__).resolve().parents[4] / "local_clips"
    return repo_fallback.resolve()


def resolve_allowed_video_path(source_ref: str) -> Path:
    """Resolve a camera file source_ref strictly inside ALLOWED_VIDEO_DIR (blocks LFI/traversal/symlinks)."""
    cleaned = source_ref.strip()
    if not cleaned or "\x00" in cleaned:
        raise PermissionError("Invalid video file path")
    if "://" in cleaned:
        raise PermissionError("URI schemes are not allowed for file cameras")
    if "\\" in cleaned:
        raise PermissionError("Backslash traversal is not allowed in file source_ref")

    base_dir = _get_allowed_video_base_dir()
    normalized = cleaned.replace("\\", "/")
    parts = [p for p in normalized.split("/") if p]
    if ".." in parts:
        raise PermissionError("Path traversal ('..') is forbidden in file source_ref")
    if any(p.startswith(".") for p in parts):
        raise PermissionError("Hidden files/dotfiles are forbidden in file source_ref")

    raw_path = Path(cleaned)
    if _WINDOWS_DRIVE_RE.match(cleaned) and not raw_path.resolve().is_relative_to(base_dir):
        raise PermissionError("Camera file path must reside strictly inside ALLOWED_VIDEO_DIR")
    if raw_path.is_absolute():
        candidate = raw_path.resolve()
    else:
        rel = cleaned
        if rel.startswith("local_clips/"):
            rel = rel[len("local_clips/") :]
        if not rel or rel.startswith("/"):
            raise PermissionError("Invalid relative video path")
        candidate = (base_dir / rel).resolve()

    if not candidate.is_relative_to(base_dir) or candidate == base_dir:
        raise PermissionError("Camera file path must reside strictly inside ALLOWED_VIDEO_DIR")
    return candidate


def validate_camera_source_ref(source_type: str, source_ref: str) -> str:
    """Enforce path jail for file cameras and strict RTSP/SSRF allowlist for rtsp cameras."""
    cleaned = source_ref.strip()
    if not cleaned:
        raise ValueError("source_ref must not be empty")
    if "\x00" in cleaned:
        raise ValueError("source_ref contains invalid null byte")
    if _EMBEDDED_CREDS_RE.search(cleaned):
        # Never echo the rejected URL back into validation errors/logs.
        raise ValueError("Plaintext credentials are forbidden in source_ref; use credentials_env_key instead.")

    if source_type == "file":
        try:
            resolve_allowed_video_path(cleaned)
        except PermissionError as exc:
            raise ValueError(str(exc)) from exc
        return cleaned

    if source_type == "rtsp":
        parsed = urlsplit(cleaned)
        scheme = parsed.scheme.lower()
        if scheme not in _ALLOWED_RTSP_SCHEMES:
            raise ValueError("RTSP camera source_ref must use rtsp:// or rtsps:// scheme")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("Plaintext credentials are forbidden in source_ref; use credentials_env_key instead.")
        host = (parsed.hostname or "").strip().lower()
        if not host:
            raise ValueError("RTSP camera source_ref must include a hostname")
        if host in _BLOCKED_HOSTNAMES:
            raise ValueError("Cloud metadata hosts are forbidden in RTSP source_ref")

        allow_local = get_settings().allow_local_rtsp_hosts
        if (host in _LOOPBACK_HOSTNAMES or host in _INTERNAL_SERVICE_HOSTNAMES) and not allow_local:
            raise ValueError("Loopback and internal service RTSP hosts are disabled unless ALLOW_LOCAL_RTSP_HOSTS=true")

        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None

        if ip is not None:
            if ip.is_link_local or ip.is_multicast:
                raise ValueError("Link-local and cloud metadata IPs are forbidden in RTSP source_ref")
            if (ip.is_loopback or ip.is_unspecified) and not allow_local:
                raise ValueError("Loopback/unspecified RTSP IPs are disabled unless ALLOW_LOCAL_RTSP_HOSTS=true")
        return cleaned

    raise ValueError(f"Unsupported camera source_type: {source_type}")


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
    for x in range(0, width, 60):
        cv2.line(img, (x, 0), (x, height), (214, 219, 224), 1)
    for y in range(0, height, 60):
        cv2.line(img, (0, y), (width, y), (214, 219, 224), 1)

    cv2.rectangle(img, (90, 120), (350, 290), (195, 206, 214), -1)
    cv2.rectangle(img, (90, 120), (350, 290), (96, 114, 128), 2)
    cv2.putText(img, "SHELF BAY A (DEMO)", (115, 212), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (40, 56, 68), 2)

    cv2.rectangle(img, (410, 120), (670, 290), (195, 206, 214), -1)
    cv2.rectangle(img, (410, 120), (670, 290), (96, 114, 128), 2)
    cv2.putText(img, "SHELF BAY B (DEMO)", (435, 212), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (40, 56, 68), 2)

    cv2.rectangle(img, (730, 120), (890, 290), (195, 206, 214), -1)
    cv2.rectangle(img, (730, 120), (890, 290), (96, 114, 128), 2)
    cv2.putText(img, "BAY C", (778, 212), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (40, 56, 68), 2)

    cv2.rectangle(img, (180, 420), (780, 495), (206, 227, 222), -1)
    cv2.rectangle(img, (180, 420), (780, 495), (14, 107, 94), 2)
    cv2.putText(img, "ENTRANCE CORRIDOR (SYNTHETIC)", (305, 464), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (14, 107, 94), 2)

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


def generate_synthetic_shelf_reference_frame(
    camera_name: str,
    reference_type: Literal["full", "empty"],
    width: int = 960,
    height: int = 540,
) -> NDArray[np.uint8]:
    """Visibly distinct watermarked demo shelf frame for full vs. empty reference captures."""
    img = generate_synthetic_demo_frame(f"{camera_name} [{reference_type.upper()} REF]", width=width, height=height)
    # Draw crisp corner markers to provide static background features for ORB alignment
    for x in range(20, width - 20, 80):
        cv2.rectangle(img, (x, 70), (x + 14, 84), (70, 86, 100), -1)
        cv2.rectangle(img, (x, height - 30), (x + 14, height - 16), (70, 86, 100), -1)
    if reference_type == "full":
        for bx in (110, 430):
            for col in range(5):
                x1 = bx + col * 42
                cv2.rectangle(img, (x1, 145), (x1 + 32, 265), (34, 139, 94), -1)
                cv2.rectangle(img, (x1, 145), (x1 + 32, 265), (18, 80, 54), 2)
    else:
        for bx in (110, 430):
            cv2.rectangle(img, (bx, 145), (bx + 210, 265), (235, 238, 240), -1)
            cv2.putText(img, "EMPTY SHELF", (bx + 42, 210), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (140, 40, 40), 2)
    return img


def save_blurred_media(
    *,
    media_root: str | Path,
    bucket: str,
    store_id: UUID,
    filename: str,
    image_bgr: NDArray[np.uint8],
    detector: object | None = None,
    is_synthetic_frame: bool = False,
    require_detector: bool = False,
) -> dict:
    """Detect persons, MANDATORILY blur before disk write, compute SHA-256, and save atomically.

    When require_detector=True (all non-demo frames), fails closed by raising
    PersonDetectorUnavailableError if the detector is missing or detection raises.
    """
    if bucket not in ALLOWED_MEDIA_BUCKETS:
        raise ValueError(f"Unsupported media bucket: {bucket}")
    if not _SAFE_FILENAME_RE.match(filename) or ".." in filename or "/" in filename or "\\" in filename:
        raise ValueError("Invalid media filename")

    if require_detector and (detector is None or not hasattr(detector, "detect")):
        raise PersonDetectorUnavailableError(
            "Person blur detector unavailable: configure valid ONNX weights via VISION_MODEL_PATH."
        )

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
        except Exception as exc:
            if require_detector:
                raise PersonDetectorUnavailableError(
                    f"Person blur detection failed ({type(exc).__name__}); refusing to write unverified frame."
                ) from exc
            person_boxes = []

    blurred = default_blur_persons(image_bgr, person_boxes)
    ok, encoded = cv2.imencode(".png", blurred)
    if not ok:
        raise RuntimeError("Failed to encode blurred PNG media")
    raw_png = encoded.tobytes()
    checksum = hashlib.sha256(raw_png).hexdigest()

    now = datetime.now(tz=timezone.utc)
    store_dir = Path(media_root) / bucket / str(store_id)
    store_dir.mkdir(parents=True, exist_ok=True)

    target = store_dir / filename
    tmp_path = store_dir / f".{filename}.tmp"
    tmp_path.write_bytes(raw_png)
    os.replace(tmp_path, target)

    return {
        "url": f"/api/v1/media/{bucket}/{filename}",
        "snapshot_url": f"/api/v1/media/{bucket}/{filename}",
        "file_path": str(target),
        "checksum_sha256": checksum,
        "width": int(blurred.shape[1]),
        "height": int(blurred.shape[0]),
        "blurred_person_count": len(person_boxes),
        "is_synthetic_frame": is_synthetic_frame,
        "captured_at_utc": now,
    }


def capture_and_save_blurred_snapshot(
    *,
    media_root: str | Path,
    store_id: UUID,
    camera_id: UUID,
    image_bgr: NDArray[np.uint8],
    detector: object | None = None,
    is_synthetic_frame: bool = False,
    require_detector: bool = False,
) -> dict:
    ts_slug = datetime.now(tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    filename = f"{camera_id}_{ts_slug}.png"
    return save_blurred_media(
        media_root=media_root,
        bucket="snapshots",
        store_id=store_id,
        filename=filename,
        image_bgr=image_bgr,
        detector=detector,
        is_synthetic_frame=is_synthetic_frame,
        require_detector=require_detector,
    )


def resolve_store_media_path(
    media_root: str | Path,
    bucket: str,
    store_id: UUID,
    filename: str,
) -> Path:
    """Resolve media file strictly inside the caller's store bucket (blocks traversal & cross-store reads)."""
    if bucket not in ALLOWED_MEDIA_BUCKETS:
        raise ValueError("Invalid media bucket")
    if not _SAFE_FILENAME_RE.match(filename) or ".." in filename or "/" in filename or "\\" in filename:
        raise ValueError("Invalid media filename")
    store_dir = (Path(media_root) / bucket / str(store_id)).resolve()
    candidate = (store_dir / filename).resolve()
    if not candidate.is_relative_to(store_dir) or not candidate.is_file():
        raise FileNotFoundError("Media file not found")
    return candidate


def resolve_store_snapshot_path(media_root: str | Path, store_id: UUID, filename: str) -> Path:
    return resolve_store_media_path(media_root, "snapshots", store_id, filename)


def read_video_first_frame(video_path: str | Path) -> NDArray[np.uint8]:
    p = resolve_allowed_video_path(str(video_path))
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
