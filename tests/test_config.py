import logging

from agent.config import Env, get_settings, load_yaml, CONFIG_DIR
from agent.logging_setup import RedactingFilter, redact


def test_settings_load():
    s = get_settings()
    keys = {i.key for i in s.instruments}
    assert {"spx", "ndx", "dji", "rut", "vix", "us10y", "btc", "eth", "es"} <= keys
    assert len([i for i in s.instruments if i.group == "sector"]) == 11
    assert len(keys) == len(s.instruments), "instrument keys must be unique"
    assert "yahoo" in s.sources and "fred" in s.sources


def test_calendar_yaml_valid():
    events = load_yaml(CONFIG_DIR / "calendar.yaml")["events"]
    assert events
    for e in events:
        assert {"date", "time", "name", "category", "importance", "url"} <= set(e)


def test_env_flags():
    s = get_settings()
    env = Env.from_environ(s, {"LLM_ENABLED": "false", "CLAUDE_MODEL": "sonnet"})
    assert env.llm_enabled is False and env.claude_model == "sonnet"
    env = Env.from_environ(s, {})
    assert env.llm_enabled is True and env.claude_model == "haiku"


def test_env_repr_hides_keys():
    env = Env.from_environ(get_settings(), {"FRED_API_KEY": "supersecretkey123"})
    assert "supersecretkey123" not in repr(env)


def test_redaction(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-abcdefghijklmnop")
    assert "abcdefghijklmnop" not in redact("token is sk-ant-oat01-abcdefghijklmnop here")
    assert "[REDACTED]" in redact("api_key=ABCDEF1234567890XYZ")
    rec = logging.LogRecord("x", logging.INFO, "", 0, "leak sk-ant-zzz111222333", None, None)
    RedactingFilter().filter(rec)
    assert "zzz111" not in rec.getMessage()
