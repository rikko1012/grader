"""A priced forecast can arrive before that player's match log on a restart."""
import json
from copy import deepcopy

import pytest

import gen_sports
import grade_every as g
import slip_quality as sq
from tests.test_display_stake_history_1226 import on, shown, EMPTY  # noqa: F401
from tests.test_dota_member_allocation_1226 import native


@pytest.mark.parametrize("flag", ["0", "1"])
@pytest.mark.parametrize("tally", [None, {}, {"n": 0}, {"n": True, "over": 1, "under": 0},
                                    {"n": 1, "over": True, "under": 0},
                                    {"n": 2, "over": 3, "under": -1},
                                    {"n": 0, "over": 0, "under": 0, "push": 0},
                                    {"n": 5, "over": 4, "under": 0},
                                    {"n": 11, "over": 7, "under": 4}])
def test_cold_approval_cannot_outlive_dota_history(monkeypatch, flag, tally):
    monkeypatch.setenv("SCOUT_UNITS_ALL", flag)
    r = native(units=.5, units_model=.5, featured=True, stake_basis="board", stake_until=1_800_000_000)
    r.update(history=dict(EMPTY, l10=tally), parity={"sizes_pct": [1], "price": 2})
    original = deepcopy(r)
    displayed = shown(r)
    card = g.card_body("dota", r["offer"]["platform"], r["offer"]["offer_id"],
                       json.dumps({"record": r}).encode())
    for row in (displayed, json.loads(card)["record"], g.view(r), g.view(displayed), g.for_slips("dota", [r])[0]):
        s = row["scout"]
        assert s["units"] == s["units_model"] == 0
        assert not s.get("featured") and not s.get("stake_basis") and not s.get("stake_until")
        assert s["no_stake"] == "missing_history" and not row["slip_ok"]
        assert row["research_only"] and row["parity"] == {"price": 2}
        assert (s["grade"], s["p_side"], s["projection"]) == ("B", .62, 12.3)
        assert not gen_sports.letter_ok(row)
    assert sq.source_exclusion(r) and not gen_sports.letter_ok(r)
    assert r == original


@pytest.mark.parametrize("projection", [None, True, "12.3", float("nan"), float("inf")])
def test_partial_valid_log_allows_the_original_forecast_and_no_other(projection):
    r = native(units=.5, units_model=.5)
    r["history"] = dict(r["history"], l10={"n": 7, "over": 4, "under": 2, "push": 1})
    assert shown(r)["scout"]["units"] > 0
    bad = deepcopy(r)
    bad["scout"]["projection"] = projection
    assert g.view(bad)["scout"]["units"] == 0
    assert sq.source_exclusion(bad)


def test_compact_window_omission_is_not_an_explicit_empty_sample():
    r = native(units=.5, units_model=.5)
    assert "l10" not in r["history"]
    assert shown(r)["scout"]["units"] > 0 and not sq.stake_denied(r)
    r.pop("history")
    assert g.view(r)["scout"]["units"] > 0 and not sq.stake_denied(r)


@pytest.mark.parametrize("fields,reason", [
    (dict(ga="ga-1"), "No stake on this grade."),
    (dict(offer_fact={"actionable": True, "stake": "Payout not covered."}), "Payout not covered."),
])
def test_stronger_native_veto_keeps_its_reason_despite_a_stale_approval(fields, reason):
    r = native(units=.5, units_model=.5, **fields)
    r["history"] = EMPTY
    for result in (g.view(r), shown(r), g.for_slips("dota", [r])[0]):
        sc = result["scout"]
        assert not sc["units"] and not sc["units_model"] and not result["slip_ok"]
        assert result["research_only"] and sc["stake_reason"] == reason
