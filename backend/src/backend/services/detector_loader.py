from __future__ import annotations

import logging
import threading
from pathlib import Path

from backend.config import get_settings

logger = logging.getLogger(__name__)


class PersonDetectorUnavailableError(RuntimeError):
    """Raised when mandatory non-demo person detection cannot load or execute."""


_lock = threading.Lock()
_cached_detector: object | None = None
_cached_key: tuple[str, int] | None = None


def resolve_vision_model_path(configured_path: str | None = None) -> Path | None:
    """Resolve ONNX model path. Explicit VISION_MODEL_PATH never falls back silently."""
    raw = (configured_path or "").strip()
    if raw:
        candidate = Path(raw)
        return candidate if candidate.is_file() else None

    repo_root = Path(__file__).resolve().parents[4]
    for candidate in (
        Path("/app/models/yolox_tiny.onnx"),
        Path("/app/models/yolox_s.onnx"),
        repo_root / "models" / "yolox_tiny.onnx",
        repo_root / "models" / "yolox_s.onnx",
    ):
        if candidate.is_file():
            return candidate
    return None


def get_lazy_person_detector() -> object | None:
    """Lazily load and cache a thread-safe YoloxOnnxDetector singleton, or return None on failure."""
    global _cached_detector, _cached_key
    settings = get_settings()
    threads = max(1, int(settings.vision_intra_op_threads))
    cache_key = (settings.vision_model_path.strip(), threads)

    with _lock:
        if _cached_detector is not None and _cached_key == cache_key:
            return _cached_detector

        model_path = resolve_vision_model_path(settings.vision_model_path)
        if model_path is None:
            logger.warning(
                "Person detector unavailable: no ONNX weights found (VISION_MODEL_PATH=%r)",
                settings.vision_model_path,
            )
            _cached_detector = None
            _cached_key = cache_key
            return None

        try:
            from vision.detectors.yolox_onnx import YoloxOnnxDetector

            detector = YoloxOnnxDetector(
                model_path=model_path,
                input_size=None,
                intra_op_num_threads=threads,
                inter_op_num_threads=1,
            )
            detector.warmup()
            _cached_detector = detector
            _cached_key = cache_key
            logger.info(
                "Loaded lazy ONNX person detector model=%s provider=%s threads=%d",
                model_path.name,
                detector.execution_provider,
                threads,
            )
            return detector
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to load ONNX person detector from %s: %s", model_path, exc)
            _cached_detector = None
            _cached_key = cache_key
            return None


def reset_detector_cache() -> None:
    """Release and clear the cached detector singleton (used in tests and config reloads)."""
    global _cached_detector, _cached_key
    with _lock:
        det = _cached_detector
        _cached_detector = None
        _cached_key = None
    if det is not None and hasattr(det, "close"):
        try:
            det.close()  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass
