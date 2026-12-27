"""Member-facing price/history cannot reinstate an absent Dota stake."""
from copy import deepcopy

import pytest

import every_track
import gen_sports
import grade_every as g
import offer_sides
from tests.test_display_stake_history_1226 import on, shown  # noqa: F401
from tests.test_grade_every_1223 import hist, row
from tests.test_member_watch_1226 import sample, summary, NOW


def native(**fields):
    sc = dict(units=0., forecast_at="2026-12-25T14:22:00Z", read_rev="dated-kills",
              model_version="verified-1", projection=12.3, side="over", grade="B",
              hold=None, p_side=.62, p_over=.62, p_under=.38, validation={"kind": "live"})
    sc.update(fields)
    return row(sport="dota", app="prizepicks", stat="kills", period="maps12",
               research_only=False, slip_ok=True, scout=sc, history=hist(14, 6, 12.3))


@pytest.mark.parametrize("values", [
    {}, {"units":None, "units_model":0.0, "ga":"ga-1"}, {"units":1.0, "units_model":0.0},
    {"units":None, "units_model":0.0}, {"units":0.0, "units_model":None}, {"units":None},
])
def test_worker_zero_survives_member_repricing_even_with_history(values):
    rec = native(**values)
    before = deepcopy(rec)
    out = shown(rec)
    sc = out["scout"]
    assert sc["units"] == sc["units_model"] == 0
    assert sc["no_stake"] == "model_zero" and "0U" in sc["stake_reason"]
    assert out["research_only"] is True and out["slip_ok"] is False and not gen_sports.letter_ok(out)
    assert (sc["p_side"],sc["projection"],sc["grade"]) == (.62, 12.3, "B")
    assert g.view(out)["scout"]["units"] == 0
    assert every_track.mark_of(sc)["no_stake"] == "model_zero"
    assert before == rec


def test_native_stake_and_history_only_receipt_keep_different_rights():
    positive = shown(native(units=1.))
    assert positive["scout"]["units"] > 0 and not positive["scout"].get("no_stake")
    rec = row(sport="dota", app="underdog", stat="fantasy_points", period="maps12",
              scout={"read_rev":"history-only"}, research_only=True, slip_ok=False, history=hist(14,6,12.3))
    out = shown(rec)
    assert out["scout"]["units"] == 0 and out["scout"]["no_stake"] == "unmatched_forecast"
    assert not gen_sports.letter_ok(out) and not out["slip_ok"]
    assert out["history"] == rec["history"]


@pytest.mark.parametrize("sport", ["dota", "cfb", "cs2", "soccer", "nba", "nfl", "nhl", "valorant"])
@pytest.mark.parametrize("with_field", [False, True])
@pytest.mark.parametrize("letter", ["D", None])
def test_opposite_side_withdrawn_board_and_card(monkeypatch, sport, with_field, letter):
    monkeypatch.setenv("SCOUT_ONE_SIDED_LETTER", "1" if letter else "0")
    rec = native(units=.5, p_over=.266, p_under=.734, p_side=.266, grade="Lean", projection=5.84)
    rec.update(sport=sport)
    rec["offer"].update(platform="underdog", line=7.5,
                        over=dict(offered=True, payout=1., price=None), under=dict(offered=False, payout=None, price=None))
    if with_field:
        rec["scout"]["units_model"] = .5
    offer_sides.apply(rec)
    assert rec["scout"]["offer_fact"]["actionable"] is False
    assert rec["scout"]["units"] is None
    before = deepcopy(rec)
    item = shown(rec)
    alone = g.view(rec)
    for out in (item, alone, g.view(item)):
        assert out["slip_ok"] is False and out["research_only"] is True
        sc = out["scout"]
        assert sc["units"] == sc["units_model"] == 0 and sc["no_stake"] == "model_zero"
        # The only offered side is the opposite of the model. Its letter (os-l1)
        # is read from its own chance, no substitute stake. Preserve both raw facts.
        # (os-l1: the raw row by itself has none, its prop's standard line is not known there.)
        assert sc["side"] == "over" and sc["grade"] == (None if out is alone else letter) and sc["p_side"] == .266 and sc["projection"] == 5.84
        assert sc["offer_fact"]["model_side"] == "under" and sc["offer_fact"]["actionable"] is False
        assert sc.get("featured") is None
        assert not gen_sports.letter_ok(out) and "0U" in sc["stake_reason"]
    assert rec == before


@pytest.mark.parametrize("dated", [False, True])
def test_monitor_evidence_on_same_price_with_an_unearned_stake(dated):
    rec = sample()
    rec.update(sport="dota", slip_ok=False, research_only=True)
    rec["scout"].update(units=.5, units_model=0., read_rev="proof" if dated else "history-only")
    if dated:
        rec["scout"].update(model_version="verified-1", forecast_at=NOW-50)
    def counts():
        return summary(rec, sport="dota")["counts"]
    assert counts().get("unsupported_stakes") == 1
    rec["scout"]["units"] = 0.
    assert not counts().get("unsupported_stakes")
