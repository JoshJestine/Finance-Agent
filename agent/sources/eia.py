"""EIA API v2: WTI Cushing spot price (daily, U.S. government data). Requires a free EIA_API_KEY."""
from __future__ import annotations

import httpx

from agent.sources.base import SourceError, SourceResult, http_get

URL = "https://api.eia.gov/v2/petroleum/pri/spt/data/"


def parse(payload: dict) -> list[dict]:
    rows = (payload.get("response") or {}).get("data") or []
    out = []
    for r in rows:
        try:
            out.append({"date": r["period"], "value": float(r["value"])})
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out, key=lambda r: r["date"], reverse=True)


def fetch(client: httpx.Client, api_key: str | None) -> SourceResult:
    if not api_key:
        return SourceResult(key="eia", status="disabled", detail="EIA_API_KEY not set")
    params = {
        "api_key": api_key, "frequency": "daily", "data[0]": "value",
        "facets[series][]": "RWTC", "sort[0][column]": "period",
        "sort[0][direction]": "desc", "length": 10,
    }
    rows = parse(http_get(client, URL, params=params).json())
    if not rows:
        raise SourceError("EIA returned no WTI rows")
    return SourceResult(key="eia", data={"latest": rows[0], "recent": rows}, as_of=rows[0]["date"])
