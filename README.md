# US Market Outlook Agent

An autonomous AI agent that runs every 15 minutes, 24/7. Each run it gathers free US market data, decides
whether anything material has changed, and if so asks Claude (Haiku) for a call on the market plus up to 5
S&P 500 stocks to buy and 5 to avoid. Every claim must cite the data point behind it. A maker-checker loop
of deterministic checks rejects or sends back weak answers, every decision is logged so it can be replayed
and re-verified, and every call is graded after the close against simple baselines.

**Live site:** https://joshjestine.github.io/Finance-Agent/

## How it works

```
heartbeat.yml dispatches at :07/:22/:37/:52 (agent.yml cron as backup)  ← concurrency group: never overlaps
  └─ python -m agent run
       1. Market clock: NYSE session (open / pre / post / closed / holiday), via exchange_calendars
       2. Ingest in parallel: Yahoo (yfinance), Treasury, FRED, EIA, CoinGecko, RSS, calendar
          (retries with backoff; Stooq fallback; a failing source never breaks the run)
       3. Indicators: returns, MAs, RSI, breadth, curve spreads, VIX percentile; each one a citable fact (F/N/E ids)
          Signal scorecard: 12 readings in 6 groups -> one composite (-100..+100), also citable facts
          Stock screen: every S&P 500 member scored; 31-name shortlist with analyst targets, earnings, headlines (S ids)
       4. Materiality gate: the model is called only if something changed or the outlook is too old
       5. Data-quality checks; suspicious headlines quarantined (prompt-injection defence)
       6. Maker-checker: claude -p --model haiku --json-schema …  → schema + citation + consistency rules
          (hard reject) → rule-based reviewer (judgment calls) → one revision with the reasons
       7. Decision log: inputs, every draft, every objection and the result (replayable, hash-verified)
       8. Picks: predicted close + likely range per pick (fixed formula, never typed by the AI)
       9. Grade the AI's and the scorecard's pre-open calls and the stock picks (1 and 5 sessions, vs random
          and screen-only baselines); guardrail evals; alerts; write JSON; prune history
  ├─ force-push data/ to the `data` branch (one squashed commit, so the repo never grows)
  └─ deploy web/ + data/*.json to GitHub Pages
```

The website is static HTML, CSS and JS that reads `data/*.json`. **Visitors never trigger model calls.**
`how-it-works.html` explains the method to analysts with live charts, without implementation detail.

### The signal scorecard

`agent/scorecard.py` scores twelve readings with fixed, published rules (each from -1 bearish to +1
bullish) and combines six groups with the weights in `config/settings.yaml`:

| Group | Weight | Readings |
|---|---|---|
| Trend | 25% | S&P 500 vs its 200-day and 50-day averages |
| Momentum | 15% | 1-month return; RSI(14) (stretched above 70 / below 30 counts against the move) |
| Breadth | 20% | sectors above their 50-day average; sectors up on the day; equal-weight minus cap-weight, 1 month |
| Fear gauge | 20% | VIX 1-year percentile; VIX daily change |
| Futures | 10% | S&P 500 futures since the last 4pm ET stock close |
| Rates & dollar | 10% | 10-year yield change; dollar index change |

Missing readings are skipped and the remaining weights renormalised. The composite reads neutral within
±15 and drops the "leans" qualifier beyond ±40. It serves three purposes: it keeps the site current when
the AI is unavailable, it is given to the AI as citable facts (the AI must explain any disagreement), and its
own pre-open call is graded exactly like the AI's, so the track record shows whether the AI beats simple rules.

### Stock picks

