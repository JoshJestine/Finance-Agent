"""One scheduled run: ingest -> snapshot -> gate -> (maybe) model -> score -> publish JSON.

Idempotent per 15-minute slot; never leaves the dashboard without an outlook (the last valid one
is kept and labelled stale when the model is unavailable)."""
from __future__ import annotations

import logging
import time
import traceback
from datetime import datetime, timezone
from typing import Callable

from agent import __version__, gate, scoring
from agent.analysis import AnalysisResult, fake_generate, generate
from agent.config import Env, Settings, get_settings
from agent.ingest import RawData, ingest
from agent.llm import LLMError
from agent.logging_setup import log, redact
from agent.market_clock import session_info, slot_key, utcnow_iso
from agent.snapshot import build
from agent.store import Store, older_than

logger = logging.getLogger(__name__)
HISTORY_FILE = "archive/outlooks.jsonl"
MARKET_SOURCES = ("yahoo", "stooq")


def apply_display_policy(snapshot: dict, settings: Settings) -> dict:
    """Blank out values from sources whose licence forbids public display."""
    hidden = {k for k, v in settings.sources.items() if not v.public_display}
    if not hidden:
        return snapshot
    for items in snapshot.get("groups", {}).values():
        for q in items:
            if q.get("source") in hidden:
                q.update(price=None, prev_close=None, change_pct=None, change_bp=None, spark=[], hidden=True)
    return snapshot


def _sources_registry(settings: Settings) -> dict:
    return {k: v.model_dump() for k, v in settings.sources.items()}


def _history_entry(result: AnalysisResult, now: datetime, session_state: str) -> dict:
    o = result.outlook
    return {
        "generated_at": utcnow_iso(now), "outlook": o.outlook, "confidence": o.confidence,
        "horizon": o.horizon, "summary": o.summary[:400], "model": result.meta.get("model"),
        "session": session_state,
    }


