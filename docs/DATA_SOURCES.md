# Data sources: limits, licensing and display terms

This was last reviewed on 2026-12-18. Terms change, so re-check each source before you rely on it.
Every source has a `public_display` switch in `config/settings.yaml`. Set it to `false` and the
agent can still analyse that source's data, but its values are blanked on the public site.

| Source | Used for | Key | Free-tier limits | Public display / licence | Risk |
|---|---|---|---|---|---|
| **Yahoo Finance via `yfinance`** | Indices, sector ETFs, VIX, intraday 5Y/10Y/30Y yields, index futures, WTI, gold, DXY, BTC/ETH fallback | none | Unofficial, with no published limit. The agent makes **2 batched requests a run**, about 192 a day. Yahoo rate-limits or blocks shared cloud IPs from time to time (`YFRateLimitError`). | Yahoo's ToS restrict automated collection and **public display without permission**, and `yfinance` says it is "for personal use only". **The site owner has knowingly accepted this risk.** If Yahoo objects, set `sources.yahoo.public_display: false`. | **High** (legal and reliability) |
| **Stooq** CSV | Daily-close fallback for anything Yahoo did not return | Since about March 2026, possibly yes (`STOOQ_API_KEY`, parameter unverified) | Daily quota undisclosed. Over-quota returns HTTP 200 with "Exceeded the daily hits limit", which the agent detects. Used only when Yahoo misses a symbol. | No published terms; treated as personal use. | Medium |
| **U.S. Treasury daily par yield curve** (XML) | Official 2Y/10Y/30Y and curve spreads | none | No stated limit; 1 request a run. **Daily only**: based on about 3:30pm ET quotes and posted by about 6pm ET. | U.S. government work, public domain. | Low |
| **FRED** (DGS2/DGS10/DGS30) | Fallback for official yields | `FRED_API_KEY` (free) | About 120 req/min per key (third-party figure). 3 requests a run. Daily, about one business day behind. | These series are **public domain, citation requested**. Shown with the required notice: *"This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis."* **Do not add** SP500, DJIA or ICE BofA series: they are copyrighted and their redistribution is restricted. | Low |
| **EIA API v2** (WTI spot, RWTC) | Daily WTI reference price | `EIA_API_KEY` (free) | Throttled per second and per hour (numbers not published); 1 request a run. Daily. | U.S. government data, subject to the EIA API terms. | Low |
| **CoinGecko** simple price | BTC/ETH price and 24h change | optional `COINGECKO_API_KEY` (Demo) | Demo tier: 100 calls/min and 10,000 calls/month. The agent uses 1 call a run, about 2,900 a month. | **Attribution required.** The site shows "Data provided by CoinGecko" with a link. | Low |
| **RSS headlines**: Fed, BLS, Yahoo Finance, CNBC, MarketWatch | News context (N-ids) | none | 6 feeds, 1 request each per run. | **Only the headline, source, time and an outbound link** are stored or shown. Article text is never reproduced. Fed and BLS are government (public domain). Commercial feed terms vary; Yahoo explicitly allows unmodified display with attribution. Reuters has had no public RSS since 2020. | Low to medium |
| **Economic calendar** (`config/calendar.yaml`) | FOMC, CPI, jobs, PPI, JOLTS, GDP, PCE dates | none | n/a | Compiled from official Fed, BLS and BEA schedules (public domain). Covers through **2027-06-29**. The health panel warns 30 days before it runs out, so refresh it from the URLs in the file header. | Low |

## Sources considered and rejected

- **Finnhub (free):** its ToS forbid redistributing even derived results, and the economic calendar is premium.
- **Alpha Vantage (free):** 25 requests a day is too few for 15-minute runs, and the redistribution terms are unclear.
- **Forex Factory calendar export:** republishing requires consent.
- **FRED SP500 / DJIA / ICE BofA:** reproduction requires permission from the copyright holder.

## Known data caveats

- Intraday quotes from Yahoo are typically delayed up to about 15 minutes.
- `ES=F`/`NQ=F` are continuous front-month contracts. On quarterly roll days (the third Friday of
  Mar/Jun/Sep/Dec) the "change vs prior close" mixes two contracts and can overstate the move by
  the roll spread.
- The yield change for `^TNX`/`^TYX` is measured against Yahoo's prior daily close. The official
  Treasury curve is a different daily snapshot taken at 3:30pm ET.
- The 2-year yield has no reliable free intraday source, so it comes from the official daily curve.
