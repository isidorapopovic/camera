from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import cv2
import numpy as np
from numpy.typing import NDArray

from vision.models import Frame, NormalizedBBox, ShelfState, Track, ZoneConfig
from vision.privacy.blur import PersonBlurFilter
from vision.interfaces import PrivacyFilter

# OpenCV BGR palette matching the operational dashboard aesthetic
_COLOR_ENTRANCE = (130, 178, 22)     # emerald-teal
_COLOR_AISLE = (224, 152, 48)        # slate-blue
_COLOR_TRACK = (212, 188, 36)        # crisp cyan-teal
_COLOR_FLOOR_DOT = (84, 214, 120)    # bright green floor point

_SHELF_COLORS: dict[ShelfState, tuple[int, int, int]] = {
    ShelfState.FULL: (98, 168, 46),      # green
    ShelfState.LOW: (30, 158, 232),      # amber
    ShelfState.EMPTY: (58, 58, 220),     # red
    ShelfState.UNKNOWN: (138, 130, 118), # slate gray
}


@dataclass(frozen=True, slots=True)
class RenderedPreview:
    """In-memory JPEG preview pair (both derived strictly from the person-blurred frame)."""

    hud_jpeg: bytes
    clean_jpeg: bytes
    blurred_persons: int


def _format_local_clock(ts_utc: datetime, store_timezone: str) -> str:
    aware = ts_utc if ts_utc.tzinfo is not None else ts_utc.replace(tzinfo=timezone.utc)
    try:
        tz = ZoneInfo(store_timezone)
    except ZoneInfoNotFoundError:
        tz = timezone.utc
        store_timezone = "UTC"
    local_dt = aware.astimezone(tz)
    return f"{local_dt.strftime('%Y-%m-%d %H:%M:%S')} {store_timezone}"


def _put_label(
    canvas: NDArray[np.uint8],
    text: str,
    x: int,
    y: int,
    bg_bgr: tuple[int, int, int],
    fg_bgr: tuple[int, int, int] = (255, 255, 255),
    scale: float = 0.42,
) -> None:
    font = cv2.FONT_HERSHEY_SIMPLEX
    (tw, th), baseline = cv2.getTextSize(text, font, scale, 1)
    h, w = canvas.shape[:2]
    tx = max(2, min(x, max(2, w - tw - 8)))
    ty = max(th + 6, min(y, max(th + 6, h - baseline - 4)))
    cv2.rectangle(canvas, (tx - 3, ty - th - 4), (tx + tw + 4, ty + baseline + 2), bg_bgr, -1)
    cv2.putText(canvas, text, (tx, ty), font, scale, fg_bgr, 1, cv2.LINE_AA)


