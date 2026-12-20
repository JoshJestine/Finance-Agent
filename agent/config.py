"""Configuration: YAML settings plus environment variables (secrets only ever come from env)."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"


class Instrument(BaseModel):
    symbol: str
    key: str
    name: str
    group: str
    trades: Literal["equity", "24h"] = "equity"
    stooq: str | None = None
    unit: Literal["price", "yield"] = "price"


class Feed(BaseModel):
    key: str
    name: str
    url: str
    tier: int = 2


class SourceInfo(BaseModel):
    name: str
    url: str = ""
    license: str = ""
    public_display: bool = True


class Freshness(BaseModel):
    stale_after_minutes: int = 45
    alert_after_minutes: int = 120


class LLMSettings(BaseModel):
    default_model: str = "haiku"
    effort: str = "low"
    timeout_seconds: int = 120
    max_age_minutes_open: int = 120
    max_age_minutes_closed: int = 360
    cooldown_base_minutes: int = 30
    cooldown_max_minutes: int = 720


class GateSettings(BaseModel):
    index_return_pct: float = 0.25
    vix_points: float = 1.0
    yield_bp: float = 5
    macro_pct: float = 0.5


class ScoringSettings(BaseModel):
    benchmark: str = "SPY"
    neutral_band_pct: float = 0.25
    official_cutoff_et: str = "09:30"


class ScorecardSettings(BaseModel):
    neutral_band: float = 15       # |composite| below this reads "neutral"
    strong: float = 40             # |composite| at or above this drops the "leans" qualifier
    weights: dict[str, float] = Field(default_factory=lambda: {
        "trend": 0.25, "momentum": 0.15, "breadth": 0.20, "volatility": 0.20, "futures": 0.10, "macro": 0.10})


class StockSettings(BaseModel):
    enabled: bool = True
    buy_candidates: int = 15        # strongest names by stock score sent to the AI
    weak_candidates: int = 10       # weakest names
    uncertain_candidates: int = 6   # most unusually volatile names not already listed
    headlines_per_stock: int = 2
    max_market_move_pct: float = 1.0   # expected S&P move at 100% confidence, for predicted closes
    universe_url: str = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"


class ReviewSettings(BaseModel):
    """The rule-based reviewer (the "checker" in maker-checker) that can send a draft back once."""
    enabled: bool = True
    disagree_confidence: int = 65      # opposing a strong scorecard reading at or above this confidence
    one_sided_confidence: int = 70     # no opposing or mixed driver at or above this confidence
    earnings_days: int = 3             # a buy reporting earnings within this many days
    max_same_sector_buys: int = 2


class AlertSettings(BaseModel):
    consecutive_failures: int = 3      # failed runs in a row
    model_down_hours: float = 6        # model unavailable for this long
    source_down_runs: int = 8          # a critical source failing this many runs in a row (2 hours)
    critical_sources: list[str] = Field(default_factory=lambda: ["yahoo", "news", "stocks"])


class Retention(BaseModel):
    outlook_history_days: int = 365
    decision_log_days: int = 30
    activity_days: int = 14
    health_runs: int = 50
    sparkline_points: int = 30


class Settings(BaseModel):
    timezone: str = "America/New_York"
    slot_minutes: int = 15
    freshness: Freshness = Field(default_factory=Freshness)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    gate: GateSettings = Field(default_factory=GateSettings)
    scoring: ScoringSettings = Field(default_factory=ScoringSettings)
    scorecard: ScorecardSettings = Field(default_factory=ScorecardSettings)
    stocks: StockSettings = Field(default_factory=StockSettings)
    retention: Retention = Field(default_factory=Retention)
    review: ReviewSettings = Field(default_factory=ReviewSettings)
    alerts: AlertSettings = Field(default_factory=AlertSettings)
    instruments: list[Instrument] = Field(default_factory=list)
    rss_feeds: list[Feed] = Field(default_factory=list)
    headline_keywords: list[str] = Field(default_factory=list)
    sources: dict[str, SourceInfo] = Field(default_factory=dict)

    def instrument(self, key: str) -> Instrument | None:
        return next((i for i in self.instruments if i.key == key), None)


class Env(BaseModel):
    """Runtime environment. Values are read once; secrets are never logged or serialized."""

    llm_enabled: bool = True
    llm_provider: str = "claude-cli"
    claude_model: str = "haiku"
    claude_effort: str = "low"
    claude_bin: str = "claude"
    fred_api_key: str | None = None
    eia_api_key: str | None = None
    coingecko_api_key: str | None = None
    stooq_api_key: str | None = None
    data_dir: Path = REPO_ROOT / "data"

    @classmethod
    def from_environ(cls, settings: Settings, environ: dict[str, str] | None = None) -> "Env":
        e = os.environ if environ is None else environ
        flag = e.get("LLM_ENABLED", "true").strip().lower()
        return cls(
            llm_enabled=flag not in {"0", "false", "no", "off"},
            llm_provider=(e.get("LLM_PROVIDER") or "claude-cli").strip(),
            claude_model=(e.get("CLAUDE_MODEL") or settings.llm.default_model).strip(),
            claude_effort=(e.get("CLAUDE_EFFORT") or settings.llm.effort).strip(),
            claude_bin=e.get("CLAUDE_BIN", "claude"),
            fred_api_key=e.get("FRED_API_KEY") or None,
            eia_api_key=e.get("EIA_API_KEY") or None,
            coingecko_api_key=e.get("COINGECKO_API_KEY") or None,
            stooq_api_key=e.get("STOOQ_API_KEY") or None,
            data_dir=Path(e.get("DATA_DIR") or (REPO_ROOT / "data")),
        )

    def __repr__(self) -> str:  # never leak keys through repr
        return f"Env(llm_enabled={self.llm_enabled}, llm_provider={self.llm_provider!r}, claude_model={self.claude_model!r})"

    __str__ = __repr__


def load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@lru_cache(maxsize=1)
def get_settings(path: str | None = None) -> Settings:
    return Settings.model_validate(load_yaml(Path(path) if path else CONFIG_DIR / "settings.yaml"))
