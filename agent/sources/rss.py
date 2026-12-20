"""News headlines from RSS feeds. Only headline, source, time and link are kept or displayed."""
from __future__ import annotations

import calendar
import hashlib
import html
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import feedparser
import httpx

from agent.config import Feed
from agent.sources.base import SourceError, SourceResult, http_get

MAX_AGE_HOURS = 36
MAX_ITEMS = 20


def _norm(title: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", title.lower()).strip()


def headline_id(link: str, title: str) -> str:
    return hashlib.sha1((link or title).encode("utf-8")).hexdigest()[:10]


def is_market_moving(title: str, tier: int, keywords: list[str]) -> bool:
    t = title.lower()
    return tier == 1 or any(re.search(rf"\b{re.escape(k)}\b", t) for k in keywords)


def parse_feed(content: bytes | str, feed: Feed, keywords: list[str], now: datetime) -> list[dict]:
    parsed = feedparser.parse(content)
    items = []
    for e in parsed.entries:
        title = html.unescape((e.get("title") or "").strip())
        link = (e.get("link") or "").strip()
        if not title or not link.startswith("http"):
            continue
        st = e.get("published_parsed") or e.get("updated_parsed")
        published = datetime.fromtimestamp(calendar.timegm(st), timezone.utc) if st else None
        if published and now - published > timedelta(hours=MAX_AGE_HOURS):
            continue
        if published and published > now + timedelta(hours=1):
            published = now
        items.append({
            "id": headline_id(link, title),
            "title": title[:220],
            "link": link,
            "source": feed.name,
            "feed": feed.key,
            "tier": feed.tier,
            "published": published.isoformat().replace("+00:00", "Z") if published else None,
            "market_moving": is_market_moving(title, feed.tier, keywords),
        })
    return items


def merge(items: list[dict], limit: int = MAX_ITEMS) -> list[dict]:
    """Dedupe by normalized title, rank market-moving + newest first."""
    seen, out = set(), []
    ranked = sorted(items, key=lambda i: (i["market_moving"], i["published"] or ""), reverse=True)
    for it in ranked:
        k = _norm(it["title"])
        if k in seen:
            continue
        seen.add(k)
        out.append(it)
    return sorted(out[:limit], key=lambda i: i["published"] or "", reverse=True)


def fetch(feeds: list[Feed], client: httpx.Client, keywords: list[str],
          now: datetime | None = None) -> SourceResult:
    now = now or datetime.now(timezone.utc)

    def one(feed: Feed):
        try:
            return feed, parse_feed(http_get(client, feed.url).content, feed, keywords, now), None
        except Exception as exc:  # noqa: BLE001
            return feed, [], f"{feed.key}: {type(exc).__name__}"

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(one, feeds))
    items = [i for _, its, _ in results for i in its]
    errors = [e for _, _, e in results if e]
    if not items:
        raise SourceError("no headlines from any feed" + (f" ({'; '.join(errors)})" if errors else ""))
    merged = merge(items)
    per_feed = {f.key: len(its) for f, its, _ in results}
    return SourceResult(
        key="news", status="ok" if not errors else "degraded",
        data={"headlines": merged, "per_feed": per_feed},
        as_of=max((i["published"] for i in merged if i["published"]), default=None),
        detail="; ".join(errors) or None,
    )
