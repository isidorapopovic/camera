from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from vision.models import ShelfCheckResult, ShelfState, UnknownReason

AlertType = Literal["shelf_low", "shelf_empty"]
TransitionAction = Literal["none", "open", "confirm", "escalate", "auto_resolve", "camera_degraded"]

_SEVERITY_RANK: dict[AlertType, int] = {
    "shelf_low": 1,
    "shelf_empty": 2,
}


@dataclass(frozen=True, slots=True)
class HysteresisTransition:
    action: TransitionAction
    alert_type: AlertType | None = None
    reason: str | None = None


class AlertHysteresis:
    """Single-shelf alert hysteresis state machine.

    Locked owner decisions (2026-12-29):
    - Prolonged occlusion (> 600s): reset pending open/close counters and emit camera_degraded.
    - False-alarm cooldown (7200s): suppress same-or-lower severity, still allow higher severity escalation.
    """

    def __init__(
        self,
        n_open: int = 3,
        m_close: int = 2,
        max_occlusion_freeze_sec: float = 600.0,
        false_alarm_cooldown_sec: float = 7200.0,
    ) -> None:
        self.n_open = n_open
        self.m_close = m_close
        self.max_occlusion_freeze_sec = max_occlusion_freeze_sec
        self.false_alarm_cooldown_sec = false_alarm_cooldown_sec

        self._open_alert: AlertType | None = None
        self._pending_type: AlertType | None = None
        self._open_count: int = 0
        self._close_count: int = 0
        self._occlusion_started_at: datetime | None = None
        self._cooldown_until: datetime | None = None
        self._cooldown_alert_type: AlertType | None = None

    def mark_false_alarm(self, at_utc: datetime, alert_type: AlertType | None = None) -> None:
        resolved_type = alert_type or self._open_alert
        self._open_alert = None
        self._pending_type = None
        self._open_count = 0
        self._close_count = 0
        if resolved_type is not None:
            from datetime import timedelta

            self._cooldown_alert_type = resolved_type
            self._cooldown_until = at_utc + timedelta(seconds=self.false_alarm_cooldown_sec)

    def clear_cooldown(self) -> None:
        """Called when shelf reference image is refreshed."""
        self._cooldown_alert_type = None
        self._cooldown_until = None

    def _is_suppressed(self, candidate: AlertType, now_utc: datetime) -> bool:
        if self._cooldown_until is None or self._cooldown_alert_type is None:
            return False
        if now_utc >= self._cooldown_until:
            self.clear_cooldown()
            return False
        return _SEVERITY_RANK[candidate] <= _SEVERITY_RANK[self._cooldown_alert_type]

    def update(self, result: ShelfCheckResult) -> HysteresisTransition:
        ts = result.observed_at_utc

        if result.state == ShelfState.UNKNOWN:
            if result.unknown_reason == UnknownReason.OCCLUDED_BY_PERSON:
                if self._occlusion_started_at is None:
                    self._occlusion_started_at = ts
                elif (ts - self._occlusion_started_at).total_seconds() > self.max_occlusion_freeze_sec:
                    # Locked decision: reset pending counters and warn camera_degraded
                    self._open_count = 0
                    self._close_count = 0
                    self._pending_type = None
                    return HysteresisTransition(action="camera_degraded", reason="prolonged_occlusion")
            elif result.unknown_reason == UnknownReason.CAMERA_MOVED:
                return HysteresisTransition(action="camera_degraded", reason="camera_moved")
            return HysteresisTransition(action="none")

        # Any valid non-unknown check clears the occlusion timer.
        self._occlusion_started_at = None

        if result.state == ShelfState.FULL:
            self._open_count = 0
            self._pending_type = None
            if self._open_alert is not None:
                self._close_count += 1
                if self._close_count >= self.m_close:
                    closed = self._open_alert
                    self._open_alert = None
                    self._close_count = 0
                    return HysteresisTransition(action="auto_resolve", alert_type=closed)
            return HysteresisTransition(action="none")

        # LOW or EMPTY
        self._close_count = 0
        candidate: AlertType = "shelf_empty" if result.state == ShelfState.EMPTY else "shelf_low"

        if self._open_alert is not None:
            if _SEVERITY_RANK[candidate] > _SEVERITY_RANK[self._open_alert]:
                # Track consecutive higher-severity frames to escalate in place.
                if self._pending_type == candidate:
                    self._open_count += 1
                else:
                    self._pending_type = candidate
                    self._open_count = 1
                if self._open_count >= self.n_open:
                    self._open_alert = candidate
                    self._pending_type = None
                    self._open_count = 0
                    return HysteresisTransition(action="escalate", alert_type=candidate)
                return HysteresisTransition(action="confirm", alert_type=self._open_alert)
            self._pending_type = None
            self._open_count = 0
            return HysteresisTransition(action="confirm", alert_type=self._open_alert)

        if self._is_suppressed(candidate, ts):
            self._pending_type = None
            self._open_count = 0
            return HysteresisTransition(action="none", reason="false_alarm_cooldown")

        if self._pending_type == candidate:
            self._open_count += 1
        else:
            self._pending_type = candidate
            self._open_count = 1

        if self._open_count >= self.n_open:
            self._open_alert = candidate
            self._pending_type = None
            self._open_count = 0
            return HysteresisTransition(action="open", alert_type=candidate)

        return HysteresisTransition(action="none")
