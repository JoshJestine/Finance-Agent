"""S&P 500 stock screen, AI pick validation, predicted closes and grading."""
import re
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

import agent.run as run_mod
from agent import stocks
from agent.analysis import pick_problems
from agent.config import Env
from agent.llm import LLMResult
from agent.market_clock import session_info
from agent.schema import Outlook
from agent.snapshot import FactRegistry
from agent.store import Store
from tests.test_scheduler import NOW, fake_ingest, model_caller  # noqa: F401 - fixtures

REAL_SCREEN = stocks.screen   # the scheduler fixture stubs stocks.screen; keep the real one
N = 40
UNIVERSE = [{"ticker": f"T{i:02d}" if i != 3 else "BRK.B", "symbol": f"T{i:02d}" if i != 3 else "BRK-B",
             "name": f"Company {i}", "sector": "Tech" if i % 2 else "Energy", "industry": ""} for i in range(N)]


def _daily(syms):
    idx = pd.bdate_range(end="2026-12-17", periods=280)
    rng = np.random.default_rng(7)
    out = {}
    for i, s in enumerate(syms):
        drift = 0.0003 if s == "SPY" else 0.003 - i * 0.00015
        closes = 100 * np.cumprod(1 + rng.normal(drift, 0.01, len(idx)))
        if i in (30, 31):  # recent volatility spike
            closes[-20:] *= 1 + rng.normal(0, 0.08, 20)
        out[s] = closes
    return idx, out


def downloader(**kw):
    """Daily bars with a different drift per stock (T00 strongest ... T39 weakest), plus SPY.
    Intraday bars continue from each stock's last daily close."""
    syms = kw["tickers"]
    idx, daily = _daily(syms)
    if kw["interval"] != "1d":
        idx = pd.date_range(end="2026-12-18 14:55", periods=12, freq="5min", tz="UTC")
        daily = {s: np.full(len(idx), v[-1] * 1.002) for s, v in daily.items()}
    cols, data = [], []
    for s in syms:
        for fld in ("Close", "Volume"):
            cols.append((s, fld))
            data.append(daily[s] if fld == "Close" else np.full(len(idx), 1e6))
    return pd.DataFrame(np.array(data).T, index=idx, columns=pd.MultiIndex.from_tuples(cols))


def info(sym):
    return {"targetMeanPrice": 150.0, "recommendationKey": "buy", "numberOfAnalystOpinions": 12}


def news(sym, now):
    return [{"title": f"{sym} wins a contract", "link": f"https://example.com/{sym}", "source": "Yahoo Finance",
             "published": "2026-12-18T12:00:00Z"}]


@pytest.fixture
def screen_now(settings, tmp_path):
    store = Store(tmp_path)
    return stocks.screen(settings, store, session_info(NOW), NOW, downloader=downloader, info_fetcher=info,
                         news_fetcher=news, universe=UNIVERSE)


def test_screen_scores_and_shortlists(screen_now, settings):
    sc = screen_now
    assert sc.results["stocks"].ok and sc.live
    assert sc.metrics["score"].between(-100, 100).all()
    roles = [r["role"] for r in sc.shortlist]
    assert roles.count("strong") == settings.stocks.buy_candidates
    assert roles.count("weak") == settings.stocks.weak_candidates
    strong = {r["ticker"] for r in sc.shortlist if r["role"] == "strong"}
    assert "T00" in strong and "T39" not in strong
    assert {r["ticker"] for r in sc.shortlist} <= {u["ticker"] for u in UNIVERSE}, "only S&P 500 members"
    assert "SPY" not in {r["ticker"] for r in sc.shortlist}
    assert sc.shortlist[0]["target"] == 150.0 and sc.shortlist[0]["headlines"]


def test_history_is_cached_between_runs(screen_now, settings, tmp_path):
    calls = []

    def counting(**kw):
        calls.append(kw["interval"])
        return downloader(**kw)
    stocks.screen(settings, Store(tmp_path), session_info(NOW), NOW + timedelta(minutes=15), downloader=counting,
                  info_fetcher=info, news_fetcher=news, universe=UNIVERSE)
    assert calls == ["5m"], "daily history reused; only live prices fetched while open"


