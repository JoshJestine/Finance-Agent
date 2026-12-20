"""Turn raw source data into (1) a display snapshot and (2) a registry of citable facts.

Every number the LLM may reference is a Fact with a stable-per-run ID (F1.., N1.., E1..) that
resolves back to its source, URL, value and timestamp. That registry is what makes every claim
on the dashboard traceable.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from agent import guard, indicators as ind
from agent.config import Instrument, Settings
from agent.ingest import RawData
from agent.market_clock import minutes_since, utcnow_iso
from agent.sources import treasury as treasury_src

ET = ZoneInfo("America/New_York")
LIVE_WINDOW_MIN = {"equity": 30, "24h": 60}


@dataclass
class Fact:
    id: str
    label: str
    value: str
    raw: float | None
    source: str
    url: str
    as_of: str | None
    live: bool = False
    kind: str = "data"         # data | indicator | headline | event | stock | stock_news

    def line(self) -> str:
        # Labels and values can carry third-party text (headlines, company names): never let it
        # break the one-fact-per-line format (see agent.guard).
        ts = (self.as_of or "")[:16]
        return f"{self.id} | {guard.clean(self.label, 240)} | {guard.clean(self.value, 700)} | {self.source} | {ts}"


@dataclass
class FactRegistry:
    facts: list[Fact] = field(default_factory=list)
    _counters: dict[str, int] = field(default_factory=lambda: {"F": 0, "N": 0, "E": 0, "S": 0})
    quarantined: list[dict] = field(default_factory=list)   # third-party text kept out of the prompt

    def quarantine(self, text: str, source: str, url: str | None, match: str) -> None:
        self.quarantined.append({"text": guard.clean(text, 200), "source": source, "url": url, "matched": match})

    def add(self, prefix: str, **kw) -> Fact:
        self._counters[prefix] += 1
        f = Fact(id=f"{prefix}{self._counters[prefix]}", **kw)
        self.facts.append(f)
        return f

    def by_id(self) -> dict[str, Fact]:
        return {f.id: f for f in self.facts}

    def to_list(self) -> list[dict]:
        return [asdict(f) for f in self.facts]


# --- formatting ---------------------------------------------------------------

def fmt_pct(v: float | None, signed: bool = True) -> str:
    return "n/a" if v is None else (f"{v:+.2f}%" if signed else f"{v:.2f}%")


def fmt_num(v: float | None, dp: int = 2) -> str:
    return "n/a" if v is None else f"{v:,.{dp}f}"


def fmt_bp(v: float | None) -> str:
    return "n/a" if v is None else f"{v:+.0f} bp"


def yahoo_url(symbol: str) -> str:
    return f"https://finance.yahoo.com/quote/{symbol}"


# --- quotes -----------------------------------------------------------------------

def _normalize_yield(v: float) -> float:
    return v / 10.0 if v > 20 else v  # Yahoo historically quoted ^TNX as yield x10


def build_quote(inst: Instrument, raw: RawData, spark_points: int) -> dict | None:
    daily = raw.daily.get(inst.symbol)
    last = raw.last.get(inst.symbol)
    if (daily is None or daily.empty) and not last:
        return None
    src = raw.daily_source.get(inst.symbol, "yahoo")
    if inst.unit == "yield" and daily is not None:
        daily = daily.map(_normalize_yield)

    if last:
        price = _normalize_yield(last["price"]) if inst.unit == "yield" else last["price"]
        ts = pd.Timestamp(last["ts"])
        ref_date = ts.tz_convert(ET).date()
        as_of = last["ts"]
    else:
        price = float(daily.iloc[-1])
        ref_date = daily.index[-1].date()
        as_of = daily.index[-1].date().isoformat()

    prev = None
    if daily is not None and not daily.empty:
        earlier = daily[[d.date() < ref_date for d in daily.index]]
        if not earlier.empty:
            prev = float(earlier.iloc[-1])
        elif len(daily) >= 2:
            prev = float(daily.iloc[-2])

    change = price - prev if prev is not None else None
    if inst.unit == "yield":
        change_disp = change * 100 if change is not None else None   # basis points
        change_pct = None
    else:
        change_disp = None
        change_pct = (price / prev - 1.0) * 100 if prev else None

    age = minutes_since(as_of if "T" in as_of else None, raw.now)
    window = LIVE_WINDOW_MIN[inst.trades]
    live = age is not None and age <= window and (inst.trades == "24h" or raw.session.state == "open")

    # Futures: measure from the 5-minute series (always a single contract) against the price at the
    # last 4pm ET stock close. Daily futures closes splice contracts at each quarterly roll, which
    # can fake a 1-2% "move" (seen on the Dec 2026 expiry).
    basis = "prior_close"
    intra = raw.intraday.get(inst.symbol)
    if inst.group == "futures" and intra is not None and not intra.empty and raw.session.last_close_utc:
        cutoff = pd.Timestamp(raw.session.last_close_utc)
        before = intra[intra.index <= cutoff]
        if not before.empty and (cutoff - before.index[-1]) <= pd.Timedelta(minutes=30):
            ref = float(before.iloc[-1])
            if ref:
                prev, change_pct, basis = ref, (price / ref - 1.0) * 100, "since_close"

    spark = [] if daily is None else [round(float(x), 4) for x in daily.iloc[-spark_points:].tolist()]
    return {
        "key": inst.key, "symbol": inst.symbol, "name": inst.name, "group": inst.group,
        "unit": inst.unit, "price": round(price, 4), "prev_close": None if prev is None else round(prev, 4),
        "change_pct": None if change_pct is None else round(change_pct, 3),
        "change_bp": None if change_disp is None else round(change_disp, 1),
        "as_of": as_of, "live": live, "source": src, "change_basis": basis,
        "url": yahoo_url(inst.symbol) if src == "yahoo" else "https://stooq.com",
        "spark": spark,
    }


# --- snapshot + facts -------------------------------------------------------------

def build(settings: Settings, raw: RawData) -> tuple[dict, FactRegistry]:
    reg = FactRegistry()
    sp = settings.retention.sparkline_points
    quotes: dict[str, dict] = {}
    for inst in settings.instruments:
        q = build_quote(inst, raw, sp)
        if q:
            quotes[inst.key] = q

    groups: dict[str, list[dict]] = {}
    for q in quotes.values():
        groups.setdefault(q["group"], []).append(q)

    def qfact(key: str, label: str | None = None) -> None:
        q = quotes.get(key)
        if not q:
            return
        name = label or q["name"]
        if q["unit"] == "yield":
            reg.add("F", label=f"{name} level", value=f"{q['price']:.3f}%", raw=q["price"],
                    source=q["source"], url=q["url"], as_of=q["as_of"], live=q["live"])
            if q["change_bp"] is not None:
                reg.add("F", label=f"{name} change vs prior close", value=fmt_bp(q["change_bp"]),
                        raw=q["change_bp"], source=q["source"], url=q["url"], as_of=q["as_of"], live=q["live"])
            return
        reg.add("F", label=f"{name} last", value=fmt_num(q["price"]), raw=q["price"],
                source=q["source"], url=q["url"], as_of=q["as_of"], live=q["live"])
        if q["change_pct"] is not None:
            what = ("change since the last 4pm ET stock-market close" if q.get("change_basis") == "since_close"
                    else "change vs prior close")
            reg.add("F", label=f"{name} {what}", value=fmt_pct(q["change_pct"]),
                    raw=q["change_pct"], source=q["source"], url=q["url"], as_of=q["as_of"], live=q["live"])

    # Indices: level/change + technicals
    index_ind: dict[str, dict] = {}
    for key in ("spx", "ndx", "dji", "rut"):
        qfact(key)
        inst = settings.instrument(key)
        s = raw.daily.get(inst.symbol) if inst else None
        if s is None or key not in quotes:
            continue
        summ = ind.series_summary(s)
        index_ind[key] = summ
        q = quotes[key]
        base = dict(source=q["source"], url=q["url"], as_of=q["as_of"], kind="indicator")
        name = q["name"]
        if summ["ret_5d"] is not None:
            reg.add("F", label=f"{name} 5-day return", value=fmt_pct(summ["ret_5d"]), raw=summ["ret_5d"], **base)
        if summ["ret_1m"] is not None:
            reg.add("F", label=f"{name} 1-month return", value=fmt_pct(summ["ret_1m"]), raw=summ["ret_1m"], **base)
        for n in (50, 200):
            v = summ[f"vs_ma{n}"]
            if v is not None:
                reg.add("F", label=f"{name} vs {n}-day moving average", value=fmt_pct(v), raw=v, **base)
        if summ["rsi14"] is not None:
            reg.add("F", label=f"{name} RSI(14)", value=f"{summ['rsi14']:.1f}", raw=summ["rsi14"], **base)

    # Volatility
    qfact("vix")
    vix_inst = settings.instrument("vix")
    vix_series = raw.daily.get(vix_inst.symbol) if vix_inst else None
    vix_pctile = ind.percentile_rank(vix_series) if vix_series is not None else None
    if vix_pctile is not None and "vix" in quotes:
        q = quotes["vix"]
        reg.add("F", label="VIX 1-year percentile", value=f"{vix_pctile:.0f}th", raw=vix_pctile,
                source=q["source"], url=q["url"], as_of=q["as_of"], kind="indicator")

    # Breadth: sectors
    sectors = groups.get("sector", [])
    sec_up = [q for q in sectors if (q["change_pct"] or 0) > 0]
    above50 = []
    for q in sectors:
        s = raw.daily.get(q["symbol"])
        v = ind.pct_vs_sma(s, 50) if s is not None else None
        q["vs_ma50"] = None if v is None else round(v, 2)
        if v is not None and v > 0:
            above50.append(q)
    breadth = {
        "sectors_total": len(sectors),
        "sectors_up": len(sec_up),
        "sectors_above_50dma": len(above50),
    }
    sec_src = dict(source="yahoo", url="https://finance.yahoo.com/sectors", as_of=utcnow_iso(raw.now), kind="indicator")
    if sectors:
        reg.add("F", label="Sector ETFs up today", value=f"{len(sec_up)} of {len(sectors)}", raw=len(sec_up), **sec_src)
        reg.add("F", label="Sector ETFs above 50-day average", value=f"{len(above50)} of {len(sectors)}",
                raw=len(above50), **sec_src)
        ranked = sorted([q for q in sectors if q["change_pct"] is not None], key=lambda q: q["change_pct"])
        if ranked:
            best, worst = ranked[-1], ranked[0]
            breadth.update(best=best["key"], worst=worst["key"])
            reg.add("F", label=f"Best sector today: {best['name']} ({best['symbol']})", value=fmt_pct(best["change_pct"]),
                    raw=best["change_pct"], source=best["source"], url=best["url"], as_of=best["as_of"], live=best["live"])
            reg.add("F", label=f"Worst sector today: {worst['name']} ({worst['symbol']})", value=fmt_pct(worst["change_pct"]),
                    raw=worst["change_pct"], source=worst["source"], url=worst["url"], as_of=worst["as_of"], live=worst["live"])

    # Equal-weight vs cap-weight (participation)
    spy, rsp = raw.daily.get("SPY"), raw.daily.get("RSP")
    if spy is not None and rsp is not None:
        a, b = ind.pct_return(rsp, 21), ind.pct_return(spy, 21)
        if a is not None and b is not None:
            breadth["rsp_minus_spy_1m"] = round(a - b, 2)
            reg.add("F", label="Equal-weight minus cap-weight S&P 500, 1-month (RSP-SPY)", value=fmt_pct(a - b),
                    raw=a - b, source="yahoo", url=yahoo_url("RSP"), as_of=quotes.get("spy", {}).get("as_of"),
                    kind="indicator")

    # Rates: intraday (Yahoo) + official daily curve (Treasury, else FRED)
    for key in ("us5y", "us10y", "us30y"):
        qfact(key)
    official = None
    tr = raw.data("treasury")
    if tr:
        official = {"date": tr["date"], "us2y": tr.get("us2y"), "us10y": tr.get("us10y"), "us30y": tr.get("us30y"),
                    "source": "treasury", "url": treasury_src.PAGE}
    else:
        fr = raw.data("fred")
        if fr and "us10y" in fr:
            official = {"date": max(v["date"] for v in fr.values()), "source": "fred",
                        "url": "https://fred.stlouisfed.org/series/DGS10",
                        **{k: v["value"] for k, v in fr.items()}}
    curve = {}
    if official:
        src, url, d = official["source"], official["url"], official["date"]
        for key, label in (("us2y", "2-year"), ("us10y", "10-year"), ("us30y", "30-year")):
            if official.get(key) is not None:
                reg.add("F", label=f"Official {label} Treasury yield (daily)", value=f"{official[key]:.2f}%",
                        raw=official[key], source=src, url=url, as_of=d)
        if official.get("us2y") is not None and official.get("us10y") is not None:
            v = (official["us10y"] - official["us2y"]) * 100
            curve["spread_2s10s_bp"] = round(v, 1)
            reg.add("F", label="2s10s Treasury curve spread (10Y minus 2Y)", value=f"{v:+.0f} bp", raw=v,
                    source=src, url=url, as_of=d, kind="indicator")
        if official.get("us10y") is not None and official.get("us30y") is not None:
            v = (official["us30y"] - official["us10y"]) * 100
            curve["spread_10s30s_bp"] = round(v, 1)
            reg.add("F", label="10s30s Treasury curve spread (30Y minus 10Y)", value=f"{v:+.0f} bp", raw=v,
                    source=src, url=url, as_of=d, kind="indicator")

    # Futures, commodities, FX
    for key in ("es", "nq", "ym", "rty", "wti", "gold", "dxy"):
        qfact(key)
    eia = raw.data("eia")
    if eia:
        l = eia["latest"]
        reg.add("F", label="WTI crude spot, Cushing (EIA daily)", value=f"${l['value']:.2f}", raw=l["value"],
                source="eia", url="https://www.eia.gov/dnav/pet/hist/RWTCD.htm", as_of=l["date"])

    # Crypto: CoinGecko preferred, Yahoo fallback
    cg = raw.data("coingecko")
    crypto = {}
    for key, name, slug in (("btc", "Bitcoin", "bitcoin"), ("eth", "Ether", "ethereum")):
        if cg and key in cg:
            c = cg[key]
            crypto[key] = {"price": c["price"], "change_24h_pct": c["change_24h_pct"], "as_of": c["ts"], "source": "coingecko"}
            url = f"https://www.coingecko.com/en/coins/{slug}"
            reg.add("F", label=f"{name} price (USD)", value=f"${c['price']:,.0f}", raw=c["price"],
                    source="coingecko", url=url, as_of=c["ts"], live=True)
            if c["change_24h_pct"] is not None:
                reg.add("F", label=f"{name} 24h change", value=fmt_pct(c["change_24h_pct"]), raw=c["change_24h_pct"],
                        source="coingecko", url=url, as_of=c["ts"], live=True)
        elif key in quotes:
            qfact(key)

    # Headlines
    headlines = []
    news = raw.data("news")
    if news:
        for h in news["headlines"][:12]:
            hit = guard.suspicious(h["title"])
            if hit:
                reg.quarantine(h["title"], h["source"], h["link"], hit)
                continue
            h = {**h, "title": guard.clean(h["title"])}
            f = reg.add("N", label=h["title"], value=h["source"], raw=None, source="news", url=h["link"],
                        as_of=h["published"], kind="headline")
            headlines.append({**h, "fact_id": f.id})

    # Calendar
    events = []
    cal = raw.data("calendar")
    if cal:
        for e in cal["events"]:
            when_et = pd.Timestamp(e["when_utc"]).tz_convert(ET).strftime("%a %b %d %H:%M ET")
            status = "released" if e["released"] else f"in {e['hours_until']:.0f}h"
            f = reg.add("E", label=f"{e['name']} ({when_et})", value=status, raw=e["hours_until"],
                        source="calendar", url=e["url"], as_of=e["when_utc"], kind="event")
            events.append({**e, "fact_id": f.id, "when_et": when_et})

    snapshot = {
        "generated_at": utcnow_iso(raw.now),
        "session": raw.session.to_dict(),
        "groups": groups,
        "indicators": {k: {kk: (None if vv is None else (round(vv, 2) if isinstance(vv, float) else vv))
                           for kk, vv in v.items()} for k, v in index_ind.items()},
        "vix_percentile_1y": None if vix_pctile is None else round(vix_pctile, 0),
        "breadth": breadth,
        "rates": {"official": official, "curve": curve},
        "crypto": crypto,
        "wti_spot": eia["latest"] if eia else None,
        "headlines": headlines,
        "calendar": events,
    }
    return snapshot, reg
