from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from agent.config import get_settings


@pytest.fixture
def settings():
    return get_settings()


@pytest.fixture
def now():
    return datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)  # Fri 10:00 ET, market open


def make_daily(symbols, n=260, start=100.0, drift=0.001, end="2026-12-18", seed=1):
    """Synthetic yfinance-shaped daily frame with (ticker, field) MultiIndex columns."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=end, periods=n)
    cols, data = [], []
    for i, sym in enumerate(symbols):
        rets = rng.normal(drift, 0.01, n)
        closes = (start + i) * np.cumprod(1 + rets)
        for fld in ("Open", "High", "Low", "Close", "Adj Close", "Volume"):
            cols.append((sym, fld))
            data.append(closes if fld != "Volume" else np.full(n, 1e6))
    return pd.DataFrame(np.array(data).T, index=idx, columns=pd.MultiIndex.from_tuples(cols))


def make_intraday(symbols, end="2026-12-18 14:55", n=12):
    idx = pd.date_range(end=end, periods=n, freq="5min", tz="UTC")
    cols, data = [], []
    for i, sym in enumerate(symbols):
        for fld in ("Close",):
            cols.append((sym, fld))
            data.append(np.linspace(100 + i, 101 + i, n))
    return pd.DataFrame(np.array(data).T, index=idx, columns=pd.MultiIndex.from_tuples(cols))


@pytest.fixture
def fake_downloader():
    def dl(**kwargs):
        syms = kwargs["tickers"]
        if kwargs.get("interval") == "1d":
            return make_daily(syms)
        return make_intraday(syms)
    return dl
