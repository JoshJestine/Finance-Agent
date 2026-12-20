"""S&P 500 stock screen: the shortlist the AI picks from, predicted closes, and grading of the picks.

Everything in this module is rule-based and explained on the "How it works" page:
- every S&P 500 member gets a stock score from -100 to +100 (trend, momentum against the S&P 500,
  RSI and volume);
- the strongest, the weakest and the most unusually volatile names form the AI's shortlist,
  together with analyst targets, the next earnings date and recent headlines;
- the AI chooses up to 5 buys and 5 names to avoid from that shortlist only. The predicted close
  for each pick is computed here from a published formula, never typed by the AI;
- after each session closes, the picks are graded against what actually happened.
"""
from __future__ import annotations

import csv
import io
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from agent import guard, scoring
from agent.config import CONFIG_DIR, Feed, Settings
from agent.logging_setup import log, redact
from agent.market_clock import SessionInfo, parse_iso, session_bounds, utcnow_iso
from agent.scorecard import _rsi_score
from agent.sources import rss
from agent.sources.base import SourceResult, http_get, make_client
from agent.sources.yahoo import extract_field
from agent.store import Store

logger = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
BENCH = "SPY"
CACHE = "cache"
PICKS_FILE = "archive/picks.jsonl"                    # the AI's graded picks
SCREEN_PICKS_FILE = "archive/screen_picks.jsonl"      # the screen's own top picks: a baseline the AI must beat
BASELINE_FILE = "archive/pick_baselines.jsonl"        # per session: share of S&P 500 members that beat SPY
HORIZON_LONG = 5                                      # also grade picks over 5 sessions
MIN_HISTORY = 210                       # trading days of data needed to score a stock
WEIGHTS = {"trend": 0.30, "rs3m": 0.30, "rs1m": 0.15, "rsi": 0.15, "volume": 0.10}
ROLE_LABEL = {"strong": "screen: strongest", "weak": "screen: weakest", "volatile": "screen: unusually volatile"}
NEWS_TTL_MIN = 60


def yahoo_symbol(ticker: str) -> str:
    return ticker.replace(".", "-")


def quote_url(ticker: str) -> str:
    return f"https://finance.yahoo.com/quote/{yahoo_symbol(ticker)}"


def _num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else v


def _r(x, dp=2):
    v = _num(x)
    return None if v is None else round(v, dp)


# --- universe -------------------------------------------------------------------------------

def parse_universe(text: str) -> list[dict]:
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        t = (r.get("Symbol") or "").strip().upper()
        if t:
            rows.append({"ticker": t, "symbol": yahoo_symbol(t), "name": (r.get("Security") or t).strip(),
                         "sector": (r.get("GICS Sector") or "").strip(),
                         "industry": (r.get("GICS Sub-Industry") or "").strip()})
    return rows


def load_universe(store: Store, client, now: datetime, url: str) -> tuple[list[dict], SourceResult]:
    """S&P 500 members: refreshed weekly from the open dataset, else the cached or bundled copy."""
    meta = store.read(f"{CACHE}/meta.json", {}) or {}
    cached = store.path(f"{CACHE}/sp500.csv")
    fetched = meta.get("universe_fetched_at")
    err = None
    if cached.exists() and fetched and now - parse_iso(fetched) < timedelta(days=7):
        text, origin = cached.read_text(encoding="utf-8"), "cached list"
    else:
        try:
            text = http_get(client, url).text
            if len(parse_universe(text)) < 480:
                raise ValueError("list looks incomplete")
            Store._atomic(cached, text)
            meta["universe_fetched_at"] = fetched = utcnow_iso(now)
            store.write(f"{CACHE}/meta.json", meta)
            origin = "refreshed"
        except Exception as exc:  # noqa: BLE001
            err = redact(f"{type(exc).__name__}: {exc}")[:160]
            if cached.exists():
                text, origin = cached.read_text(encoding="utf-8"), "cached list"
            else:
                text, origin = (CONFIG_DIR / "sp500.csv").read_text(encoding="utf-8"), "bundled list"
    rows = parse_universe(text)
    return rows, SourceResult(key="sp500", status="degraded" if err else "ok", as_of=fetched,
                              detail=f"{len(rows)} companies ({origin})", error=err)


# --- price history (cached daily; refreshed once per session) ----------------------------

def _default_downloader(**kwargs) -> pd.DataFrame:
    import yfinance as yf

    return yf.download(**kwargs)


