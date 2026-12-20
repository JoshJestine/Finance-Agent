import copy
import json
import subprocess

import pytest

from agent import analysis
from agent.config import Env
from agent.llm import LLMError, LLMResult, build_command, call_claude, classify
from tests.test_citations import registry
from tests.test_schema import VALID

SNAP = {"session": {"state": "open", "now_et": "2026-12-18T10:00-05:00", "next_open_utc": "x", "early_close": False}}


def proc(stdout="", stderr="", code=0):
    return subprocess.CompletedProcess(args=[], returncode=code, stdout=stdout, stderr=stderr)


def ok_payload(data):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(data),
                       "structured_output": data, "num_turns": 2,
                       "modelUsage": {"claude-haiku-5-5": {"inputTokens": 100, "outputTokens": 50,
                                                           "cacheReadInputTokens": 0, "cacheCreationInputTokens": 1000}}})


@pytest.fixture
def env(settings, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    return Env.from_environ(settings, {})


@pytest.mark.parametrize("text,kind", [
    ("You've hit your session limit · resets 3pm", "rate_limit"),
    ("You've hit your weekly limit", "rate_limit"),
    ("API Error: Request rejected (429)", "rate_limit"),
    ("Server is temporarily limiting requests", "rate_limit"),
    ("API Error: 401 OAuth token has expired", "auth"),
    ("OAuth token revoked", "auth"),
    ("Login expired · Please run /login", "auth"),
    ("something odd happened", "cli"),
])
def test_classify(text, kind):
    assert classify(text) == kind


def test_command_never_uses_bare_and_disables_tools():
    cmd = build_command("claude", "haiku", {"type": "object"}, "sys")
    assert "--bare" not in cmd
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--model") + 1] == "haiku"
    assert "--json-schema" in cmd


def test_refuses_when_api_key_present(env, settings, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api-xyz")
    with pytest.raises(LLMError) as e:
        call_claude("p", "s", {}, env, settings, runner=lambda *a, **k: proc(ok_payload(VALID)))
    assert e.value.kind == "config"


def test_child_env_strips_api_key(env, settings, monkeypatch):
    seen = {}

    def runner(cmd, **kw):
        seen.update(kw["env"])
        return proc(ok_payload(VALID))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-test")
    res = call_claude("p", "s", {}, env, settings, runner=runner)
    assert "ANTHROPIC_API_KEY" not in seen and seen["CLAUDE_CODE_OAUTH_TOKEN"] == "sk-ant-oat01-test"
    assert res.meta["model"] == "claude-haiku-5-5" and res.meta["input_tokens"] == 1100


def test_is_error_rate_limit(env, settings):
    out = json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": "You've hit your session limit · resets 5pm"})
    with pytest.raises(LLMError) as e:
        call_claude("p", "s", {}, env, settings, runner=lambda *a, **k: proc(out, code=1))
    assert e.value.kind == "rate_limit"


def test_auth_failure_on_stderr(env, settings):
    with pytest.raises(LLMError) as e:
        call_claude("p", "s", {}, env, settings,
                    runner=lambda *a, **k: proc("", "API Error: 401 OAuth token has expired", 1))
    assert e.value.kind == "auth"


def test_timeout(env, settings):
    def runner(*a, **k):
        raise subprocess.TimeoutExpired(cmd="claude", timeout=1)
    with pytest.raises(LLMError) as e:
        call_claude("p", "s", {}, env, settings, runner=runner)
    assert e.value.kind == "timeout"


def test_missing_structured_output(env, settings):
    out = json.dumps({"type": "result", "is_error": False, "result": "hi"})
    with pytest.raises(LLMError) as e:
        call_claude("p", "s", {}, env, settings, runner=lambda *a, **k: proc(out))
    assert e.value.kind == "invalid"


def test_error_messages_are_redacted(env, settings, monkeypatch, caplog):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-SECRETSECRET")
    with pytest.raises(LLMError) as e:
        call_claude("p", "s", {}, env, settings,
                    runner=lambda *a, **k: proc("", "bad token sk-ant-oat01-SECRETSECRET 401", 1))
    assert "SECRETSECRET" not in str(e.value)


# --- analysis.generate: validation + retry ----------------------------------------

def test_generate_retries_once_with_feedback(env, settings):
    bad = copy.deepcopy(VALID)
    bad["drivers"][0]["claim"] = "The S&P 500 rose 9.9% versus the prior close."
    calls = []

    def caller(prompt, system, schema, env, settings):
        calls.append(prompt)
        return LLMResult(bad if len(calls) == 1 else VALID, {"input_tokens": 10, "output_tokens": 5})
    res = analysis.generate(SNAP, registry(), None, env, settings, caller=caller)
    assert len(calls) == 2 and "sent back by the automated checks" in calls[1] and "9.9%" in calls[1]
    assert res.meta["attempts"] == 2 and res.meta["input_tokens"] == 20


def test_generate_gives_up_after_two_invalid(env, settings):
    bad = copy.deepcopy(VALID)
    bad["confidence"] = 400
    with pytest.raises(LLMError) as e:
        analysis.generate(SNAP, registry(), None, env, settings,
                          caller=lambda *a: LLMResult(bad, {}))
    assert e.value.kind == "invalid"


def test_fake_generate_produces_valid_outlook(env, settings):
    res = analysis.fake_generate(SNAP, registry(), None, env, settings)
    assert res.outlook.outlook in {"bullish", "neutral", "bearish"}
    assert res.meta["model"] == "fake-rule-based"
