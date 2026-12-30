"""Manual entry is not a sample. A payout is not proof the sport forecast exists."""
from copy import deepcopy

import pytest

import grade_every as ge
import member_coverage as coverage
from tests.test_member_watch_1226 import NOW, sample, summary
from tests.test_expansion_guard_1226 import fixture, member, adapters  # noqa: F401


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("blank", [None, dict(n=0, under=0, over=0, push=0)])
def test_offer_with_manual_entry_never_funds_empty_history(sport, blank, monkeypatch):
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    raw, _ = fixture(sport, .04, "underdog", one=True)
    raw.update(research_only=True, slip_ok=True)
    raw["history"] = dict(l5=blank, l10=blank, l20=blank, recent=[], avg=None)
    raw["scout"].update(units=None, units_model=None)
    other, _ = fixture(sport, .60)
    original = deepcopy(raw)
    for idx, row in enumerate(adapters(raw, other)):
        if not idx:
            continue
        s = row["scout"]
        # since 2e9ad4481 the held forecast keeps its letter back too, not only its stake
        assert s["ga"] and s["ap"] == "source_hold" and s["grade"] is None
        assert s["units"] == 0 and s["no_stake"]
        assert row["slip_ok"] is False and row["research_only"] is True
    assert original == raw


@pytest.mark.parametrize("sport", ["soccer", "nfl", "cs2", "nba", "dota", "tennis", "cfb"])
def test_confirmed_empty_sample_differs_from_compact_copy(sport, monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "1")
    native = sample(sport)
    native.update(slip_ok=True)
    derived = dict(native, research_only=True, slip_ok=False,
                   scout=dict(native["scout"], ga=ge.MARK, ap="books", units_model=0, units=.5))
    assert ge._supported_stake(derived, native) is derived
    missing = dict(derived, history={"l5": None, "l10": None, "l20": None, "avg": None, "recent": []})
    assert ge._supported_stake(missing, native)["scout"]["units"] == 0
    assert ge._supported_stake(dict(missing, history={}), native)["scout"]["units"] == .5
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "0")
    assert ge._supported_stake(missing, native) is missing


def test_fallback_payout_cannot_conceal_an_unchanged_athlete_losing_a_forecast():
    live = sample("nba")
    older = summary(live)
    mem = {}
    assert coverage.assess("nba", older, mem, NOW, 3600)[0] == "good"
    proxy = deepcopy(live)
    proxy["scout"].update(ap="payout", ga=ge.MARK)
    now = summary(proxy, at=NOW + 100)
    assert now["counts"]["payout_only"] == 1
    assert not now["counts"].get("eligible_projected")
    assert not now["counts"].get("projected")
    assert not now["counts"].get("estimated")
    level, text, _ = coverage.assess("nba", now, mem, NOW + 110, 3600)
    assert level != "good" and "Payout-based" in text and "projection" in text
    assert coverage.assess("nba", summary(proxy), {}, NOW, 3600)[0] == "look"
