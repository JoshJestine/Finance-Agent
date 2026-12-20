# Architecture

An autonomous agent loop on free infrastructure: GitHub Actions runs it, a git branch stores its state, and
GitHub Pages serves a static dashboard. Visitors only ever read JSON; they never trigger a model call.

```mermaid
flowchart LR
    subgraph Trigger
        HB[heartbeat.yml<br/>every 15 min] --> AG
        CRON[agent.yml cron<br/>backup] --> AG
    end
    subgraph AG[agent run · one 15-minute slot]
        direction TB
        I[Ingest<br/>Yahoo, Treasury, FRED, EIA,<br/>CoinGecko, RSS, calendar] --> Q[Data-quality checks<br/>+ input guard]
        Q --> F[Fact registry<br/>F/N/E/S ids]
        F --> SC[Rule-based scorecard]
        F --> ST[S&P 500 screen<br/>~30-name shortlist]
        SC & ST --> G{Materiality<br/>gate}
        G -- nothing changed --> KEEP[Keep last call]
        G -- changed / stale --> M[Maker: Claude via<br/>provider interface]
        M --> V[Hard rules<br/>schema · citations · consistency · picks]
        V -- fail --> M
        V -- pass --> R[Checker: reviewer]
        R -- objection --> M
        R -- approve / notes --> P[Publish]
        M & V & R --> L[(Decision log)]
        P --> GR[Grade past calls<br/>vs SPY and baselines]
        GR --> EV[Evals + alerts]
    end
    AG --> D[(data branch<br/>squashed, force-pushed)]
    AG --> PG[GitHub Pages<br/>web/ + data/*.json]
    EV -- alert --> ISS[GitHub issue<br/>agent-alert]
```

## One run, step by step

| Step | Module | Notes |
|---|---|---|
| Slot lock | `run.py`, `market_clock.py` | Keyed to the 15-minute UTC slot; duplicate triggers are no-ops. Concurrency group prevents overlap. |
| Ingest | `ingest.py`, `sources/*` | Parallel, retried with backoff, per-source isolation; Stooq fallback for daily closes. |
| Quality + guard | `quality.py`, `guard.py` | Range, move and staleness checks; 10-year Yahoo vs Treasury reconciliation; headline quarantine and sanitising. |
| Facts | `snapshot.py`, `indicators.py` | Every number the model may use becomes a `Fact` with an id, source URL and timestamp. |
| Second opinion | `scorecard.py` | 12 readings in 6 groups, fixed weights, −100..+100. Graded exactly like the AI. |
| Shortlist | `stocks.py` | All S&P 500 members ranked; strongest, weakest and most unusually volatile go to the model with analyst data and headlines. |
| Gate | `gate.py` | Bucketed fingerprint of the market. The model is called only on a material change or when the call is 2 h old (open) / 6 h (closed). Usage-limit back-off with exponential cooldown. |
| Maker | `providers.py`, `llm.py`, `prompt.py` | `claude -p` with a JSON schema, no tools, subscription OAuth token. Provider interface keeps vendors swappable. |
| Checker | `analysis.py`, `citations.py`, `review.py` | Hard rules reject; reviewer sends back once; unresolved objections are published as notes. |
| Audit | `audit.py` | Inputs, every draft, every objection, prompt hash and result, per decision, gzipped JSONL. |
| Grading | `scoring.py`, `stocks.py` | One official pre-open call per session; Wilson intervals; Brier score; picks at 1 and 5 sessions vs random and screen baselines. |
| Evals + alerts | `evals.py`, `run.py` | Guardrail suite, decision metrics, regression re-validation; alert conditions for the workflow. |

## Failure modes and what happens

| Failure | Behaviour |
|---|---|
| One data source down | Run continues; source marked failed in the status panel; alert after 2 hours for critical sources. |
| All market data down | Run marked failed; the previous snapshot and call stay up, labelled stale. |
| Model rate-limited or refused | Exponential cooldown (30 min to 12 h); last valid call shown with a notice; scorecard stays live; alert after 6 hours. |
| Model output invalid twice | Nothing published; previous call stays; decision log records both drafts and why each failed. |
| Reviewer objection survives a revision | The call is published with the objection shown as a reviewer note. |
| Revision breaks a hard rule | The first draft (which passed the hard rules) is published with the reviewer's notes. |
| Prompt injection in a headline | Headline quarantined, listed on the status panel and in the decision log; never reaches the model. |
| Scheduler stalls | Banner after 45 minutes, red after 2 hours; heartbeat restarts every 2 hours; keepalive stops GitHub disabling cron. |

## Security

- The model token lives only in a GitHub Actions secret and the runner's environment. Logs pass through a
  redaction filter; `ANTHROPIC_API_KEY` is refused so billing can't silently switch to pay-per-token.
- Workflows default to no permissions; each job requests only what it needs. Actions are pinned to commit
  SHAs and updated by Dependabot. CodeQL scans Python and JavaScript weekly and on every change.
- The dashboard never uses `innerHTML` with data and only links to `http(s)` URLs.
