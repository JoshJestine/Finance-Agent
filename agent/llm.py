"""Claude access through the Claude Code CLI in headless mode (`claude -p`).

Auth: CLAUDE_CODE_OAUTH_TOKEN (from `claude setup-token`) or a local `claude` login. We never use
an API key: if ANTHROPIC_API_KEY is present the call is refused, because it would take precedence
over the OAuth token and switch billing to pay-per-token.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Callable

from agent.config import Env, Settings
from agent.logging_setup import log, redact

logger = logging.getLogger(__name__)

FORBIDDEN_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")

RATE_LIMIT_PATTERNS = [
    r"session limit", r"weekly limit", r"usage limit", r"rate limit", r"\b429\b",
    r"temporarily limiting", r"overloaded", r"\b529\b", r"too many requests",
]
AUTH_PATTERNS = [
    r"oauth token (has )?(been )?(revoked|expired)", r"\b401\b", r"login expired", r"please run /login",
    r"not logged in", r"invalid api key", r"authentication", r"unauthori[sz]ed", r"\b403\b",
]


class LLMError(RuntimeError):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind          # rate_limit | auth | timeout | invalid | cli | config


@dataclass
class LLMResult:
    data: dict
    meta: dict = field(default_factory=dict)


Runner = Callable[..., subprocess.CompletedProcess]


def classify(text: str) -> str:
    t = (text or "").lower()
    if any(re.search(p, t) for p in RATE_LIMIT_PATTERNS):
        return "rate_limit"
    if any(re.search(p, t) for p in AUTH_PATTERNS):
        return "auth"
    return "cli"


def child_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in FORBIDDEN_ENV}
    env.setdefault("DISABLE_AUTOUPDATER", "1")
    env.setdefault("DISABLE_TELEMETRY", "1")
    env.setdefault("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")
    return env


def build_command(exe: str, model: str, schema: dict, system_prompt: str, effort: str = "low") -> list[str]:
    return [
        exe, "-p",
        "--model", model,
        "--effort", effort,                  # low effort keeps thinking (and usage) small
        "--output-format", "json",
        "--json-schema", json.dumps(schema, separators=(",", ":")),
        "--tools", "",                       # no tools: the model only reads the fact sheet
        "--max-turns", "3",                  # structured output uses one internal turn
        "--permission-prompts", "none",
        "--no-session-persistence",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--system-prompt", system_prompt,
    ]


def call_claude(prompt: str, system_prompt: str, schema: dict, env: Env, settings: Settings,
                runner: Runner = subprocess.run) -> LLMResult:
    present = [k for k in FORBIDDEN_ENV if os.environ.get(k)]
    if present:
        raise LLMError("config", f"{', '.join(present)} is set; refusing to call Claude (would bill per token). Unset it.")
    exe = shutil.which(env.claude_bin) or env.claude_bin
    cmd = build_command(exe, env.claude_model, schema, system_prompt, env.claude_effort)
    try:
        proc = runner(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                      timeout=settings.llm.timeout_seconds, env=child_env())
    except subprocess.TimeoutExpired as exc:
        raise LLMError("timeout", f"claude timed out after {settings.llm.timeout_seconds}s") from exc
    except FileNotFoundError as exc:
        raise LLMError("config", f"claude CLI not found ({env.claude_bin})") from exc

    stdout, stderr = proc.stdout or "", proc.stderr or ""
    try:
        payload = json.loads(stdout) if stdout.strip() else {}
    except json.JSONDecodeError:
        payload = {}

    if proc.returncode != 0 or payload.get("is_error") or not payload:
        text = f"{payload.get('result', '')} {stderr} {stdout if not payload else ''}"
        kind = classify(text)
        msg = redact(" ".join(text.split()))[:300] or f"exit code {proc.returncode}"
        log(logger, logging.WARNING, "claude call failed", kind=kind, exit_code=proc.returncode, error=msg)
        raise LLMError(kind, msg)

    data = payload.get("structured_output")
    if not isinstance(data, dict):
        raise LLMError("invalid", "no structured_output in claude response")

    usage = payload.get("modelUsage") or {}
    model_id = next(iter(usage), env.claude_model)
    mu = usage.get(model_id, {}) if usage else {}
    meta = {
        "model": model_id,
        "input_tokens": int(mu.get("inputTokens", 0)) + int(mu.get("cacheReadInputTokens", 0))
                        + int(mu.get("cacheCreationInputTokens", 0)),
        "output_tokens": int(mu.get("outputTokens", 0)),
        "num_turns": payload.get("num_turns"),
        "duration_ms": payload.get("duration_ms"),
    }
    log(logger, logging.INFO, "claude call ok", **meta)
    return LLMResult(data=data, meta=meta)
