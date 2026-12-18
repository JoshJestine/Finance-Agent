"""Pure technical indicators on daily close series (no I/O)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def _clean(s: pd.Series | None) -> pd.Series:
    if s is None:
        return pd.Series(dtype=float)
    return pd.to_numeric(s, errors="coerce").dropna().astype(float)


def pct_return(s: pd.Series, periods: int) -> float | None:
    s = _clean(s)
    if len(s) <= periods or s.iloc[-1 - periods] == 0:
        return None
    return (s.iloc[-1] / s.iloc[-1 - periods] - 1.0) * 100.0


def sma(s: pd.Series, n: int) -> float | None:
    s = _clean(s)
    return float(s.iloc[-n:].mean()) if len(s) >= n else None


def pct_vs_sma(s: pd.Series, n: int) -> float | None:
    m = sma(s, n)
    s = _clean(s)
    return (s.iloc[-1] / m - 1.0) * 100.0 if m else None


def rsi(s: pd.Series, n: int = 14) -> float | None:
    """Wilder's RSI."""
    s = _clean(s)
    if len(s) <= n:
        return None
    delta = s.diff().dropna()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean().iloc[-1]
    avg_loss = loss.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean().iloc[-1]
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return float(100.0 - 100.0 / (1.0 + rs))


def realized_vol(s: pd.Series, n: int = 20) -> float | None:
    """Annualized realized volatility of daily returns, in %."""
    s = _clean(s)
    if len(s) <= n:
        return None
    r = np.log(s / s.shift(1)).dropna().iloc[-n:]
    return float(r.std(ddof=1) * math.sqrt(252) * 100.0)


def percentile_rank(s: pd.Series, lookback: int = 252) -> float | None:
    """Where the latest value sits within the lookback window (0-100)."""
    s = _clean(s).iloc[-lookback:]
    if len(s) < 20:
        return None
    return float((s < s.iloc[-1]).mean() * 100.0)


def trend_label(vs50: float | None, vs200: float | None) -> str | None:
    if vs50 is None or vs200 is None:
        return None
    if vs50 > 0 and vs200 > 0:
        return "uptrend"
    if vs50 < 0 and vs200 < 0:
        return "downtrend"
    return "mixed"


def series_summary(s: pd.Series) -> dict:
    """Standard indicator set for an index/ETF close series."""
    vs50, vs200 = pct_vs_sma(s, 50), pct_vs_sma(s, 200)
    return {
        "ret_5d": pct_return(s, 5),
        "ret_1m": pct_return(s, 21),
        "ret_3m": pct_return(s, 63),
        "vs_ma20": pct_vs_sma(s, 20),
        "vs_ma50": vs50,
        "vs_ma200": vs200,
        "rsi14": rsi(s, 14),
        "rvol20": realized_vol(s, 20),
        "trend": trend_label(vs50, vs200),
    }
