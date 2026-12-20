"""The reviewer: the "checker" in a maker-checker (four-eyes) loop.

The model (the maker) drafts the outlook. Hard rules are enforced first by the validators in
`citations` and `analysis` (every number cited, picks from the S&P 500 shortlist, and so on); a draft
that breaks one is rejected outright. This reviewer then looks at judgment calls a second reader
would challenge:

  * strong confidence against a clear reading of the rule-based scorecard
  * one-sided evidence: a confident directional call with no opposing or mixed driver, while the
    scorecard shows signals the other way
  * a buy that reports earnings within days (the prompt forbids it, the model sometimes slips)
  * too many buys from one sector
  * a "likely to fall" call on a stock the screen ranks near the top, and high confidence while
    stock prices are as of the last close

Blocking findings send the draft back to the model once, with the reviewer's reasons. Whatever the
second draft does, the reviewer never discards a draft that passed the hard rules: unresolved
findings are published as reviewer notes next to the outlook, so the reader sees the disagreement.
The reviewer is deterministic and costs no model calls.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from agent.config import Settings
from agent.schema import Outlook

OPPOSITE = {"bullish": "bearish", "bearish": "bullish"}


@dataclass
class Review:
    blocking: list[str] = field(default_factory=list)   # sent back to the model for one revision
    notes: list[str] = field(default_factory=list)      # published with the outlook

    def to_dict(self) -> dict:
        return {"blocking": self.blocking, "notes": self.notes}


def _days_until(d: str | None, today: date) -> int | None:
    try:
        return (date.fromisoformat(str(d)[:10]) - today).days
    except (TypeError, ValueError):
        return None


def review(o: Outlook, card: dict | None, shortlist: dict[str, dict] | None, session_state: str,
           now: datetime, settings: Settings) -> Review:
    cfg = settings.review
    r = Review()
    if not cfg.enabled:
        return r
    opp = OPPOSITE.get(o.outlook)

    # 1. Strong confidence against a clear scorecard reading.
    if card and opp and card.get("direction") == opp and abs(card["composite"]) >= settings.scorecard.strong \
            and o.confidence >= cfg.disagree_confidence:
        r.blocking.append(
            f"The rule-based scorecard reads {card['label'].lower()} ({card['composite']:+.0f}), the opposite of a "
            f"{o.outlook} call at {o.confidence}% confidence. Lower the confidence, or explain in a driver or the "
            "uncertainty_note which evidence outweighs the scorecard.")

    # 2. One-sided evidence.
    dirs = [d.direction for d in o.drivers]
    if opp and o.confidence >= cfg.one_sided_confidence and all(d == o.outlook for d in dirs) and card:
        against = [g for g in card.get("groups") or []
                   if g.get("contribution") is not None and (g["contribution"] < -5 if opp == "bearish" else g["contribution"] > 5)]
        if against:
            names = ", ".join(g["name"].lower() for g in against[:3])
            r.blocking.append(
                f"Every driver is {o.outlook} at {o.confidence}% confidence, but the scorecard shows {names} pointing "
                f"{opp}. Add the opposing evidence as a driver or lower the confidence.")

    # 3-4. Picks.
    today = now.date()
    sectors: dict[str, list[str]] = {}
    for p in o.buy:
        row = (shortlist or {}).get(p.ticker.upper()) or {}
        days = _days_until(row.get("earnings"), today)
        if days is not None and 0 <= days <= cfg.earnings_days:
            r.blocking.append(f"Buy pick {p.ticker} reports earnings on {row['earnings']} (in {days} day"
                              f"{'' if days == 1 else 's'}). Replace it, or move it to avoid as \"too uncertain\".")
        if row.get("sector"):
            sectors.setdefault(row["sector"], []).append(p.ticker)
    for sector, names in sectors.items():
        if len(names) > cfg.max_same_sector_buys:
            r.notes.append(f"{len(names)} of the buys are in {sector} ({', '.join(names)}), so they will tend to move together.")
    for p in o.avoid:
        row = (shortlist or {}).get(p.ticker.upper()) or {}
        if p.kind == "likely to fall" and (row.get("score") or 0) >= 60:
            r.notes.append(f"{p.ticker} is called likely to fall although the screen ranks it near the top "
                           f"(stock score {row['score']:+d}); the call rests on the reason given.")

    # 5. Confidence while stock prices are stale.
    if session_state != "open" and o.confidence >= 75:
        r.notes.append("Stock prices are as of the last close, yet confidence is 75% or more: overnight news can still change the picture.")
    return r