def draw_operational_hud(
    blurred_bgr: NDArray[np.uint8],
    *,
    zones: Sequence[ZoneConfig],
    tracks: Sequence[Track],
    shelf_states: Mapping[UUID, ShelfState],
    dwell_seconds: Mapping[int, float],
    fps: float,
    status: str,
    timestamp_utc: datetime,
    store_timezone: str = "UTC",
) -> NDArray[np.uint8]:
    """Draw crisp operational HUD overlays ON TOP OF an already person-blurred frame."""
    canvas = blurred_bgr.copy()
    h, w = canvas.shape[:2]

    # 1. Normalized [0..1] zones
    for zone in zones:
        if zone.zone_type == "entrance_line" and len(zone.polygon_norm) == 2:
            p1 = (int(round(zone.polygon_norm[0].x * w)), int(round(zone.polygon_norm[0].y * h)))
            p2 = (int(round(zone.polygon_norm[1].x * w)), int(round(zone.polygon_norm[1].y * h)))
            cv2.line(canvas, p1, p2, _COLOR_ENTRANCE, 2, cv2.LINE_AA)
            mx, my = (p1[0] + p2[0]) // 2, (p1[1] + p2[1]) // 2
            if zone.inward_vector is not None:
                vx, vy = zone.inward_vector
                mag = max(1e-6, (vx * vx + vy * vy) ** 0.5)
                ex = int(round(mx + (vx / mag) * 26))
                ey = int(round(my + (vy / mag) * 26))
                cv2.arrowedLine(canvas, (mx, my), (ex, ey), _COLOR_ENTRANCE, 2, cv2.LINE_AA, tipLength=0.35)
            _put_label(canvas, f"{zone.name} (IN)", mx - 30, my + 18, (22, 42, 34))
        elif len(zone.polygon_norm) >= 3:
            pts = np.array(
                [[int(round(p.x * w)), int(round(p.y * h))] for p in zone.polygon_norm],
                dtype=np.int32,
            )
            if zone.zone_type == "shelf":
                st = shelf_states.get(zone.zone_id, ShelfState.UNKNOWN)
                color = _SHELF_COLORS.get(st, _SHELF_COLORS[ShelfState.UNKNOWN])
                label = f"{zone.name}: {st.value.upper()}"
            else:
                color = _COLOR_AISLE
                label = zone.name
            overlay = canvas.copy()
            cv2.fillPoly(overlay, [pts], color)
            cv2.addWeighted(overlay, 0.14, canvas, 0.86, 0.0, canvas)
            cv2.polylines(canvas, [pts], True, color, 2, cv2.LINE_AA)
            top_x = int(pts[:, 0].min())
            top_y = int(pts[:, 1].min()) + 16
            _put_label(canvas, label, top_x + 4, top_y, color)

    # 2. Anonymous person tracks (box + bottom-center floor dot + dwell seconds)
    for tr in tracks:
        if tr.state != "active":
            continue
        x1 = int(max(0.0, min(1.0, tr.bbox_norm.x1)) * w)
        y1 = int(max(0.0, min(1.0, tr.bbox_norm.y1)) * h)
        x2 = int(max(0.0, min(1.0, tr.bbox_norm.x2)) * w)
        y2 = int(max(0.0, min(1.0, tr.bbox_norm.y2)) * h)
        cv2.rectangle(canvas, (x1, y1), (x2, y2), _COLOR_TRACK, 2, cv2.LINE_AA)
        fx = int(max(0.0, min(1.0, tr.floor_point.x)) * w)
        fy = int(max(0.0, min(1.0, tr.floor_point.y)) * h)
        cv2.circle(canvas, (fx, fy), 4, _COLOR_FLOOR_DOT, -1, cv2.LINE_AA)
        cv2.circle(canvas, (fx, fy), 5, (18, 28, 36), 1, cv2.LINE_AA)
        dwell = dwell_seconds.get(tr.track_id)
        if dwell is not None and dwell >= 0.5:
            _put_label(canvas, f"#{tr.track_id} {dwell:.1f}s", x1, max(34, y1 - 4), (16, 32, 44))
        else:
            _put_label(canvas, f"#{tr.track_id}", x1, max(34, y1 - 4), (16, 32, 44))

    # 3. Compact top telemetry strip (never covers bottom footer)
    bar_h = 22
    cv2.rectangle(canvas, (0, 0), (w, bar_h), (16, 26, 36), -1)
    clock_str = _format_local_clock(timestamp_utc, store_timezone)
    dot_color = (84, 214, 120) if status == "online" else (48, 168, 240)
    cv2.circle(canvas, (11, bar_h // 2), 4, dot_color, -1, cv2.LINE_AA)
    strip_text = f"{status.upper()} | {fps:.1f} FPS | {len([t for t in tracks if t.state == 'active'])} tracked | {clock_str} | BLUR ON"
    cv2.putText(canvas, strip_text, (20, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.39, (232, 238, 244), 1, cv2.LINE_AA)

    return canvas


def _encode_jpeg(img_bgr: NDArray[np.uint8], quality: int) -> bytes:
    q = max(30, min(95, int(quality)))
    ok, buf = cv2.imencode(".jpg", img_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), q])
    if not ok:
        raise RuntimeError("Failed to encode preview frame as JPEG")
    return buf.tobytes()


def render_blurred_preview(
    *,
    frame: Frame,
    person_boxes: Sequence[NormalizedBBox],
    tracks: Sequence[Track],
    zones: Sequence[ZoneConfig],
    shelf_states: Mapping[UUID, ShelfState],
    dwell_seconds: Mapping[int, float],
    fps: float,
    status: str,
    store_timezone: str = "UTC",
    privacy_filter: PrivacyFilter | None = None,
    jpeg_quality: int = 70,
) -> RenderedPreview:
    """Strictly blur persons FIRST, then encode clean and HUD-annotated JPEGs in memory only."""
    blurrer: PrivacyFilter = privacy_filter or PersonBlurFilter()
    # MANDATORY privacy invariant: blur raw pixels BEFORE any overlay or encoding.
    blurred = blurrer.blur_persons(frame, list(person_boxes))
    clean_jpeg = _encode_jpeg(blurred, jpeg_quality)
    hud_bgr = draw_operational_hud(
        blurred,
        zones=zones,
        tracks=tracks,
        shelf_states=shelf_states,
        dwell_seconds=dwell_seconds,
        fps=fps,
        status=status,
        timestamp_utc=frame.timestamp_utc,
        store_timezone=store_timezone,
    )
    hud_jpeg = _encode_jpeg(hud_bgr, jpeg_quality)
    return RenderedPreview(
        hud_jpeg=hud_jpeg,
        clean_jpeg=clean_jpeg,
        blurred_persons=len(person_boxes),
    )
