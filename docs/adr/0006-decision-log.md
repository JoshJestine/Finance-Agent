# 0006 · Replayable decision log

**Status:** accepted

**Context.** "Why did it say bearish on the 3rd?" needs an answer backed by evidence, and prompt or
validator changes need a way to show they didn't break past behaviour.

**Decision.** Each model decision is appended to `archive/decisions/YYYY-MM-DD.jsonl.gz` with: the exact
facts, session context, data-quality warnings, quarantined headlines, shortlist and scorecard used by the
reviewer; every draft, the problems found and the reviewer's objections; the SHA-256 of each prompt; a
prompt-version hash (system prompt + schema); the resolved model id; and the published result.

`python -m agent explain` prints a readable account. `python -m agent replay` rebuilds the prompt from the
stored inputs, checks the hash, and re-validates the published output against today's rules; every run does
the same for the last 30 days and publishes the result as a regression metric.

**Consequences.** About 15 KB per decision compressed, roughly 5-10 MB at 30-day retention, which keeps the data branch small.
Replays are exact for inputs and checks. The model itself is not deterministic, so `eval --live` measures
agreement rather than identity.
