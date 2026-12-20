# Model card: US Market Outlook Agent

Written in the spirit of a model-risk inventory entry (for example SR 11-7 in US banking): what the
system is for, what it is not for, how it can fail, and how it is monitored.

## Summary

| | |
|---|---|
| **System** | Autonomous agent that publishes a next-session call on the US stock market (bullish / neutral / bearish with a 0-100 confidence) and up to 5 S&P 500 stocks to buy and 5 to avoid, each with a predicted close and likely range. |
| **Model** | Claude Haiku (alias `haiku`) through the Claude Code CLI, low reasoning effort, structured JSON output. Swappable behind `agent/providers.py`. |
| **Deterministic components** | Indicators, signal scorecard, stock ranking, materiality gate, validators, reviewer, predicted-close formula and all grading. None of these use a model. |
| **Cadence** | Data every 15 minutes; model calls only on material change or when the call is 2 h (market open) / 6 h (closed) old. Typically 10-25 calls a day. |
| **Owner / contact** | Repository owner; alerts arrive as GitHub issues labelled `agent-alert`. |

## Intended use

- A demonstration of a governed, auditable LLM agent: evidence-grounded generation, maker-checker review,
  replayable decisions and honest out-of-sample grading.
- A second reader for an analyst: a cited summary of what moved, with the evidence one click away.

## Out of scope

- Automated trading or execution. Nothing places orders.
- Horizons beyond a few sessions; long-term valuation; non-US or non-S&P 500 securities.
- Any use where a missed or wrong call has consequences: the track record is short and is shown with its
  uncertainty.

## Inputs

About 150 facts per run: index, sector, futures, volatility, rates, commodities, FX and crypto prices and
derived indicators; a rule-based scorecard; a ~30-stock S&P 500 shortlist with analyst targets, earnings
dates and headlines; RSS headlines; the official economic calendar. Sources and licences:
[DATA_SOURCES.md](DATA_SOURCES.md).

## Known limitations and risks

| Risk | Mitigation |
|---|---|
| **Hallucinated numbers** | Every %/bp figure must match a cited fact; unknown citations rejected; guardrail suite in CI. |
| **Plausible but wrong reasoning** | Reviewer challenges confident calls against the scorecard and one-sided reasoning; scorecard shown as a second opinion; calibration and Brier score published. |
| **Prompt injection via news** | Headlines fenced as untrusted data, instruction-like text quarantined, delimiters stripped. |
| **Bad data from free feeds** | Range, move, staleness and cross-source checks flagged to the model and shown publicly. |
| **Short, noisy track record** | One graded call per session; 95% intervals; "too few calls to tell skill from luck" shown until the sample is large enough; picks compared with random and screen-only baselines. |
| **Model drift or alias change** | Prompt-version hash and resolved model id stored per decision; regression re-validation each run; `eval --live` before a change. |
| **Vendor or seat dependency** | Provider interface; when the model is unavailable the last valid call stays up, clearly marked, and data collection continues. |
| **Data licensing** | Yahoo data via yfinance is demo-grade; per-source `public_display` switch; production would use a licensed feed. |
| **Predicted closes look precise** | Always shown with a likely range; the formula is published; range coverage is graded (about 68% expected). |

## Monitoring

| Signal | Where |
|---|---|
| Hit rate, interval, Brier, calibration, baselines | Dashboard "Track record", `accuracy.json`, `stocks.json` |
| First-draft pass rate, send-back reasons, failures, latency | Dashboard "Self-checks", `evals.json` |
| Guardrail suite pass rate | CI (`python -m agent eval --strict`) and every run |
| Regression: past calls still valid, prompts reproducible | `evals.json` → `decisions.regression` |
| Run health, source freshness, data-quality flags, quarantined headlines | Dashboard "System status", `health.json` |
| Alerts | GitHub issue `agent-alert`, opened and closed automatically |

## Change management

1. Change the prompt, schema or model alias on a branch.
2. `pytest` and `python -m agent eval --strict` must pass (CI enforces both).
3. `python -m agent eval --live 20 --data-dir <data branch checkout>` replays recent decisions against the new
   version: compare direction agreement, pass rate and confidence shift before merging.
4. After deploy, the new `prompt_version` appears in every decision record and on the dashboard.
