"""Structured JSON logging with secret redaction.

Every record passes through `RedactingFilter`, which scrubs:
  * the literal values of known secret env vars (OAuth token, API keys)
  * anything shaped like an Anthropic key/token (sk-ant-...)
  * long opaque token-like strings
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
from datetime import datetime, timezone

SECRET_ENV_VARS = (
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "FRED_API_KEY",
    "EIA_API_KEY",
    "COINGECKO_API_KEY",
    "STOOQ_API_KEY",
    "GITHUB_TOKEN",
)

_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]+"),
    re.compile(r"(?i)(api[_-]?key|token|secret|authorization)([\"'=:\s]+)([A-Za-z0-9_\-\.]{12,})"),
    re.compile(r"\b[A-Za-z0-9_\-]{40,}\b"),
]


def redact(text: str) -> str:
    if not text:
        return text
    for var in SECRET_ENV_VARS:
        val = os.environ.get(var)
        if val and len(val) >= 6:
            text = text.replace(val, "[REDACTED]")
    text = _PATTERNS[0].sub("[REDACTED]", text)
    text = _PATTERNS[1].sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)
    text = _PATTERNS[2].sub("[REDACTED]", text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(str(record.msg))
        if record.args:
            record.args = tuple(redact(str(a)) for a in record.args) if isinstance(record.args, tuple) else record.args
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            record.fields = {k: redact(v) if isinstance(v, str) else v for k, v in fields.items()}
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(fields)
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def setup_logging(level: str | None = None) -> None:
    root = logging.getLogger()
    root.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactingFilter())
    root.addHandler(handler)
    root.setLevel(level or os.environ.get("LOG_LEVEL", "INFO"))
    for noisy in ("httpx", "httpcore", "peewee", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # yfinance logs per-symbol failures at ERROR; they are captured in source health instead.
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)


def log(logger: logging.Logger, level: int, msg: str, **fields) -> None:
    """Log with structured key/value fields: log(logger, logging.INFO, "fetched", source="fred")."""
    logger.log(level, msg, extra={"fields": fields})
