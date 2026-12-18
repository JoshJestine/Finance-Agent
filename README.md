# US Market Outlook Agent

An autonomous agent that runs every 15 minutes, 24/7. Each run it collects free US market data, asks Claude
(Haiku) for a short outlook, and publishes the result to a public dashboard. Every claim on the dashboard
links to the data point behind it.

**Live site:** https://joshjestine.github.io/Finance-Agent/

> Informational only; not investment advice. Outlooks are probabilistic, often wrong, and always
> shown with their confidence and uncertainty. The track record is scored honestly against SPY.

## How it works

```
heartbeat.yml dispatches at :07/:22/:37/:52 (agent.yml cron as backup)  ← concurrency group: never overlaps
  └─ python -m agent run
       1. Market clock: NYSE session (open / pre / post / closed / holiday), via exchange_calendars
       2. Ingest in parallel: Yahoo (yfinance), Treasury, FRED, EIA, CoinGecko, RSS, calendar
          (retries with backoff; Stooq fallback; a failing source never breaks the run)
       3. Indicators: returns, MAs, RSI, breadth, curve spreads, VIX percentile; each one a citable fact (F/N/E ids)
       4. Materiality gate: the model is called only if something changed or the outlook is too old
       5. claude -p --model haiku --json-schema …  → Pydantic validation + citation check (1 retry)
       6. Score yesterday's official call against SPY; write JSON; prune history
  ├─ force-push data/ to the `data` branch (one squashed commit, so the repo never grows)
  └─ deploy web/ + data/*.json to GitHub Pages
```

The website is static HTML, CSS and JS that reads `data/*.json`. **Visitors never trigger model calls.**

| Path | What |
|---|---|
| `agent/` | Python package: `sources/`, `indicators.py`, `snapshot.py` (fact registry), `gate.py`, `llm.py`, `analysis.py`, `citations.py`, `scoring.py`, `store.py`, `run.py` |
| `config/settings.yaml` | Instruments, feeds, thresholds, retention, per-source `public_display` flags |
| `config/calendar.yaml` | Economic calendar from official schedules (refresh quarterly) |
| `web/` | Dashboard (no build step) |
| `.github/workflows/` | `agent.yml` (run, deploy, backup cron), `heartbeat.yml` (reliable 15-minute trigger), `ci.yml` (tests), `keepalive.yml` |
| `docs/DATA_SOURCES.md` | Every source's limits, licensing and display terms |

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
3. Trigger a run with `gh workflow run agent.yml -f force=true`, then check the Status section on the
   site, or `gh run watch`.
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
  source, and a strip of the last 50 runs. A failed scheduled run also shows as a red ✗ in the Actions
  tab, and GitHub emails the repo owner.
- **Data and retention:** state lives on the `data` branch as a single force-pushed commit.
  `archive/outlooks.jsonl` keeps 365 days, `health.json` the last 50 runs, and the site's `history.json`
  30 days. `archive/predictions.jsonl` (one row per session) is kept.
- **Accuracy method:** one official call per session, defined as the last outlook made before the 09:30
  ET open. It is scored on SPY's close-to-close move:
  - bullish is a hit above +0.25%
  - bearish is a hit below −0.25%
  - neutral is a hit within ±0.25%

  An always-bullish baseline is shown alongside for honesty.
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
| "Model unavailable (auth)" | Token expired or revoked. Rotate it (see above). |
| Outlook never updates, model "Paused" | `LLM_ENABLED=false`, or the `CLAUDE_CODE_OAUTH_TOKEN` secret is missing. |
