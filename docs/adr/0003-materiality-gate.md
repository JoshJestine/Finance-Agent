# 0003 · Materiality gate: think again only when something changed

**Status:** accepted

**Context.** Data refreshes every 15 minutes, but most refreshes change nothing that matters. Calling the
model 96 times a day would burn plan limits and produce churn that looks like noise.

**Decision.** Fingerprint the market in coarse buckets (index moves in 0.25% steps, VIX in 1-point steps,
10-year yield in 5 bp, dollar and oil in 0.5%, new top-tier headlines, a release within 24 hours, the
session state). Call the model only when the fingerprint changes, or the call is older than 2 hours while
the market is open (6 hours when closed). Rate limits trigger an exponential cooldown.

**Consequences.** About 10-25 calls a day. Every skipped check is still recorded ("nothing material
changed") and shown in the activity feed, so the agent's restraint is visible rather than looking idle.
