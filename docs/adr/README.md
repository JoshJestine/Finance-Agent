# Architecture decision records

Short records of the decisions that shape the agent: the context, what was chosen, and what it costs.

| # | Decision |
|---|---|
| [0001](0001-model-access.md) | Call Claude through the Claude Code CLI on a subscription token, behind a provider interface |
| [0002](0002-fact-registry-citations.md) | Give the model an id-tagged fact sheet and reject any number it cannot cite |
| [0003](0003-materiality-gate.md) | Call the model only when the market has materially changed |
| [0004](0004-maker-checker.md) | Deterministic checker: hard rules reject, a reviewer sends back once, notes are published |
| [0005](0005-static-hosting.md) | Static site on GitHub Pages, state on a squashed git branch, $0 to run |
| [0006](0006-decision-log.md) | Log every decision with its exact inputs so it can be replayed and re-verified |