def test_facts_carry_numbers_the_ai_can_cite(screen_now, settings):
    reg = FactRegistry()
    stocks.add_facts(screen_now, reg, settings)
    s = [f for f in reg.facts if f.id.startswith("S")]
    assert len(s) == len(screen_now.shortlist)
    assert "stock score" in s[0].value and "analyst target 150.00" in s[0].value
    assert all(r.get("fact_id") for r in screen_now.shortlist)
    assert any(f.kind == "stock_news" for f in reg.facts)


def test_predicted_close_formula():
    r = {"price": 100.0, "vol20": 2.0, "beta": 1.5, "score": 80}
    p = stocks.predict(r, market_pct=0.4, frac=1.0)
    # 1.5 x 0.4 + 0.8 x 0.25 x 2.0 = 0.6 + 0.4 = +1.0%
    assert p["expected_pct"] == 1.0 and p["predicted"] == 101.0
    assert p["low"] == 99.0 and p["high"] == 103.0
    half = stocks.predict(r, 0.4, 0.25)
    assert half["expected_pct"] == 0.25 and half["range_pct"] == 1.0
    # an avoid "likely to fall" points the stock's own move down even when its score is positive
    down = stocks.predict(r, 0.4, 1.0, stocks.call_sign("avoid", "likely to fall"))
    assert down["expected_pct"] == pytest.approx(0.2) and down["predicted"] < 101
    flat = stocks.predict({**r, "score": 10}, 0.0, 1.0, stocks.call_sign("avoid", "too uncertain"))
    assert flat["predicted"] == 100.0
    weak_buy = stocks.predict({**r, "score": -10}, 0.0, 1.0, 1)   # conviction floor of 30
    assert weak_buy["expected_pct"] == pytest.approx(0.15)


def test_market_move_from_outlook(settings):
    assert stocks.market_move("bullish", 75, settings) == pytest.approx(0.5)
    assert stocks.market_move("bearish", 60, settings) == pytest.approx(-0.2)
    assert stocks.market_move("neutral", 90, settings) == 0


def _outlook(buy, avoid):
    base = {"outlook": "neutral", "confidence": 55, "horizon": "next session",
            "drivers": [{"claim": "Index level is recorded.", "direction": "neutral", "fact_ids": ["F1"]}] * 3,
            "risks": [{"text": "Mixed signals today.", "fact_ids": ["F1"]}], "summary": "Balanced market with mixed signals.",
            "summary_fact_ids": ["F1"], "uncertainty_note": "Signals are mixed."}
    return Outlook.model_validate({**base, "buy": buy, "avoid": avoid})


def test_pick_validation(screen_now, settings):
    reg = FactRegistry()
    stocks.add_facts(screen_now, reg, settings)
    look = screen_now.lookup()
    rows = screen_now.shortlist
    buy = [{"ticker": rows[0]["ticker"], "reason": "Strongest trend on the screen.", "fact_ids": [rows[0]["fact_id"]]}]
    avoid = [{"ticker": r["ticker"], "reason": "Weakest trend on the screen.", "kind": "likely to fall",
              "fact_ids": [r["fact_id"]]} for r in rows[-5:]]
    assert pick_problems(_outlook(buy, avoid), look) == []
    outside = [{"ticker": "TSLA", "reason": "Not on the shortlist at all.", "fact_ids": ["S1"]}]
    assert any("not in the stock shortlist" in p for p in pick_problems(_outlook(outside, avoid), look))
    assert any("exactly 5" in p for p in pick_problems(_outlook(buy, avoid[:3]), look))
    wrong_cite = [{**buy[0], "fact_ids": [rows[1]["fact_id"]]}]
    assert any("its own stock fact" in p for p in pick_problems(_outlook(wrong_cite, avoid), look))
    dup = avoid[:4] + [{**avoid[0], "ticker": rows[0]["ticker"], "fact_ids": [rows[0]["fact_id"]]}]
    assert any("more than once" in p for p in pick_problems(_outlook(buy, dup), look))
    assert look["BRK-B"] is look.get("BRK.B", look["BRK-B"])


