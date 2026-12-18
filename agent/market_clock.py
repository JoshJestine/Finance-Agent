"""NYSE session awareness and 15-minute run slots.

Session states (US/Eastern):
  open     regular session (09:30 to close, half-days included)
  pre      04:00 to 09:30 on a trading day
  post     close to 20:00 on a trading day
  closed   overnight on a trading day, or a weekend
  holiday  a weekday the exchange is shut
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

import pandas as pd

ET = ZoneInfo("America/New_York")
PRE_OPEN = time(4, 0)
POST_CLOSE = time(20, 0)


@lru_cache(maxsize=1)
def _calendar():
    import exchange_calendars as xcals

    return xcals.get_calendar("XNYS")


@dataclass(frozen=True)
class SessionInfo:
    state: str                    # open | pre | post | closed | holiday
    is_trading_day: bool
    session_date: str | None      # today's session (ET) if a trading day
    open_utc: str | None
    close_utc: str | None
    early_close: bool
    next_open_utc: str
    last_close_utc: str
    now_et: str

    @property
    def equities_live(self) -> bool:
        return self.state == "open"

    @property
    def light_mode(self) -> bool:
        """Closed or extended hours: futures, crypto, news only; equity data is 'as of close'."""
        return self.state != "open"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["light_mode"] = self.light_mode
        return d


def _iso(ts: pd.Timestamp | datetime) -> str:
    return pd.Timestamp(ts).tz_convert("UTC").isoformat().replace("+00:00", "Z")


def _ensure_utc(now: datetime | None) -> datetime:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(timezone.utc)


def is_trading_day(d: date) -> bool:
    try:
        return bool(_calendar().is_session(pd.Timestamp(d)))
    except Exception:  # outside calendar bounds: fall back to weekday rule
        return d.weekday() < 5


def session_bounds(d: date) -> tuple[pd.Timestamp, pd.Timestamp]:
    cal = _calendar()
    s = pd.Timestamp(d)
    return cal.session_open(s), cal.session_close(s)


def session_info(now: datetime | None = None) -> SessionInfo:
    now = _ensure_utc(now)
    now_et = now.astimezone(ET)
    today = now_et.date()
    cal = _calendar()
    ts_now = pd.Timestamp(now)

    trading = is_trading_day(today)
    open_utc = close_utc = None
    early = False
    if trading:
        o, c = session_bounds(today)
        open_utc, close_utc = o, c
        early = c.tz_convert(ET).time() < time(16, 0)
        pre_start = pd.Timestamp(datetime.combine(today, PRE_OPEN, ET))
        post_end = pd.Timestamp(datetime.combine(today, POST_CLOSE, ET))
        if o <= ts_now < c:
            state = "open"
        elif pre_start <= ts_now < o:
            state = "pre"
        elif c <= ts_now < post_end:
            state = "post"
        else:
            state = "closed"
    else:
        state = "holiday" if today.weekday() < 5 else "closed"

    nxt = cal.next_open(ts_now)
    prev_close = cal.previous_close(ts_now)
    return SessionInfo(
        state=state,
        is_trading_day=trading,
        session_date=today.isoformat() if trading else None,
        open_utc=_iso(open_utc) if open_utc is not None else None,
        close_utc=_iso(close_utc) if close_utc is not None else None,
        early_close=early,
        next_open_utc=_iso(nxt),
        last_close_utc=_iso(prev_close),
        now_et=now_et.isoformat(timespec="minutes"),
    )


def slot_key(now: datetime | None = None, minutes: int = 15) -> str:
    """Stable identifier for the run window containing `now`, e.g. '2026-12-18T14:15Z'."""
    now = _ensure_utc(now)
    floored = now.replace(minute=(now.minute // minutes) * minutes, second=0, microsecond=0)
    return floored.strftime("%Y-%m-%dT%H:%MZ")


def target_session_for_prediction(now: datetime | None = None) -> str:
    """The trading session an outlook made at `now` is about.

    Before or during a session: that session. After the close (or on a non-trading day):
    the next session.
    """
    now = _ensure_utc(now)
    today = now.astimezone(ET).date()
    if is_trading_day(today):
        _, c = session_bounds(today)
        if pd.Timestamp(now) < c:
            return today.isoformat()
    nxt = _calendar().next_open(pd.Timestamp(now))
    return nxt.tz_convert(ET).date().isoformat()


def previous_session(d: date) -> date:
    return _calendar().previous_session(pd.Timestamp(d)).date()


def minutes_since(iso_ts: str | None, now: datetime | None = None) -> float | None:
    if not iso_ts:
        return None
    try:
        then = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (_ensure_utc(now) - then.astimezone(timezone.utc)).total_seconds() / 60.0


def utcnow_iso(now: datetime | None = None) -> str:
    return _ensure_utc(now).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_iso(iso_ts: str) -> datetime:
    return datetime.fromisoformat(iso_ts.replace("Z", "+00:00")).astimezone(timezone.utc)


__all__ = [
    "ET", "SessionInfo", "session_info", "slot_key", "target_session_for_prediction",
    "previous_session", "is_trading_day", "minutes_since", "utcnow_iso", "parse_iso", "timedelta",
]
