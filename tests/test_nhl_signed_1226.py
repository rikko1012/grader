"""NHL plus/minus can cross zero. Shooting and scoring counts cannot."""
import json

import pytest

import grade_every as grade
from tests.test_grade_every_1223 import NOW, body, hist, row


def inputs(i, app, *, line=.5, projection=-.37):
    return row(i, sport="nhl", app=app, line=line, stat="plus_minus", history=hist(6, 14, -.3),
               point_estimate={"model": "history-p1", "projection": projection, "n": 20})


@pytest.mark.parametrize("line", [-1.5, -.5, 0., .5, 1.5])
def test_shift_across_even_never_turns_a_signed_result_into_a_nonnegative_count(line):
    args = ("nhl", "plus_minus", "Plus/Minus")
    assert not grade._counts(line, *args)
    assert grade._over(line, line, *args) == pytest.approx(.5)
    for mu in (-.7, .0, .7):
        p = grade._over(mu, line, *args)
        assert 0 < p < 1
        assert grade._over(-mu, -line, *args) == pytest.approx(1 - p)
        assert grade._centre(p, line, *args) == pytest.approx(mu, abs=1e-6)


def test_signed_history_and_chances_are_consistent_on_both_apps(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "1")
    pp, ud = inputs(1, "prizepicks"), inputs(2, "underdog")
    result = grade.build("nhl", body(ud, pp, sport="nhl"), now=NOW)[0]
    a, b = json.loads(result)["records"]
    assert a["scout"]["projection"] == b["scout"]["projection"] == -.37
    assert a["scout"]["p_over"] == b["scout"]["p_over"] < .5
    assert a["scout"]["ap"] == b["scout"]["ap"] == "form"
    assert a["scout"]["ga"] and b["scout"]["ga"]
    assert pp["point_estimate"]["projection"] == -.37


def test_moving_a_price_to_a_negative_half_point_is_finite_and_ordered():
    rec = inputs(3, "prizepicks")
    rec["market_chance"] = {"p_over": .28, "p_under": .72, "sources": 2}
    read = grade.Read("nhl", "plus_minus")
    read.add(rec, NOW)
    assert read.centre() < 0
    at_negative = grade._sig(read.price(-.5)[0])
    assert .5 < at_negative < .9
    assert grade.shown(grade.Read("nhl", "plus_minus"), "books", .5, .28, "nhl", "plus_minus", "") < 0


def test_count_models_are_unchanged():
    assert grade._counts(.5, "nhl", "goals", "")
    assert grade._counts(.5, "nhl", "assists", "")
    assert grade.spread("nhl", "assists", .5) == .8
    assert grade._over(0., .5, "nhl", "goals", "") < .02
    assert grade.typical(.4, .5, "nhl", "points", "") < .4
