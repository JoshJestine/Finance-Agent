from datetime import datetime, timezone

import httpx
import pandas as pd
import pytest
import respx

from agent.config import Env, Feed
from agent.ingest import ingest
from agent.market_clock import session_info
from agent.sources import coingecko, eia, fred, rss, stooq, treasury, yahoo
from agent.sources import calendar as cal_src
from agent.sources.base import SourceError, make_client, run_source
from tests.conftest import make_daily

TREASURY_XML = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom"
  xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"
  xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">
 <entry><content><m:properties>
   <d:NEW_DATE>2026-12-17T00:00:00</d:NEW_DATE><d:BC_2YEAR>4.79</d:BC_2YEAR>
   <d:BC_10YEAR>4.95</d:BC_10YEAR><d:BC_30YEAR>5.35</d:BC_30YEAR></m:properties></content></entry>
 <entry><content><m:properties>
   <d:NEW_DATE>2026-12-18T00:00:00</d:NEW_DATE><d:BC_2YEAR>4.81</d:BC_2YEAR>
   <d:BC_10YEAR>4.98</d:BC_10YEAR><d:BC_30YEAR>5.37</d:BC_30YEAR></m:properties></content></entry>
</feed>"""

RSS_XML = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Fed holds rates steady</title><link>https://example.com/a</link>
  <pubDate>Fri, 18 Dec 2026 14:00:00 GMT</pubDate></item>
<item><title>Fed holds rates steady</title><link>https://example.com/dup</link>
  <pubDate>Fri, 18 Dec 2026 13:00:00 GMT</pubDate></item>
<item><title>Celebrity buys house</title><link>https://example.com/b</link>
  <pubDate>Fri, 18 Dec 2026 14:30:00 GMT</pubDate></item>
<item><title>Old news</title><link>https://example.com/c</link>
  <pubDate>Mon, 01 Dec 2026 14:30:00 GMT</pubDate></item>
</channel></rss>"""

NOW = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)


# --- yahoo -----------------------------------------------------------------

def test_yahoo_extracts_daily_and_last(fake_downloader):
    r = yahoo.fetch(["^GSPC", "SPY"], downloader=fake_downloader)
    assert r.status == "ok"
    assert len(r.data["daily"]["^GSPC"]) == 260
    assert r.data["last"]["SPY"]["ts"].endswith("Z")


def test_yahoo_partial_is_degraded():
    def dl(**kw):
        return make_daily(["^GSPC"]) if kw["interval"] == "1d" else pd.DataFrame()
    r = yahoo.fetch(["^GSPC", "SPY"], downloader=dl)
    assert r.status == "degraded" and r.data["missing"] == ["SPY"]


def test_yahoo_retries_dropped_symbols_once():
    calls = []

    def dl(**kw):
        calls.append(list(kw["tickers"]))
        if kw["interval"] != "1d":
            return pd.DataFrame()
        syms = [s for s in kw["tickers"] if s != "XLV"] if len(calls) == 1 else kw["tickers"]
        return make_daily(syms)
    r = yahoo.fetch(["^GSPC", "XLV"], downloader=dl)
    assert "XLV" in r.data["daily"] and calls[1] == ["XLV"]


@respx.mock
def test_stooq_without_key_is_disabled_not_failed():
    respx.get(stooq.URL).mock(return_value=httpx.Response(200, text="<html>Get your apikey</html>"))
    with make_client() as c:
        r = run_source("stooq", lambda: stooq.fetch({"XLV": "xlv.us"}, c))
    assert r.status == "disabled" and "API key" in r.detail


def test_yahoo_empty_raises_and_is_isolated():
    r = run_source("yahoo", lambda: yahoo.fetch(["^GSPC"], downloader=lambda **k: pd.DataFrame()))
    assert r.status == "failed" and "no data" in r.error


def test_yahoo_single_level_columns():
    df = pd.DataFrame({"Close": [1.0, 2.0]}, index=pd.bdate_range(end="2026-12-18", periods=2))
    assert yahoo.extract_field(df, "X").iloc[-1] == 2.0


# --- stooq -----------------------------------------------------------------

def test_stooq_parse_ok():
    s = stooq.parse_csv("Date,Open,High,Low,Close,Volume\n2026-12-17,1,1,1,10,0\n2026-12-18,1,1,1,11,0\n")
    assert s.iloc[-1] == 11


@pytest.mark.parametrize("body,msg", [
    ("Exceeded the daily hits limit", "quota"),
    ("<html>get your apikey</html>", "non-CSV"),
])
def test_stooq_rejects_bad_bodies(body, msg):
    with pytest.raises(SourceError, match=msg):
        stooq.parse_csv(body)


@respx.mock
def test_stooq_fetch_stops_on_quota():
    respx.get(stooq.URL).mock(return_value=httpx.Response(200, text="Exceeded the daily hits limit"))
    with make_client() as c, pytest.raises(SourceError):
        stooq.fetch({"SPY": "spy.us", "XLK": "xlk.us"}, c)
    assert respx.calls.call_count == 1


# --- treasury / fred / eia / coingecko --------------------------------------

def test_treasury_picks_latest_row():
    row = treasury.parse_xml(TREASURY_XML)
    assert row == {"date": "2026-12-18", "us2y": 4.81, "us10y": 4.98, "us30y": 5.37}


