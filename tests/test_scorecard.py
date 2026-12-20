import pytest

from agent import scorecard


def snap(**over):
    s = {
        "generated_at": "2026-12-18T15:00:00Z", "session": {"state": "open"},
        "indicators": {"spx": {"vs_ma200": 5.0, "vs_ma50": 3.0, "ret_1m": 4.0, "rsi14": 60.0}},
        "breadth": {"sectors_total": 11, "sectors_up": 11, "sectors_above_50dma": 11, "rsp_minus_spy_1m": 2.0},
        "vix_percentile_1y": 0.0,
        "groups": {
            "volatility": [{"key": "vix", "change_pct": -10.0}],
            "futures": [{"key": "es", "change_pct": 1.0}],
            "rates": [{"key": "us10y", "change_bp": -10.0}],
            "fx": [{"key": "dxy", "change_pct": -0.75}],
        },
    }
    s.update(over)
    return s


def test_all_bullish_inputs_max_out(settings):
    c = scorecard.compute(snap(), settings)
    # RSI 60 scores +0.25 (momentum, not stretched); everything else is at +1.
    assert 90 < c["composite"] <= 100
    assert c["direction"] == "bullish" and c["label"] == "Bullish"
    assert c["agreement"] == 1.0
    assert c["coverage"] == {"groups": 6, "groups_total": 6, "factors": 12}


def test_contributions_add_up_to_composite(settings):
    c = scorecard.compute(snap(), settings)
    by_group = sum(g["contribution"] for g in c["groups"])
    by_factor = sum(f["contribution"] for g in c["groups"] for f in g["factors"])
    assert by_group == pytest.approx(c["composite"], abs=0.3)
    assert by_factor == pytest.approx(c["composite"], abs=0.6)


def test_missing_groups_are_reweighted_not_guessed(settings):
    c = scorecard.compute(snap(groups={}, vix_percentile_1y=None), settings)
    assert c["coverage"]["groups"] == 3                  # trend, momentum, breadth only
    assert {g["key"] for g in c["groups"] if g["score"] is None} == {"volatility", "futures", "macro"}
    assert sum(g["effective_weight"] for g in c["groups"]) == pytest.approx(1.0, abs=0.01)


@pytest.mark.parametrize("rsi,expected", [(50, 0.0), (70, 0.5), (75, 0.0), (85, -1.0), (30, -0.5), (25, 0.0), (15, 1.0)])
def test_rsi_rule(rsi, expected):
    assert scorecard._rsi_score(rsi) == pytest.approx(expected)


def test_labels_and_disagreement(settings):
    assert scorecard.label_for(10, settings) == ("neutral", "Neutral")
    assert scorecard.label_for(20, settings) == ("bullish", "Leans bullish")
    assert scorecard.label_for(-45, settings) == ("bearish", "Bearish")
    card = {"composite": -30.0, "label": "Leans bearish"}
    assert "bullish" in scorecard.disagreement("bullish", card, settings)
    assert scorecard.disagreement("bearish", card, settings) is None
    assert scorecard.disagreement("bullish", {"composite": 5.0, "label": "Neutral"}, settings) is None


def test_scorecard_facts_are_citable(settings):
    from agent.snapshot import FactRegistry
    reg = FactRegistry()
    ids = scorecard.add_facts(scorecard.compute(snap(), settings), reg)
    assert ids["composite"] == "F1" and len(ids) == 7
    assert reg.facts[0].source == "indicators"
