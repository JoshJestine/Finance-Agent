"""Citation enforcement: every claim must reference real facts, and every number it states must
appear in one of the facts it cites. Validated outlooks are then resolved to full source records."""
from __future__ import annotations

import re

from agent.config import Settings
from agent.schema import Outlook
from agent.snapshot import Fact, FactRegistry

# Numbers that are clearly data claims: percentages and basis points (e.g. "-1.4%", "17 bp").
_NUM_RE = re.compile(r"([-+]?\d+(?:\.\d+)?)\s*(%|bp\b|bps\b|basis points)")
_FACT_NUM_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")


def _fact_numbers(f: Fact) -> list[float]:
    nums = []
    for tok in _FACT_NUM_RE.findall(f"{f.value} {f.label}"):
        try:
            nums.append(abs(float(tok.replace(",", ""))))
        except ValueError:
            pass
    if f.raw is not None:
        nums.append(abs(float(f.raw)))
    return nums


def _unsupported_numbers(text: str, facts: list[Fact]) -> list[str]:
    pool = [n for f in facts for n in _fact_numbers(f)]
    bad = []
    for num, unit in _NUM_RE.findall(text):
        v = abs(float(num))
        tol = max(0.06, v * 0.02)
        if not any(abs(v - p) <= tol for p in pool):
            bad.append(f"{num}{'%' if unit == '%' else ' bp'}")
    return bad


_MAX_IDS = {"drivers": 6, "risks": 4, "catalysts": 3, "buy": 4, "avoid": 4, "summary": 12}


def _canon(num: str) -> str:
    """Exact displayed digits without sign: '+1.46' -> '1.46' (no rounding, so 4.979 != 4.98)."""
    return num.lstrip("+-")


def _value_index(reg: FactRegistry) -> dict[str, list[str]]:
    """Map canonical displayed numbers (e.g. '1.46') to the ids of facts showing exactly that value."""
    idx: dict[str, list[str]] = {}
    for f in reg.facts:
        if f.kind not in ("data", "indicator", "stock"):
            continue
        for num, _unit in _NUM_RE.findall(f.value):
            idx.setdefault(_canon(num), []).append(f.id)
    return idx


def repair(o: Outlook, reg: FactRegistry) -> tuple[Outlook, list[str]]:
    """Attach a missing citation when a stated %/bp figure matches exactly one fact's displayed value.

    Ambiguous or unmatched numbers are left alone so `validate` still rejects them.
    """
    idx = _value_index(reg)
    known = reg.by_id()
    data = o.model_dump()
    notes: list[str] = []

    def fix(where: str, text: str, ids: list[str], cap: int) -> None:
        cited = [known[i] for i in ids if i in known]
        for num, unit in _NUM_RE.findall(text):
            if not _unsupported_numbers(f"{num}{'%' if unit == '%' else ' bp'}", cited):
                continue
            matches = idx.get(_canon(num), [])
            if len(matches) == 1 and len(ids) < cap and matches[0] not in ids:
                ids.append(matches[0])
                cited.append(known[matches[0]])
                notes.append(f"{where}: attached {matches[0]} for {num}")

    for name, key in (("drivers", "claim"), ("risks", "text"), ("catalysts", "event"), ("buy", "reason"), ("avoid", "reason")):
        for n, item in enumerate(data[name], 1):
            fix(f"{name[:-1]} {n}", item[key], item["fact_ids"], _MAX_IDS[name])
    fix("summary", data["summary"], data["summary_fact_ids"], _MAX_IDS["summary"])
    return (Outlook.model_validate(data) if notes else o), notes


def _strip_own_confidence(text: str, confidence: int) -> str:
    """'55% confidence' / 'confidence of 55%' state the model's own call, not a market fact."""
    c = re.escape(str(confidence))
    return re.sub(rf"(?i)\b{c}\s*%\s+confiden\w*|\bconfiden\w*\s+(?:of|at|is|level of)?\s*{c}\s*%", "", text)


def validate(o: Outlook, reg: FactRegistry) -> list[str]:
    """Return a list of human-readable problems (empty means valid)."""
    known = reg.by_id()
    errors: list[str] = []

    def check(where: str, text: str, ids: list[str]) -> None:
        text = _strip_own_confidence(text, o.confidence)
        missing = [i for i in ids if i not in known]
        if missing:
            errors.append(f"{where}: unknown fact ids {missing}")
        cited = [known[i] for i in ids if i in known]
        bad = _unsupported_numbers(text, cited)
        if bad:
            errors.append(f"{where}: numbers {bad} do not appear in its cited facts {ids}")

    for n, d in enumerate(o.drivers, 1):
        check(f"driver {n}", d.claim, d.fact_ids)
    for n, r in enumerate(o.risks, 1):
        check(f"risk {n}", r.text, r.fact_ids)
    for n, c in enumerate(o.catalysts, 1):
        check(f"catalyst {n}", c.event, c.fact_ids)
    for n, p in enumerate(o.buy, 1):
        check(f"buy pick {n} ({p.ticker})", p.reason, p.fact_ids)
    for n, p in enumerate(o.avoid, 1):
        check(f"avoid pick {n} ({p.ticker})", p.reason, p.fact_ids)
    check("summary", o.summary, o.summary_fact_ids)
    if not any(i.startswith("F") for i in o.summary_fact_ids):
        errors.append("summary must cite at least one market data fact (F-id)")
    return errors


def resolve(o: Outlook, reg: FactRegistry, settings: Settings) -> dict:
    """Expand fact ids into full citation records for the dashboard."""
    known = reg.by_id()

    def cite(ids: list[str]) -> list[dict]:
        out = []
        for i in ids:
            f = known.get(i)
            if not f:
                continue
            info = settings.sources.get(f.source)
            visible = info.public_display if info else True
            out.append({
                "id": f.id, "label": f.label, "value": f.value if visible else "hidden (licence)",
                "source": f.source, "source_name": info.name if info else f.source,
                "url": f.url, "as_of": f.as_of, "live": f.live, "kind": f.kind,
            })
        return out

    data = o.model_dump()
    for d in data["drivers"]:
        d["citations"] = cite(d["fact_ids"])
    for r in data["risks"]:
        r["citations"] = cite(r["fact_ids"])
    for c in data["catalysts"]:
        c["citations"] = cite(c["fact_ids"])
    for p in data["buy"] + data["avoid"]:
        p["citations"] = cite(p["fact_ids"])
    data["summary_citations"] = cite(o.summary_fact_ids)
    return data
