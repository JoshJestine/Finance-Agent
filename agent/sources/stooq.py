"""Stooq daily-close CSV: fallback for instruments Yahoo did not return.

Stooq answers over-quota requests with HTTP 200 and a text body, and (since 2026) may demand an
API key, so the body is validated before parsing. The `apikey` parameter is sent only when
STOOQ_API_KEY is set (parameter name unverified; failures are isolated per symbol).
"""
from __future__ import annotations

import io

import httpx
import pandas as pd

from agent.sources.base import SourceError, SourceResult, http_get

URL = "https://stooq.com/q/d/l/"


def parse_csv(text: str) -> pd.Series:
    head = text.lstrip()[:200].lower()
    if "exceeded the daily hits limit" in head:
        raise SourceError("stooq daily quota exceeded")
    if not head.startswith("date,"):
        raise SourceError("stooq returned non-CSV body")
    df = pd.read_csv(io.StringIO(text))
    if df.empty or "Close" not in df.columns:
        raise SourceError("stooq CSV empty")
    s = pd.Series(pd.to_numeric(df["Close"], errors="coerce").values, index=pd.to_datetime(df["Date"]))
    return s.dropna().astype(float).sort_index()


def fetch(symbol_map: dict[str, str], client: httpx.Client, api_key: str | None = None,
          max_symbols: int = 15) -> SourceResult:
    """symbol_map: {yahoo_symbol: stooq_symbol}. Returns {"daily": {yahoo_symbol: Series}}."""
    daily: dict[str, pd.Series] = {}
    errors: list[str] = []
    for ysym, ssym in list(symbol_map.items())[:max_symbols]:
        params = {"s": ssym, "i": "d"}
        if api_key:
            params["apikey"] = api_key
        try:
            s = parse_csv(http_get(client, URL, params=params).text)
            daily[ysym] = s.iloc[-300:]
        except SourceError as exc:
            errors.append(f"{ssym}: {exc}")
            if "quota" in str(exc):
                break
        except httpx.HTTPError as exc:
            errors.append(f"{ssym}: {type(exc).__name__}")
    if not daily:
        if not api_key and errors and all("non-CSV" in e for e in errors):
            # Stooq now asks for an API key; without one this fallback is simply unavailable.
            return SourceResult(key="stooq", status="disabled",
                                detail="Stooq requires an API key (STOOQ_API_KEY not set)")
        raise SourceError("; ".join(errors) or "no symbols requested")
    as_of = max(s.index[-1] for s in daily.values()).date().isoformat()
    return SourceResult(key="stooq", status="ok" if not errors else "degraded",
                        data={"daily": daily}, as_of=as_of, detail="; ".join(errors) or None)
