"""Honest accuracy tracking.

One official prediction per trading session: the last model outlook generated before the
session's 09:30 ET open (an outlook made after the prior close targets the next session).
It is scored against the benchmark's close-to-close move for that session:
  bullish hit  if move >  +band
  bearish hit  if move <  -band
  neutral hit  if |move| <= band
An "always bullish" baseline is computed on the same sessions for comparison.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd

from agent.config import Settings
from agent.market_clock import parse_iso, session_bounds, target_session_for_prediction, utcnow_iso
from agent.store import Store

PRED_FILE = "archive/predictions.jsonl"              # the AI's official calls
SC_PRED_FILE = "archive/scorecard_predictions.jsonl"  # the rule-based scorecard's calls, graded the same way


def record_candidate(store: Store, outlook: dict, made_at: datetime, model: str,
                     file: str = PRED_FILE, extra: dict | None = None) -> dict | None:
    """Register an outlook as the official call for its target session if made before that open."""
    target = target_session_for_prediction(made_at)
    open_utc, _ = session_bounds(date.fromisoformat(target))
    if pd.Timestamp(made_at) >= open_utc:
        return None  # made during the session: informative, but not a pre-open call
    rows = store.read_lines(file)
    rows = [r for r in rows if not (r["session_date"] == target and r.get("hit") is None)]
    if any(r["session_date"] == target for r in rows):
        return None  # already scored (should not happen pre-open)
    row = {
        "session_date": target, "outlook": outlook["outlook"], "confidence": outlook["confidence"],
        "made_at": utcnow_iso(made_at), "model": model, "return_pct": None, "hit": None, **(extra or {}),
    }
    rows.append(row)
    rows.sort(key=lambda r: r["session_date"])
    store.write_lines(file, rows)
    return row


def is_hit(outlook: str, ret: float, band: float) -> bool:
    if outlook == "bullish":
        return ret > band
    if outlook == "bearish":
        return ret < -band
    return abs(ret) <= band


def score_pending(store: Store, closes: pd.Series | None, now: datetime, settings: Settings,
                  file: str = PRED_FILE) -> int:
    """Score every unscored prediction whose session has closed. Returns number scored."""
    if closes is None or closes.empty:
        return 0
    closes = closes.copy()
    closes.index = pd.to_datetime(closes.index).normalize()
    rows = store.read_lines(file)
    band = settings.scoring.neutral_band_pct
    scored = 0
    for r in rows:
        if r.get("hit") is not None:
            continue
        d = pd.Timestamp(r["session_date"])
        _, close_utc = session_bounds(d.date())
        if pd.Timestamp(now) < close_utc + pd.Timedelta(minutes=30):
            continue
        if d not in closes.index:
            continue
        prior = closes[closes.index < d]
        if prior.empty:
            continue
        ret = (float(closes.loc[d]) / float(prior.iloc[-1]) - 1.0) * 100.0
        r["return_pct"] = round(ret, 3)
        r["hit"] = is_hit(r["outlook"], ret, band)
        r["baseline_bullish_hit"] = is_hit("bullish", ret, band)
        r["scored_at"] = utcnow_iso(now)
        scored += 1
    if scored:
        store.write_lines(file, rows)
    return scored


def summarize(store: Store, now: datetime, settings: Settings, file: str = PRED_FILE) -> dict:
    rows = store.read_lines(file)
    scored = [r for r in rows if r.get("hit") is not None]
    pending = [r for r in rows if r.get("hit") is None]

    def window(days: int | None) -> dict:
        if days is None:
            sel = scored
        else:
            cutoff = (now - timedelta(days=days)).date().isoformat()
            sel = [r for r in scored if r["session_date"] >= cutoff]
        n = len(sel)
        return {
            "n": n,
            "hit_rate": round(sum(r["hit"] for r in sel) / n * 100, 1) if n else None,
            "baseline_bullish_hit_rate": round(sum(r.get("baseline_bullish_hit", False) for r in sel) / n * 100, 1) if n else None,
        }

    buckets = []
    for lo, hi in ((0, 59), (60, 69), (70, 79), (80, 100)):
        sel = [r for r in scored if lo <= r["confidence"] <= hi]
        buckets.append({"range": f"{lo}-{hi}", "n": len(sel),
                        "hit_rate": round(sum(r["hit"] for r in sel) / len(sel) * 100, 1) if sel else None})
    return {
        "generated_at": utcnow_iso(now),
        "benchmark": settings.scoring.benchmark,
        "neutral_band_pct": settings.scoring.neutral_band_pct,
        "method": ("One official call per session: the last outlook made before the 09:30 ET open, scored on the "
                   f"{settings.scoring.benchmark} close-to-close move. Bullish is a hit above +{settings.scoring.neutral_band_pct}%, "
                   f"bearish below -{settings.scoring.neutral_band_pct}%, neutral within that band."),
        "windows": {"30d": window(30), "90d": window(90), "all": window(None)},
        "calibration": buckets,
        "pending": len(pending),
        "recent": list(reversed(rows[-30:])),
    }


def compare(store: Store, limit: int = 30) -> list[dict]:
    """Per session: the AI's official call next to the scorecard's, and what the benchmark did."""
    ai = {r["session_date"]: r for r in store.read_lines(PRED_FILE)}
    sc = {r["session_date"]: r for r in store.read_lines(SC_PRED_FILE)}
    out = []
    for d in sorted(set(ai) | set(sc), reverse=True)[:limit]:
        a, s = ai.get(d) or {}, sc.get(d) or {}
        ret = a.get("return_pct") if a.get("return_pct") is not None else s.get("return_pct")
        out.append({"session_date": d, "return_pct": ret,
                    "ai": {"outlook": a.get("outlook"), "confidence": a.get("confidence"), "hit": a.get("hit")} if a else None,
                    "scorecard": {"outlook": s.get("outlook"), "composite": s.get("composite"), "hit": s.get("hit")} if s else None})
    return out
