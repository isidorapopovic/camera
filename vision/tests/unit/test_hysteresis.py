from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from vision.analytics.hysteresis import AlertHysteresis
from vision.models import ShelfCheckResult, ShelfState, UnknownReason


def _obs(zone_id, state: ShelfState, ts: datetime, reason: UnknownReason | None = None) -> ShelfCheckResult:
    return ShelfCheckResult(
        zone_id=zone_id,
        observed_at_utc=ts,
        state=state,
        confidence_score=None if state == ShelfState.UNKNOWN else 0.9,
        unknown_reason=reason,
        method_version="ref_cmp_v1",
    )


def test_requires_3_empty_to_open() -> None:
    zid = uuid4()
    t0 = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
    h = AlertHysteresis(n_open=3, m_close=2)

    assert h.update(_obs(zid, ShelfState.EMPTY, t0)).action == "none"
    assert h.update(_obs(zid, ShelfState.EMPTY, t0 + timedelta(seconds=45))).action == "none"
    t3 = h.update(_obs(zid, ShelfState.EMPTY, t0 + timedelta(seconds=90)))
    assert t3.action == "open" and t3.alert_type == "shelf_empty"

    # 4th consecutive empty confirms in place without opening duplicate
    t4 = h.update(_obs(zid, ShelfState.EMPTY, t0 + timedelta(seconds=135)))
    assert t4.action == "confirm"


def test_brief_occlusion_freezes_counter_without_reset() -> None:
    zid = uuid4()
    t0 = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
    h = AlertHysteresis(n_open=3, m_close=2, max_occlusion_freeze_sec=600.0)

    h.update(_obs(zid, ShelfState.EMPTY, t0))
    h.update(_obs(zid, ShelfState.EMPTY, t0 + timedelta(seconds=45)))
    # Brief occlusion (120s <= 600s): frozen at 2
    occ = h.update(_obs(zid, ShelfState.UNKNOWN, t0 + timedelta(seconds=165), UnknownReason.OCCLUDED_BY_PERSON))
    assert occ.action == "none"
    # Next unoccluded EMPTY hits 3 -> opens alert
    opened = h.update(_obs(zid, ShelfState.EMPTY, t0 + timedelta(seconds=210)))
    assert opened.action == "open" and opened.alert_type == "shelf_empty"


def test_prolonged_occlusion_over_600s_resets_counters_and_emits_camera_degraded() -> None:
    zid = uuid4()
    t0 = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
    h = AlertHysteresis(n_open=3, m_close=2, max_occlusion_freeze_sec=600.0)

    h.update(_obs(zid, ShelfState.EMPTY, t0))
    h.update(_obs(zid, ShelfState.EMPTY, t0 + timedelta(seconds=45)))
    # First occluded tick starts timer
    h.update(_obs(zid, ShelfState.UNKNOWN, t0 + timedelta(seconds=90), UnknownReason.OCCLUDED_BY_PERSON))
    # Continuous occlusion past 600s resets counter and warns camera_degraded
    warn = h.update(_obs(zid, ShelfState.UNKNOWN, t0 + timedelta(seconds=720), UnknownReason.OCCLUDED_BY_PERSON))
    assert warn.action == "camera_degraded"
    # Subsequent single EMPTY starts fresh from 1 (does NOT open immediately)
    after = h.update(_obs(zid, ShelfState.EMPTY, t0 + timedelta(seconds=765)))
    assert after.action == "none"


def test_2_full_auto_resolves() -> None:
    zid = uuid4()
    t0 = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
    h = AlertHysteresis(n_open=3, m_close=2)

    for i in range(3):
        h.update(_obs(zid, ShelfState.EMPTY, t0 + timedelta(seconds=45 * i)))
    assert h.update(_obs(zid, ShelfState.FULL, t0 + timedelta(seconds=135))).action == "none"
    resolved = h.update(_obs(zid, ShelfState.FULL, t0 + timedelta(seconds=180)))
    assert resolved.action == "auto_resolve"


def test_low_escalates_to_empty_in_place() -> None:
    zid = uuid4()
    t0 = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
    h = AlertHysteresis(n_open=3, m_close=2)

    for i in range(3):
        res = h.update(_obs(zid, ShelfState.LOW, t0 + timedelta(seconds=45 * i)))
    assert res.action == "open" and res.alert_type == "shelf_low"

    for i in range(3, 6):
        res = h.update(_obs(zid, ShelfState.EMPTY, t0 + timedelta(seconds=45 * i)))
    assert res.action == "escalate" and res.alert_type == "shelf_empty"


def test_false_alarm_suppresses_same_or_lower_severity_but_allows_empty_escalation() -> None:
    zid = uuid4()
    t0 = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
    h = AlertHysteresis(n_open=3, m_close=2, false_alarm_cooldown_sec=7200.0)

    for i in range(3):
        h.update(_obs(zid, ShelfState.LOW, t0 + timedelta(seconds=45 * i)))
    h.mark_false_alarm(t0 + timedelta(seconds=150), alert_type="shelf_low")

    # Same severity (LOW) suppressed during 2h cooldown
    for i in range(3):
        suppressed = h.update(_obs(zid, ShelfState.LOW, t0 + timedelta(seconds=300 + 45 * i)))
        assert suppressed.action == "none"

    # Higher severity (EMPTY) IS allowed to escalate even during LOW false-alarm cooldown
    for i in range(3):
        esc = h.update(_obs(zid, ShelfState.EMPTY, t0 + timedelta(seconds=600 + 45 * i)))
    assert esc.action == "open" and esc.alert_type == "shelf_empty"
