# 0001 · Model access: Claude Code CLI on a subscription, behind a provider interface

**Status:** accepted

**Context.** The project must not use API keys or per-token billing; model calls go through the owner's
existing Claude plan. The Agent SDK's terms exclude claude.ai logins for SDK-built products, while
`claude setup-token` issues a one-year OAuth token intended for CI and scripts.

**Decision.** Call `claude -p` with `--json-schema`, no tools, low effort and the Haiku alias. The token lives
only in a GitHub secret. `ANTHROPIC_API_KEY` is refused at runtime because it would take precedence and
switch billing. All callers go through `agent/providers.py` (`Provider.complete`), with `claude-cli` the only
registered adapter.

**Consequences.** Free at the margin and within plan limits, but usage limits apply, so the gate (0003) and
cooldowns matter. The token expires yearly and dies with the seat; the README documents rotation and the
status panel and alerts surface auth failures. An enterprise deployment would add an adapter for its
approved model gateway and select it with `LLM_PROVIDER`; nothing above the provider layer changes.