def test_record_and_grade_picks(tmp_path):
    store = Store(tmp_path)
    pick = {"ticker": "T00", "symbol": "T00", "side": "buy", "kind": None, "base": 100, "predicted": 101,
            "low": 99, "high": 103}
    avoid = {**pick, "ticker": "T01", "symbol": "T01", "side": "avoid", "predicted": 99, "low": 97, "high": 101}
    pre = datetime(2026, 12, 18, 13, 0, tzinfo=timezone.utc)      # 8:00 ET, before the open
    assert stocks.record_picks(store, {"buy": [pick], "avoid": [avoid]}, "2026-12-18", pre, "ai")
    later = datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc)    # during the session: can't replace
    assert not stocks.record_picks(store, {"buy": [{**pick, "predicted": 120}], "avoid": []}, "2026-12-18", later, "ai")
    idx = pd.to_datetime(["2026-12-17", "2026-12-18"])
    closes = pd.DataFrame({"T00": [100.0, 102.0], "T01": [100.0, 98.0], "SPY": [100.0, 100.5]}, index=idx)
    assert stocks.score_picks(store, closes, datetime(2026, 12, 18, 21, 45, tzinfo=timezone.utc)) == 2
    s = stocks.picks_summary(store)
    assert s["all"]["buy"]["right_rate"] == 100 and s["all"]["avoid"]["right_rate"] == 100
    rows = {r["ticker"]: r for r in s["last_session"]["rows"]}
    assert rows["T00"]["in_range"] is True and rows["T00"]["error_pct"] == pytest.approx(-0.98, abs=0.01)


def test_run_publishes_ai_picks_with_predicted_closes(settings, tmp_path, fake_ingest, monkeypatch):  # noqa: F811
    env = Env.from_environ(settings, {"DATA_DIR": str(tmp_path)})

    def screener(settings_, store, session, now):
        return REAL_SCREEN(settings_, store, session, now, downloader=downloader, info_fetcher=info,
                             news_fetcher=news, universe=UNIVERSE)

    base = model_caller()

    def caller(prompt, system, schema, env_, settings_):
        assert "STOCK SHORTLIST" in prompt
        res = base(prompt, system, schema, env_, settings_)
        rows = re.findall(r"^(S\d+) \| (\S+) .*\[screen: (\w+)", prompt, re.M)
        strong = [r for r in rows if r[2] == "strongest"][:2]
        weak = [r for r in rows if r[2] != "strongest"][:5]
        res.data["buy"] = [{"ticker": t, "reason": "Leads the screen on trend.", "fact_ids": [i]} for i, t, _ in strong]
        res.data["avoid"] = [{"ticker": t, "reason": "Lags the screen on trend.", "kind": "likely to fall",
                              "fact_ids": [i]} for i, t, _ in weak]
        return res
    rec = run_mod.run(NOW, settings=settings, env=env, llm_caller=caller, screener=screener)
    assert rec["llm"]["ok"] is True
    latest = Store(tmp_path).read("latest.json")
    picks = latest["picks"]
    assert len(picks["buy"]) == 2 and len(picks["avoid"]) == 5
    b = picks["buy"][0]
    assert b["url"].startswith("https://finance.yahoo.com/quote/") and b["low"] < b["predicted"] < b["high"]
    assert b["citations"] and "buy" not in latest and "disclaimer" not in latest
    page = Store(tmp_path).read("stocks.json")
    assert page["screen_picks"]["buy"] and page["quotes"]["T00"][0] > 0 and page["shortlist"]
    assert Store(tmp_path).read_lines(stocks.PICKS_FILE), "AI picks recorded for grading"