@respx.mock
def test_treasury_falls_back_to_previous_month():
    empty = '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
    route = respx.get(treasury.URL).mock(side_effect=[httpx.Response(200, text=empty),
                                                       httpx.Response(200, text=TREASURY_XML)])
    with make_client() as c:
        r = treasury.fetch(c, NOW)
    assert r.as_of == "2026-12-18" and route.call_count == 2


def test_fred_disabled_without_key():
    with make_client() as c:
        assert fred.fetch(c, None).status == "disabled"


@respx.mock
def test_fred_skips_missing_values():
    respx.get(fred.URL).mock(return_value=httpx.Response(200, json={"observations": [
        {"date": "2026-12-18", "value": "."}, {"date": "2026-12-17", "value": "4.95"}]}))
    with make_client() as c:
        r = fred.fetch(c, "k")
    assert r.data["us10y"] == {"date": "2026-12-17", "value": 4.95, "series": "DGS10",
                               "url": "https://fred.stlouisfed.org/series/DGS10"}


@respx.mock
def test_retry_then_success_on_503():
    respx.get(fred.URL).mock(side_effect=[httpx.Response(503)] + [httpx.Response(200, json={
        "observations": [{"date": "2026-12-17", "value": "4.9"}]})] * 3)
    with make_client() as c:
        assert fred.fetch(c, "k").ok


@respx.mock
def test_eia_parse():
    respx.get(eia.URL).mock(return_value=httpx.Response(200, json={"response": {"data": [
        {"period": "2026-12-16", "value": "61.2"}, {"period": "2026-12-17", "value": 62.0}]}}))
    with make_client() as c:
        r = eia.fetch(c, "k")
    assert r.data["latest"] == {"date": "2026-12-17", "value": 62.0}


@respx.mock
def test_coingecko_parse():
    respx.get(coingecko.URL).mock(return_value=httpx.Response(200, json={
        "bitcoin": {"usd": 45000, "usd_24h_change": -1.2, "last_updated_at": 1797600000},
        "ethereum": {"usd": 1500, "usd_24h_change": 0.5, "last_updated_at": 1797600000}}))
    with make_client() as c:
        r = coingecko.fetch(c)
    assert r.status == "ok" and r.data["btc"]["price"] == 45000.0


# --- rss / calendar ---------------------------------------------------------

def test_rss_dedupes_and_filters_old():
    feed = Feed(key="x", name="X", url="https://x", tier=2)
    items = rss.parse_feed(RSS_XML, feed, ["fed"], NOW)
    assert len(items) == 3  # old item dropped
    merged = rss.merge(items)
    assert [i["title"] for i in merged].count("Fed holds rates steady") == 1
    assert next(i for i in merged if i["title"].startswith("Fed"))["market_moving"]
    assert not next(i for i in merged if i["title"].startswith("Celebrity"))["market_moving"]


@respx.mock
def test_rss_one_feed_failing_is_degraded():
    respx.get("https://good").mock(return_value=httpx.Response(200, text=RSS_XML))
    respx.get("https://bad").mock(return_value=httpx.Response(404))
    feeds = [Feed(key="good", name="G", url="https://good"), Feed(key="bad", name="B", url="https://bad")]
    with make_client() as c:
        r = rss.fetch(feeds, c, ["fed"], NOW)
    assert r.status == "degraded" and "bad" in r.detail


def test_calendar_window(tmp_path):
    p = tmp_path / "cal.yaml"
    p.write_text('events:\n'
                 '  - {date: "2026-12-23", time: "08:30", name: "PCE", category: inflation, importance: high, url: "u"}\n'
                 '  - {date: "2027-03-01", time: "08:30", name: "Far", category: labor, importance: high, url: "u"}\n')
    r = cal_src.fetch(NOW, path=p)
    assert [e["name"] for e in r.data["events"]] == ["PCE"]
    assert r.data["events"][0]["hours_until"] == pytest.approx(118.5)  # 13:30Z Dec 23 - 15:00Z Dec 18


# --- ingest orchestration -----------------------------------------------------

@respx.mock
def test_ingest_isolates_failures_and_uses_stooq_fallback(settings, now):
    respx.get(treasury.URL).mock(return_value=httpx.Response(500))
    respx.get(coingecko.URL).mock(side_effect=httpx.ConnectError("down"))
    respx.get(stooq.URL).mock(return_value=httpx.Response(
        200, text="Date,Open,High,Low,Close,Volume\n2026-12-17,1,1,1,10,0\n2026-12-18,1,1,1,11,0\n"))
    respx.route().mock(return_value=httpx.Response(200, text=RSS_XML))

    def dl(**kw):  # Yahoo returns everything except SPY
        syms = [s for s in kw["tickers"] if s != "SPY"]
        return make_daily(syms) if kw["interval"] == "1d" else pd.DataFrame()

    env = Env.from_environ(settings, {})
    raw = ingest(settings, env, session_info(now), now, yahoo_downloader=dl)
    assert raw.results["treasury"].status == "failed"
    assert raw.results["coingecko"].status == "failed"
    assert raw.results["fred"].status == "disabled"
    assert raw.results["news"].ok
    assert raw.daily_source["SPY"] == "stooq" and raw.daily_source["^GSPC"] == "yahoo"
