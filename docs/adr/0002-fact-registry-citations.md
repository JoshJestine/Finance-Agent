# 0002 · Evidence-grounded output: id-tagged facts and enforced citations

**Status:** accepted

**Context.** A market commentary is only useful if every number in it is real and current. Free-text
generation invites invented figures and stale memories of prices.

**Decision.** The system computes every number and puts it on a fact sheet, one line per fact:
`ID | label | value | source | timestamp`. The model must list fact ids for every claim. A validator
extracts every percentage and basis-point figure from each claim and requires it to appear in one of that
claim's cited facts; unknown ids are rejected; the summary must cite market data. An unambiguous missing
citation is repaired deterministically, everything else is sent back once.

**Consequences.** Hallucinated figures cannot reach the page. The dashboard resolves each id to its source,
value and timestamp. The model is limited to what is on the sheet, which is the point. The model may state
its own confidence ("55% confidence"); that phrase is exempt, and any other use of the same number is not.
