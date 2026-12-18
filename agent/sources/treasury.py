"""U.S. Treasury daily par yield curve (XML feed, public domain, no key).

Daily only: based on ~3:30pm ET indicative quotes and usually posted by 6pm ET.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import httpx

from agent.sources.base import SourceError, SourceResult, http_get

URL = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
PAGE = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve"
FIELDS = {"us2y": "BC_2YEAR", "us10y": "BC_10YEAR", "us30y": "BC_30YEAR"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_xml(text: str) -> dict | None:
    """Return the most recent curve row: {"date": ..., "us2y": .., "us10y": .., "us30y": ..}."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise SourceError(f"treasury XML parse error: {exc}") from exc
    rows = []
    for props in root.iter():
        if _local(props.tag) != "properties":
            continue
        row: dict = {}
        for child in props:
            name = _local(child.tag)
            if name == "NEW_DATE" and child.text:
                row["date"] = child.text[:10]
            for key, fld in FIELDS.items():
                if name == fld and child.text:
                    try:
                        row[key] = float(child.text)
                    except ValueError:
                        pass
        if "date" in row and len(row) > 1:
            rows.append(row)
    return max(rows, key=lambda r: r["date"]) if rows else None


def _months(now: datetime) -> list[str]:
    prev = (now.year, now.month - 1) if now.month > 1 else (now.year - 1, 12)
    return [f"{now.year}{now.month:02d}", f"{prev[0]}{prev[1]:02d}"]


def fetch(client: httpx.Client, now: datetime | None = None) -> SourceResult:
    now = now or datetime.now(timezone.utc)
    for month in _months(now):  # early in a month the current file may be empty
        params = {"data": "daily_treasury_yield_curve", "field_tdr_date_value_month": month}
        row = parse_xml(http_get(client, URL, params=params).text)
        if row:
            return SourceResult(key="treasury", data=row, as_of=row["date"])
    raise SourceError("treasury feed had no rows for current or previous month")
