"""CoinGecko simple price API for BTC/ETH (24/7). Demo key optional; attribution required."""
from __future__ import annotations

from datetime import datetime, timezone

import httpx

from agent.sources.base import SourceError, SourceResult, http_get

URL = "https://api.coingecko.com/api/v3/simple/price"
COINS = {"bitcoin": "btc", "ethereum": "eth"}


def parse(payload: dict) -> dict:
    out = {}
    for coin, key in COINS.items():
        row = payload.get(coin) or {}
        if "usd" not in row:
            continue
        ts = row.get("last_updated_at")
        out[key] = {
            "price": float(row["usd"]),
            "change_24h_pct": float(row["usd_24h_change"]) if row.get("usd_24h_change") is not None else None,
            "ts": datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z") if ts else None,
        }
    return out


def fetch(client: httpx.Client, api_key: str | None = None) -> SourceResult:
    headers = {"x-cg-demo-api-key": api_key} if api_key else {}
    params = {"ids": ",".join(COINS), "vs_currencies": "usd",
              "include_24hr_change": "true", "include_last_updated_at": "true"}
    data = parse(http_get(client, URL, params=params, headers=headers).json())
    if not data:
        raise SourceError("CoinGecko returned no prices")
    as_of = max((v["ts"] for v in data.values() if v["ts"]), default=None)
    return SourceResult(key="coingecko", status="ok" if len(data) == len(COINS) else "degraded",
                        data=data, as_of=as_of)
