"""Signal scorecard: a transparent, rule-based reading of the market, computed on every run.

It answers six plain questions (trend, momentum, breadth, fear, futures, rates & dollar). Each
reading becomes a score from -1 (bearish) to +1 (bullish) using a fixed, published rule; the six
group averages are weighted into one composite from -100 to +100.

Why it exists:
- It keeps working when the AI model is unavailable, so the site always has a current signal.
- The AI receives it as citable facts, which anchors the model to the same evidence every run.
- It is graded exactly like the AI, so readers can see whether the AI adds anything over simple rules.
It is not a trading model; the rules are deliberately simple so an analyst can check them by hand.
"""
from __future__ import annotations

from agent.config import Settings

GROUPS: dict[str, tuple[str, str]] = {
    "trend": ("Trend", "Is the S&P 500 in an uptrend or a downtrend?"),
    "momentum": ("Momentum", "Has it been rising or falling lately, and is the move stretched?"),
    "breadth": ("Breadth", "Are most stocks taking part, or only a few?"),
    "volatility": ("Fear gauge", "Are investors calm or nervous?"),
    "futures": ("Futures", "What are S&P 500 futures signalling right now?"),
    "macro": ("Rates & dollar", "Are bond yields and the dollar a headwind or a tailwind?"),
}


def _clip(x: float) -> float:
    return max(-1.0, min(1.0, x))


def _rsi_score(rsi: float) -> float:
    """30-70: follows momentum (up to +/-0.5). Beyond 70 the market is stretched and the score
    falls (pullbacks are more common); below 30 it is washed out and the score rises."""
    if rsi > 70:
        return _clip(0.5 - (rsi - 70) / 10)
    if rsi < 30:
        return _clip(-0.5 + (30 - rsi) / 10)
    return (rsi - 50) / 40


def _quote(snapshot: dict, key: str) -> dict | None:
    for items in (snapshot.get("groups") or {}).values():
        for q in items:
            if q.get("key") == key:
                return q
    return None


def _f(group: str, key: str, name: str, reading: str, score: float, rule: str, note: str) -> dict:
    return {"group": group, "key": key, "name": name, "reading": reading, "score": round(_clip(score), 3),
            "rule": rule, "note": note}


def factors(snapshot: dict) -> list[dict]:
    """Every factor that has data this run. Missing inputs are skipped, never guessed."""
    out: list[dict] = []
    spx = (snapshot.get("indicators") or {}).get("spx") or {}

    v = spx.get("vs_ma200")
    if v is not None:
        out.append(_f("trend", "spx_ma200", "S&P 500 vs its 200-day average", f"{v:+.1f}%", v / 5,
                      "+5% above = fully bullish, 5% below = fully bearish",
                      "Above its long-term average: the long-run uptrend is intact." if v > 0
                      else "Below its long-term average: the long-run trend is down."))
    v = spx.get("vs_ma50")
    if v is not None:
        out.append(_f("trend", "spx_ma50", "S&P 500 vs its 50-day average", f"{v:+.1f}%", v / 3,
                      "+3% above = fully bullish, 3% below = fully bearish",
                      "Above its medium-term average." if v > 0 else "Below its medium-term average."))

    v = spx.get("ret_1m")
    if v is not None:
        out.append(_f("momentum", "spx_1m", "S&P 500 1-month return", f"{v:+.1f}%", v / 4,
                      "+4% = fully bullish, -4% = fully bearish",
                      "Rising over the past month." if v > 0 else "Falling over the past month."))
    v = spx.get("rsi14")
    if v is not None:
        note = ("Stretched after a strong run; pullbacks are more common from here." if v > 70 else
                "Washed out after a sharp fall; rebounds are more common from here." if v < 30 else
                "Momentum is positive but not stretched." if v >= 50 else "Momentum is soft but not washed out.")
        out.append(_f("momentum", "spx_rsi", "S&P 500 RSI (14-day)", f"{v:.0f}", _rsi_score(v),
                      "30-70 follows momentum; above 70 or below 30 leans the other way", note))

    b = snapshot.get("breadth") or {}
    tot = b.get("sectors_total") or 0
    if tot:
        a = b.get("sectors_above_50dma") or 0
        out.append(_f("breadth", "sectors_50d", "Sectors above their 50-day average", f"{a} of {tot}",
                      (a / tot - 0.5) * 2, "all 11 = fully bullish, none = fully bearish",
                      "Most sectors are in medium-term uptrends." if a / tot > 0.5
                      else "Most sectors are below their medium-term averages."))
        u = b.get("sectors_up") or 0
        out.append(_f("breadth", "sectors_up", "Sectors up on the day", f"{u} of {tot}", (u / tot - 0.5) * 2,
                      "all 11 up = fully bullish, all down = fully bearish",
                      "Gains were broad." if u / tot > 0.5 else "Declines were broad." if u / tot < 0.5 else "Evenly split."))
    v = b.get("rsp_minus_spy_1m")
    if v is not None:
        out.append(_f("breadth", "equal_vs_cap", "Average stock vs the index, 1 month", f"{v:+.1f}%", v / 2,
                      "equal-weight beating cap-weight by 2% = fully bullish",
                      "The typical stock is keeping up with the big names." if v >= 0
                      else "Gains are concentrated in the largest companies."))

    v = snapshot.get("vix_percentile_1y")
    if v is not None:
        out.append(_f("volatility", "vix_level", "VIX vs its past year", f"{v:.0f}th percentile", (50 - v) / 50,
                      "calmest day of the year = fully bullish, most fearful = fully bearish",
                      "Investors are calmer than usual." if v < 40 else
                      "Investors are more nervous than usual." if v > 60 else "Fear is around normal levels."))
    q = _quote(snapshot, "vix")
    if q and q.get("change_pct") is not None:
        v = q["change_pct"]
        out.append(_f("volatility", "vix_change", "VIX change on the day", f"{v:+.1f}%", -v / 10,
                      "VIX down 10% = fully bullish, up 10% = fully bearish",
                      "Little changed." if abs(v) < 1 else "Fear is easing." if v < 0 else "Fear is rising."))

    q = _quote(snapshot, "es")
    if q and q.get("change_pct") is not None:
        v = q["change_pct"]
        out.append(_f("futures", "es_change", "S&P 500 futures since the 4pm stock close", f"{v:+.2f}%", v / 1.0,
                      "+1% = fully bullish, -1% = fully bearish",
                      "Futures are roughly flat." if abs(v) < 0.1 else "Futures point higher." if v > 0 else "Futures point lower."))

    q = _quote(snapshot, "us10y")
    if q and q.get("change_bp") is not None:
        v = q["change_bp"]
        out.append(_f("macro", "us10y_change", "10-year Treasury yield change", f"{v:+.0f} bp", -v / 10,
                      "yield down 10 bp = fully bullish, up 10 bp = fully bearish",
                      "Little changed." if abs(v) < 2 else "Falling yields ease pressure on stock valuations." if v < 0
                      else "Rising yields weigh on stock valuations."))
    q = _quote(snapshot, "dxy")
    if q and q.get("change_pct") is not None:
        v = q["change_pct"]
        out.append(_f("macro", "dxy_change", "US dollar index change", f"{v:+.2f}%", -v / 0.75,
                      "dollar down 0.75% = fully bullish, up 0.75% = fully bearish",
                      "Little changed." if abs(v) < 0.1 else "A softer dollar helps multinational earnings." if v < 0
                      else "A stronger dollar is a headwind for multinational earnings."))
    return out


