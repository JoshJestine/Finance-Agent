from datetime import datetime, timedelta, timezone

from agent import gate

NOW = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)


def snap(spx=0.1, vix=17.2, tnx=4.98, headlines=(), state="open", events=()):
    return {
        "session": {"state": state},
        "groups": {
            "index": [{"key": "spx", "change_pct": spx}, {"key": "ndx", "change_pct": 0.2}],
            "volatility": [{"key": "vix", "price": vix}],
            "rates": [{"key": "us10y", "price": tnx}],
        },
        "headlines": [{"id": h, "market_moving": True} for h in headlines],
        "calendar": list(events),
    }


def test_fingerprint_buckets(settings):
    fp = gate.fingerprint(snap(spx=0.30), settings)
    assert fp["spx"] == 1 and fp["vix"] == 17 and fp["us10y"] == 99


def test_small_moves_do_not_trigger(settings):
    a = gate.fingerprint(snap(spx=0.26, vix=17.1), settings)
    b = gate.fingerprint(snap(spx=0.40, vix=17.9), settings)
    assert gate.diff(a, b) == []


def test_bucket_cross_triggers(settings):
    a = gate.fingerprint(snap(spx=0.40), settings)
    b = gate.fingerprint(snap(spx=0.55), settings)
    assert any(c.startswith("spx") for c in gate.diff(a, b))


def test_new_headline_triggers_but_dropped_one_does_not(settings):
    a = gate.fingerprint(snap(headlines=["h1", "h2"]), settings)
    assert gate.diff(a, gate.fingerprint(snap(headlines=["h1"]), settings)) == []
    assert "new market-moving" in gate.diff(a, gate.fingerprint(snap(headlines=["h1", "h2", "h3"]), settings))[0]


def test_catalyst_release_triggers(settings):
    ev = {"name": "CPI", "importance": "high", "hours_until": 2, "released": False}
    a = gate.fingerprint(snap(events=[ev]), settings)
    b = gate.fingerprint(snap(events=[{**ev, "hours_until": -0.2, "released": True}]), settings)
    assert gate.diff(a, b)


def test_decide_flow(settings):
    fp = gate.fingerprint(snap(), settings)
    state = {}
    assert gate.decide(state, fp, "open", NOW, settings, has_outlook=False) == (True, "no current outlook")
    gate.register_success(state, fp, NOW)
    assert gate.decide(state, fp, "open", NOW + timedelta(minutes=15), settings, True) == (False, "no material change")
    call, reason = gate.decide(state, fp, "open", NOW + timedelta(minutes=121), settings, True)
    assert call and "older than 120" in reason
    # closed market tolerates an older outlook
    assert gate.decide(state, fp, "closed", NOW + timedelta(minutes=121), settings, True)[0] is False


def test_cooldown_backoff_doubles_and_caps(settings):
    state = {}
    mins = []
    for _ in range(8):
        gate.register_failure(state, "rate_limit", "You've hit your session limit", NOW, settings)
        mins.append(state["cooldown"]["minutes"])
    assert mins[:4] == [30, 60, 120, 240] and max(mins) == 720
    call, reason = gate.decide(state, {}, "open", NOW + timedelta(minutes=10), settings, True, force=True)
    assert call is False and "cooldown" in reason   # even --force respects usage limits
    assert gate.decide(state, {}, "open", NOW + timedelta(hours=13), settings, False)[0] is True


def test_invalid_output_does_not_cool_down(settings):
    state = {}
    gate.register_failure(state, "invalid", "bad json", NOW, settings)
    assert "until" not in state["cooldown"]


def test_success_clears_cooldown(settings):
    state = {}
    gate.register_failure(state, "auth", "401", NOW, settings)
    gate.register_success(state, {}, NOW)
    assert state["cooldown"] == {}
