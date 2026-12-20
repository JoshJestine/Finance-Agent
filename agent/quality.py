"""Data-quality checks on each run's snapshot, before anything reaches the model.

Free data feeds occasionally return a bad print: a stale contract, a unit change, a missing decimal.
These checks catch the obvious ones and turn them into warnings that are
  * placed at the top of the model's fact sheet ("do not lean on these"),
  * stored with the decision in the audit log, and
  * shown on the status page.

Checks: plausible ranges per asset class, an extreme daily move, a flat-lined series, and
reconciliation of the intraday 10-year yield (Yahoo) against the official Treasury close.
"""
from __future__ import annotations

# (low, high) plausible levels, and the largest believable one-day move in % (or bp for yields).
RANGES = {
    "index": ((100, 1_000_000), 12.0),
    "breadth": ((10, 10_000), 12.0),
    "sector": ((5, 10_000), 15.0),
    "futures": ((100, 1_000_000), 12.0),
    "volatility": ((5, 150), 150.0),
    "rates": ((-1.0, 25.0), 60.0),        # yields in %, move in bp
    "commodities": ((0.01, 100_000), 25.0),
    "fx": ((50, 200), 5.0),
    "crypto": ((0.01, 10_000_000), 40.0),
}
RECONCILE_10Y_PP = 0.30   # intraday vs official 10-year differing by more than this (percentage points)


def check(snapshot: dict) -> list[dict]:
    issues: list[dict] = []

    def add(item: str, problem: str, severity: str = "warning") -> None:
        issues.append({"item": item, "problem": problem, "severity": severity})

    for group, quotes in (snapshot.get("groups") or {}).items():
        spec = RANGES.get(group)
        for q in quotes or []:
            if q.get("hidden") or q.get("price") is None:
                continue
            name = q.get("name") or q.get("key")
            if spec:
                (lo, hi), max_move = spec
                if not lo <= q["price"] <= hi:
                    add(name, f"level {q['price']:g} is outside the plausible range {lo:g} to {hi:g}", "error")
                move = q.get("change_bp") if q.get("unit") == "yield" else q.get("change_pct")
                if move is not None and abs(move) > max_move:
                    unit = " bp" if q.get("unit") == "yield" else "%"
                    add(name, f"one-day move of {move:+.2f}{unit} is larger than any plausible move", "error")
            sp = q.get("spark") or []
            if len(sp) >= 10 and len(set(sp[-10:])) == 1:
                add(name, "price has not changed for 10 sessions (feed may be stuck)")

    rates = {q.get("key"): q for q in (snapshot.get("groups") or {}).get("rates") or []}
    official = ((snapshot.get("rates") or {}).get("official") or {}).get("us10y")
    intraday = (rates.get("us10y") or {}).get("price")
    if official is not None and intraday is not None and abs(official - intraday) > RECONCILE_10Y_PP:
        add("US 10Y yield", f"intraday {intraday:.2f}% differs from the official Treasury close "
                            f"{official:.2f}% by more than {RECONCILE_10Y_PP:.2f} points")
    return issues


def prompt_lines(issues: list[dict]) -> list[str]:
    return [f"{i['item']}: {i['problem']}" for i in issues]
