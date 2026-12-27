"""Discarding primary output must not change the grade of any comparison."""
import copy
import itertools

import pytest

import grade_every as ge
from tests.test_grade_every_1223 import on, body
from tests.test_one_chance_1224 import towns
from tests.test_standard_line_1223 import at, own, defaults


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("one,std,pays", list(itertools.product("01", repeat=3)))
@pytest.mark.parametrize("published", [False, True])
def test_only_requested_rows_are_emitted_with_identical_full_context(sport, one, std, pays, published, monkeypatch):
    for key, value in (("SCOUT_ONE_CHANCE", one), ("SCOUT_STD_LINE", std), ("SCOUT_LETTER_PAYS", pays)):
        monkeypatch.setenv(key, value)
    rows = towns() + [at(6, 4.5, kind="goblin"), at(7, 8.5, kind="demon"),
                      at(8, 3.5, stat="tackles", scout=own(.71, "A")),
                      at(9, 3.5, stat="fantasy", scout=own(.59, "B")),
                      at(10, 3.5, period="first_half", scout=own(.76, "A")),
                      at(11, 3.5, "sleeper", "alternate", own(.67, "A", units=0), over=.8, under=1.3),
                      at(12, 3.5, "dabble", "standard", own(.55, "C")),
                      at(13, 3.5, "sleeper", "standard", own(.55, "C"), stat="fantasy")]
    for r in rows:
        r["sport"] = sport
    if published:
        ge.board_body(sport, body(*rows[:-3], sport=sport))
    before = copy.deepcopy(rows)
    whole = ge.for_slips(sport, rows)
    for size in (0, 1, 3, 6, len(rows)):
        assert ge.for_slips(sport, rows, comparison_tail=size) == (whole[-size:] if size else [])
    assert rows == before


@pytest.mark.parametrize("conflict", [False, True])
def test_binding_from_another_stat_can_veto_a_false_alias(conflict):
    rows = [at(1, 3.5, "prizepicks", scout=own(.72, "A")), at(2, 3.5, "prizepicks", stat="assists", scout=own(.63, "B")),
            at(3, 3.5, "sleeper", scout=own(.54, "C"))]
    for i, row in enumerate(rows):
        row["player"].update(key=str(i), name="Jordan Smith Jr." if i==2 else "Jordan Smith")
    rows[0]["player"]["id"] = "nba:player:espn:1"
    rows[1]["player"]["id"] = "nba:player:espn:2" if conflict else "nba:player:espn:1"
    expected = ge.for_slips("nba", rows)[-1:]
    assert ge.for_slips("nba", rows, comparison_tail=1) == expected


def test_extra_prices_size_only_once_and_never_size_primary_again(monkeypatch):
    rows = towns()
    real, called = ge.offer_sizing.apply, []
    def size(r, *a, **kw):
        called.append(r["offer"]["offer_id"])
        return real(r, *a, **kw)
    monkeypatch.setattr(ge.offer_sizing, "apply", size)
    assert len(ge.for_slips("nba", rows, comparison_tail=2)) == 2
    assert called == ["o4", "o5"]


def test_reference_only_estimates_and_disabled_overlay(monkeypatch):
    rows = towns()
    rows[-1]["sleeper_listing_only"] = True
    for state in ("1", "0"):
        monkeypatch.setenv("SCOUT_GRADE_EVERY", state)
        for sport in ("nba", "nfl", "cs2", "soccer"):
            assert ge.for_slips(sport, rows, comparison_tail=1) == ge.for_slips(sport, rows)[-1:]
