from datetime import datetime, timezone

import pytest

from agent.market_clock import (
    minutes_since, session_info, slot_key, target_session_for_prediction,
)


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


@pytest.mark.parametrize("now,state", [
    (utc(2026, 12, 18, 15, 0), "open"),      # Fri 10:00 ET
    (utc(2026, 12, 18, 12, 0), "pre"),       # 07:00 ET
    (utc(2026, 12, 18, 22, 0), "post"),      # 17:00 ET
    (utc(2026, 12, 19, 3, 0), "closed"),     # Fri 22:00 ET
    (utc(2026, 12, 19, 16, 0), "closed"),    # Saturday
    (utc(2026, 12, 25, 16, 0), "holiday"),   # Christmas (Fri)
    (utc(2026, 1, 19, 16, 0), "holiday"),    # MLK day
])
def test_session_states(now, state):
    assert session_info(now).state == state


def test_half_day_close():
    # Day after Thanksgiving 2026 (Nov 27): 13:00 ET close
    info = session_info(utc(2026, 11, 27, 17, 30))  # 12:30 ET
    assert info.state == "open" and info.early_close
    assert session_info(utc(2026, 11, 27, 18, 30)).state == "post"  # 13:30 ET


def test_dst_transition():
    # EST: 09:30 ET = 14:30 UTC (Fri 2026-03-06); EDT: 13:30 UTC (Mon 2026-03-09)
    assert session_info(utc(2026, 3, 6, 14, 0)).state == "pre"
    assert session_info(utc(2026, 3, 6, 14, 35)).state == "open"
    assert session_info(utc(2026, 3, 9, 13, 35)).state == "open"


def test_light_mode_flags():
    assert not session_info(utc(2026, 12, 18, 15, 0)).light_mode
    assert session_info(utc(2026, 12, 19, 15, 0)).light_mode


def test_slot_key_is_stable_within_window():
    assert slot_key(utc(2026, 12, 18, 14, 7, 30)) == "2026-12-18T14:00Z"
    assert slot_key(utc(2026, 12, 18, 14, 14, 59)) == "2026-12-18T14:00Z"
    assert slot_key(utc(2026, 12, 18, 14, 15, 0)) == "2026-12-18T14:15Z"
    assert slot_key(utc(2026, 12, 18, 14, 52)) == "2026-12-18T14:45Z"


def test_slot_key_requires_tz():
    with pytest.raises(ValueError):
        slot_key(datetime(2026, 12, 18, 14, 0))


def test_target_session():
    assert target_session_for_prediction(utc(2026, 12, 18, 13, 0)) == "2026-12-18"   # pre-open
    assert target_session_for_prediction(utc(2026, 12, 18, 22, 0)) == "2026-12-21"   # after close -> Mon
    assert target_session_for_prediction(utc(2026, 12, 24, 19, 0)) == "2026-12-28"   # after Xmas-eve half day


def test_minutes_since():
    assert minutes_since("2026-12-18T14:00:00Z", utc(2026, 12, 18, 14, 30)) == pytest.approx(30)
    assert minutes_since(None) is None
    assert minutes_since("garbage") is None