def _frame(df: pd.DataFrame, symbols: list[str], fld: str) -> pd.DataFrame:
    cols = {}
    for s in symbols:
        x = extract_field(df, s, fld)
        if not x.empty:
            idx = pd.to_datetime(x.index)
            x.index = (idx.tz_localize(None) if idx.tz is not None else idx).normalize()
            cols[s] = x[~x.index.duplicated(keep="last")]
    return pd.DataFrame(cols).sort_index()


def _read_cache(store: Store, name: str) -> pd.DataFrame | None:
    p = store.path(f"{CACHE}/{name}")
    if not p.exists():
        return None
    try:
        return pd.read_csv(p, index_col=0, parse_dates=True, compression="gzip")
    except Exception:  # noqa: BLE001 - a corrupt cache is simply rebuilt
        return None


def _write_cache(store: Store, name: str, df: pd.DataFrame) -> None:
    p = store.path(f"{CACHE}/{name}")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    df.to_csv(tmp, float_format="%.4g" if name.startswith("volume") else "%.2f",
              compression={"method": "gzip", "mtime": 0})
    tmp.replace(p)


def load_history(store: Store, symbols: list[str], session: SessionInfo, now: datetime,
                 downloader: Callable) -> tuple[pd.DataFrame | None, pd.DataFrame | None, str | None]:
    meta = store.read(f"{CACHE}/meta.json", {}) or {}
    closes, volume = _read_cache(store, "closes.csv.gz"), _read_cache(store, "volume.csv.gz")
    need = pd.Timestamp(session.last_close_utc).tz_convert(ET).date().isoformat()
    have_all = closes is not None and len(set(symbols) - set(closes.columns)) <= 5
    if have_all and meta.get("history_checked_for") == need:
        return closes, volume, None
    try:
        df = downloader(tickers=symbols, period="14mo", interval="1d", group_by="ticker",
                        auto_adjust=False, progress=False, threads=True)
        c, v = _frame(df, symbols, "Close"), _frame(df, symbols, "Volume")
        c = c[c.index <= pd.Timestamp(need)]
        v = v[v.index <= pd.Timestamp(need)]
        if c.empty or c.shape[1] < len(symbols) * 0.8:
            raise ValueError(f"only {c.shape[1]} of {len(symbols)} stocks returned")
    except Exception as exc:  # noqa: BLE001
        return closes, volume, redact(f"history refresh failed: {type(exc).__name__}: {exc}")[:160]
    _write_cache(store, "closes.csv.gz", c)
    _write_cache(store, "volume.csv.gz", v)
    # Yahoo can lag a few minutes after the close: keep retrying until the session's bar appears
    # (or give up after 6 hours so a data gap can't cause a download every run).
    last = c.index[-1].date().isoformat()
    if last >= need or now - parse_iso(session.last_close_utc) > timedelta(hours=6):
        meta["history_checked_for"] = need
    meta["history_through"] = last
    store.write(f"{CACHE}/meta.json", meta)
    return c, v, None


def live_prices(symbols: list[str], downloader: Callable) -> dict[str, float]:
    df = downloader(tickers=symbols, period="1d", interval="5m", group_by="ticker",
                    auto_adjust=False, progress=False, threads=True, prepost=False)
    out = {}
    for s in symbols:
        x = extract_field(df, s, "Close")
        if not x.empty:
            out[s] = float(x.iloc[-1])
    return out


# --- metrics and the stock score ------------------------------------------------------------

