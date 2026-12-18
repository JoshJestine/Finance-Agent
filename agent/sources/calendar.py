"""Economic calendar from config/calendar.yaml (official Fed/BLS/BEA schedules)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent.config import CONFIG_DIR, load_yaml
from agent.market_clock import ET
from agent.sources.base import SourceError, SourceResult


def load_events(path: Path | None = None) -> list[dict]:
    events = load_yaml(path or CONFIG_DIR / "calendar.yaml").get("events") or []
    out = []
    for e in events:
        hh, mm = (int(x) for x in str(e.get("time", "08:30")).split(":"))
        y, m, d = (int(x) for x in str(e["date"]).split("-"))
        when = datetime(y, m, d, hh, mm, tzinfo=ET).astimezone(timezone.utc)
        out.append({**e, "when_utc": when.isoformat().replace("+00:00", "Z")})
    return sorted(out, key=lambda e: e["when_utc"])


def fetch(now: datetime | None = None, path: Path | None = None,
          ahead_days: int = 14, past_days: int = 2) -> SourceResult:
    now = now or datetime.now(timezone.utc)
    events = load_events(path)
    if not events:
        raise SourceError("calendar.yaml has no events")
    lo, hi = now - timedelta(days=past_days), now + timedelta(days=ahead_days)
    window = []
    for e in events:
        when = datetime.fromisoformat(e["when_utc"].replace("Z", "+00:00"))
        if lo <= when <= hi:
            hours = (when - now).total_seconds() / 3600
            window.append({**e, "hours_until": round(hours, 1), "released": hours < 0})
    last_date = events[-1]["date"]
    days_left = (datetime.fromisoformat(events[-1]["when_utc"].replace("Z", "+00:00")) - now).days
    status = "ok" if days_left > 30 else "degraded"
    detail = (f"schedule covers through {last_date}" if status == "ok"
              else f"calendar.yaml ends {last_date}; refresh it from official schedules")
    return SourceResult(key="calendar", status=status, data={"events": window, "covers_through": last_date},
                        as_of=None, detail=detail)
