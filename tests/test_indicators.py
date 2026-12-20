import numpy as np
import pandas as pd
import pytest

from agent import indicators as ind
from agent.config import Env
from agent.ingest import RawData
from agent.market_clock import session_info
from agent.snapshot import build, build_quote
from agent.sources.base import SourceResult
from tests.conftest import make_daily


def series(vals):
    return pd.Series(vals, index=pd.bdate_range(end="2026-12-18", periods=len(vals)), dtype=float)


def test_pct_return_and_sma():
    s = series([100, 101, 102, 103, 104, 110])
    assert ind.pct_return(s, 5) == pytest.approx(10.0)
    assert ind.pct_return(s, 10) is None
    assert ind.sma(s, 2) == pytest.approx(107.0)
    assert ind.pct_vs_sma(s, 2) == pytest.approx((110 / 107 - 1) * 100)


def test_rsi_extremes():
    assert ind.rsi(series(np.arange(1, 40))) == 100.0
    assert ind.rsi(series(np.arange(40, 1, -1))) == pytest.approx(0.0, abs=1e-9)
    assert ind.rsi(series([1, 2])) is None


def test_rsi_known_value():
    # alternating +1/-1 moves -> RSI near 50
    vals = np.cumsum([1, -1] * 30) + 100
    assert ind.rsi(series(vals)) == pytest.approx(50, abs=5)


def test_trend_label():
    assert ind.trend_label(1, 2) == "uptrend"
    assert ind.trend_label(-1, -2) == "downtrend"
    assert ind.trend_label(1, -2) == "mixed"
    assert ind.trend_label(None, 1) is None


def test_percentile_rank():
    s = series(list(range(1, 101)))
    assert ind.percentile_rank(s) == pytest.approx(99.0)


def _raw(settings, now, with_last=True):
    syms = [i.symbol for i in settings.instruments]
    df = make_daily(syms)
    from agent.sources.yahoo import extract_field
    daily = {s: extract_field(df, s) for s in syms}
    last = {s: {"price": float(daily[s].iloc[-1]) * 1.01, "ts": "2026-12-18T14:55:00Z"} for s in syms} if with_last else {}
    raw = RawData(session=session_info(now), now=now, daily=daily, last=last,
                  daily_source={s: "yahoo" for s in syms})
    raw.results["treasury"] = SourceResult(key="treasury", data={"date": "2026-12-17", "us2y": 4.8, "us10y": 5.0, "us30y": 5.4})
    raw.results["coingecko"] = SourceResult(key="coingecko", data={"btc": {"price": 45000.0, "change_24h_pct": -1.0, "ts": "2026-12-18T14:59:00Z"}})
    raw.results["news"] = SourceResult(key="news", data={"headlines": [
        {"id": "a", "title": "Fed holds", "link": "https://x/a", "source": "Fed", "feed": "fed", "tier": 1,
         "published": "2026-12-18T14:00:00Z", "market_moving": True}], "per_feed": {}})
    raw.results["calendar"] = SourceResult(key="calendar", data={"events": [
        {"date": "2026-12-23", "time": "08:30", "name": "PCE", "category": "inflation", "importance": "high",
         "url": "https://bea", "when_utc": "2026-12-23T13:30:00Z", "hours_until": 118.5, "released": False}]})
    return raw


def test_quote_change_uses_prior_session_close(settings, now):
    raw = _raw(settings, now)
    q = build_quote(settings.instrument("spx"), raw, 30)
    prev = float(raw.daily["^GSPC"].iloc[-2])   # last bar is today (12-18), so prior close is 12-17
    assert q["prev_close"] == pytest.approx(prev, rel=1e-6)
    assert q["live"] is True
    assert len(q["spark"]) == 30


def test_quote_not_live_when_market_closed(settings):
    from datetime import datetime, timezone
    sat = datetime(2026, 12, 19, 16, 0, tzinfo=timezone.utc)
    raw = _raw(settings, sat)
    assert build_quote(settings.instrument("spx"), raw, 30)["live"] is False


def test_yield_quote_in_bp(settings, now):
    raw = _raw(settings, now)
    raw.daily["^TNX"] = series([49.0, 49.5])  # x10 quoting is normalized
    raw.last["^TNX"] = {"price": 50.0, "ts": "2026-12-18T14:55:00Z"}
    q = build_quote(settings.instrument("us10y"), raw, 30)
    assert q["price"] == pytest.approx(5.0)
    assert q["change_bp"] == pytest.approx(10.0)  # 5.00 - 4.90 (12-17 close; 12-18 bar is today)


def test_build_snapshot_and_facts(settings, now):
    snap, reg = build(settings, _raw(settings, now))
    ids = [f.id for f in reg.facts]
    assert len(ids) == len(set(ids))
    labels = " ".join(f.label for f in reg.facts)
    assert "S&P 500 RSI(14)" in labels
    assert "2s10s" in labels
    assert snap["rates"]["curve"]["spread_2s10s_bp"] == pytest.approx(20.0)
    assert snap["breadth"]["sectors_total"] == 11
    assert snap["headlines"][0]["fact_id"].startswith("N")
    assert snap["calendar"][0]["fact_id"].startswith("E")
    assert snap["crypto"]["btc"]["source"] == "coingecko"
    assert all(f.url for f in reg.facts)


def test_futures_change_ignores_contract_roll(settings):
    """Daily ES=F closes splice contracts at expiry; the change must come from one contract's
    5-minute series, measured from the last 4pm ET stock close."""
    from datetime import datetime, timezone
    sat = datetime(2026, 12, 19, 16, 0, tzinfo=timezone.utc)        # weekend: last close Fri 21:00Z
    raw = _raw(settings, sat)
    raw.daily["ES=F"] = series([7196.25, 7372.0])                     # Dec contract, then Mar (+2.44%)
    idx = pd.date_range("2026-12-18 20:50", periods=5, freq="5min", tz="UTC")   # 20:50..21:10Z
    raw.intraday["ES=F"] = pd.Series([7370.0, 7372.0, 7373.0, 7374.0, 7376.0], index=idx)
    raw.last["ES=F"] = {"price": 7376.0, "ts": "2026-12-18T21:10:00Z"}
    q = build_quote(settings.instrument("es"), raw, 30)
    assert q["change_basis"] == "since_close"
    assert q["prev_close"] == pytest.approx(7373.0)                   # the 21:00Z bar
    assert q["change_pct"] == pytest.approx((7376 / 7373 - 1) * 100, abs=1e-3)


def test_futures_fall_back_to_daily_without_intraday(settings, now):
    raw = _raw(settings, now)
    q = build_quote(settings.instrument("es"), raw, 30)
    assert q["change_basis"] == "prior_close" and q["change_pct"] is not None
