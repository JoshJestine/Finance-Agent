"""FRED: official daily Treasury constant-maturity yields (DGS2/DGS10/DGS30, public domain).

Requires a free FRED_API_KEY. Daily data from the H.15 release, roughly one business day behind.
"""
from __future__ import annotations

import httpx

from agent.sources.base import SourceError, SourceResult, http_get

URL = "https://api.stlouisfed.org/fred/series/observations"
SERIES = {"us2y": "DGS2", "us10y": "DGS10", "us30y": "DGS30"}


def latest_observation(payload: dict) -> tuple[str, float] | None:
    for obs in payload.get("observations", []):  # requested newest-first
        v = obs.get("value")
        if v not in (None, "", "."):
            return obs["date"], float(v)
    return None


def fetch(client: httpx.Client, api_key: str | None) -> SourceResult:
    if not api_key:
        return SourceResult(key="fred", status="disabled", detail="FRED_API_KEY not set")
    out: dict[str, dict] = {}
    for key, series in SERIES.items():
        params = {"series_id": series, "api_key": api_key, "file_type": "json",
                  "sort_order": "desc", "limit": 10}
        obs = latest_observation(http_get(client, URL, params=params).json())
        if obs:
            out[key] = {"date": obs[0], "value": obs[1], "series": series,
                        "url": f"https://fred.stlouisfed.org/series/{series}"}
    if not out:
        raise SourceError("FRED returned no observations")
    as_of = max(v["date"] for v in out.values())
    return SourceResult(key="fred", status="ok" if len(out) == len(SERIES) else "degraded",
                        data=out, as_of=as_of)
