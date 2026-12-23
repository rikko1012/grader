"""ba-1 (SPORTS_BOOK_AGREES_1222): an NBA assists / rebounds / threes side on Underdog that the books price at least as high keeps
its letter, stake and slip leg. Every other quote, and the flag off, is n4s-1 byte for byte."""
import itertools

import pytest

from sports import board_view as bv, service

L10 = (6, 4, 0, 10)
AGREE = {"po": .62, "pu": .38, "n": 3}              # books 62% Over, we say 58%
BELOW = {"po": .52, "pu": .48, "n": 3}


def quote(stat="threes", platform="underdog", mkc=AGREE, league="nba", po=.58, pp=0.):
    return bv.quote_x(league, stat, po, 1 - po - pp, 2.4, 1.5 if not pp else 2., mkc, L10, None, platform=platform, model_pp=pp)[0]


def test_the_service_turns_it_on_and_render_zero_wins():
    env = {}
    service.apply_default_flags(env)
    assert env[bv.BA_FLAG] == "1"
    env = {bv.BA_FLAG: "0"}
    service.apply_default_flags(env)
    assert env[bv.BA_FLAG] == "0"


def test_an_agreed_side_keeps_its_letter(monkeypatch):
    monkeypatch.setenv(bv.BA_FLAG, "0")
    old = quote()
    assert old["gr"] == "Lean" and old["pe"] is False and "ba" not in old
    monkeypatch.setenv(bv.BA_FLAG, "1")
    new = quote()
    assert new["gr"] == bv.research_grade(.58, "nba", "threes") == "B" and new["ba"] == "ba-1" and "pe" not in new
    assert new["ln"] == old["ln"] == "over" and new["pl"] == old["pl"] and new["e"] == old["e"]      # side, chance, edge as they were
    assert new["s"] == pytest.approx(old["s"] + bv.N4_SORT_PENALTY)


def test_everything_else_is_unchanged(monkeypatch):
    cases = [dict(stat=s, platform=p, mkc=m, league=lg) for s, p, m, lg in itertools.product(
        ("points", "assists", "rebounds", "threes"), ("underdog", "prizepicks", "fanduel"), (AGREE, BELOW, None), ("nba", "nfl"))]
    got = {}
    for v in ("0", "1"):
        monkeypatch.setenv(bv.BA_FLAG, v)
        got[v] = [quote(**c) for c in cases]
    for c, a, b in zip(cases, got["0"], got["1"]):
        moved = c["league"] == "nba" and c["platform"] == "underdog" and c["stat"] != "points" and c["mkc"] is AGREE
        assert (a != b) == moved, c


def test_marks_stop_calling_it_a_lean(monkeypatch):
    """grade_rules.letter_for (tracked picks, slip pool) reads the board's marks: marked Lean under n4s-1, its letter under ba-1."""
    from sports import grade_rules
    for v, want in (("0", "Lean"), ("1", "B")):
        monkeypatch.setenv(bv.BA_FLAG, v)
        x = quote()
        monkeypatch.setattr(grade_rules, "marks", lambda lg, x=x: {"r": {k: x[k] for k in ("gr", "ln", "pe") if k in x}})
        assert grade_rules.letter_for("nba", "r", "over", "B") == want
