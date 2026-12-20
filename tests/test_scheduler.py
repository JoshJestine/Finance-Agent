"""Run-level guarantees: idempotent slots, gating, graceful degradation, never-blank dashboard."""
import re
from datetime import datetime, timedelta, timezone

import pytest

import agent.run as run_mod
from agent.config import Env
from agent.llm import LLMError, LLMResult
from agent.sources.base import SourceResult
from tests.test_indicators import _raw

NOW = datetime(2026, 12, 18, 15, 1, tzinfo=timezone.utc)


@pytest.fixture
def env(settings, tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return Env.from_environ(settings, {"DATA_DIR": str(tmp_path)})


@pytest.fixture
def fake_ingest(monkeypatch, settings):
    holder = {"fail_market": False}

    def _ingest(settings_, env_, session, now, **kw):
        raw = _raw(settings_, now)
        raw.results["yahoo"] = SourceResult(key="yahoo", status="failed" if holder["fail_market"] else "ok")
        if holder["fail_market"]:
            raw.daily, raw.last = {}, {}
        return raw
    monkeypatch.setattr(run_mod, "ingest", _ingest)
    monkeypatch.setattr(run_mod.stocks, "screen", lambda *a, **k: None)  # stock picks are tested separately
    return holder


def model_caller(snapshot_holder={}):
    """A fake Claude that cites the first real facts so validation passes."""
    def caller(prompt, system, schema, env, settings):
        ids = re.findall(r"^(F\d+) \|", prompt, re.M)[:4]
        ev = re.findall(r"^(E\d+) \|", prompt, re.M)[:1]
        data = {
            "outlook": "neutral", "confidence": 55, "horizon": "next session",
            "drivers": [{"claim": "Index level is recorded in the fact sheet.", "direction": "neutral", "fact_ids": [i]} for i in ids[:3]],
            "risks": [{"text": "Mixed signals across the fact sheet.", "fact_ids": [ids[0]]}],
            "catalysts": [{"event": "Scheduled data release", "when": "soon", "fact_ids": ev}] if ev else [],
            "summary": "Markets look balanced with mixed signals from trend and volatility.",
            "summary_fact_ids": ids[:2], "uncertainty_note": "Signals are mixed and could change quickly.",
        }
        return LLMResult(data, {"model": "claude-haiku-5-5", "input_tokens": 100, "output_tokens": 50})
    return caller


def test_first_run_publishes_everything(settings, env, fake_ingest, tmp_path):
    rec = run_mod.run(NOW, settings=settings, env=env, llm_caller=model_caller())
    assert rec["status"] in ("ok", "degraded") and rec["llm"]["ok"] is True
    for f in ("latest.json", "snapshot.json", "health.json", "history.json", "accuracy.json", "state.json"):
        assert (tmp_path / f).exists(), f
    latest = run_mod.Store(tmp_path).read("latest.json")
    assert latest["drivers"][0]["citations"][0]["url"]
    assert latest["model_status"]["available"] is True
    gen = latest["generation"]
    assert gen["model"] == "claude-haiku-5-5" and gen["attempts"] == 1
    assert gen["facts_available"] >= gen["facts_cited"] >= 3
    assert sum(gen["driver_directions"].values()) == len(latest["drivers"])
    assert gen["official"]["session_date"] and gen["official"]["benchmark"] == "SPY"
    assert gen["trigger"] == "no current outlook" and gen["previous"] is None


def test_same_slot_is_skipped(settings, env, fake_ingest):
    run_mod.run(NOW, settings=settings, env=env, llm_caller=model_caller())
    assert run_mod.run(NOW + timedelta(minutes=5), settings=settings, env=env)["status"] == "skipped"
    assert run_mod.run(NOW + timedelta(minutes=5), force=True, settings=settings, env=env,
                       llm_caller=model_caller())["status"] != "skipped"


def test_unchanged_data_skips_model(settings, env, fake_ingest):
    run_mod.run(NOW, settings=settings, env=env, llm_caller=model_caller())
    calls = []

    def counting(*a):
        calls.append(1)
        return model_caller()(*a)
    rec = run_mod.run(NOW + timedelta(minutes=15), settings=settings, env=env, llm_caller=counting)
    assert rec["llm"]["called"] is False and rec["llm"]["reason"] == "no material change" and not calls
    latest = run_mod.Store(env.data_dir).read("latest.json")
    assert latest["last_checked_at"] > latest["generated_at"]
    assert latest["last_check_reason"] == "no material change"


def test_rate_limit_keeps_last_outlook_and_cools_down(settings, env, fake_ingest, tmp_path):
    run_mod.run(NOW, settings=settings, env=env, llm_caller=model_caller())
    store = run_mod.Store(tmp_path)
    before = store.read("latest.json")

    def limited(*a):
        raise LLMError("rate_limit", "You've hit your session limit")
    rec = run_mod.run(NOW + timedelta(minutes=15), force=True, settings=settings, env=env, llm_caller=limited)
    after = store.read("latest.json")
    assert rec["llm"]["error_kind"] == "rate_limit" and rec["status"] == "degraded"
    assert after["summary"] == before["summary"], "dashboard must keep the last valid outlook"
    assert after["model_status"]["available"] is False
    # next run inside the cooldown does not call the model
    rec2 = run_mod.run(NOW + timedelta(minutes=30), settings=settings, env=env, llm_caller=limited)
    assert rec2["llm"]["called"] is False and "cooldown" in rec2["llm"]["reason"]


def test_market_outage_keeps_previous_snapshot(settings, env, fake_ingest, tmp_path):
    run_mod.run(NOW, settings=settings, env=env, llm_caller=model_caller())
    fake_ingest["fail_market"] = True
    rec = run_mod.run(NOW + timedelta(minutes=15), settings=settings, env=env, llm_caller=model_caller())
    store = run_mod.Store(tmp_path)
    assert rec["status"] == "failed" and rec["llm"]["called"] is False
    snap = store.read("snapshot.json")
    assert snap["stale"] is True and snap["groups"], "previous snapshot is kept, marked stale"
    assert store.read("latest.json")["summary"]
    assert store.read("health.json")["runs"][0]["status"] == "failed"


def test_llm_disabled_marks_outlook(settings, tmp_path, fake_ingest, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    on = Env.from_environ(settings, {"DATA_DIR": str(tmp_path)})
    run_mod.run(NOW, settings=settings, env=on, llm_caller=model_caller())
    off = Env.from_environ(settings, {"DATA_DIR": str(tmp_path), "LLM_ENABLED": "false"})
    rec = run_mod.run(NOW + timedelta(minutes=15), settings=settings, env=off)
    assert "disabled" in rec["llm"]["reason"]
    assert run_mod.Store(tmp_path).read("latest.json")["model_status"]["kind"] == "disabled"


def test_health_history_is_capped(settings, env, fake_ingest, tmp_path):
    for i in range(settings.retention.health_runs + 5):
        run_mod.run(NOW + timedelta(minutes=15 * i), settings=settings, env=env, llm_caller=model_caller())
    assert len(run_mod.Store(tmp_path).read("health.json")["runs"]) == settings.retention.health_runs


def test_display_policy_hides_restricted_sources(settings):
    s = settings.model_copy(deep=True)
    s.sources["yahoo"].public_display = False
    snap = {"groups": {"index": [{"source": "yahoo", "price": 1.0, "spark": [1]}, {"source": "coingecko", "price": 2.0}]}}
    out = run_mod.apply_display_policy(snap, s)
    assert out["groups"]["index"][0]["price"] is None and out["groups"]["index"][0]["hidden"]
    assert out["groups"]["index"][1]["price"] == 2.0


def test_scorecard_published_and_graded_alongside_ai(settings, env, fake_ingest, tmp_path):
    pre_open = NOW - timedelta(hours=2)          # 08:01 ET: calls made now are graded on today's session
    run_mod.run(pre_open, settings=settings, env=env, llm_caller=model_caller())
    store = run_mod.Store(tmp_path)
    card = store.read("scorecard.json")
    assert -100 <= card["composite"] <= 100 and card["groups"] and len(card["history"]) == 1
    latest = store.read("latest.json")
    assert any(f["source"] == "indicators" and "scorecard" in f["label"].lower() for f in latest["facts"])
    assert latest["generation"]["scorecard"]["composite"] == card["composite"]
    acc = store.read("accuracy.json")
    assert "windows" in acc["scorecard"] and acc["comparison"][0]["scorecard"]["outlook"] == card["direction"]
    # a second run in the same hour updates the hourly point instead of adding one
    run_mod.run(pre_open + timedelta(minutes=15), settings=settings, env=env, llm_caller=model_caller())
    assert len(store.read("scorecard.json")["history"]) == 1


def test_model_lockout_marks_runs_degraded(settings, env, fake_ingest, tmp_path):
    run_mod.run(NOW, settings=settings, env=env, llm_caller=model_caller())

    def refused(*a):
        raise LLMError("auth", "API Error: 403 Your role does not include access to this feature.")
    run_mod.run(NOW + timedelta(minutes=15), force=True, settings=settings, env=env, llm_caller=refused)
    rec = run_mod.run(NOW + timedelta(minutes=30), settings=settings, env=env, llm_caller=refused)
    assert rec["llm"]["called"] is False and rec["status"] == "degraded"
    assert rec["model_unavailable"] == "auth"
    assert run_mod.Store(tmp_path).read("scorecard.json")["generated_at"], "scorecard keeps updating"


def test_retry_model_lifts_backoff_once(settings, env, fake_ingest, tmp_path):
    run_mod.run(NOW, settings=settings, env=env, llm_caller=model_caller())

    def refused(*a):
        raise LLMError("auth", "API Error: 403 Your role does not include access to this feature.")
    run_mod.run(NOW + timedelta(minutes=15), force=True, settings=settings, env=env, llm_caller=refused)
    later = NOW + timedelta(minutes=30)
    assert run_mod.run(later, settings=settings, env=env, llm_caller=model_caller())["llm"]["called"] is False
    rec = run_mod.run(later, retry_model=True, settings=settings, env=env, llm_caller=model_caller())
    assert rec["llm"]["called"] is True and rec["status"] == "ok"
    assert not run_mod.Store(tmp_path).read("state.json")["cooldown"].get("until")
