"""Run every source in parallel, apply fallbacks, and return one raw bundle for the run."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

import httpx
import pandas as pd

from agent.config import Env, Settings
from agent.logging_setup import log
from agent.market_clock import SessionInfo
from agent.sources import calendar as cal_src
from agent.sources import coingecko, eia, fred, rss, stooq, treasury, yahoo
from agent.sources.base import SourceResult, make_client, run_source

logger = logging.getLogger(__name__)


@dataclass
class RawData:
    session: SessionInfo
    now: datetime
    results: dict[str, SourceResult] = field(default_factory=dict)
    daily: dict[str, pd.Series] = field(default_factory=dict)      # yahoo symbol -> daily closes
    last: dict[str, dict] = field(default_factory=dict)            # yahoo symbol -> latest print
    daily_source: dict[str, str] = field(default_factory=dict)     # yahoo symbol -> source key
    intraday: dict[str, pd.Series] = field(default_factory=dict)   # yahoo symbol -> 5-minute closes (UTC)

    def get(self, key: str) -> SourceResult | None:
        return self.results.get(key)

    def data(self, key: str):
        r = self.results.get(key)
        return r.data if r and r.ok else None


def ingest(settings: Settings, env: Env, session: SessionInfo, now: datetime,
           client: httpx.Client | None = None, yahoo_downloader=None) -> RawData:
    own_client = client is None
    client = client or make_client()
    symbols = [i.symbol for i in settings.instruments]
    try:
        jobs = {
            "yahoo": lambda: yahoo.fetch(symbols, downloader=yahoo_downloader),
            "treasury": lambda: treasury.fetch(client, now),
            "fred": lambda: fred.fetch(client, env.fred_api_key),
            "eia": lambda: eia.fetch(client, env.eia_api_key),
            "coingecko": lambda: coingecko.fetch(client, env.coingecko_api_key),
            "news": lambda: rss.fetch(settings.rss_feeds, client, settings.headline_keywords, now),
            "calendar": lambda: cal_src.fetch(now),
        }
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = {k: pool.submit(run_source, k, fn) for k, fn in jobs.items()}
            results = {k: f.result() for k, f in futures.items()}

        raw = RawData(session=session, now=now, results=results)
        y = results["yahoo"]
        if y.ok:
            raw.daily.update(y.data["daily"])
            raw.last.update(y.data["last"])
            raw.intraday.update(y.data.get("intraday") or {})
            raw.daily_source.update({s: "yahoo" for s in y.data["daily"]})

        # Fallback: Stooq daily closes for anything Yahoo didn't return.
        missing = {i.symbol: i.stooq for i in settings.instruments if i.stooq and i.symbol not in raw.daily}
        if missing:
            st = run_source("stooq", lambda: stooq.fetch(missing, client, env.stooq_api_key))
            st.fallback_used = "for " + ", ".join(sorted(missing))[:200]
            results["stooq"] = st
            if st.ok:
                for sym, series in st.data["daily"].items():
                    raw.daily[sym] = series
                    raw.daily_source[sym] = "stooq"
                if y.ok:
                    y.fallback_used = "stooq"
        else:
            results["stooq"] = SourceResult(key="stooq", status="disabled", detail="not needed this run")

        ok = sum(1 for r in results.values() if r.ok)
        log(logger, logging.INFO, "ingest complete", sources_ok=ok, sources_total=len(results),
            instruments=len(raw.daily))
        return raw
    finally:
        if own_client:
            client.close()