def run(now: datetime | None = None, *, force: bool = False, fake_llm: bool = False,
        settings: Settings | None = None, env: Env | None = None,
        yahoo_downloader=None, llm_caller: Callable | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    settings = settings or get_settings()
    env = env or Env.from_environ(settings)
    store = Store(env.data_dir)
    state = store.read("state.json", {}) or {}
    slot = slot_key(now, settings.slot_minutes)
    started = time.perf_counter()

    if state.get("last_slot") == slot and not force:
        log(logger, logging.INFO, "slot already processed; skipping", slot=slot)
        return {"status": "skipped", "slot": slot}

    session = session_info(now)
    run_rec = {"slot": slot, "started_at": utcnow_iso(now), "session": session.state, "status": "ok",
               "llm": {"called": False}}
    health = store.read("health.json", {}) or {}
    try:
        raw: RawData = ingest(settings, env, session, now, yahoo_downloader=yahoo_downloader)
        market_ok = any(raw.results.get(k) and raw.results[k].ok for k in MARKET_SOURCES)
        snapshot, reg = build(settings, raw)
        failed = [k for k, r in raw.results.items() if r.status == "failed"]
        if failed:
            run_rec["status"] = "degraded"
        run_rec["sources_failed"] = failed

        latest = store.read("latest.json") or None
        has_outlook = bool(latest and latest.get("outlook"))

        # ---- model call (gated) -------------------------------------------------
        fp = gate.fingerprint(snapshot, settings)
        if not market_ok:
            call, reason = False, "no market data this run"
        elif not env.llm_enabled and not fake_llm:
            call, reason = False, "LLM disabled (LLM_ENABLED=false)"
        else:
            call, reason = gate.decide(state, fp, session.state, now, settings, has_outlook, force=force)
        run_rec["llm"] = {"called": call, "reason": reason}
        if latest and not env.llm_enabled and not fake_llm:
            latest["model_status"] = {"available": False, "kind": "disabled", "since": utcnow_iso(now)}
            store.write("latest.json", latest)

        if call:
            previous = ({"outlook": latest["outlook"], "confidence": latest["confidence"],
                         "generated_at": latest["generated_at"]} if has_outlook else None)
            try:
                if fake_llm:
                    result = fake_generate(snapshot, reg, previous, env, settings)
                else:
                    result = generate(snapshot, reg, previous, env, settings,
                                      **({"caller": llm_caller} if llm_caller else {}))
            except LLMError as exc:
                gate.register_failure(state, exc.kind, str(exc), now, settings)
                run_rec["llm"].update(ok=False, error_kind=exc.kind, error=redact(str(exc))[:200])
                run_rec["status"] = "degraded"
                if latest:
                    latest["model_status"] = {"available": False, "since": state["cooldown"].get("last_error_at"),
                                              "kind": exc.kind, "retry_after": state["cooldown"].get("until")}
                    store.write("latest.json", latest)
            else:
                gate.register_success(state, fp, now)
                run_rec["llm"].update(ok=True, **{k: result.meta.get(k) for k in
                                                  ("model", "attempts", "input_tokens", "output_tokens", "citation_repairs")})
                latest = {
                    **result.resolved,
                    "generated_at": utcnow_iso(now),
                    "model": result.meta.get("model"),
                    "is_placeholder": fake_llm,
                    "session": session.to_dict(),
                    "data_as_of": snapshot["generated_at"],
                    "model_status": {"available": True},
                    "facts": reg.to_list(),
                    "sources": _sources_registry(settings),
                    "disclaimer": "Informational only; not investment advice. Outlooks are probabilistic and often wrong.",
                }
                store.write("latest.json", latest)
                store.append_line(HISTORY_FILE, _history_entry(result, now, session.state))
                if not fake_llm:
                    scoring.record_candidate(store, latest, now, result.meta.get("model") or "")

        # ---- scoring ---------------------------------------------------------------
        bench = settings.instrument(settings.scoring.benchmark.lower())
        closes = raw.daily.get(bench.symbol if bench else settings.scoring.benchmark)
        run_rec["scored"] = scoring.score_pending(store, closes, now, settings)
        store.write("accuracy.json", scoring.summarize(store, now, settings))

        # ---- publish snapshot ------------------------------------------------------
        if market_ok:
            store.write("snapshot.json", apply_display_policy(snapshot, settings))
        else:
            run_rec["status"] = "failed"
            prev = store.read("snapshot.json")
            if prev:
                prev["stale"] = True
                store.write("snapshot.json", prev)

        sources = {}
        for k, r in raw.results.items():
            info = settings.sources.get(k)
            meta = {"name": info.name, "url": info.url, "license": info.license} if info else {"name": k}
            sources[k] = {**r.health(), **meta}
        health["sources"] = sources
    except Exception as exc:  # noqa: BLE001 - record the failure, then surface it
        run_rec["status"] = "failed"
        run_rec["error"] = redact(f"{type(exc).__name__}: {exc}")[:300]
        log(logger, logging.ERROR, "run failed", error=run_rec["error"], tb=redact(traceback.format_exc())[-1500:])
        _finish(store, state, health, run_rec, now, started, settings, env, slot)
        raise
    _finish(store, state, health, run_rec, now, started, settings, env, slot)
    return run_rec


def _finish(store: Store, state: dict, health: dict, run_rec: dict, now: datetime, started: float,
            settings: Settings, env: Env, slot: str) -> None:
    run_rec["duration_ms"] = int((time.perf_counter() - started) * 1000)
    run_rec["finished_at"] = utcnow_iso()
    runs = [run_rec] + list(health.get("runs") or [])
    health["runs"] = runs[: settings.retention.health_runs]
    health["agent"] = {
        "version": __version__,
        "last_run_at": run_rec["started_at"],
        "last_status": run_rec["status"],
        "last_success_at": run_rec["started_at"] if run_rec["status"] != "failed"
        else (health.get("agent") or {}).get("last_success_at"),
        "llm_enabled": env.llm_enabled,
        "model_alias": env.claude_model,
        "cooldown": state.get("cooldown") or {},
        "schedule": "every 15 minutes (GitHub Actions cron; may be delayed under load)",
        "stale_after_minutes": settings.freshness.stale_after_minutes,
        "alert_after_minutes": settings.freshness.alert_after_minutes,
    }
    store.write("health.json", health)

    # Retention + website history (last 30 days only)
    store.prune_lines(HISTORY_FILE, older_than(settings.retention.outlook_history_days, now))
    recent = [r for r in store.read_lines(HISTORY_FILE) if older_than(30, now)(r)]
    store.write("history.json", {"generated_at": utcnow_iso(now), "outlooks": recent[-500:]})

    state["last_slot"] = slot
    state["last_run_at"] = run_rec["started_at"]
    store.write("state.json", state, indent=1)
    log(logger, logging.INFO, "run finished", slot=slot, status=run_rec["status"],
        llm=run_rec["llm"].get("reason"), duration_ms=run_rec["duration_ms"])
