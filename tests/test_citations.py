import copy

from agent import citations
from agent.schema import Outlook
from agent.snapshot import FactRegistry
from tests.test_schema import VALID


def registry():
    reg = FactRegistry()
    for _ in range(40):
        reg.add("F", label="filler", value="0", raw=0.0, source="yahoo", url="u", as_of=None)
    reg.facts[1].label, reg.facts[1].value, reg.facts[1].raw = "S&P 500 change vs prior close", "+1.46%", 1.46
    reg.facts[28].label, reg.facts[28].value, reg.facts[28].raw = "VIX last", "17.52", 17.52
    reg.facts[29].label, reg.facts[29].value, reg.facts[29].raw = "VIX change", "-14.03%", -14.03
    reg.facts[5].label, reg.facts[5].value, reg.facts[5].raw = "S&P 500 vs 200-day", "-1.06%", -1.06
    reg.facts[32].label, reg.facts[32].value, reg.facts[32].raw = "Sectors above 50d", "3 of 11", 3
    reg.add("E", label="PCE (Wed Dec 23 08:30 ET)", value="in 118h", raw=118, source="calendar", url="https://bea", as_of=None, kind="event")
    return reg


def test_valid_outlook_passes(settings):
    o = Outlook.model_validate(VALID)
    assert citations.validate(o, registry()) == []
    resolved = citations.resolve(o, registry(), settings)
    c = resolved["drivers"][0]["citations"][0]
    assert c["id"] == "F2" and c["value"] == "+1.46%" and c["source_name"].startswith("Yahoo")


def test_unknown_fact_id_rejected():
    d = copy.deepcopy(VALID)
    d["drivers"][0]["fact_ids"] = ["F99"]
    errs = citations.validate(Outlook.model_validate(d), registry())
    assert any("unknown fact ids" in e for e in errs)


def test_hallucinated_number_rejected():
    d = copy.deepcopy(VALID)
    d["drivers"][0]["claim"] = "The S&P 500 rose 3.2% versus the prior close."
    errs = citations.validate(Outlook.model_validate(d), registry())
    assert any("3.2%" in e for e in errs)


def test_number_from_uncited_fact_rejected():
    d = copy.deepcopy(VALID)
    d["drivers"][2]["claim"] = "The S&P 500 rose 1.46% but sits below its 200-day."  # cites only F6
    errs = citations.validate(Outlook.model_validate(d), registry())
    assert any("driver 3" in e for e in errs)


def test_repair_attaches_unique_exact_match():
    d = copy.deepcopy(VALID)
    d["summary"] = "Stocks rose 1.46% while the trend stays 1.06% below the 200-day average."
    d["summary_fact_ids"] = ["F2"]
    o, notes = citations.repair(Outlook.model_validate(d), registry())
    assert "F6" in o.summary_fact_ids and notes
    assert citations.validate(o, registry()) == []


def test_repair_leaves_ambiguous_numbers():
    reg = registry()
    reg.add("F", label="Other thing", value="-1.06%", raw=-1.06, source="yahoo", url="u", as_of=None)
    d = copy.deepcopy(VALID)
    d["summary"] = "Stocks rose 1.46% while the trend stays 1.06% below the 200-day average."
    d["summary_fact_ids"] = ["F2"]
    o, notes = citations.repair(Outlook.model_validate(d), reg)
    assert not notes and citations.validate(o, reg)


def test_repair_never_invents_for_unknown_numbers():
    d = copy.deepcopy(VALID)
    d["drivers"][0]["claim"] = "The S&P 500 rose 3.33% versus the prior close."
    o, notes = citations.repair(Outlook.model_validate(d), registry())
    assert not notes and citations.validate(o, registry())


def test_summary_needs_market_fact():
    d = copy.deepcopy(VALID)
    d["summary_fact_ids"] = ["E1"]
    errs = citations.validate(Outlook.model_validate(d), registry())
    assert any("summary must cite" in e for e in errs)


def test_public_display_flag_hides_values(settings):
    s = settings.model_copy(deep=True)
    s.sources["yahoo"].public_display = False
    resolved = citations.resolve(Outlook.model_validate(VALID), registry(), s)
    assert resolved["drivers"][0]["citations"][0]["value"] == "hidden (licence)"
