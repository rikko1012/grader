"""Period projection provenance must not claim a measured split sample."""
import pytest

import grade_every as g
from tests.test_grade_every_1223 import NOW, body, hist, on, read, row  # noqa: F401


@pytest.mark.parametrize("sport,stat,period,line", [
    ("nfl", "pass_yds", "first_half", 98.5),
    ("nfl", "pass_yds", "q1", 35.5),
    ("nba", "points", "first_half", 10.5),
    ("nba", "points", "q1", 4.5),
])
def test_scaled_period_uses_full_game_explanation(sport, stat, period, line):
    average = 203.0 if sport == "nfl" else 24.0
    full = row(1, sport=sport, stat=stat, app="prizepicks", history=hist(10, 10, average))
    split = row(2, sport=sport, stat=stat, app="prizepicks", period=period, line=line)
    out = read(g.build(sport, body(full, split), now=NOW)[0])
    sc = out["o2"]["scout"]
    assert sc["ap"] == "form" and sc["projection"] is not None
    assert "scaled from the full-game estimate" in sc["validation"]["detail"]
    assert "last 20" not in sc["validation"]["detail"] and not out["o2"]["history"]


def test_scaling_to_the_exact_line_does_not_claim_twenty_period_results():
    full = row(1, sport="nfl", stat="pass_yds", app="prizepicks", history=hist(10, 10, 200))
    split = row(2, sport="nfl", stat="pass_yds", app="prizepicks", period="first_half", line=98.)
    sc = read(g.build("nfl", body(full, split), now=NOW)[0])["o2"]["scout"]
    assert sc["ap"] == "usual" and "full-game" in sc["validation"]["detail"]
    assert "last 20" not in sc["validation"]["detail"]


def test_direct_period_form_is_identical_with_or_without_full_games():
    full = row(1, sport="nfl", stat="pass_yds", app="prizepicks", history=hist(10, 10, 200))
    split = row(2, sport="nfl", stat="pass_yds", app="prizepicks", period="first_half", line=98.5,
                history=hist(5, 2, 125.0))
    with_full = read(g.build("nfl", body(full, split), now=NOW)[0])["o2"]
    assert with_full == read(g.build("nfl", body(split), now=NOW)[0])["o2"]
    assert "last 7 games" in with_full["scout"]["validation"]["detail"]


def test_fantasy_never_uses_a_full_game_as_a_split():
    full = row(1, sport="nfl", stat="pp_fantasy", app="prizepicks", history=hist(10, 10, 20))
    split = row(2, sport="nfl", stat="pp_fantasy", app="prizepicks", period="first_half", line=8.5)
    sc = read(g.build("nfl", body(full, split), now=NOW)[0])["o2"]["scout"]
    assert sc.get("projection") is None
    assert "full-game" not in sc["validation"]["detail"]
