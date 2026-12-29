from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from vision.models import NormalizedPoint, Track, ZoneConfig


@dataclass(frozen=True, slots=True)
class CrossingEvent:
    zone_id: UUID
    zone_name: str
    track_id: int
    track_session_id: UUID
    direction: Literal["inward", "outward"]
    frame_ts_ms: int


def _cross_2d(ax: float, ay: float, bx: float, by: float) -> float:
    return ax * by - ay * bx


def _segments_intersect(
    a: NormalizedPoint,
    b: NormalizedPoint,
    p1: NormalizedPoint,
    p2: NormalizedPoint,
) -> bool:
    """Proper intersection test excluding collinear slides."""
    abx, aby = b.x - a.x, b.y - a.y
    ppx, ppy = p2.x - p1.x, p2.y - p1.y
    d1 = _cross_2d(abx, aby, p1.x - a.x, p1.y - a.y)
    d2 = _cross_2d(abx, aby, p2.x - a.x, p2.y - a.y)
    d3 = _cross_2d(ppx, ppy, a.x - p1.x, a.y - p1.y)
    d4 = _cross_2d(ppx, ppy, b.x - p1.x, b.y - p1.y)

    if d1 == 0.0 and d2 == 0.0:
        return False
    return (d1 * d2 <= 0.0) and (d3 * d4 <= 0.0)


class LineCrosser:
    """Directed entrance-line crossing detector with displacement guard and debounce."""

    def __init__(
        self,
        min_cross_distance_norm: float = 0.02,
        entrance_debounce_sec: float = 3.0,
    ) -> None:
        self.min_cross_distance_norm = min_cross_distance_norm
        self.entrance_debounce_ms = int(round(entrance_debounce_sec * 1000.0))
        self._last_point: dict[UUID, NormalizedPoint] = {}
        self._last_crossing_ms: dict[tuple[UUID, UUID], int] = {}

    def process_tracks(
        self,
        tracks: Sequence[Track],
        zones: Sequence[ZoneConfig],
        frame_ts_ms: int,
    ) -> list[CrossingEvent]:
        entrance_zones = [
            z
            for z in zones
            if z.zone_type == "entrance_line"
            and len(z.polygon_norm) == 2
            and z.inward_vector is not None
        ]
        events: list[CrossingEvent] = []

        for track in tracks:
            if track.state != "active":
                continue
            sid = track.track_session_id
            curr = track.floor_point
            prev = self._last_point.get(sid)
            if prev is not None:
                dx = curr.x - prev.x
                dy = curr.y - prev.y
                dist = math.hypot(dx, dy)
                if dist >= self.min_cross_distance_norm:
                    for zone in entrance_zones:
                        a, b = zone.polygon_norm
                        if not _segments_intersect(a, b, prev, curr):
                            continue
                        nx, ny = zone.inward_vector  # type: ignore[misc]
                        dot = dx * nx + dy * ny
                        if abs(dot) <= 1e-12:
                            continue
                        direction: Literal["inward", "outward"] = "inward" if dot > 0.0 else "outward"
                        key = (zone.zone_id, sid)
                        last_ts = self._last_crossing_ms.get(key)
                        if last_ts is not None and (frame_ts_ms - last_ts) < self.entrance_debounce_ms:
                            continue
                        self._last_crossing_ms[key] = frame_ts_ms
                        events.append(
                            CrossingEvent(
                                zone_id=zone.zone_id,
                                zone_name=zone.name,
                                track_id=track.track_id,
                                track_session_id=sid,
                                direction=direction,
                                frame_ts_ms=frame_ts_ms,
                            )
                        )
                    self._last_point[sid] = curr
                # If below min displacement, hold prev so slow deliberate crossings accumulate.
            else:
                self._last_point[sid] = curr

        return events

    def reset(self) -> None:
        self._last_point.clear()
        self._last_crossing_ms.clear()
