"""Yahoo Finance via yfinance: daily history (for indicators) plus latest intraday prints.

Two batched requests per run regardless of instrument count. Yahoo's terms restrict automated
collection and public display; the site owner has accepted that risk (see docs/DATA_SOURCES.md).
"""
from __future__ import annotations

from typing import Callable

import pandas as pd

from agent.sources.base import SourceError, SourceResult

Downloader = Callable[..., pd.DataFrame]


def _default_downloader(**kwargs) -> pd.DataFrame:
    import yfinance as yf

    return yf.download(**kwargs)


def extract_field(df: pd.DataFrame, symbol: str, field: str = "Close") -> pd.Series:
    """Pull one column for one symbol from a yfinance frame (handles both column layouts)."""
    if df is None or df.empty:
        return pd.Series(dtype=float)
    cols = df.columns
    s = None
    if isinstance(cols, pd.MultiIndex):
        lvl0, lvl1 = cols.get_level_values(0), cols.get_level_values(1)
        if symbol in lvl0 and field in lvl1:
            s = df[(symbol, field)]
        elif field in lvl0 and symbol in lvl1:
            s = df[(field, symbol)]
    elif field in cols:
        s = df[field]
    if s is None:
        return pd.Series(dtype=float)
    if isinstance(s, pd.DataFrame):
        s = s.iloc[:, 0]
    return pd.to_numeric(s, errors="coerce").dropna().astype(float)


def _iso_utc(ts) -> str:
    t = pd.Timestamp(ts)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return t.isoformat().replace("+00:00", "Z")


def fetch(symbols: list[str], downloader: Downloader | None = None) -> SourceResult:
    dl = downloader or _default_downloader
    common = dict(tickers=symbols, group_by="ticker", auto_adjust=False, progress=False, threads=True)

    daily: dict[str, pd.Series] = {}

    def collect(frame: pd.DataFrame, syms: list[str]) -> None:
        for sym in syms:
            s = extract_field(frame, sym)
            if not s.empty:
                s.index = pd.to_datetime(s.index).tz_localize(None) if getattr(s.index, "tz", None) else pd.to_datetime(s.index)
                daily[sym] = s

    collect(dl(period="14mo", interval="1d", **common), symbols)
    # Yahoo's batch endpoint occasionally drops a symbol; retry just those once.
    retry = [s for s in symbols if s not in daily]
    if retry and daily:
        try:
            collect(dl(period="14mo", interval="1d", **{**common, "tickers": retry}), retry)
        except Exception:  # noqa: BLE001 - fall through to the Stooq fallback
            pass

    last: dict[str, dict] = {}
    intraday: dict[str, pd.Series] = {}
    try:
        intra_df = dl(period="5d", interval="5m", prepost=True, **common)
        for sym in symbols:
            s = extract_field(intra_df, sym)
            if not s.empty:
                last[sym] = {"price": float(s.iloc[-1]), "ts": _iso_utc(s.index[-1])}
                idx = pd.to_datetime(s.index)
                s.index = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
                intraday[sym] = s
    except Exception as exc:  # intraday is a nice-to-have; daily bars still work
        intra_err = f"intraday failed: {type(exc).__name__}"
    else:
        intra_err = None

    if not daily and not last:
        raise SourceError("yfinance returned no data (possible rate limit or block)")

    missing = [s for s in symbols if s not in daily]
    status = "ok" if not missing and not intra_err else "degraded"
    newest = max((v["ts"] for v in last.values()), default=None)
    detail = "; ".join(x for x in [f"missing daily: {', '.join(missing)}" if missing else "", intra_err or ""] if x)
    return SourceResult(
        key="yahoo", status=status, data={"daily": daily, "last": last, "intraday": intraday, "missing": missing},
        as_of=newest, detail=detail or None,
    )
