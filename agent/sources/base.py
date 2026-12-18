"""Shared plumbing for data sources: HTTP with retries, timing, and failure isolation."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx
from tenacity import (
    retry, retry_if_exception, stop_after_attempt, wait_exponential_jitter,
)

from agent.logging_setup import log, redact
from agent.market_clock import utcnow_iso

logger = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; market-outlook-agent/0.1)"
DEFAULT_TIMEOUT = httpx.Timeout(15.0, connect=8.0)


class SourceError(RuntimeError):
    """A source responded but the payload is unusable (quota page, empty data, bad schema)."""


@dataclass
class SourceResult:
    key: str
    status: str = "ok"                 # ok | degraded | failed | disabled
    data: Any = None
    error: str | None = None
    fetched_at: str = field(default_factory=utcnow_iso)
    as_of: str | None = None
    latency_ms: int = 0
    fallback_used: str | None = None
    detail: str | None = None

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "degraded")

    def health(self) -> dict:
        return {
            "key": self.key, "status": self.status, "error": self.error,
            "fetched_at": self.fetched_at, "as_of": self.as_of, "latency_ms": self.latency_ms,
            "fallback_used": self.fallback_used, "detail": self.detail,
        }


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.TransportError, httpx.TimeoutException)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return False


def make_client() -> httpx.Client:
    return httpx.Client(
        timeout=DEFAULT_TIMEOUT,
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
        follow_redirects=True,
    )


@retry(
    retry=retry_if_exception(_retryable),
    stop=stop_after_attempt(3),
    wait=wait_exponential_jitter(initial=1, max=8),
    reraise=True,
)
def http_get(client: httpx.Client, url: str, **kwargs) -> httpx.Response:
    resp = client.get(url, **kwargs)
    resp.raise_for_status()
    return resp


def run_source(key: str, fn: Callable[[], SourceResult | Any]) -> SourceResult:
    """Run one source fetch; any exception becomes a `failed` result instead of crashing the run."""
    start = time.perf_counter()
    try:
        out = fn()
        result = out if isinstance(out, SourceResult) else SourceResult(key=key, data=out)
    except Exception as exc:  # noqa: BLE001 - isolation is the point
        msg = redact(f"{type(exc).__name__}: {exc}")[:300]
        result = SourceResult(key=key, status="failed", error=msg)
        log(logger, logging.WARNING, "source failed", source=key, error=msg)
    result.latency_ms = int((time.perf_counter() - start) * 1000)
    if result.ok:
        log(logger, logging.INFO, "source fetched", source=key, status=result.status,
            latency_ms=result.latency_ms, fallback=result.fallback_used)
    return result
