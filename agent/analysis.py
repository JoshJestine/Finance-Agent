"""Generate a validated, fully cited outlook (real Claude call or a deterministic fake for dry runs)."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from pydantic import ValidationError

from agent import citations
from agent.config import Env, Settings
from agent.llm import LLMError, call_claude
from agent.logging_setup import log
from agent.prompt import SYSTEM_PROMPT, build_user_prompt, horizon_for
from agent.schema import Outlook, json_schema
from agent.snapshot import FactRegistry

logger = logging.getLogger(__name__)


@dataclass
class AnalysisResult:
    outlook: Outlook
    resolved: dict
    meta: dict


def _validation_messages(exc: ValidationError) -> list[str]:
    return [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()][:10]


def consistency_problems(outlook: Outlook) -> list[str]:
    """Cheap sanity checks on the model's reasoning (not on its view)."""
    dirs = [d.direction for d in outlook.drivers]
    problems = []
    if outlook.outlook in ("bullish", "bearish") and outlook.outlook not in dirs:
        problems.append(f"outlook is {outlook.outlook} but no driver has direction {outlook.outlook}; "
                        "add the driver that supports the call or change the outlook")
    opposite = {"bullish": "bearish", "bearish": "bullish"}.get(outlook.outlook)
    if opposite and outlook.confidence >= 75 and dirs.count(opposite) > dirs.count(outlook.outlook):
        problems.append(f"confidence {outlook.confidence} is high although most drivers are {opposite}; "
                        "lower the confidence or revisit the outlook")
    return problems


def pick_problems(outlook: Outlook, shortlist: dict[str, dict] | None) -> list[str]:
    """Picks must come from the S&P 500 shortlist, cite their own stock fact, and not repeat."""
    if not shortlist:
        return [] if not (outlook.buy or outlook.avoid) else ["no stock shortlist this run: leave buy and avoid empty"]
    problems = []
    if not outlook.buy:
        problems.append("give at least 1 and at most 5 buy picks from the stock shortlist")
    if len(outlook.avoid) != 5:
        problems.append(f"give exactly 5 avoid picks (got {len(outlook.avoid)})")
    seen = set()
    for side, picks in (("buy", outlook.buy), ("avoid", outlook.avoid)):
        for p in picks:
            row = shortlist.get(p.ticker.upper())
            if not row:
                problems.append(f"{side} pick {p.ticker} is not in the stock shortlist; use only shortlisted S&P 500 tickers")
                continue
            if row["ticker"] in seen:
                problems.append(f"{p.ticker} appears more than once across buy and avoid")
            seen.add(row["ticker"])
            if row.get("fact_id") and row["fact_id"] not in p.fact_ids:
                problems.append(f"{side} pick {p.ticker} must cite its own stock fact {row['fact_id']}")
    return problems


def generate(snapshot: dict, reg: FactRegistry, previous: dict | None, env: Env, settings: Settings,
             caller=call_claude, shortlist: dict[str, dict] | None = None) -> AnalysisResult:
    """Call the model, validate schema + citations, retry once with feedback. Raises LLMError."""
    horizon = horizon_for(snapshot["session"]["state"])
    schema = json_schema()
    feedback: list[str] | None = None
    total_in = total_out = total_ms = 0
    for attempt in (1, 2):
        prompt = build_user_prompt(snapshot, reg.facts, previous, horizon, feedback)
        res = caller(prompt, SYSTEM_PROMPT, schema, env, settings)
        total_in += res.meta.get("input_tokens", 0)
        total_out += res.meta.get("output_tokens", 0)
        total_ms += res.meta.get("duration_ms") or 0
        try:
            outlook = Outlook.model_validate(res.data)
        except ValidationError as exc:
            feedback = _validation_messages(exc)
        else:
            outlook, repairs = citations.repair(outlook, reg)
            feedback = (citations.validate(outlook, reg) + consistency_problems(outlook)
                        + pick_problems(outlook, shortlist))
            if not feedback:
                meta = {**res.meta, "attempts": attempt, "input_tokens": total_in, "output_tokens": total_out,
                        "duration_ms": total_ms or None, "citation_repairs": len(repairs)}
                return AnalysisResult(outlook, citations.resolve(outlook, reg, settings), meta)
        log(logger, logging.WARNING, "outlook failed validation", attempt=attempt, problems=feedback[:5])
    raise LLMError("invalid", "outlook failed validation twice: " + "; ".join(feedback[:3]))


# --- deterministic stand-in for local dry runs and tests ---------------------------------

def fake_generate(snapshot: dict, reg: FactRegistry, previous: dict | None, env: Env,
                  settings: Settings, shortlist: dict[str, dict] | None = None) -> AnalysisResult:
    """Rule-based outlook built only from registry facts. Used with --fake-llm; never published as AI output."""
    by_label = {f.label: f for f in reg.facts}

    def find(prefix: str):
        return next((f for lbl, f in by_label.items() if lbl.startswith(prefix)), None)

    chg = find("S&P 500 change vs prior close")
    ma200 = find("S&P 500 vs 200-day")
    vix = find("VIX last")
    breadth = find("Sector ETFs up today")
    curve = find("2s10s")
    fut = find("S&P 500 futures change")
    score = 0
    for f, sign in ((chg, 1), (ma200, 1), (fut, 1)):
        if f and f.raw is not None:
            score += sign * (1 if f.raw > 0 else -1)
    if vix and vix.raw is not None:
        score += -1 if vix.raw > 20 else 1
    outlook = "bullish" if score >= 2 else "bearish" if score <= -2 else "neutral"
    picks = [f for f in (chg, ma200, vix, breadth, curve, fut) if f][:5]
    while len(picks) < 3 and len(picks) < len(reg.facts):
        picks.append(reg.facts[len(picks)])
    drivers = [{"claim": f"{f.label} is {f.value}.", "direction": "neutral", "fact_ids": [f.id]} for f in picks[:5]]
    events = [f for f in reg.facts if f.kind == "event" and f.value != "released"][:2]
    data = {
        "outlook": outlook, "confidence": 50 + min(abs(score), 3) * 5, "horizon": "next session",
        "drivers": drivers,
        "risks": [{"text": f"Volatility reading: {vix.label} at {vix.value}." if vix else "Data coverage is incomplete this run.",
                   "fact_ids": [vix.id if vix else picks[0].id]}],
        "catalysts": [{"event": e.label[:140], "when": e.value, "fact_ids": [e.id]} for e in events],
        "summary": "Rule-based placeholder outlook generated without a language model for local testing. "
                   f"It weighs the S&P 500 move, trend, futures and volatility facts only.",
        "summary_fact_ids": [picks[0].id],
        "uncertainty_note": "Dry-run placeholder; not produced by the model and not a forecast.",
    }
    rows = list({r["ticker"]: r for r in (shortlist or {}).values()}.values())
    strong = [r for r in rows if r["role"] == "strong"][:3]
    other = [r for r in rows if r["role"] != "strong"][:5]
    if strong and len(other) == 5:
        data["buy"] = [{"ticker": r["ticker"], "reason": f"Highest stock score on the screen ({r['score']:+d}).",
                        "fact_ids": [r["fact_id"]]} for r in strong]
        data["avoid"] = [{"ticker": r["ticker"], "reason": "Weak or unusually volatile on the screen.",
                          "kind": "too uncertain" if r["role"] == "volatile" else "likely to fall",
                          "fact_ids": [r["fact_id"]]} for r in other]
    o = Outlook.model_validate(data)
    return AnalysisResult(o, citations.resolve(o, reg, settings), {"model": "fake-rule-based", "attempts": 1})
