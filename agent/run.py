"""One scheduled run: ingest -> snapshot -> gate -> (maybe) model -> score -> publish JSON.

Idempotent per 15-minute slot; never leaves the dashboard without an outlook (the last valid one
is kept and labelled stale when the model is unavailable)."""
from __future__ import annotations

import logging
import os
import time
import traceback
from datetime import datetime, timezone
from typing import Callable

from agent import __version__, gate, scorecard, scoring
from agent.analysis import AnalysisResult, fake_generate, generate
from agent.config import Env, Settings, get_settings
from agent.ingest import RawData, ingest
from agent.llm import LLMError
from agent.logging_setup import log, redact
from agent.market_clock import session_info, slot_key, target_session_for_prediction, utcnow_iso
from agent.snapshot import build
from agent.store import Store, older_than

logger = logging.getLogger(__name__)
HISTORY_FILE = "archive/outlooks.jsonl"
SCORECARD_FILE = "archive/scorecard.jsonl"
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


def _cited(resolved: dict) -> list[dict]:
    cites = list(resolved.get("summary_citations") or [])
    for key in ("drivers", "risks", "catalysts"):
        for item in resolved.get(key) or []:
            cites.extend(item.get("citations") or [])
    return cites


def _generation(result: AnalysisResult, reg, reason: str, session_state: str, previous: dict | None,
                official: dict | None, target: str, env: Env, settings: Settings,
                card: dict | None = None) -> dict:
    """What the dashboard needs to explain how this outlook was produced (no prompt text, no secrets)."""
    cites = _cited(result.resolved)
    directions = {"bullish": 0, "neutral": 0, "bearish": 0}
    for d in result.outlook.drivers:
        directions[d.direction] = directions.get(d.direction, 0) + 1
    m = result.meta
    return {
        "model": m.get("model"), "model_alias": env.claude_model, "effort": env.claude_effort,
        "attempts": m.get("attempts"), "input_tokens": m.get("input_tokens"), "output_tokens": m.get("output_tokens"),
        "duration_ms": m.get("duration_ms"), "citation_repairs": m.get("citation_repairs", 0),
        "trigger": reason, "session_state": session_state,
        "facts_available": len(reg.facts), "facts_cited": len({c["id"] for c in cites}),
        "sources_cited": sorted({c.get("source") for c in cites if c.get("source")}),
        "driver_directions": directions,
        "previous": previous,
        "official": {
            "session_date": target, "is_official": official is not None,
            "benchmark": settings.scoring.benchmark, "neutral_band_pct": settings.scoring.neutral_band_pct,
        },
        "scorecard": None if not card else {
            "composite": card["composite"], "label": card["label"], "direction": card["direction"],
            "agrees": card["direction"] == result.outlook.outlook,
            "disagreement": scorecard.disagreement(result.outlook.outlook, card, settings),
        },
    }


def _publish_scorecard(store: Store, card: dict, now: datetime, settings: Settings) -> None:
    """Current card plus a 30-day hourly history for the charts (full history kept in the archive)."""
    row = {"t": utcnow_iso(now), "composite": card["composite"], "direction": card["direction"],
           "session": card["session"], "groups": {g["key"]: g["score"] for g in card["groups"]}}
    keep = older_than(settings.retention.outlook_history_days, now, field="t")
    rows = [r for r in store.read_lines(SCORECARD_FILE) if keep(r)]
    if rows and rows[-1]["t"][:13] == row["t"][:13]:
        rows[-1] = row                       # one point per hour: the latest reading in that hour
    else:
        rows.append(row)
    store.write_lines(SCORECARD_FILE, rows)
    recent = older_than(30, now, field="t")
    store.write("scorecard.json", {**card, "history": [r for r in rows if recent(r)]})


def run(now: datetime | None = None, *, force: bool = False, fake_llm: bool = False,
        retry_model: bool = False, settings: Settings | None = None, env: Env | None = None,
        yahoo_downloader=None, llm_caller: Callable | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    settings = settings or get_settings()
    env = env or Env.from_environ(settings)
    store = Store(env.data_dir)
    state = store.read("state.json", {}) or {}
    slot = slot_key(now, settings.slot_minutes)
    started = time.perf_counter()

    if retry_model:
        # Manual "retry the model now" (e.g. after rotating the token): lift the current back-off
        # once, but keep the failure count so a repeat failure still backs off for a long time.
        force = True
        if (state.get("cooldown") or {}).get("until"):
            state["cooldown"] = {**state["cooldown"], "until": None}
            log(logger, logging.INFO, "cooldown lifted for a manual model retry")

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
        card = scorecard.compute(snapshot, settings) if market_ok else None
        if card:
            scorecard.add_facts(card, reg)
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
        if latest and not call:
            # The outlook was re-examined against fresh data and kept: say so, so it doesn't look abandoned.
            latest["last_checked_at"] = utcnow_iso(now)
            latest["last_check_reason"] = reason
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
                official = (scoring.record_candidate(store, {"outlook": result.outlook.outlook,
                                                             "confidence": result.outlook.confidence},
                                                     now, result.meta.get("model") or "")
                            if not fake_llm else None)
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
                    "last_checked_at": utcnow_iso(now),
                    "last_check_reason": reason,
                    "generation": _generation(result, reg, reason, session.state, previous, official,
                                              target_session_for_prediction(now), env, settings, card),
                }
                store.write("latest.json", latest)
                store.append_line(HISTORY_FILE, _history_entry(result, now, session.state))

        # ---- scoring ---------------------------------------------------------------
        bench = settings.instrument(settings.scoring.benchmark.lower())
        closes = raw.daily.get(bench.symbol if bench else settings.scoring.benchmark)
        if card:
            scoring.record_candidate(store, {"outlook": card["direction"], "confidence": card["confidence_equivalent"]},
                                     now, "scorecard", file=scoring.SC_PRED_FILE, extra={"composite": card["composite"]})
            _publish_scorecard(store, card, now, settings)
        run_rec["scored"] = scoring.score_pending(store, closes, now, settings)
        scoring.score_pending(store, closes, now, settings, file=scoring.SC_PRED_FILE)
        accuracy = scoring.summarize(store, now, settings)
        sc_acc = scoring.summarize(store, now, settings, file=scoring.SC_PRED_FILE)
        accuracy["scorecard"] = {k: sc_acc[k] for k in ("windows", "pending")}
        accuracy["comparison"] = scoring.compare(store)
        store.write("accuracy.json", accuracy)
        if card:
            run_rec["scorecard"] = {"composite": card["composite"], "direction": card["direction"]}

        # The run itself can succeed while the model is locked out: report that as degraded so it is
        # visible in the status panel and the Actions log, not hidden behind a green run.
        cd = state.get("cooldown") or {}
        if env.llm_enabled and gate.in_cooldown(state, now)[0] and run_rec["status"] == "ok":
            run_rec["status"] = "degraded"
            run_rec["model_unavailable"] = cd.get("last_error_kind")
        if cd.get("last_error_kind") == "auth" and gate.in_cooldown(state, now)[0] and os.environ.get("GITHUB_ACTIONS"):
            print("::error title=Claude access refused::The model call was refused (auth). "
                  "Check the CLAUDE_CODE_OAUTH_TOKEN secret and that your Claude organization allows Claude Code. "
                  "The site keeps showing the last valid outlook plus the live scorecard.", flush=True)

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
        "schedule": "every 15 minutes (heartbeat dispatch, cron backup)",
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
