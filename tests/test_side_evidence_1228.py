"""Real positions need evidence on the line. Population-only rows stay inspectable."""
import copy
import json

import pytest

import grade_every as g
from tests.test_grade_every_1223 import NOW, body, hist, on, read, row  # noqa: F401


@pytest.mark.parametrize("units", ["0", "1"])
@pytest.mark.parametrize("sport", ["tennis", "nfl", "nba", "cfb", "soccer", "dota"])
def test_neither_population_direction_creates_a_grade_on_any_surface(monkeypatch, units, sport):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    r = row(sport=sport, app="prizepicks", history={"l5": None, "l10": None, "l20": None},
            parity={"sizes_pct": [0.5]}, manual_track=True)
    source = copy.deepcopy(r)
    board = read(g.board_body(sport, body(r)))["o1"]
    card = json.loads(g.card_body(sport, "prizepicks", "o1", json.dumps({"record": r}).encode()))
    for out in (board, card["record"], g.member_row(sport, r), g.view(board), g.for_slips(sport, [board])[0]):
        s = out["scout"]
        assert all(s[k] is None for k in ("side", "p_side", "p_over", "p_under", "p_push", "grade"))
        assert s["units"] == s["units_model"] == 0 and s["hold"]["code"] == "no_side"
        assert out["research_only"] and not out["slip_ok"] and not out.get("parity")
        assert out["offer"] == r["offer"] and out["manual_track"]
    assert r == source


def test_zero_model_games_never_reuse_an_unrelated_log_as_form():
    # A population estimate can be beside an eight-game, zero-weight card log.
    r = row(sport="soccer", app="prizepicks", stat="fantasy_goalie", line=9.5,
            scout={"chance_withheld": True, "projection": 9.3569, "range80": [2.23, 16.49],
                   "hold": {"short": "Model used 0 past games", "reason": "No player games."}},
            history=hist(6, 2, 11.125))
    out = g.view(r)
    assert out["history"] == r["history"]
    for result in (out, g.view(out)):
        s = result["scout"]
        assert s.get("p_side") is s.get("projection") is s.get("range80") is None
        assert s["side"] is s["grade"] is None and s["units"] == 0


def test_a_tied_projection_is_not_a_pick_and_stays_tied_when_revisited():
    r = row(sport="nba", stat="blocks", line=1.5, history=hist(10, 10, 1.5/g.typical(1., 1.5, "nba", "blocks", "")))
    out = g.view(r)
    for item in (out, g.view(out)):
        s = item["scout"]
        assert s["projection"] == 1.5
        assert s["side"] is s["grade"] is s["p_side"] is None and s["units"] == 0


def test_legacy_tied_projection_cannot_be_regraded_from_its_own_pick_or_a_modifier():
    old = dict(side="under", grade="Lean", p_side=.507499, p_under=.507499, p_over=.492501,
               ga=g.MARK, ap="usual", units=.5, projection=1.5, hold=None)
    r = row(sport="nba", stat="blocks", line=1.5, scout=old, over=1.05, under=.94)
    doc = dict(record=r, forecast=old,
               books=[dict(platform="underdog", row_id=k, side="under", p_side=.507499, grade="Lean", units=.5)
                      for k in ("o1", "other")])
    out = json.loads(g.card_body("nba", "underdog", "o1", json.dumps(doc).encode()))
    for s in (out["record"]["scout"], out["forecast"], out["books"][0]):
        assert s["side"] is s["grade"] is s["p_side"] is None and s["units"] == 0
    assert out["record"]["scout"]["projection"] == 1.5
    assert out["books"][1] == doc["books"][1]


def test_soccer_form_is_symmetric_without_a_sport_wide_under_offset():
    def result(projection):
        return g.view(row(sport="soccer", stat="fantasy_goalie", line=9.5, app="prizepicks",
                          history=hist(4, 4, projection)))["scout"]
    high, low = result(9.6), result(9.4)
    assert high["side"] == "over" and low["side"] == "under"
    assert high["p_side"] == low["p_side"] == round(g._sig(.5 * .1 / g.spread("soccer", "fantasy_goalie", 9.5)), 6)
    assert high["grade"] == low["grade"] == "Lean"


@pytest.mark.parametrize("side", ["over", "under"])
def test_cs2_conditional_live_side_is_not_divided_by_decisive_mass_twice(side):
    # Same basis and values as the captured live 0.512 pick with 0.0503 push.
    s = dict(side=side, p_side=.512, p_push=.0503, validation={"kind": "live"}, hold=None)
    s["p_" + side] = .512
    native = row(1, sport="cs2", stat="kills", line=28., app="prizepicks", scout=s)
    sibling = row(2, sport="cs2", stat="kills", line=28.)
    for pair in ((native, sibling), (sibling, native)):
        out = read(g.build("cs2", body(*pair), now=NOW)[0])
        assert [out[k]["scout"]["p_side"] for k in ("o1", "o2")] == [.512, .512]
        assert out["o2"]["scout"]["side"] == side
    raw = dict(s, chance_basis="incl_push")
    chosen = g._own(raw, "cs2")
    assert (chosen if side == "over" else 1-chosen) == pytest.approx(.512 / (1-.0503))


def test_unproven_period_limit_uses_the_same_form_ceiling_for_each_side():
    r = row(sport="soccer", app="prizepicks")
    expected = g.letter("soccer", g._sig(g.FORM_SLOPE["soccer"] * g.CLAMP), 1.)
    for side in ("over", "under"):
        assert g._no_better("A+", r, side, True) == expected
