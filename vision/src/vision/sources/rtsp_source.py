from __future__ import annotations

import logging
import os
import queue
import random
import re
import threading
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import cv2

from vision.models import Frame, SourceType, VideoSourceStats

logger = logging.getLogger(__name__)

_URL_CREDS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)([^/\s:@]+):([^/\s@]+)@")


def scrub_url_credentials(text: str, extra_secrets: Sequence[str] = ()) -> str:
    """Mask any URL user:password credentials and optional secret substrings."""
    redacted = _URL_CREDS_RE.sub(r"\1***:***@", text)
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


def inject_rtsp_credentials(url_template: str, credentials_env_key: str | None) -> str:
    """Inject RTSP credentials strictly from an environment variable; reject plaintext URLs."""
    parsed = urlsplit(url_template)
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(
            "RTSP stream URL template must not contain plaintext credentials; use credentials_env_key."
        )
    if not credentials_env_key:
        return url_template

    raw_secret = os.environ.get(credentials_env_key, "").strip()
    if not raw_secret:
        raise RuntimeError(f"Missing required RTSP credentials env var: {credentials_env_key}")

    # Support either full URI override or user:pass injection into template netloc.
    if "://" in raw_secret:
        return raw_secret

    if ":" not in raw_secret:
        raise RuntimeError(
            f"RTSP credentials env var {credentials_env_key} must be 'user:pass' or a full RTSP URI"
        )
    netloc = f"{raw_secret}@{parsed.netloc}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def compute_backoff_delay(
    attempt: int,
    *,
    min_backoff_sec: float = 1.0,
    max_backoff_sec: float = 30.0,
    jitter_ratio: float = 0.2,
    rng: random.Random | None = None,
) -> float:
    """Exponential reconnect delay capped at max_backoff_sec with +/- jitter_ratio jitter."""
    exp = min(max_backoff_sec, min_backoff_sec * (2 ** max(attempt, 0)))
    if jitter_ratio <= 0.0:
        return float(exp)
    chooser = rng or random
    factor = 1.0 + chooser.uniform(-jitter_ratio, jitter_ratio)
    return float(max(0.0, exp * factor))


def _default_capture_factory(url: str) -> Any:
    return cv2.VideoCapture(url)


