"""Model providers behind one small interface, so the agent is not tied to a single vendor or transport.

Everything above this layer (prompting, validation, review, audit) only sees `Provider.complete`,
which takes a prompt, a system prompt and a JSON schema and returns structured data plus usage
metadata, or raises `LLMError` with a kind the scheduler understands (rate_limit, auth, timeout,
invalid, cli, config).

This deployment ships one provider: the Claude Code CLI on a Claude subscription (`claude -p`), which
is what the project's constraints require (no API keys, no per-token billing). An enterprise
deployment would register another adapter here, for example a cloud model gateway its risk team has
approved, selected with LLM_PROVIDER. See docs/adr/0001-model-access.md.
"""
from __future__ import annotations

from typing import Protocol

from agent.config import Env, Settings
from agent.llm import LLMError, LLMResult, call_claude


class Provider(Protocol):
    name: str

    def complete(self, prompt: str, system_prompt: str, schema: dict, env: Env, settings: Settings) -> LLMResult:
        ...


class ClaudeCLI:
    """Claude through the Claude Code CLI in headless mode, authenticated by a subscription token."""

    name = "claude-cli"

    def complete(self, prompt: str, system_prompt: str, schema: dict, env: Env, settings: Settings) -> LLMResult:
        return call_claude(prompt, system_prompt, schema, env, settings)


REGISTRY: dict[str, Provider] = {ClaudeCLI.name: ClaudeCLI()}


def get(name: str) -> Provider:
    try:
        return REGISTRY[name]
    except KeyError:
        raise LLMError("config", f"unknown LLM_PROVIDER {name!r}; available: {', '.join(sorted(REGISTRY))}") from None


def caller_for(env: Env):
    """The callable `analysis.generate` uses: (prompt, system, schema, env, settings) -> LLMResult."""
    return get(env.llm_provider).complete
