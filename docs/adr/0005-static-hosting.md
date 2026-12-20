# 0005 · Static hosting and git-branch state

**Status:** accepted

**Context.** Hosting must cost $0, and visitors must never trigger model calls.

**Decision.** GitHub Actions runs the agent (unlimited minutes for public repositories). State is a set of
JSON and JSONL files on an orphan `data` branch, force-pushed as a single squashed commit each run, so the
repository never grows. The site is static HTML/CSS/JS on GitHub Pages that reads the published JSON.
A heartbeat workflow dispatches the agent every 15 minutes because GitHub's cron is best-effort.

**Consequences.** No servers, databases or keys to manage; idempotent runs keyed to 15-minute slots.
GitHub can delay runs, so the dashboard shows freshness and banners when updates are late.