`agent/stocks.py` works only on S&P 500 members (list refreshed weekly from
[datasets/s-and-p-500-companies](https://github.com/datasets/s-and-p-500-companies), with a bundled copy in
`config/sp500.csv` as fallback).

1. **Score** every member from -100 to +100: trend vs the 50/200-day averages 30%, 3-month return vs the
   S&P 500 30%, 1-month vs the S&P 500 15%, RSI 15%, volume confirmation 10%. Daily history is cached in
   `data/cache/` and refreshed once per session; live prices are fetched every run while the market is open.
2. **Shortlist** the 15 highest, the 10 lowest and the 6 most unusually volatile names, adding the analyst
   mean target, consensus rating, next earnings date (cached daily) and two Yahoo headlines per stock.
3. **The AI picks** up to 5 buys and exactly 5 avoids (`likely to fall` or `too uncertain`) from that shortlist.
   A pick outside the shortlist, a duplicate, or one that doesn't cite its own stock fact is sent back.
4. **Predicted close** = price × (1 + f × (beta × expected S&P move + direction × conviction × ¼ × typical
   daily move)), where the expected S&P move is ±1% × (confidence − 50) / 50, conviction is |stock score|
   (at least 30) / 100, and f is the share of the session still to trade. Likely range = ± one typical daily move.
5. **Grading** (`archive/picks.jsonl`): one set per session (the last made before the open, else the first made
   during it). A buy is right if it beats the S&P 500 that day, an avoid if it trails it; the predicted close
   error and whether the close fell inside the likely range are tracked too.

If the AI is unavailable, the dashboard shows the screen's own top-ranked picks, labelled as such.

Design notes: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (diagram and data flow),
[docs/MODEL_CARD.md](docs/MODEL_CARD.md) (intended use, limits, monitoring) and
[docs/adr/](docs/adr/) (why each key decision was made).

### Robustness checks on the AI

- **Maker-checker.** Hard rules (below) reject an answer outright. A deterministic reviewer then challenges
  judgment calls: high confidence against a strong scorecard reading, one-sided reasons, a buy that reports
  earnings within days. Either sends the draft back once with the reasons; unresolved reviewer objections
  are published as notes next to the call, and a draft that passed the hard rules is never discarded
  because a revision got worse.
- **Prompt-injection defence** (`agent/guard.py`). Headlines and company names are fenced in the prompt
  as untrusted data. Text that reads like instructions to an AI is quarantined and listed on the status
  panel; line breaks, invisible characters and the fact-sheet separator are stripped so a headline can't
  forge a data point.
- **Data-quality checks** (`agent/quality.py`). Implausible levels or moves, stuck feeds and a Yahoo vs
  Treasury 10-year mismatch are flagged to the model and shown on the status panel.
- **Decision log** (`agent/audit.py`). Every model decision is stored with its exact inputs, each draft and
  objection, a prompt-version hash and the result. `python -m agent explain` prints the full account of one
  decision; `python -m agent replay` rebuilds its prompt from the stored inputs, verifies the hash and
  re-validates the published output against today's rules.
- **Evals** (`agent/evals.py`). A guardrail suite of known-bad answers and inputs (made-up numbers, unknown
  citations, non-S&P picks, injected headlines, forged fact lines) plus benign look-alikes that must *not*
  be flagged; CI fails unless every case passes. Decision metrics (first-draft pass rate, send-back reasons,
  latency, regression re-validation) are published to `evals.json` and the dashboard.
  `python -m agent eval --live N` replays the last N prompts against the current model before a change.
- Schema validation, then every %/bp figure must appear in a cited fact (deterministic repair, then one retry).
- A bullish or bearish call needs at least one driver pointing that way; high confidence against the
  majority of drivers is sent back once.
- Disagreement with a clear scorecard reading is flagged on the dashboard, not silently overridden.
- Futures are measured on a single contract from the 5-minute series. Daily continuous-futures closes
  splice contracts at each quarterly roll and can show a fake 1-2% move (this happened on the Dec 2026 expiry).
- When the model is refused or rate-limited, runs report `degraded` and the Actions log gets an error
  annotation for auth failures, so an outage is visible even though data collection keeps working.

| Path | What |
|---|---|
| `agent/` | Python package: `sources/`, `indicators.py`, `snapshot.py` (fact registry), `scorecard.py`, `stocks.py` (S&P 500 screen and picks), `gate.py`, `providers.py` + `llm.py` (model access), `analysis.py` (maker-checker loop), `review.py`, `citations.py`, `guard.py`, `quality.py`, `audit.py`, `evals.py`, `scoring.py`, `store.py`, `run.py` |
| `config/settings.yaml` | Instruments, feeds, thresholds, retention, per-source `public_display` flags |
| `config/calendar.yaml` | Economic calendar from official schedules (refresh quarterly) |
| `web/` | Dashboard (`index.html`, `app.js`) and the explainer (`how-it-works.html`, `how.js`); shared `styles.css` and `nav.js` (mobile menu); no build step |
| `.github/workflows/` | `agent.yml` (run, alert, deploy, backup cron), `heartbeat.yml` (reliable 15-minute trigger), `ci.yml` (tests + guardrail evals), `codeql.yml` (security scan), `keepalive.yml`; actions are pinned to commit SHAs and kept current by `dependabot.yml` |
| `docs/` | `ARCHITECTURE.md`, `MODEL_CARD.md`, `adr/` (decision records), `DATA_SOURCES.md` (every source's limits, licensing and display terms) |

## Cost: $0

| Piece | Why it's free | Limits to know |
|---|---|---|
| GitHub Actions | Standard runners are free and unlimited for **public** repos | Cron can be **delayed or dropped** under load, and on a new repo it may not fire for hours. That is why `heartbeat.yml` exists: one runner sleeps until each 15-minute slot and dispatches `agent.yml`, handing off to a fresh copy of itself every ~5.7 h (jobs are capped at 6 h). It occupies one runner around the clock, which is free on public repos. Stop it with `gh workflow disable heartbeat.yml`; the agent's own cron remains as a fallback. Schedules are **disabled after 60 days** without repo activity in public repos (`keepalive.yml` re-enables them twice a month). The minimum interval is 5 minutes. |
| GitHub Pages | Free HTTPS hosting for public repos | Soft limits of 1 GB per site and 100 GB of bandwidth a month. Not for commercial hosting. |
| Claude | Runs through your existing Claude seat via `claude -p`; there is **no API key and no per-token billing** | Shares your plan's usage allowance. Each call is about 6k input and 2.5k output tokens, and roughly 10 to 25 calls a day are made. |
| Data | Free tiers and public-domain government data | See `docs/DATA_SOURCES.md`, including the **Yahoo ToS risk**. |

How the design copes with free-tier limits:
- Runs are idempotent per 15-minute slot.
- The dashboard shows "last updated" times. It labels data stale after 45 minutes and shows a red
  "agent not running" banner after 2 hours.
- When the model is unavailable, the last valid outlook stays up, marked stale.

## Claude authentication (no API key)

Model calls use the **Claude Code CLI in headless mode** (`claude -p`), authenticated with a long-lived
OAuth token from your Claude account:

1. On your machine, run `claude setup-token`. It opens a browser sign-in and prints a **one-year** token once.
2. Store it as a repo secret. It should exist only in GitHub secrets, never in the repo, logs or frontend:
   `gh secret set CLAUDE_CODE_OAUTH_TOKEN` (paste the token when prompted).

Safeguards:
- If `ANTHROPIC_API_KEY` is present, the agent **refuses to call Claude**, because that key would override
  the OAuth token and switch to pay-per-token billing. The workflow also strips it from the environment.
- `--bare` is never used, because it ignores the OAuth token.
- With no token configured, model calls switch off automatically and the rest of the site keeps working.
- All logs pass through a redaction filter that removes token values and anything shaped like a token.

**Enterprise and policy notes. Confirm these with your Claude admin before you add the token:**
- Unattended use of a seat: Anthropic's terms describe OAuth as for "ordinary use" of Claude Code, and
  ask developers building "products or services" to use API keys. A personal scheduled job whose output
  is public is a gray area. Confirm with your admin or Anthropic before you rely on it.
- The seat must have Claude Code access enabled. Managed settings such as `forceLoginOrgUUID` or
  `forceLoginMethod` may affect `setup-token`.
- The token is tied to **your** seat. If the seat is removed, model calls stop. The dashboard then shows
  the last outlook as stale, and nothing breaks.

### Rotating the token (about every 11 months, or immediately if exposed)

1. Run `claude setup-token` to get a new token.
2. Run `gh secret set CLAUDE_CODE_OAUTH_TOKEN` and paste the new token.
3. Trigger a run with `gh workflow run agent.yml -f retry_model=true`, then check the Status section on the
   site, or `gh run watch`. `retry_model` skips the back-off once, so the new token is tried straight away
   rather than after the current back-off ends (up to 12 hours).
4. Revoke the old token in your claude.ai account settings (Claude Code / authorized apps).

To check auth locally with one tiny call, run `CLAUDE_CODE_OAUTH_TOKEN=... python -m agent check-llm`.

**Symptoms of an expired or revoked token:** the Status panel shows "Model: Backing off (auth)", and the run
logs contain `OAuth token has expired`, `OAuth token revoked`, or `401`. Rotating the token fixes it. The
agent backs off exponentially (30m, 1h, 2h … up to 12h) so it doesn't hammer the API meanwhile.

## Usage-limit behaviour

- **Materiality gate.** The model is called only when one of these happens: an index return crosses a
  0.25% bucket, the VIX moves a full point, the 10Y yield moves 5 bp, the dollar or oil moves 0.5%, a new
  market-moving headline appears, a high-importance release comes within 24 hours or is released, the
  session changes, or the outlook is older than 2 hours (market open) or 6 hours (closed).
- **Rate limits, usage caps, auth failures and timeouts** trigger an exponential cooldown. `--force`
  still respects the cooldown.
- **Validation.** Output must match the schema, every claim must cite fact IDs, and every %/bp number
  must appear in a cited fact. Otherwise the agent retries once with the errors, then falls back to the
  last valid outlook.
- **Pausing the model:** set the repo variable `LLM_ENABLED=false` (Settings → Secrets and variables →
  Variables). Data and the dashboard keep updating.

## Secrets and variables

| Name | Type | Required | Purpose |
|---|---|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | secret | for AI outlooks | From `claude setup-token`. **Never** set `ANTHROPIC_API_KEY`. |
| `FRED_API_KEY` | secret | optional | Official yields fallback ([free key](https://fred.stlouisfed.org/docs/api/api_key.html)) |
| `EIA_API_KEY` | secret | optional | Daily WTI spot ([free key](https://www.eia.gov/opendata/register.php)) |
| `COINGECKO_API_KEY` | secret | optional | Demo key for steadier crypto limits |
| `LLM_ENABLED` | variable | optional | `true` (default) or `false` to pause model calls |
| `CLAUDE_MODEL` | variable | optional | Claude Code model alias, default `haiku`. It is configurable so you can follow alias changes. |
| `CLAUDE_EFFORT` | variable | optional | `low` (default) keeps thinking tokens small |
| `LLM_PROVIDER` | variable | optional | Model provider adapter, default `claude-cli` (the only one shipped; see `agent/providers.py`) |

`GITHUB_TOKEN` is provided automatically.

## Setup and deployment

```bash
git clone https://github.com/JoshJestine/Finance-Agent && cd Finance-Agent
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest                                              # tests run offline (no network or model calls)

# One local cycle with the rule-based placeholder (no model call):
python -m agent run --fake-llm --data-dir /tmp/mo-data
# One local cycle with Claude (uses your local `claude` login, one small call):
python -m agent run --force --data-dir /tmp/mo-data

# Preview the site locally
mkdir -p /tmp/mo-site && cp -r web/* /tmp/mo-site && cp -r /tmp/mo-data /tmp/mo-site/data
python -m http.server -d /tmp/mo-site 8000          # open http://localhost:8000
```

To deploy (the repo must be **public** for free Actions minutes and Pages):
1. Push to `main`.
2. Enable Pages with "GitHub Actions" as the source: Settings → Pages → Build and deployment, or
   `gh api -X POST repos/OWNER/REPO/pages -f build_type=workflow`.
3. Add the secrets above, at least `CLAUDE_CODE_OAUTH_TOKEN`.
4. Run `gh workflow run agent.yml -f force=true` to start immediately. Pushing `heartbeat.yml` starts the 15-minute heartbeat; its 2-hourly cron restarts it if it ever stops.

## Operations

- **Health:** the Status section shows the last run, its success or failure, model state, freshness per
  source, flagged data and quarantined headlines, and a strip of the last 50 runs. A failed scheduled run
  also shows as a red ✗ in the Actions tab, and GitHub emails the repo owner.
- **Alerts:** each run computes alerts (3 failed runs in a row, the model unavailable for 6 hours, a
  critical source down for 2 hours). The workflow opens a GitHub issue labelled `agent-alert` and closes it
  when the condition clears. `python -m agent alerts` prints the current list.
- **Investigating a call:** fetch the data branch (`git fetch origin data && git worktree add /tmp/d data`),
  then `python -m agent explain 2026-12-18T14 --data-dir /tmp/d` or `python -m agent replay --all --data-dir /tmp/d`.
- **Data and retention:** state lives on the `data` branch as a single force-pushed commit.
  `archive/outlooks.jsonl` keeps 365 days, `health.json` the last 50 runs, and the site's `history.json`
  30 days. `archive/predictions.jsonl` (one row per session) is kept. The decision log
  (`archive/decisions/*.jsonl.gz`) keeps 30 days and the activity log 14.
- **Accuracy method:** one official call per session, defined as the last outlook made before the 09:30
  ET open. It is scored on SPY's close-to-close move:
  - bullish is a hit above +0.25%
  - bearish is a hit below −0.25%
  - neutral is a hit within ±0.25%

  An always-bullish baseline is shown alongside, with a 95% Wilson interval and a Brier score so a short
  lucky streak isn't mistaken for skill. Stock calls are graded after 1 and 5 sessions and compared with
  random S&P 500 stocks on the same days and with the screen's own top picks.
- **Calendar upkeep:** refresh `config/calendar.yaml` quarterly from the official schedule URLs listed in
  its header. The health panel warns when fewer than 30 days of events remain.
- **Licensing:** see `docs/DATA_SOURCES.md`. To stop showing Yahoo-derived values publicly, set
  `sources.yahoo.public_display: false`.

### Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Red "agent hasn't run" banner | The heartbeat stopped and cron is delayed or disabled. Check the Actions tab, run `gh workflow enable heartbeat.yml agent.yml`, then `gh workflow run heartbeat.yml`. |
| Yahoo `failed` in Status | Yahoo rate-limited the runner's IP. Usually clears within a few runs; Stooq covers daily closes meanwhile. |
| "Model unavailable (rate limit)" | Your plan's usage limit was reached. The agent waits out the cooldown automatically. |
| "Model unavailable (access refused)" | Either the token expired or was revoked (rotate it, see above), or the error says `403 Your role does not include access to this feature`: your Claude organization no longer allows Claude Code for your role. First check that your own login still works (`claude -p "hi" --model haiku`). If it does, the stored token is what's refused: rotate it (see above). If it doesn't, only an org admin can fix it. The agent retries every 12 hours and the scorecard keeps the site current meanwhile. |
| Outlook never updates, model "Paused" | `LLM_ENABLED=false`, or the `CLAUDE_CODE_OAUTH_TOKEN` secret is missing. |