class RtspVideoSource:
    """Live RTSP video source with drop-oldest Queue(maxsize=2), backoff reconnect & credential scrubbing."""

    def __init__(
        self,
        url_template: str,
        credentials_env_key: str | None = None,
        *,
        max_queue_size: int = 2,
        target_person_fps: float = 6.0,
        offline_grace_sec: float = 15.0,
        min_backoff_sec: float = 1.0,
        max_backoff_sec: float = 30.0,
        jitter_ratio: float = 0.2,
        read_timeout_sec: float = 0.1,
        capture_factory: Callable[[str], Any] | None = None,
        clock_fn: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._url_template = url_template
        self._credentials_env_key = credentials_env_key
        self._max_queue_size = max(1, int(max_queue_size))
        self._sample_interval_sec = 1.0 / max(target_person_fps, 0.1)
        self._offline_grace_sec = float(offline_grace_sec)
        self._min_backoff_sec = float(min_backoff_sec)
        self._max_backoff_sec = float(max_backoff_sec)
        self._jitter_ratio = float(jitter_ratio)
        self._read_timeout_sec = float(read_timeout_sec)
        self._capture_factory = capture_factory or _default_capture_factory
        self._clock = clock_fn or time.monotonic
        self._sleep = sleep_fn or time.sleep
        self._rng = rng or random.Random()

        self._queue: queue.Queue[Frame] = queue.Queue(maxsize=self._max_queue_size)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._connected = False
        self._native_fps = 0.0
        self._frames_read = 0
        self._frames_dropped = 0
        self._reconnect_attempts = 0
        self._last_frame_mono: float | None = None
        self._disconnected_since_mono: float | None = None
        self._last_error: str | None = None
        self._secrets_to_scrub: list[str] = []

    @property
    def source_type(self) -> SourceType:
        return "rtsp"

    @property
    def native_fps(self) -> float:
        return self._native_fps

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def is_offline(self) -> bool:
        with self._lock:
            if self._connected:
                return False
            if self._disconnected_since_mono is None:
                return False
            return (self._clock() - self._disconnected_since_mono) >= self._offline_grace_sec

    @property
    def last_error(self) -> str | None:
        with self._lock:
            return self._last_error

    def _scrub(self, message: str) -> str:
        return scrub_url_credentials(message, self._secrets_to_scrub)

    def _enqueue_drop_oldest(self, frame: Frame) -> None:
        """Non-blocking push that drops the oldest queued frame when congested."""
        while True:
            try:
                self._queue.put_nowait(frame)
                return
            except queue.Full:
                try:
                    self._queue.get_nowait()
                    with self._lock:
                        self._frames_dropped += 1
                except queue.Empty:
                    continue

    def _mark_disconnected(self, error_text: str | None = None) -> None:
        now = self._clock()
        with self._lock:
            self._connected = False
            if self._disconnected_since_mono is None:
                self._disconnected_since_mono = now
            if error_text is not None:
                self._last_error = self._scrub(error_text)

    def _capture_loop(self, stream_url: str) -> None:
        attempt = 0
        raw_index = 0
        last_sample_mono = 0.0
        while not self._stop_event.is_set():
            cap = None
            try:
                cap = self._capture_factory(stream_url)
                if cap is None or not cap.isOpened():
                    raise RuntimeError(f"Failed to open RTSP stream: {stream_url}")
                fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
                with self._lock:
                    self._connected = True
                    self._disconnected_since_mono = None
                    self._native_fps = fps if fps > 0.0 else 15.0
                attempt = 0

                while not self._stop_event.is_set():
                    ok, image_bgr = cap.read()
                    if not ok or image_bgr is None:
                        raise RuntimeError(f"RTSP stream disconnected: {stream_url}")

                    now_mono = self._clock()
                    raw_idx = raw_index
                    raw_index += 1
                    if last_sample_mono > 0.0 and (now_mono - last_sample_mono) < self._sample_interval_sec:
                        continue
                    last_sample_mono = now_mono

                    h, w = image_bgr.shape[:2]
                    now_utc = datetime.now(tz=timezone.utc)
                    frame = Frame(
                        frame_index=raw_idx,
                        timestamp_utc=now_utc,
                        pts_ms=int(now_utc.timestamp() * 1000.0),
                        width=w,
                        height=h,
                        image_bgr=image_bgr,
                        source_clock_type="capture_wall",
                    )
                    with self._lock:
                        self._frames_read += 1
                        self._last_frame_mono = now_mono
                    self._enqueue_drop_oldest(frame)
            except Exception as exc:  # noqa: BLE001
                scrubbed = self._scrub(str(exc))
                self._mark_disconnected(scrubbed)
                with self._lock:
                    self._reconnect_attempts += 1
                if self._stop_event.is_set():
                    break
                delay = compute_backoff_delay(
                    attempt,
                    min_backoff_sec=self._min_backoff_sec,
                    max_backoff_sec=self._max_backoff_sec,
                    jitter_ratio=self._jitter_ratio,
                    rng=self._rng,
                )
                attempt += 1
                logger.warning(
                    "RTSP reconnect scheduled camera_url=%s attempt=%d delay_sec=%.2f error=%s",
                    self._scrub(self._url_template),
                    attempt,
                    delay,
                    scrubbed,
                )
                self._sleep(delay)
            finally:
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:  # noqa: BLE001
                        pass

    def open(self) -> None:
        stream_url = inject_rtsp_credentials(self._url_template, self._credentials_env_key)
        self._secrets_to_scrub = []
        if self._credentials_env_key:
            secret = os.environ.get(self._credentials_env_key, "").strip()
            if secret:
                self._secrets_to_scrub.append(secret)
                if ":" in secret and "://" not in secret:
                    self._secrets_to_scrub.append(secret.split(":", 1)[1])
        self._stop_event.clear()
        with self._lock:
            self._disconnected_since_mono = self._clock()
        self._thread = threading.Thread(
            target=self._capture_loop,
            args=(stream_url,),
            daemon=True,
            name="shelfsense-rtsp-capture",
        )
        self._thread.start()

    def read(self) -> Frame | None:
        try:
            return self._queue.get(timeout=self._read_timeout_sec)
        except queue.Empty:
            return None

    def stats(self) -> VideoSourceStats:
        with self._lock:
            age = (
                max(0.0, self._clock() - self._last_frame_mono)
                if self._last_frame_mono is not None
                else None
            )
            return VideoSourceStats(
                frames_read=self._frames_read,
                frames_dropped=self._frames_dropped,
                reconnect_attempts=self._reconnect_attempts,
                last_frame_age_sec=age,
                source_clock_type="capture_wall",
            )

    def close(self) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._thread = None
        with self._lock:
            self._connected = False