def compute_metrics(closes: pd.DataFrame, volume: pd.DataFrame | None, live: dict[str, float]) -> pd.DataFrame:
    """One row per stock (index = Yahoo symbol). Percent values are in %, e.g. 4.2 = +4.2%."""
    c = closes.sort_index().ffill()
    enough = closes.notna().sum() >= MIN_HISTORY
    c = c.loc[:, enough[enough].index]
    last = c.iloc[-1]
    price = last.copy()
    for s, p in (live or {}).items():
        if s in price.index and p:
            price[s] = p
    is_live = bool(live)
    prev = last if is_live else c.iloc[-2]
    full = pd.concat([c, price.to_frame().T]) if is_live else c
    rets = np.log(c / c.shift(1)).iloc[1:]

    delta = full.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean().iloc[-1]
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean().iloc[-1]
    rsi = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    rsi = rsi.fillna(100.0)

    m = pd.DataFrame(index=c.columns)
    m["price"] = price
    m["day_pct"] = (price / prev - 1) * 100
    m["ret_1m"] = (price / c.iloc[-21] - 1) * 100
    m["ret_3m"] = (price / c.iloc[-63] - 1) * 100
    m["vs_50d"] = (price / c.iloc[-50:].mean() - 1) * 100
    m["vs_200d"] = (price / c.iloc[-200:].mean() - 1) * 100
    m["off_high"] = (price / c.iloc[-252:].max() - 1) * 100
    m["rsi"] = rsi
    m["vol20"] = rets.iloc[-20:].std() * 100           # typical daily move, %
    m["vol1y"] = rets.iloc[-252:].std() * 100
    m["unusual_vol"] = m["vol20"] / m["vol1y"]
    if BENCH in rets.columns:
        r = rets.iloc[-252:]
        var = r[BENCH].var()
        m["beta"] = r.apply(lambda col: col.cov(r[BENCH])) / var if var else 1.0
    else:
        m["beta"] = 1.0
    last_day = (c.iloc[-1] / c.iloc[-2] - 1) * 100
    if volume is not None and not volume.empty:
        v = volume.reindex(columns=c.columns)
        m["volume_ratio"] = v.iloc[-1] / v.iloc[-21:-1].mean()
    else:
        m["volume_ratio"] = np.nan

    bench = m.loc[BENCH] if BENCH in m.index else None
    b1 = bench["ret_1m"] if bench is not None else 0.0
    b3 = bench["ret_3m"] if bench is not None else 0.0
    m["rs_1m"] = m["ret_1m"] - b1
    m["rs_3m"] = m["ret_3m"] - b3

    clip = lambda s: s.clip(-1, 1)  # noqa: E731
    comp = pd.DataFrame({
        "trend": 0.5 * clip(m["vs_200d"] / 10) + 0.5 * clip(m["vs_50d"] / 5),
        "rs3m": clip(m["rs_3m"] / 15),
        "rs1m": clip(m["rs_1m"] / 8),
        "rsi": m["rsi"].map(_rsi_score),
        "volume": clip((m["volume_ratio"].fillna(1) - 1) / 1.5) * np.sign(last_day.reindex(m.index).fillna(0)),
    })
    m["score"] = (sum(comp[k] * w for k, w in WEIGHTS.items()) * 100).round(0)
    for k in WEIGHTS:
        m[f"c_{k}"] = comp[k]
    return m.replace([np.inf, -np.inf], np.nan)


# --- shortlist: analyst data, earnings dates and headlines --------------------------------

def _default_info(symbol: str) -> dict:
    import yfinance as yf

    return yf.Ticker(symbol).info or {}


def _next_earnings(info: dict, now: datetime) -> str | None:
    stamps = [info.get(k) for k in ("earningsTimestampStart", "earningsTimestamp", "earningsTimestampEnd")]
    future = sorted(int(t) for t in stamps if isinstance(t, (int, float)) and t > now.timestamp() - 86400)
    if not future:
        return None
    return datetime.fromtimestamp(future[0], ET).date().isoformat()


def fetch_info(store: Store, symbols: list[str], now: datetime, fetcher: Callable) -> tuple[dict, int]:
    """Analyst targets and earnings dates, cached for the day (they change slowly)."""
    cache = store.read(f"{CACHE}/stock_info.json", {}) or {}
    today = now.astimezone(ET).date().isoformat()
    todo = [s for s in symbols if (cache.get(s) or {}).get("date") != today]
    failed = 0

    def one(sym):
        try:
            i = fetcher(sym)
            return sym, {
                "date": today,
                "target": _num(i.get("targetMeanPrice")),
                "rating": i.get("recommendationKey") if i.get("recommendationKey") not in (None, "none") else None,
                "analysts": i.get("numberOfAnalystOpinions"),
                "earnings": _next_earnings(i, now),
                "forward_pe": _r(i.get("forwardPE"), 1),
                "market_cap": _num(i.get("marketCap")),
            }
        except Exception:  # noqa: BLE001
            return sym, None

    if todo:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for sym, rec in pool.map(one, todo):
                if rec:
                    cache[sym] = rec
                else:
                    failed += 1
        cutoff = (now - timedelta(days=10)).astimezone(ET).date().isoformat()
        cache = {k: v for k, v in cache.items() if v.get("date", "") >= cutoff}
        store.write(f"{CACHE}/stock_info.json", cache)
    return cache, failed


