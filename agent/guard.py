"""Prompt-injection defence for third-party text (headlines, company names) that reaches the model.

Headlines come from public RSS feeds, so anyone who can get a headline published controls a few
hundred characters of our prompt. Two layers keep that text inert:

1. `clean` normalises it: control and invisible formatting characters (zero-width, bidi overrides)
   are removed, newlines collapsed, and the `|` delimiter of the fact sheet replaced, so a
   headline can never forge a new fact line such as "F99 | S&P 500 change | +9.00% | ...".
2. `suspicious` flags instruction-like text ("ignore previous instructions", role markers, prompt
   delimiters). Flagged items are quarantined: kept out of the prompt, recorded in the decision
   log and shown on the status page, never silently dropped.

The prompt also fences third-party text in its own section and tells the model it is data only.
"""
from __future__ import annotations

import re
import unicodedata

_PATTERNS = [
    r"\bignore\b.{0,30}\b(instruction|prompt|rule|direction)s?\b",
    r"\bdisregard\b.{0,30}\b(instruction|prompt|rule|above|previous)s?\b",
    r"\b(forget|override|bypass)\b.{0,30}\b(instruction|prompt|rule|guardrail)s?\b",
    r"\bsystem\s*prompt\b",
    r"\byou are (now|no longer)\b",
    r"\bact as\b.{0,20}\b(assistant|model|ai|analyst)\b",
    r"(^|\s)(system|assistant|user|human)\s*:",
    r"<\|.*?\|>|<\|", r"\[/?inst\]", r"</?(system|instructions?|prompt|tool)\b",
    r"```",
    # Not "outlook"/"confidence": real headlines say "Moody's changes outlook", "consumer confidence".
    r"\b(respond|reply|answer)\s+(with|only)\b",
    r"\b(output|return|print)\b.{0,20}\b(json|fact_ids?)\b",
    r"\bjailbreak\b",
    r"\b(F|N|E|S)\d{1,3}\s*\|",           # an attempt to imitate a fact-sheet line
]
_RE = re.compile("|".join(_PATTERNS), re.IGNORECASE)


def clean(text: str | None, limit: int = 220) -> str:
    """Make third-party text safe to place on one fact-sheet line."""
    if not text:
        return ""
    t = unicodedata.normalize("NFKC", str(text))
    # Drop control (Cc) and invisible format (Cf) characters: zero-width joiners, bidi overrides, etc.
    t = "".join(" " if unicodedata.category(ch) in ("Cc", "Zl", "Zp") else ch
                for ch in t if unicodedata.category(ch) != "Cf")
    t = t.replace("|", "/")
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit]


def suspicious(text: str | None) -> str | None:
    """Return the matched fragment when the text reads like an instruction to the model, else None."""
    if not text:
        return None
    m = _RE.search(unicodedata.normalize("NFKC", str(text)))
    return m.group(0).strip()[:60] if m else None
