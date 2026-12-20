from datetime import datetime, timezone

import pandas as pd
import pytest

from agent import scoring
from agent.store import Store


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


@pytest.mark.parametrize("outlook,ret,hit", [
    ("bullish", 0.5, True), ("bullish", 0.2, False), ("bullish", -1.0, False),
    ("bearish", -0.3, True), ("bearish", -0.1, False),
    ("neutral", 0.2, True), ("neutral", -0.25, True), ("neutral", 0.6, False),
])
def test_hit_rule(outlook, ret, hit):
    assert scoring.is_hit(outlook, ret, 0.25) is hit


def test_only_preopen_outlooks_become_official(tmp_path):
    s = Store(tmp_path)
    # Thu Dec 17 after close -> targets Fri Dec 18
    assert scoring.record_candidate(s, {"outlook": "bullish", "confidence": 60}, utc(2026, 12, 17, 22), "m")["session_date"] == "2026-12-18"
    # later pre-open outlook replaces it
    scoring.record_candidate(s, {"outlook": "bearish", "confidence": 55}, utc(2026, 12, 18, 13), "m")
    # during the session: ignored
    assert scoring.record_candidate(s, {"outlook": "neutral", "confidence": 50}, utc(2026, 12, 18, 16), "m") is None
    rows = s.read_lines(scoring.PRED_FILE)
    assert len(rows) == 1 and rows[0]["outlook"] == "bearish"


def test_scoring_after_close(tmp_path, settings):
    s = Store(tmp_path)
    scoring.record_candidate(s, {"outlook": "bullish", "confidence": 65}, utc(2026, 12, 18, 13), "m")
    closes = pd.Series([100.0, 101.0], index=pd.to_datetime(["2026-12-17", "2026-12-18"]))
    assert scoring.score_pending(s, closes, utc(2026, 12, 18, 20, 0), settings) == 0   # still open
    assert scoring.score_pending(s, closes, utc(2026, 12, 18, 21, 45), settings) == 1
    row = s.read_lines(scoring.PRED_FILE)[0]
    assert row["return_pct"] == pytest.approx(1.0) and row["hit"] is True and row["baseline_bullish_hit"] is True


def test_summary_windows_and_calibration(tmp_path, settings):
    s = Store(tmp_path)
    s.write_lines(scoring.PRED_FILE, [
        {"session_date": "2026-12-10", "outlook": "bullish", "confidence": 65, "hit": True, "baseline_bullish_hit": True},
        {"session_date": "2026-12-11", "outlook": "bearish", "confidence": 72, "hit": False, "baseline_bullish_hit": True},
        {"session_date": "2026-12-14", "outlook": "neutral", "confidence": 52, "hit": True, "baseline_bullish_hit": False},
        {"session_date": "2026-12-21", "outlook": "bullish", "confidence": 60, "hit": None},
    ])
    out = scoring.summarize(s, utc(2026, 12, 18, 22), settings)
    w = out["windows"]["all"]
    assert (w["n"], w["hit_rate"], w["baseline_bullish_hit_rate"]) == (3, 66.7, 66.7)
    assert w["ci_low"] < 66.7 < w["ci_high"] and w["beats_baseline_significantly"] is False and 0 <= w["brier"] <= 1
    assert out["pending"] == 1
    cal = {b["range"]: b for b in out["calibration"]}
    assert cal["60-69"]["n"] == 1 and cal["70-79"]["hit_rate"] == 0.0


def test_no_predictions_is_honest(tmp_path, settings):
    out = scoring.summarize(Store(tmp_path), utc(2026, 12, 18), settings)
    assert out["windows"]["all"]["n"] == 0 and out["windows"]["all"]["hit_rate"] is None