def _default_news(client, symbol: str, now: datetime) -> list[dict]:
    feed = Feed(key=f"yahoo_{symbol}", name="Yahoo Finance",
                url=f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={symbol}&region=US&lang=en-US", tier=2)
    return rss.parse_feed(http_get(client, feed.url).content, feed, [], now)


def fetch_news(store: Store, symbols: list[str], now: datetime, per_stock: int, fetcher: Callable) -> dict:
    cache = store.read(f"{CACHE}/stock_news.json", {}) or {}
    todo = [s for s in symbols
            if not cache.get(s) or now - parse_iso(cache[s]["at"]) > timedelta(minutes=NEWS_TTL_MIN)]

    def one(sym):
        try:
            items = sorted(fetcher(sym, now), key=lambda i: i.get("published") or "", reverse=True)
            return sym, items[:per_stock]
        except Exception:  # noqa: BLE001
            return sym, None

    if todo:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for sym, items in pool.map(one, todo):
                if items is not None:
                    cache[sym] = {"at": utcnow_iso(now), "items": items}
        cache = {k: v for k, v in cache.items() if now - parse_iso(v["at"]) < timedelta(days=2)}
        store.write(f"{CACHE}/stock_news.json", cache)
    return {s: (cache.get(s) or {}).get("items") or [] for s in symbols}


# --- the screen ------------------------------------------------------------------------------

@dataclass
class Screen:
    metrics: pd.DataFrame
    shortlist: list[dict]
    closes: pd.DataFrame
    live: bool
    as_of: str
    bench: dict
    universe: dict[str, dict]
    results: dict[str, SourceResult] = field(default_factory=dict)

    def lookup(self) -> dict[str, dict]:
        """Shortlist rows keyed by every spelling of the ticker the AI might use (BRK.B / BRK-B)."""
        out = {}
        for r in self.shortlist:
            out[r["ticker"]] = r
            out[r["symbol"]] = r
        return out


def _row(sym: str, m: pd.Series, uni: dict, role: str | None = None) -> dict:
    u = uni.get(sym, {})
    return {
        "ticker": u.get("ticker", sym), "symbol": sym, "name": u.get("name", sym), "sector": u.get("sector", ""),
        "role": role, "price": _r(m["price"]), "day_pct": _r(m["day_pct"]), "ret_1m": _r(m["ret_1m"]),
        "ret_3m": _r(m["ret_3m"]), "rs_1m": _r(m["rs_1m"]), "rs_3m": _r(m["rs_3m"]), "vs_50d": _r(m["vs_50d"]),
        "vs_200d": _r(m["vs_200d"]), "off_high": _r(m["off_high"]), "rsi": _r(m["rsi"], 0),
        "vol20": _r(m["vol20"]), "vol1y": _r(m["vol1y"]), "unusual_vol": _r(m["unusual_vol"]),
        "volume_ratio": _r(m["volume_ratio"], 1), "beta": _r(m["beta"]), "score": int(m["score"]) if _num(m["score"]) is not None else 0,
    }


def build_shortlist(metrics: pd.DataFrame, uni: dict, settings: Settings) -> list[dict]:
    cfg = settings.stocks
    m = metrics.drop(index=[BENCH], errors="ignore").dropna(subset=["score", "price", "vol20"])
    strong = m.nlargest(cfg.buy_candidates, "score")
    rest = m.drop(index=strong.index)
    weak = rest.nsmallest(cfg.weak_candidates, "score")
    rest = rest.drop(index=weak.index)
    volatile = rest[rest["unusual_vol"] >= 1.5].nlargest(cfg.uncertain_candidates, "unusual_vol")
    rows = []
    for frame, role in ((strong, "strong"), (weak, "weak"), (volatile, "volatile")):
        rows += [_row(sym, frame.loc[sym], uni, role) for sym in frame.index]
    return rows


def screen(settings: Settings, store: Store, session: SessionInfo, now: datetime, *, client=None,
           downloader: Callable | None = None, info_fetcher: Callable | None = None,
           news_fetcher: Callable | None = None, universe: list[dict] | None = None) -> Screen | None:
    cfg = settings.stocks
    own = client is None
    client = client or make_client()
    try:
        results: dict[str, SourceResult] = {}
        if universe is None:
            universe, results["sp500"] = load_universe(store, client, now, cfg.universe_url)
        uni = {u["symbol"]: u for u in universe}
        symbols = list(uni) + [BENCH]
        dl = downloader or _default_downloader
        closes, volume, hist_err = load_history(store, symbols, session, now, dl)
        if closes is None or closes.empty:
            results["stocks"] = SourceResult(key="stocks", status="failed", error=hist_err or "no price history")
            return Screen(pd.DataFrame(), [], pd.DataFrame(), False, utcnow_iso(now), {}, uni, results)
        live, live_err = {}, None
        if session.state == "open":
            try:
                live = live_prices(symbols, dl)
            except Exception as exc:  # noqa: BLE001 - fall back to the last close
                live_err = f"live prices failed: {type(exc).__name__}"
        metrics = compute_metrics(closes, volume, live)
        shortlist = build_shortlist(metrics, uni, settings)
        syms = [r["symbol"] for r in shortlist]
        nf = news_fetcher or (lambda sym, now_: _default_news(client, sym, now_))
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_info = pool.submit(fetch_info, store, syms, now, info_fetcher or _default_info)
            f_news = pool.submit(fetch_news, store, syms, now, cfg.headlines_per_stock, nf)
            (info, info_failed), news = f_info.result(), f_news.result()
        for r in shortlist:
            i = info.get(r["symbol"]) or {}
            r.update(target=i.get("target"), rating=i.get("rating"), analysts=i.get("analysts"),
                     earnings=i.get("earnings"), forward_pe=i.get("forward_pe"))
            r["target_upside"] = _r((r["target"] / r["price"] - 1) * 100) if r.get("target") and r.get("price") else None
            r["headlines"] = news.get(r["symbol"], [])
        as_of = utcnow_iso(now) if live else closes.index[-1].date().isoformat()
        bench = {k: _r(metrics.loc[BENCH, k]) for k in ("ret_1m", "ret_3m", "day_pct")} if BENCH in metrics.index else {}
        notes = [x for x in (hist_err, live_err, f"analyst data missing for {info_failed}" if info_failed else None) if x]
        results["stocks"] = SourceResult(
            key="stocks", status="degraded" if notes else "ok", as_of=as_of,
            detail=f"{len(metrics) - (BENCH in metrics.index)} stocks scored; {len(shortlist)} shortlisted"
                   + ("; live prices" if live else "; prices as of the last close") + (f"; {'; '.join(notes)}" if notes else ""))
        return Screen(metrics, shortlist, closes, bool(live), as_of, bench, uni, results)
    finally:
        if own:
            client.close()


# --- facts for the AI ----------------------------------------------------------------------

def _fmt(v, unit="%"):
    return "n/a" if v is None else f"{v:+.2f}{unit}"


def fact_value(r: dict, bench: dict) -> str:
    parts = [
        f"price {r['price']:.2f}", f"today {_fmt(r['day_pct'])}",
        f"1-month {_fmt(r['ret_1m'])} (S&P 500 {_fmt(bench.get('ret_1m'))})",
        f"3-month {_fmt(r['ret_3m'])} (S&P 500 {_fmt(bench.get('ret_3m'))})",
        f"vs 50-day average {_fmt(r['vs_50d'])}", f"vs 200-day average {_fmt(r['vs_200d'])}",
        f"off 52-week high {_fmt(r['off_high'])}", f"RSI {r['rsi']:.0f}" if r.get("rsi") is not None else "RSI n/a",
        f"typical daily move {r['vol20']:.2f}% (1-year norm {r['vol1y']:.2f}%)" if r.get("vol1y") else "",
        f"volume {r['volume_ratio']:.1f}x its 20-day average" if r.get("volume_ratio") is not None else "",
        f"stock score {r['score']:+d}",
    ]
    if r.get("target"):
        parts.append(f"analyst target {r['target']:.2f} ({_fmt(r.get('target_upside'))})"
                     + (f", consensus {r['rating'].replace('_', ' ')}" if r.get("rating") else "")
                     + (f", {r['analysts']} analysts" if r.get("analysts") else ""))
    if r.get("forward_pe"):
        parts.append(f"forward P/E {r['forward_pe']:.1f}")
    if r.get("earnings"):
        parts.append(f"next earnings {r['earnings']}")
    return "; ".join(p for p in parts if p)


def add_facts(sc: Screen, reg, settings: Settings) -> None:
    for r in sc.shortlist:
        f = reg.add("S", label=f"{r['ticker']} {r['name']} ({r['sector']}) [{ROLE_LABEL[r['role']]}]",
                    value=fact_value(r, sc.bench), raw=float(r["score"]), source="stocks",
                    url=quote_url(r["ticker"]), as_of=sc.as_of, live=sc.live, kind="stock")
        r["fact_id"] = f.id
        for hd in r.get("headlines") or []:
            hit = guard.suspicious(hd["title"])
            if hit:
                reg.quarantine(hd["title"], hd.get("source") or "Yahoo Finance", hd.get("link"), hit)
                continue
            n = reg.add("N", label=f"{r['ticker']}: {guard.clean(hd['title'])}", value=hd.get("source") or "Yahoo Finance", raw=None,
                        source="news", url=hd["link"], as_of=hd.get("published"), kind="stock_news")
            hd["fact_id"] = n.id


# --- predicted closes ----------------------------------------------------------------------

def session_fraction_left(session: SessionInfo, now: datetime) -> float:
    if session.state != "open" or not session.open_utc or not session.close_utc:
        return 1.0
    o, c = pd.Timestamp(session.open_utc), pd.Timestamp(session.close_utc)
    return float(min(1.0, max(0.05, (c - pd.Timestamp(now)) / (c - o))))


def market_move(direction: str, confidence: float, settings: Settings) -> float:
    sign = {"bullish": 1, "bearish": -1}.get(direction, 0)
    return sign * max(0.0, (confidence - 50) / 50) * settings.stocks.max_market_move_pct


def call_sign(side: str, kind: str | None = None) -> int:
    """Which way the pick itself points: up for a buy, down for "likely to fall", none for "too uncertain"."""
    return 1 if side == "buy" else -1 if kind == "likely to fall" else 0


def predict(r: dict, market_pct: float, frac: float, sign: int = 1) -> dict:
    """Predicted close = price x (1 + expected move); likely range = +/- one typical daily move.

    expected move = time left in the session x (beta x expected S&P move + own move)
    own move      = direction of the call x conviction x a quarter of the stock's typical daily move,
                    where conviction is the size of the stock score (at least 30) out of 100.
    """
    sigma = r.get("vol20") or 1.5
    beta = min(2.5, max(0.3, r.get("beta") or 1.0))
    conviction = max(abs(r.get("score", 0)), 30) / 100
    exp = frac * (beta * market_pct + sign * conviction * 0.25 * sigma)
    band = sigma * math.sqrt(frac)
    p = r["price"]
    return {"base": round(p, 2), "predicted": round(p * (1 + exp / 100), 2),
            "low": round(p * (1 + (exp - band) / 100), 2), "high": round(p * (1 + (exp + band) / 100), 2),
            "expected_pct": round(exp, 2), "range_pct": round(band, 2)}


def pick_record(r: dict, side: str, reason: str, market_pct: float, frac: float,
                kind: str | None = None, citations: list | None = None) -> dict:
    return {"ticker": r["ticker"], "symbol": r["symbol"], "name": r["name"], "sector": r["sector"], "side": side,
            "kind": kind, "reason": reason, "url": quote_url(r["ticker"]), "score": r["score"],
            "target": r.get("target"), "rating": r.get("rating"), "earnings": r.get("earnings"),
            "beta": round(min(2.5, max(0.3, r.get("beta") or 1.0)), 2), "typical_move": r.get("vol20"),
            "own_move_pct": round(call_sign(side, kind) * max(abs(r.get("score", 0)), 30) / 100 * 0.25 * (r.get("vol20") or 1.5) * frac, 2),
            "citations": citations or [], **predict(r, market_pct, frac, call_sign(side, kind))}


def screen_picks(sc: Screen, market_pct: float, frac: float) -> dict:
    """Rule-based picks straight from the screen (shown when no current AI picks exist)."""
    strong = [r for r in sc.shortlist if r["role"] == "strong" and not _earnings_soon(r)]
    weak = [r for r in sc.shortlist if r["role"] == "weak"]
    risky = sorted([r for r in sc.shortlist if r["role"] == "volatile" or _earnings_soon(r)],
                   key=lambda r: -(r.get("unusual_vol") or 0))
    buy = [pick_record(r, "buy", _buy_reason(r, sc.bench), market_pct, frac) for r in strong[:5]]
    avoid = [pick_record(r, "avoid", _weak_reason(r, sc.bench), market_pct, frac, "likely to fall") for r in weak[:3]]
    taken = {p["ticker"] for p in buy + avoid}
    for r in risky:
        if len(avoid) >= 5:
            break
        if r["ticker"] not in taken:
            avoid.append(pick_record(r, "avoid", _risky_reason(r), market_pct, frac, "too uncertain"))
            taken.add(r["ticker"])
    for r in weak[3:]:
        if len(avoid) >= 5:
            break
        if r["ticker"] not in taken:
            avoid.append(pick_record(r, "avoid", _weak_reason(r, sc.bench), market_pct, frac, "likely to fall"))
    return {"buy": buy, "avoid": avoid}


def _earnings_soon(r: dict, days: int = 4) -> bool:
    if not r.get("earnings"):
        return False
    d = date.fromisoformat(r["earnings"])
    today = datetime.now(ET).date()
    return today <= d <= today + timedelta(days=days)


def _buy_reason(r, bench):
    return (f"Strong trend: {_fmt(r['vs_200d'])} vs its 200-day average and {_fmt(r['rs_3m'])} ahead of the "
            f"S&P 500 over 3 months (stock score {r['score']:+d}).")


def _weak_reason(r, bench):
    return (f"Weak trend: {_fmt(r['vs_200d'])} vs its 200-day average and {_fmt(r['rs_3m'])} vs the "
            f"S&P 500 over 3 months (stock score {r['score']:+d}).")


def _risky_reason(r):
    if _earnings_soon(r):
        return f"Reports earnings on {r['earnings']}, which can move the stock sharply either way."
    return (f"Unusually volatile: its typical daily move is {r['vol20']:.2f}%, versus {r['vol1y']:.2f}% "
            f"over the past year.")


def quotes(sc: Screen) -> dict:
    """Compact price board for every scored stock: ticker -> [price, change today %]."""
    out = {}
    for sym, m in sc.metrics.iterrows():
        if sym == BENCH or _num(m["price"]) is None:
            continue
        out[sc.universe.get(sym, {}).get("ticker", sym)] = [round(float(m["price"]), 2), _r(m["day_pct"])]
    return out


# --- grading -------------------------------------------------------------------------------

def record_picks(store: Store, picks: dict, target: str, made_at: datetime, source: str,
                 file: str = PICKS_FILE) -> bool:
    """Keep one graded set per session: the last set made before the open, else the first one made
    during the session (so picks can't be refreshed late in the day to look accurate)."""
    open_utc, _ = session_bounds(date.fromisoformat(target))
    pre_open = pd.Timestamp(made_at) < open_utc
    rows = store.read_lines(file)
    mine = [r for r in rows if r["session_date"] == target]
    if mine:
        if any(r.get("actual") is not None for r in mine):
            return False
        if not (pre_open and pd.Timestamp(mine[0]["made_at"]) < open_utc):
            return False
        rows = [r for r in rows if r["session_date"] != target]
    for p in picks.get("buy", []) + picks.get("avoid", []):
        rows.append({"session_date": target, "made_at": utcnow_iso(made_at), "source": source,
                     "side": p["side"], "kind": p.get("kind"), "ticker": p["ticker"], "symbol": p["symbol"],
                     "base": p["base"], "predicted": p["predicted"], "low": p["low"], "high": p["high"],
                     "actual": None})
    rows.sort(key=lambda r: r["session_date"])
    store.write_lines(file, rows[-3000:])
    return True


def _session_return(col: pd.Series, d: pd.Timestamp, sessions: int = 1) -> float | None:
    """% return from the close before session d to the close `sessions` sessions later (d included)."""
    col = col.dropna()
    if d not in col.index:
        return None
    i = col.index.get_loc(d)
    j = i + sessions - 1
    if i == 0 or j >= len(col):
        return None
    return round((float(col.iloc[j]) / float(col.iloc[i - 1]) - 1) * 100, 2)


def _record_baseline(store: Store, closes: pd.DataFrame, d: pd.Timestamp) -> None:
    """Random-pick baseline: what share of S&P 500 members beat SPY in session d."""
    key = d.date().isoformat()
    rows = store.read_lines(BASELINE_FILE)
    if any(r["session_date"] == key for r in rows) or BENCH not in closes or d not in closes.index:
        return
    i = closes.index.get_loc(d)
    if i == 0:
        return
    rets = (closes.iloc[i] / closes.iloc[i - 1] - 1).dropna()
    if BENCH not in rets or len(rets) < 50:
        return
    members = rets.drop(BENCH)
    rows.append({"session_date": key, "beat_pct": round(float((members > rets[BENCH]).mean() * 100), 1),
                 "n": int(len(members))})
    store.write_lines(BASELINE_FILE, sorted(rows, key=lambda r: r["session_date"])[-1000:])


def score_picks(store: Store, closes: pd.DataFrame, now: datetime, file: str = PICKS_FILE) -> int:
    """Grade each pick after its session (vs SPY that day), and again after 5 sessions."""
    if closes is None or closes.empty:
        return 0
    rows = store.read_lines(file)
    done = 0
    bench = closes.get(BENCH)
    last_complete = None
    for d in reversed(closes.index):
        _, cu = session_bounds(d.date())
        if pd.Timestamp(now) >= cu + pd.Timedelta(minutes=30):
            last_complete = d
            break
    for r in rows:
        d = pd.Timestamp(r["session_date"])
        col = closes.get(r["symbol"])
        if col is None:
            continue
        if r.get("actual") is None:
            _, close_utc = session_bounds(d.date())
            if pd.Timestamp(now) < close_utc + pd.Timedelta(minutes=30) or d not in closes.index or pd.isna(col.get(d)):
                continue
            ret = _session_return(col, d)
            if ret is None:
                continue
            actual = float(col[d])
            r["actual"] = round(actual, 2)
            r["return_pct"] = ret
            r["sp500_pct"] = _session_return(bench, d) if bench is not None else None
            r["error_pct"] = round((r["predicted"] / actual - 1) * 100, 2)
            r["in_range"] = r["low"] <= actual <= r["high"]
            if r.get("sp500_pct") is not None:
                r["right"] = r["return_pct"] > r["sp500_pct"] if r["side"] == "buy" else r["return_pct"] < r["sp500_pct"]
            r["scored_at"] = utcnow_iso(now)
            done += 1
            if file == PICKS_FILE:
                _record_baseline(store, closes, d)
        if r.get("actual") is not None and r.get("right_5d") is None and last_complete is not None and d in closes.index:
            idx = col.dropna().index
            if d in idx and idx.get_loc(d) + HORIZON_LONG - 1 < len(idx) and idx[idx.get_loc(d) + HORIZON_LONG - 1] <= last_complete:
                r5 = _session_return(col, d, HORIZON_LONG)
                b5 = _session_return(bench, d, HORIZON_LONG) if bench is not None else None
                if r5 is not None and b5 is not None:
                    r["return_5d_pct"], r["sp500_5d_pct"] = r5, b5
                    r["right_5d"] = r5 > b5 if r["side"] == "buy" else r5 < b5
                    done += 1
    if done:
        store.write_lines(file, rows)
    return done


def _agg(rows: list[dict], key: str = "right", ret: str = "return_pct", bench: str = "sp500_pct") -> dict:
    def side(sd):
        sel = [r for r in rows if r["side"] == sd and r.get(key) is not None]
        n = len(sel)
        hits = sum(r[key] for r in sel)
        ci = scoring.wilson(hits, n)
        return {"n": n, "right_rate": round(hits / n * 100) if n else None,
                "ci_low": ci[0] if ci else None, "ci_high": ci[1] if ci else None,
                "avg_vs_sp500": round(sum(r[ret] - r[bench] for r in sel) / n, 2) if n else None}
    err = [abs(r["error_pct"]) for r in rows if r.get("error_pct") is not None]
    rng = [r["in_range"] for r in rows if r.get("in_range") is not None]
    return {"buy": side("buy"), "avoid": side("avoid"),
            "avg_close_error_pct": round(sum(err) / len(err), 2) if err else None,
            "in_range_rate": round(sum(rng) / len(rng) * 100) if rng else None, "n": len(rows)}


def picks_summary(store: Store) -> dict:
    rows = store.read_lines(PICKS_FILE)
    graded = [r for r in rows if r.get("actual") is not None]
    sessions = {r["session_date"] for r in graded}
    last_day = max(sessions, default=None)
    last = [r for r in graded if r["session_date"] == last_day]
    # Baselines on exactly the sessions the AI was graded on.
    base = [b for b in store.read_lines(BASELINE_FILE) if b["session_date"] in sessions]
    beat = round(sum(b["beat_pct"] for b in base) / len(base), 1) if base else None
    screen = [r for r in store.read_lines(SCREEN_PICKS_FILE) if r.get("actual") is not None and r["session_date"] in sessions]
    long_rows = [r for r in graded if r.get("right_5d") is not None]
    return {"all": _agg(graded), "sessions": len(sessions),
            "all_5d": {**_agg(long_rows, "right_5d", "return_5d_pct", "sp500_5d_pct"),
                       "sessions": len({r["session_date"] for r in long_rows})},
            "baselines": {
                "random": {"sessions": len(base), "buy_right_rate": beat, "avoid_right_rate": None if beat is None else round(100 - beat, 1),
                           "note": "Expected hit rate of picking S&P 500 stocks at random on the same days."},
                "screen": {**_agg(screen), "note": "The screen's own top-ranked picks, graded the same way."},
            },
            "last_session": {"date": last_day, **_agg(last), "rows": last} if last_day else None,
            "pending": len([r for r in rows if r.get("actual") is None])}
