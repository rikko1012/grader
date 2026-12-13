"""Binding exposure across current surfaces while preserving immutable receipts."""

import copy
from datetime import datetime, timezone

import pytest

import potd
import slip_quality as sq
import units_all as ua
from tests import test_potd as picks
from tests import test_slip_quality as legs
from tests.test_dfs_platforms_1209 import rec, _derive


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)


@pytest.mark.parametrize("flag", [None, "", "0", "flase", "no", "false"])
def test_no_silent_floor(monkeypatch, flag):
    if flag is not None:
        monkeypatch.setenv("SCOUT_UNITS_ALL", flag)
    assert not ua.enabled()
    for s in ({"grade": "A", "units": 0.0}, {"grade": "Lean", "units": 0.0, "letter_held": True}):
        assert ua.dota_apply(dict(s))["units"] == 0
        assert ua.cs2_rows([dict(s, side="under")])[0]["units"] == 0


@pytest.mark.parametrize("sport", "cs2 lol nba nfl tennis soccer dota".split())
def test_no_potd_from_floor_on_any_platform(sport):
    row = picks.rec(sport=sport, units_model=0, units=1.5)
    row["slip_ok"] = True
    before = copy.deepcopy(row)
    assert potd.exclusion(sport, row, datetime.now(timezone.utc), picks.day_of(row)) == "stake"
    assert row == before


@pytest.mark.parametrize("bad", [0, -2, False, True, float("nan"), float("inf"), "1", None])
def test_approval_requires_finite_amount(bad):
    assert not potd.staked("cs2", dict(units_model=bad, units=0.5))
    assert not potd.staked("cs2", dict(units_model=0.5, units=bad))
    assert not potd.staked("cs2", dict(units=0.5, no_stake=True))


def test_same_match_ceiling_seventh_pick_stays_out():
    r = legs.rec("a", "e1", 0.62, units=0, stake_reason="same-match exposure cap (7 bets on this team)")
    r["scout"].update(units_model=0, units=0.5)
    assert sq.exclusion(r, legs.NOW, None, research_ok=True) == "stake"


def test_different_platform_different_allocation():
    base = rec()
    before = copy.deepcopy(base)
    chance = dict(
        side="over", p_side=0.664, p_over=0.664, p_under=0.336, p_push=0, basis="saved distribution"
    )
    for x in (
        _derive(base, 38.5),
        _derive(base, 36.5, read=lambda b, ln: (chance, None), board_row={"ua_cap": 1}),
    ):
        sc = x["scout"]
        assert sc["grade"] == "B+"
        assert sc["units"] == 0 and not ua.staked(sc)
    assert base == before


def test_old_display_floor_cannot_return_via_cached_board_or_ladder():
    d = dict(units=0.5, units_model=0, grade="A", side="over", line=19.5)
    before = copy.deepcopy(d)
    assert ua.cs2_rows([dict(d)])[0]["units"] == 0
    card = ua.cs2_card({"grade": {"line": 19.5}, "verdict": d, "ladder": [d]})
    assert card["verdict"]["units"] == 0 and card["ladder"][0]["units"] == 0
    assert d == before


def test_do_not_raise_either_cap():
    rows = [
        dict(units=u, units_model=m, side="under")
        for u, m in [(1.0, 0.5), (0.5, 1.0), (0.0, 1.0), (0.5, None)]
    ]
    assert [r["units"] for r in ua.cs2_rows(rows)] == [0.5, 0.5, 0, 0]


def test_rollback_is_explicit_and_cache_keys_distinct(monkeypatch):
    before = ua.key()
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    assert before != ua.key()
    assert ua.cs2_rows([dict(side="over", units=0.0)])[0]["units"] == 0.5
    monkeypatch.delenv("SCOUT_UNITS_ALL")
    assert ua.key() == before


@pytest.mark.parametrize("invalid", [None, False, True, float("nan"), "1", 0, float("inf")])
def test_one_sided_missing_payout_stays_unknown(invalid):
    import offer_sides

    r = rec()
    r["offer"]["over"]["payout"] = invalid
    assert offer_sides._break_even(r, "over")[0] is None


def test_research_draft_stays_available_with_no_recommended_units(monkeypatch):
    import workspace_api as api

    monkeypatch.setattr(api.rules, "ev_status", lambda *args: dict(available=True, ev=0.22, hit_chance=0.32))
    s = dict(
        platform="prizepicks",
        entry_type="power",
        why="two",
        same_match=False,
        payout={"multiple": 3},
        legs=[],
        all_hit=0.32,
    )
    for i in (1, 2):
        r = legs.rec("x" + str(i), "e" + str(i), 0.61, sport="nba", grade="B", units=0)
        item = sq.make_leg(r, None)
        item["rank"] = i
        s["legs"].append(item)
    original = copy.deepcopy(s)
    result = api._wire_slip(s, None, datetime.now(timezone.utc))
    assert result["decision"] == {
        "kind": "research",
        "units_final": 0,
        "eligible": False,
        "reason": "no_model_allocation",
    }
    assert len(result["legs"]) == 2 and "ev" not in result and s == original
