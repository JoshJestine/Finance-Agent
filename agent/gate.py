"""Decide whether this run should spend a model call.

* Materiality: a fingerprint of bucketed market values; the model is only called when a bucket
  moves, a new market-moving headline appears, a catalyst approaches or is released, the session
  changes, or the current outlook is older than the max age.
* Usage limits: after a rate-limit/usage-cap/auth/timeout failure, back off exponentially
  (30m, 1h, 2h ... capped) and skip model calls until the cooldown expires.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

from agent.config import Settings
from agent.market_clock import minutes_since, parse_iso, utcnow_iso

COOLDOWN_KINDS = {"rate_limit", "auth", "timeout"}


def _bucket(v: float | None, size: float) -> int | None:
    return None if v is None else int(math.floor(v / size))


def _q(snapshot: dict, key: str) -> dict | None:
    for items in snapshot.get("groups", {}).values():
        for q in items:
            if q["key"] == key:
                return q
    return None


def fingerprint(snapshot: dict, settings: Settings) -> dict:
    g = settings.gate

    def chg(key: str, size: float):
        q = _q(snapshot, key)
        return _bucket(q.get("change_pct") if q else None, size)

    vix = _q(snapshot, "vix")
    tnx = _q(snapshot, "us10y")
    moving = [h["id"] for h in snapshot.get("headlines", []) if h.get("market_moving")][:5]
    near = sorted(f"{e['name']}|{'released' if e['released'] else 'pending'}"
                  for e in snapshot.get("calendar", [])
                  if e.get("importance") == "high" and -2 <= e.get("hours_until", 99) <= 24)
    return {
        "session": snapshot["session"]["state"],
        "spx": chg("spx", g.index_return_pct),
        "ndx": chg("ndx", g.index_return_pct),
        "es": chg("es", g.index_return_pct),
        "vix": _bucket(vix["price"] if vix else None, g.vix_points),
        "us10y": _bucket(tnx["price"] * 100 if tnx else None, g.yield_bp),
        "dxy": chg("dxy", g.macro_pct),
        "wti": chg("wti", g.macro_pct),
        "headlines": sorted(moving),
        "catalysts": near,
    }


def diff(old: dict | None, new: dict) -> list[str]:
    if not old:
        return ["no previous fingerprint"]
    changed = []
    for k, v in new.items():
        if k == "headlines":
            fresh = set(v) - set(old.get(k) or [])
            if fresh:
                changed.append(f"{len(fresh)} new market-moving headline(s)")
        elif old.get(k) != v:
            changed.append(f"{k}: {old.get(k)} -> {v}")
    return changed


def in_cooldown(state: dict, now: datetime) -> tuple[bool, str | None]:
    cd = state.get("cooldown") or {}
    until = cd.get("until")
    if until and parse_iso(until) > now:
        return True, until
    return False, None


def register_failure(state: dict, kind: str, message: str, now: datetime, settings: Settings) -> dict:
    cd = dict(state.get("cooldown") or {})
    cd["failures"] = int(cd.get("failures", 0)) + 1
    cd["last_error_kind"] = kind
    cd["last_error"] = message[:200]
    cd["last_error_at"] = utcnow_iso(now)
    if kind in COOLDOWN_KINDS:
        mins = min(settings.llm.cooldown_base_minutes * 2 ** (cd["failures"] - 1), settings.llm.cooldown_max_minutes)
        cd["until"] = utcnow_iso(now + timedelta(minutes=mins))
        cd["minutes"] = mins
    state["cooldown"] = cd
    return state


def register_success(state: dict, fp: dict, now: datetime) -> dict:
    state["cooldown"] = {}
    state["gate"] = {"fingerprint": fp, "last_llm_at": utcnow_iso(now)}
    return state


def decide(state: dict, fp: dict, session_state: str, now: datetime, settings: Settings,
           has_outlook: bool, force: bool = False) -> tuple[bool, str]:
    """Return (call_model, reason)."""
    cooling, until = in_cooldown(state, now)
    if cooling:
        return False, f"cooldown until {until} after {state['cooldown'].get('last_error_kind')}"
    if force:
        return True, "forced"
    if not has_outlook:
        return True, "no current outlook"
    gate = state.get("gate") or {}
    age = minutes_since(gate.get("last_llm_at"), now)
    max_age = settings.llm.max_age_minutes_open if session_state == "open" else settings.llm.max_age_minutes_closed
    if age is None or age >= max_age:
        return True, f"outlook older than {max_age} min"
    changes = diff(gate.get("fingerprint"), fp)
    if changes:
        return True, "material change: " + "; ".join(changes[:4])
    return False, "no material change"
