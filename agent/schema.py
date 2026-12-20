"""Strict output schema for the model's outlook. Also exported as JSON Schema for `claude --json-schema`."""
from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

_ID_RE = re.compile(r"^[FNES]\d{1,3}$")


def _check_ids(ids: list[str]) -> list[str]:
    bad = [i for i in ids if not _ID_RE.match(i)]
    if bad:
        raise ValueError(f"malformed fact ids: {bad}")
    return list(dict.fromkeys(ids))  # dedupe, keep order


FactIds = Annotated[list[str], AfterValidator(_check_ids)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Driver(_Strict):
    claim: str = Field(min_length=10, max_length=240, description="One sentence, plain English, citing numbers only from the referenced facts.")
    direction: Literal["bullish", "bearish", "neutral"]
    fact_ids: FactIds = Field(min_length=1, max_length=6)


class Risk(_Strict):
    text: str = Field(min_length=10, max_length=200)
    fact_ids: FactIds = Field(min_length=1, max_length=4)


class Catalyst(_Strict):
    event: str = Field(min_length=3, max_length=140)
    when: str = Field(max_length=60, description="When it happens, e.g. 'Wed Dec 23 08:30 ET'.")
    fact_ids: FactIds = Field(min_length=1, max_length=3)


class BuyPick(_Strict):
    ticker: str = Field(pattern=r"^[A-Z][A-Z0-9.\-]{0,6}$", description="Ticker exactly as shown in the stock shortlist.")
    reason: str = Field(min_length=10, max_length=240, description="One or two plain sentences on why, citing numbers only from the referenced facts.")
    fact_ids: FactIds = Field(min_length=1, max_length=4)


class AvoidPick(BuyPick):
    kind: Literal["likely to fall", "too uncertain"]


class Outlook(_Strict):
    outlook: Literal["bullish", "neutral", "bearish"]
    confidence: int = Field(ge=0, le=100, description="Calibrated probability-style confidence; 50 means a coin flip.")
    horizon: Literal["next session", "1 week"]
    drivers: list[Driver] = Field(min_length=3, max_length=5)
    risks: list[Risk] = Field(min_length=1, max_length=4)
    catalysts: list[Catalyst] = Field(default_factory=list, max_length=4)
    summary: str = Field(min_length=20, max_length=800, description="Plain-English summary under 100 words.")
    summary_fact_ids: FactIds = Field(min_length=1, max_length=12)
    uncertainty_note: str = Field(min_length=10, max_length=240)
    buy: list[BuyPick] = Field(default_factory=list, max_length=5, description="Up to 5 stocks to buy, from the stock shortlist.")
    avoid: list[AvoidPick] = Field(default_factory=list, max_length=5, description="Exactly 5 stocks to avoid, from the stock shortlist.")

    @field_validator("summary")
    @classmethod
    def _summary_words(cls, v: str) -> str:
        n = len(v.split())
        if n >= 100:
            raise ValueError(f"summary must be under 100 words (got {n})")
        return v.strip()

    def all_fact_ids(self) -> set[str]:
        ids = set(self.summary_fact_ids)
        for group in (self.drivers, self.risks, self.catalysts, self.buy, self.avoid):
            for item in group:
                ids.update(item.fact_ids)
        return ids


def json_schema() -> dict:
    return Outlook.model_json_schema()
