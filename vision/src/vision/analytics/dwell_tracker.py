from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from vision.models import NormalizedPoint, Track, ZoneConfig


@dataclass(frozen=True, slots=True)
class DwellResult:
    dwell_session_id: UUID
    zone_id: UUID
    zone_name: str
    track_session_id: UUID
    entered_at_ms: int
    exited_at_ms: int
    duration_sec: float
    is_stop: bool
    is_engaged: bool
    stitched_segments: int
    is_anomaly: bool


@dataclass(slots=True)
class _DwellSession:
    dwell_session_id: UUID
    zone_id: UUID
    zone_name: str
    current_track_id: int
    track_session_id: UUID
    entered_at_ms: int
    last_seen_ms: int
    last_floor_point: NormalizedPoint
    state: Literal["active", "pending_stitch"]
    stitched_segments: int = 1
    missed_frames: int = 0


def point_in_polygon(pt: NormalizedPoint, polygon: Sequence[NormalizedPoint]) -> bool:
    """Even-odd ray-casting point-in-polygon check."""
    n = len(polygon)
    if n < 3:
        return False
    inside = False
    x, y = pt.x, pt.y
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i].x, polygon[i].y
        xj, yj = polygon[j].x, polygon[j].y
        intersects = ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


class DwellTracker:
    """Tracks zone dwell intervals with conservative spatial track-loss stitching.

    Locked owner defaults (2026-12-29): stitch_window_sec=2.5, stitch_radius_norm=0.06.
    """

    def __init__(
        self,
        dwell_stop_sec: float = 3.0,
        dwell_engaged_sec: float = 15.0,
        stitch_window_sec: float = 2.5,
        stitch_radius_norm: float = 0.06,
        max_dwell_sec: float = 1800.0,
        exit_grace_frames: int = 2,
    ) -> None:
        self.dwell_stop_sec = dwell_stop_sec
        self.dwell_engaged_sec = dwell_engaged_sec
        self.stitch_window_ms = int(round(stitch_window_sec * 1000.0))
        self.stitch_radius_norm = stitch_radius_norm
        self.max_dwell_sec = max_dwell_sec
        self.exit_grace_frames = exit_grace_frames
        self._sessions: dict[UUID, list[_DwellSession]] = {}

    def _finalize(self, session: _DwellSession) -> DwellResult:
        duration_sec = max(0.0, (session.last_seen_ms - session.entered_at_ms) / 1000.0)
        is_anomaly = duration_sec > self.max_dwell_sec
        return DwellResult(
            dwell_session_id=session.dwell_session_id,
            zone_id=session.zone_id,
            zone_name=session.zone_name,
            track_session_id=session.track_session_id,
            entered_at_ms=session.entered_at_ms,
            exited_at_ms=session.last_seen_ms,
            duration_sec=duration_sec,
            is_stop=duration_sec >= self.dwell_stop_sec,
            is_engaged=duration_sec >= self.dwell_engaged_sec,
            stitched_segments=session.stitched_segments,
            is_anomaly=is_anomaly,
        )

    def update(
        self,
        tracks: Sequence[Track],
        zones: Sequence[ZoneConfig],
        frame_ts_ms: int,
    ) -> list[DwellResult]:
        emitted: list[DwellResult] = []
        dwell_zones = [z for z in zones if z.zone_type in ("aisle", "shelf") and len(z.polygon_norm) >= 3]
        active_tracks = [t for t in tracks if t.state == "active"]

        for zone in dwell_zones:
            sessions = self._sessions.setdefault(zone.zone_id, [])
            inside_tracks = [t for t in active_tracks if point_in_polygon(t.floor_point, zone.polygon_norm)]
            inside_by_id = {t.track_id: t for t in inside_tracks}

            matched_track_ids: set[int] = set()
            # 1. Update currently active sessions whose track_id is still inside.
            for session in sessions:
                if session.state == "active" and session.current_track_id in inside_by_id:
                    tr = inside_by_id[session.current_track_id]
                    session.last_seen_ms = frame_ts_ms
                    session.last_floor_point = tr.floor_point
                    session.missed_frames = 0
                    matched_track_ids.add(tr.track_id)
                elif session.state == "active":
                    session.missed_frames += 1
                    if session.missed_frames >= self.exit_grace_frames:
                        session.state = "pending_stitch"

            # 2. First expire pending_stitch sessions older than stitch_window_ms.
            still_alive: list[_DwellSession] = []
            for session in sessions:
                if session.state == "pending_stitch" and (frame_ts_ms - session.last_seen_ms) > self.stitch_window_ms:
                    emitted.append(self._finalize(session))
                else:
                    still_alive.append(session)
            sessions[:] = still_alive

            # 3. Greedy nearest-neighbor stitching for unmatched tracks inside zone.
            unmatched_tracks = [t for t in inside_tracks if t.track_id not in matched_track_ids]
            pending_sessions = [s for s in sessions if s.state == "pending_stitch"]

            pairs: list[tuple[float, int, int]] = []
            for t_idx, tr in enumerate(unmatched_tracks):
                for s_idx, sess in enumerate(pending_sessions):
                    dist = math.hypot(
                        tr.floor_point.x - sess.last_floor_point.x,
                        tr.floor_point.y - sess.last_floor_point.y,
                    )
                    if dist <= self.stitch_radius_norm:
                        pairs.append((dist, t_idx, s_idx))
            pairs.sort(key=lambda item: item[0])

            stitched_t: set[int] = set()
            stitched_s: set[int] = set()
            for _dist, t_idx, s_idx in pairs:
                if t_idx in stitched_t or s_idx in stitched_s:
                    continue
                tr = unmatched_tracks[t_idx]
                sess = pending_sessions[s_idx]
                sess.state = "active"
                sess.current_track_id = tr.track_id
                sess.last_seen_ms = frame_ts_ms
                sess.last_floor_point = tr.floor_point
                sess.missed_frames = 0
                sess.stitched_segments += 1
                stitched_t.add(t_idx)
                stitched_s.add(s_idx)

            # 4. Create new sessions for tracks still unmatched.
            for t_idx, tr in enumerate(unmatched_tracks):
                if t_idx in stitched_t:
                    continue
                sessions.append(
                    _DwellSession(
                        dwell_session_id=uuid4(),
                        zone_id=zone.zone_id,
                        zone_name=zone.name,
                        current_track_id=tr.track_id,
                        track_session_id=tr.track_session_id,
                        entered_at_ms=frame_ts_ms,
                        last_seen_ms=frame_ts_ms,
                        last_floor_point=tr.floor_point,
                        state="active",
                        stitched_segments=1,
                        missed_frames=0,
                    )
                )

        return emitted

    def flush(self, frame_ts_ms: int) -> list[DwellResult]:
        """Finalize and emit all active and pending_stitch sessions (EOF / shutdown)."""
        emitted: list[DwellResult] = []
        for sessions in self._sessions.values():
            for session in sessions:
                emitted.append(self._finalize(session))
            sessions.clear()
        return emitted

    def active_dwell_seconds(self, frame_ts_ms: int) -> dict[int, float]:
        """Return max active dwell duration (seconds) per live track_id for preview HUD."""
        result: dict[int, float] = {}
        for sessions in self._sessions.values():
            for session in sessions:
                if session.state != "active":
                    continue
                dur = max(0.0, (frame_ts_ms - session.entered_at_ms) / 1000.0)
                prev = result.get(session.current_track_id, 0.0)
                if dur > prev:
                    result[session.current_track_id] = dur
        return result

    def reset(self) -> None:
        self._sessions.clear()
