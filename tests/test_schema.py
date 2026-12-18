import copy

import pytest
from pydantic import ValidationError

from agent.schema import Outlook, json_schema

VALID = {
    "outlook": "bullish", "confidence": 62, "horizon": "next session",
    "drivers": [
        {"claim": "The S&P 500 rose 1.46% versus the prior close.", "direction": "bullish", "fact_ids": ["F2"]},
        {"claim": "Volatility eased, with the VIX at 17.52.", "direction": "bullish", "fact_ids": ["F29", "F30"]},
        {"claim": "The index remains below its 200-day average.", "direction": "bearish", "fact_ids": ["F6"]},
    ],
    "risks": [{"text": "Narrow breadth could limit follow-through.", "fact_ids": ["F33"]}],
    "catalysts": [{"event": "PCE inflation data", "when": "Wed Dec 23 08:30 ET", "fact_ids": ["E1"]}],
    "summary": "Stocks bounced as volatility fell, but the trend is still mixed.",
    "summary_fact_ids": ["F2", "F29"],
    "uncertainty_note": "Signals conflict between the short-term bounce and the longer trend.",
}


def mutate(**kw):
    d = copy.deepcopy(VALID)
    d.update(kw)
    return d


def test_valid_outlook():
    o = Outlook.model_validate(VALID)
    assert o.all_fact_ids() == {"F2", "F29", "F30", "F6", "F33", "E1"}


@pytest.mark.parametrize("bad", [
    mutate(outlook="very bullish"),
    mutate(confidence=101),
    mutate(confidence=-1),
    mutate(horizon="forever"),
    mutate(drivers=VALID["drivers"][:2]),                              # fewer than 3
    mutate(drivers=VALID["drivers"] * 2),                              # more than 5
    mutate(summary=" ".join(["word"] * 100)),                          # >= 100 words
    mutate(summary_fact_ids=[]),                                       # uncited summary
    mutate(drivers=[{**VALID["drivers"][0], "fact_ids": []}] + VALID["drivers"][1:]),  # uncited claim
    mutate(drivers=[{**VALID["drivers"][0], "fact_ids": ["X9"]}] + VALID["drivers"][1:]),  # malformed id
    mutate(extra_field="nope"),                                        # extra keys forbidden
])
def test_invalid_outlooks_rejected(bad):
    with pytest.raises(ValidationError):
        Outlook.model_validate(bad)


def test_duplicate_ids_deduped():
    d = mutate(summary_fact_ids=["F2", "F2"])
    assert Outlook.model_validate(d).summary_fact_ids == ["F2"]


def test_json_schema_is_strict():
    s = json_schema()
    assert s["additionalProperties"] is False
    assert set(s["required"]) >= {"outlook", "confidence", "drivers", "summary", "summary_fact_ids"}
