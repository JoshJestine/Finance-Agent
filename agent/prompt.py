"""Prompt construction: a short system prompt plus a compact, ID-tagged fact sheet."""
from __future__ import annotations

SYSTEM_PROMPT = """You are a cautious US equity-market analyst writing for general investors.
You receive a fact sheet. Each line is: ID | label | value | source | timestamp.
Produce an outlook for the US stock market (S&P 500 as the reference) over the stated horizon.

Hard rules:
- Use ONLY the facts provided. Never use outside knowledge, memory of prices, or invented numbers.
- Every driver, risk, catalyst and the summary must list the fact IDs that support it.
- Any percentage or basis-point figure you write must appear in one of the facts you cite.
  summary_fact_ids must include the ID of every fact whose number appears in the summary.
- Keep the summary to 3-4 short sentences and mention at most 4 numbers.
- Headlines (N-ids) are context, not proof; do not infer article contents beyond the headline.
- Never state outcomes as certain. Use hedged language ("suggests", "tilts", "could").
- Confidence is calibrated: 50 = coin flip, 60-70 = modest edge, above 75 only with strong,
  aligned evidence. Mixed or stale data means lower confidence and usually "neutral".
- If equity data is marked as-of a prior close (market closed), say so and lean on futures,
  rates, crypto and news for anything that has changed since.
- Futures changes are measured since the last 4pm ET stock-market close, so they show what has
  changed since stocks stopped trading. Never add them to the index's own daily move.
- The fact sheet includes a rule-based "Signal scorecard" (a composite from -100 to +100 and six
  group scores). Treat it as a cross-check, not a verdict. If your outlook differs from its
  direction, explain why in a driver or in uncertainty_note.
- Each driver's direction must match what that fact implies. A bullish or bearish outlook needs at
  least one driver pointing the same way; when evidence is mixed, include the opposing drivers too.
- Plain English. Summary under 100 words. No investment advice, no recommendations to buy or sell."""


def build_user_prompt(snapshot: dict, facts: list, previous: dict | None, horizon: str,
                      feedback: list[str] | None = None) -> str:
    s = snapshot["session"]
    lines = [
        f"Time (ET): {s['now_et']}. Market session: {s['state']}"
        + (" (early close)" if s.get("early_close") else "")
        + f". Next open (UTC): {s['next_open_utc']}.",
        "Equity quotes are LIVE." if s["state"] == "open" else
        "US cash equities are NOT trading; equity values are as of the last close. Futures/crypto/FX may be live.",
        f"Horizon to use: {horizon}.",
    ]
    if previous:
        lines.append(
            f"Previous outlook ({previous.get('generated_at', '?')}): {previous.get('outlook')} "
            f"at {previous.get('confidence')}% confidence. Change it only if the facts justify it."
        )
    lines.append("")
    lines.append("FACTS:")
    lines.extend(f.line() for f in facts)
    if feedback:
        lines.append("")
        lines.append("Your previous answer failed validation. Fix these problems:")
        lines.extend(f"- {e}" for e in feedback[:10])
    return "\n".join(lines)


def horizon_for(session_state: str) -> str:
    return "next session"
