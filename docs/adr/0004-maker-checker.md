# 0004 · Maker-checker: deterministic checks review the model

**Status:** accepted

**Context.** Banks separate who makes a decision from who approves it. An LLM grading its own work is not
an independent check, and a second model call doubles cost and shares the same blind spots.

**Decision.** The model is the maker. The checker is deterministic code in two tiers:
1. **Hard rules** (`citations.py`, `analysis.py`): schema, citations, direction consistency, S&P 500 picks.
   Failures reject the draft.
2. **Reviewer** (`review.py`): judgment calls a second analyst would challenge: confidence against a strong
   scorecard reading, one-sided reasons, a buy reporting earnings within days, sector concentration.
   Objections send the draft back once.

Either tier allows one revision. A draft that passed the hard rules is never discarded because a revision
got worse; unresolved reviewer objections are published as notes next to the call.

**Consequences.** No extra model calls in the normal case, fully testable (the guardrail suite exercises
both tiers), and every objection is visible to readers and in the decision log.
