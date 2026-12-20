"""Decision log: an append-only record of every model decision, complete enough to replay it.

For each model call the log keeps what went in (the exact fact sheet, the session context, data
quality warnings, quarantined headlines, the shortlist and scorecard the reviewer used), what came
out (every attempt's raw output, the hard-rule problems, the reviewer's findings), and what was
published. It also stores fingerprints: the SHA-256 of each prompt and a version hash of the system
prompt plus output schema.

`verify` rebuilds the prompt from the stored inputs and checks its hash, then re-runs today's
validators on the published output. That answers "why did it say X on that date" with evidence,
and doubles as a regression test: a validator change that would have rejected past published
outlooks shows up immediately (see agent.evals).

Files: archive/decisions/YYYY-MM-DD.jsonl.gz (UTC date), kept `retention.decision_log_days`.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

from agent import __version__
from agent.market_clock import utcnow_iso
from agent.store import Store

DIR = "archive/decisions"
ACTIVITY_FILE = "archive/activity.jsonl"


def prompt_version() -> str:
    """Changes whenever the system prompt or the output schema changes."""
    from agent.prompt import SYSTEM_PROMPT
    from agent.schema import json_schema
    blob = SYSTEM_PROMPT + json.dumps(json_schema(), sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


# --- records -----------------------------------------------------------------------------------

def compact_card(card: dict | None) -> dict | None:
    if not card:
        return None
    return {"composite": card["composite"], "direction": card["direction"], "label": card["label"],
            "groups": [{"key": g["key"], "name": g["name"], "contribution": g.get("contribution")}
                       for g in card.get("groups") or []]}


def compact_shortlist(lookup: dict | None) -> list[dict]:
    rows = {r["ticker"]: r for r in (lookup or {}).values()}.values()
    keys = ("ticker", "symbol", "name", "sector", "role", "score", "earnings", "fact_id")
    return [{k: r.get(k) for k in keys} for r in rows]


def shortlist_lookup(rows: list[dict]) -> dict:
    out = {}
    for r in rows or []:
        out[r["ticker"]] = r
        if r.get("symbol"):
            out[r["symbol"]] = r
    return out


def build_record(*, now: datetime, slot: str, trigger: str, snapshot: dict, reg, previous: dict | None,
                 quality: list[dict], lookup: dict | None, card: dict | None, env, settings,
                 meta: dict | None = None, outlook: dict | None = None, error: Exception | None = None) -> dict:
    from agent.prompt import horizon_for
    meta = meta or {}
    trace = meta.get("trace") if meta else getattr(error, "trace", None)
    rec = {
        "id": utcnow_iso(now), "slot": slot, "agent_version": __version__,
        "trigger": trigger, "session": snapshot["session"], "horizon": horizon_for(snapshot["session"]["state"]),
        "previous": previous,
        "provider": env.llm_provider, "model_alias": env.claude_model, "effort": env.claude_effort,
        "model": meta.get("model"), "prompt_version": prompt_version(),
        "inputs": {
            "facts": reg.to_list(), "quality": quality, "quarantined": list(reg.quarantined),
            "shortlist": compact_shortlist(lookup), "scorecard": compact_card(card),
            "prompt_sha256": (trace or [{}])[0].get("prompt_sha256"),
        },
        "attempts": trace or [],
        "tokens": {"input": meta.get("input_tokens"), "output": meta.get("output_tokens")},
        "duration_ms": meta.get("duration_ms"),
    }
    if error is not None:
        rec.update(outcome="error" if getattr(error, "kind", "") != "invalid" else "rejected",
                   error_kind=getattr(error, "kind", type(error).__name__), error=str(error)[:300])
    else:
        rec.update(outcome="published", review=meta.get("review"), chosen_attempt=meta.get("chosen_attempt"),
                   citation_repairs=meta.get("citation_repairs"), final=outlook)
    return rec


# --- storage -----------------------------------------------------------------------------------

def _file(store: Store, day: str) -> Path:
    return store.path(f"{DIR}/{day}.jsonl.gz")


def _read_file(p: Path) -> list[dict]:
    try:
        with gzip.open(p, "rt", encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]
    except (OSError, EOFError, json.JSONDecodeError):
        return []


def append(store: Store, rec: dict) -> None:
    p = _file(store, rec["id"][:10])
    rows = _read_file(p) if p.exists() else []
    rows.append(rec)
    body = "".join(json.dumps(r, default=str, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)
    store.write_bytes(str(p.relative_to(store.root)), gzip.compress(body.encode("utf-8"), mtime=0))


def load(store: Store, days: int | None = None, now: datetime | None = None) -> list[dict]:
    d = store.path(DIR)
    if not d.exists():
        return []
    files = sorted(d.glob("*.jsonl.gz"))
    if days is not None and now is not None:
        cutoff = (now - timedelta(days=days)).date().isoformat()
        files = [f for f in files if f.name[:10] >= cutoff]
    out: list[dict] = []
    for f in files:
        out.extend(_read_file(f))
    return out


def find(store: Store, ref: str | None = None) -> dict | None:
    """The latest decision, or the latest whose id starts with `ref` (e.g. '2026-12-18T14')."""
    recs = load(store)
    if ref:
        recs = [r for r in recs if r["id"].startswith(ref) or r.get("slot", "").startswith(ref)]
    return recs[-1] if recs else None


def prune(store: Store, now: datetime, days: int) -> int:
    d = store.path(DIR)
    if not d.exists():
        return 0
    cutoff = (now - timedelta(days=days)).date().isoformat()
    gone = 0
    for f in d.glob("*.jsonl.gz"):
        if f.name[:10] < cutoff:
            f.unlink()
            gone += 1
    return gone


# --- replay + verification -----------------------------------------------------------------------

def registry(rec: dict):
    from agent.snapshot import Fact, FactRegistry
    fields = set(Fact.__dataclass_fields__)
    return FactRegistry(facts=[Fact(**{k: v for k, v in f.items() if k in fields}) for f in rec["inputs"]["facts"]])


def rebuild_prompt(rec: dict, attempt: int = 1) -> str:
    from agent.prompt import build_user_prompt
    from agent.quality import prompt_lines
    reg = registry(rec)
    step = next((a for a in rec.get("attempts") or [] if a.get("attempt") == attempt), {})
    return build_user_prompt({"session": rec["session"]}, reg.facts, rec.get("previous"), rec["horizon"],
                             step.get("feedback_in") or None, prompt_lines(rec["inputs"].get("quality") or []))


def verify(rec: dict, settings) -> dict:
    """Re-derive the decision from its stored inputs. Deterministic; makes no model call."""
    from pydantic import ValidationError

    from agent.analysis import _hard_problems
    from agent.schema import Outlook
    out = {"id": rec["id"], "outcome": rec.get("outcome")}
    stored = rec["inputs"].get("prompt_sha256")
    rebuilt = hashlib.sha256(rebuild_prompt(rec).encode("utf-8")).hexdigest()
    out["prompt_reproduced"] = (stored == rebuilt) if stored else None
    out["prompt_version_matches_current"] = rec.get("prompt_version") == prompt_version()
    if rec.get("outcome") == "published" and rec.get("final"):
        try:
            o = Outlook.model_validate(rec["final"])
        except ValidationError as exc:
            out["revalidation_problems"] = [f"schema: {e['msg']}" for e in exc.errors()][:5]
        else:
            out["revalidation_problems"] = _hard_problems(o, registry(rec), shortlist_lookup(rec["inputs"].get("shortlist")))
        out["still_valid"] = not out["revalidation_problems"]
    return out


def explain(rec: dict, settings) -> str:
    """A plain-text account of one decision: inputs, each attempt, the review and the result."""
    facts = {f["id"]: f for f in rec["inputs"]["facts"]}
    v = verify(rec, settings)
    L = [f"Decision {rec['id']}  (slot {rec.get('slot')}, agent {rec.get('agent_version')})",
         f"  trigger: {rec.get('trigger')}",
         f"  session: {rec['session'].get('state')}  horizon: {rec.get('horizon')}",
         f"  model: {rec.get('model') or rec.get('model_alias')} via {rec.get('provider')}  "
         f"prompt version {rec.get('prompt_version')}" + ("" if v["prompt_version_matches_current"] else " (differs from current)"),
         f"  inputs: {len(facts)} facts, {len(rec['inputs'].get('quality') or [])} data-quality warnings, "
         f"{len(rec['inputs'].get('quarantined') or [])} quarantined headlines, "
         f"{len(rec['inputs'].get('shortlist') or [])} shortlisted stocks",
         f"  prompt reproduced from stored inputs: {v['prompt_reproduced']}"]
    if rec.get("previous"):
        p = rec["previous"]
        L.append(f"  previous view: {p.get('outlook')} at {p.get('confidence')}% ({p.get('generated_at')})")
    for q in rec["inputs"].get("quality") or []:
        L.append(f"  data warning: {q['item']}: {q['problem']}")
    for q in rec["inputs"].get("quarantined") or []:
        L.append(f"  quarantined: {q['text'][:90]!r} (matched {q['matched']!r})")
    for a in rec.get("attempts") or []:
        L.append(f"  attempt {a['attempt']}: " + (f"error {a.get('error_kind')}: {a.get('error')}" if a.get("error_kind") else
                 f"{(a.get('output') or {}).get('outlook')} at {(a.get('output') or {}).get('confidence')}%"))
        for f in a.get("feedback_in") or []:
            L.append(f"    sent back with: {f}")
        for f in a.get("hard_problems") or []:
            L.append(f"    rule violation: {f}")
        for f in (a.get("review") or {}).get("blocking") or []:
            L.append(f"    reviewer objection: {f}")
    if rec.get("outcome") != "published":
        L.append(f"  RESULT: {rec.get('outcome')} ({rec.get('error_kind')}): {rec.get('error')}")
        return "\n".join(L)
    fin = rec["final"]
    rv = rec.get("review") or {}
    L.append(f"  RESULT: published {fin['outlook']} at {fin['confidence']}%  review: {rv.get('verdict')}")
    for n in rv.get("notes") or []:
        L.append(f"    reviewer note: {n}")
    L.append(f"  summary: {fin['summary']}")
    for d in fin.get("drivers") or []:
        L.append(f"  driver ({d['direction']}): {d['claim']}")
        for i in d["fact_ids"]:
            f = facts.get(i)
            if f:
                L.append(f"      {i}: {f['label']} = {f['value']}  [{f['source']}, {f.get('as_of')}]")
    for side in ("buy", "avoid"):
        for p in fin.get(side) or []:
            L.append(f"  {side} {p['ticker']}{' (' + p['kind'] + ')' if p.get('kind') else ''}: {p['reason']}")
    L.append(f"  re-validated against today's rules: {'pass' if v.get('still_valid') else v.get('revalidation_problems')}")
    return "\n".join(L)


# --- activity feed ------------------------------------------------------------------------------

def activity_row(run_rec: dict, latest: dict | None) -> dict:
    llm = run_rec.get("llm") or {}
    kind = ("failed" if run_rec["status"] == "failed" else
            "update" if llm.get("ok") else
            "error" if llm.get("called") else
            "paused" if (llm.get("reason") or "").startswith(("cooldown", "LLM disabled")) else "check")
    row = {"t": run_rec["started_at"], "kind": kind, "status": run_rec["status"], "reason": llm.get("reason"),
           "sources_failed": len(run_rec.get("sources_failed") or []),
           "quality_issues": run_rec.get("quality_issues", 0), "quarantined": run_rec.get("quarantined", 0)}
    if run_rec.get("scorecard"):
        row["composite"] = run_rec["scorecard"]["composite"]
    if kind == "update":
        row.update({k: llm.get(k) for k in ("outlook", "confidence", "prev_outlook", "prev_confidence",
                                            "verdict", "attempts", "decision_id", "picks_changed")})
    elif kind == "error":
        row.update(error_kind=llm.get("error_kind"), decision_id=llm.get("decision_id"))
    elif latest and latest.get("outlook"):
        row.update(outlook=latest["outlook"], confidence=latest.get("confidence"))
    return {k: v for k, v in row.items() if v is not None}
