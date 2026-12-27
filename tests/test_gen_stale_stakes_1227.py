"""Auto-build must verify the stake again, even on a copy marked eligible earlier."""
from copy import deepcopy

import pytest

import gen_sports as gen
import grade_every
import slip_quality as sq
from tests.test_audit1128_autobuild import NOW, rec


HOLDS = [dict(no_stake=code) for code in
         ("cs2_history", "missing_history", "pair_research", "unmatched_forecast", "model_zero", "no_edge", "push_basis")]
HOLDS.append(dict(no_stake="entry_price", sizing={"reason": "entry_price"}))


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "1")
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", "1")
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "1")
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    monkeypatch.setenv("SLIP_DROP_C", "1")


def candidate(sport="nfl", grade="B", **scout):
    row = rec(sport, grade=grade, now=NOW)
    row.update(slip_ok=True, pick_ok=True, result_ok=True)
    row["scout"].update(dict({"units": .5, "units_model": 0.}, **scout))
    return row


def rejected(row):
    for relaxed in (False, True):
        assert sq.exclusion(row, NOW, research_ok=True, relaxed=relaxed) == "no_stake"
    reserve = []
    assert sq.pool([row], now=NOW, research_ok=True, reserve=reserve) == ([], {"no_stake": 1})
    assert not reserve


@pytest.mark.parametrize("fields", HOLDS)
@pytest.mark.parametrize("switch", ["0", "1"])
def test_a_stale_positive_cannot_erase_a_veto(fields, switch, monkeypatch):
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", switch)
    raw = candidate(**fields)
    before = deepcopy(raw)
    assert not gen.letter_ok(raw)
    rejected(dict(raw, gen_board=True))
    rejected(candidate("lol", **fields))
    rejected(candidate("nhl", "C", **fields))
    monkeypatch.setattr(grade_every, "mark", lambda sport: 1)
    monkeypatch.setattr(grade_every, "member_row", lambda *_: pytest.fail("raw veto must run before board substitution"))
    assert gen.board_row("nfl", None, raw)[0] is None
    assert gen.row_of("nhl", {"rec": candidate("nhl", **fields)})["scout"]["no_stake"] == fields["no_stake"]
    replaced, = gen.with_board("nfl", [candidate()], [(None, raw)], {}, NOW)
    rejected(replaced)
    # The opposite race: the prepared copy already saw a hold absent from the raw record.
    kept, = gen.with_board("nfl", [raw], [(None, candidate())], {}, NOW)
    rejected(kept)
    assert raw == before


@pytest.mark.parametrize("units", [None, 0, -.5, True, ".5", float("nan"), float("inf")])
def test_board_approval_requires_current_finite_positive_units(units):
    stale = dict(candidate(units=units), gen_board=True)
    if units is None:
        del stale["scout"]["units"]
    rejected(stale)
    assert not gen.letter_ok(stale)


@pytest.mark.parametrize("reason", ["grade_only", None])
def test_a_separate_positive_board_stake_is_still_allowed(reason, monkeypatch):
    raw = candidate(units=0., no_stake=reason)
    shown = candidate(stake_basis="board", stake_until=NOW.timestamp()+60)
    monkeypatch.setattr(grade_every, "mark", lambda sport: 1)
    monkeypatch.setattr(grade_every, "member_row", lambda *args: shown)
    out, why = gen.board_row("nfl", {"fid": "forecast", "g": "B"}, raw)
    assert why is None and out["gen_board"] and gen.letter_ok(out)
    assert len(sq.pool([out], now=NOW, research_ok=True)[0]) == 1


def test_native_zero_letter_and_clean_reserve_still_work():
    native = candidate("nba", units=0., sizing={"reason": "research"})
    spare = candidate("nhl", "C")
    reserve = []
    legs, why = sq.pool([native, spare], now=NOW, research_ok=True, reserve=reserve)
    assert len(legs) == 1 and legs[0]["sport"] == "nba" and not legs[0]["model_staked"]
    assert why == {"grade": 1} and len(reserve) == 1 and reserve[0]["sport"] == "nhl"