def label_for(score: float, settings: Settings) -> tuple[str, str]:
    sc = settings.scorecard
    if score >= sc.strong:
        return "bullish", "Bullish"
    if score >= sc.neutral_band:
        return "bullish", "Leans bullish"
    if score <= -sc.strong:
        return "bearish", "Bearish"
    if score <= -sc.neutral_band:
        return "bearish", "Leans bearish"
    return "neutral", "Neutral"


def confidence_equivalent(score: float) -> int:
    """For grading on the same confidence buckets as the AI: 50 + 0.4 x |score|, capped at 85."""
    return int(min(85, round(50 + 0.4 * abs(score))))


def compute(snapshot: dict, settings: Settings) -> dict:
    fs = factors(snapshot)
    weights = settings.scorecard.weights
    groups = []
    for key, (name, question) in GROUPS.items():
        members = [f for f in fs if f["group"] == key]
        groups.append({"key": key, "name": name, "question": question, "weight": weights.get(key, 0.0),
                       "score": round(sum(f["score"] for f in members) / len(members), 3) if members else None,
                       "factors": members})
    live = [g for g in groups if g["score"] is not None and g["weight"] > 0]
    total_w = sum(g["weight"] for g in live)
    composite = 0.0
    for g in groups:
        if g in live and total_w:
            share = g["weight"] / total_w
            g["effective_weight"] = round(share, 3)
            g["contribution"] = round(share * g["score"] * 100, 1)
            for f in g["factors"]:
                f["contribution"] = round(share * f["score"] / len(g["factors"]) * 100, 1)
            composite += share * g["score"] * 100
        else:
            g["effective_weight"], g["contribution"] = 0.0, None
    composite = round(composite, 1)
    direction, label = label_for(composite, settings)
    directional = [f for f in fs if abs(f["score"]) >= 0.1]
    agreement = None
    if direction != "neutral" and directional:
        sign = 1 if composite > 0 else -1
        agreement = round(sum(1 for f in directional if f["score"] * sign > 0) / len(directional), 2)
    return {
        "generated_at": snapshot.get("generated_at"),
        "session": (snapshot.get("session") or {}).get("state"),
        "composite": composite, "direction": direction, "label": label,
        "confidence_equivalent": confidence_equivalent(composite),
        "agreement": agreement,
        "coverage": {"groups": len(live), "groups_total": len(GROUPS), "factors": len(fs)},
        "thresholds": {"neutral_band": settings.scorecard.neutral_band, "strong": settings.scorecard.strong},
        "groups": groups,
    }


def add_facts(card: dict, reg) -> dict[str, str]:
    """Register the scorecard as citable facts (source: agent-computed indicators). Returns key -> fact id."""
    base = dict(source="indicators", url="", as_of=card.get("generated_at"), kind="indicator")
    ids = {}
    f = reg.add("F", label="Signal scorecard composite (rule-based, -100 bearish to +100 bullish)",
                value=f"{card['composite']:+.0f} ({card['label']})", raw=card["composite"], **base)
    ids["composite"] = f.id
    for g in card["groups"]:
        if g["score"] is None:
            continue
        f = reg.add("F", label=f"Scorecard group: {g['name']} (-1 to +1)", value=f"{g['score']:+.2f}", raw=g["score"], **base)
        ids[g["key"]] = f.id
    return ids


def disagreement(ai_outlook: str, card: dict, settings: Settings) -> str | None:
    """A short note when the AI's direction opposes a clear scorecard reading."""
    s = card["composite"]
    if abs(s) < settings.scorecard.neutral_band:
        return None
    sc_dir = "bullish" if s > 0 else "bearish"
    if ai_outlook == sc_dir:
        return None
    if ai_outlook == "neutral":
        return f"The AI is neutral while the scorecard reads {card['label'].lower()} ({s:+.0f})."
    return f"The AI is {ai_outlook} while the scorecard reads {card['label'].lower()} ({s:+.0f})."
