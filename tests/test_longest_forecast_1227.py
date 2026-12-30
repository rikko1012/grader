"""sm-1l: longest rush from forecast carries and yards. Always 0U; the other longest plays keep today's number; each switch by itself."""
import pytest

import grade_every as g
from history_point import derived_forecast as df
from history_point import longest_forecast as lf
from tests.test_display_stake_history_1226 import on, shown  # noqa: F401
from tests.test_grade_every_1223 import hist, row

FLAG, PERIOD = "SPORTS_PROJ_LONGEST_1227", "SPORTS_PROJ_PERIOD_1227"


@pytest.fixture(autouse=True)
def any_chance(monkeypatch):
    """These tests read lines far from the number. The 60% limit of unproven numbers has its own tests (test_td_forecast_1227.py)."""
    import workspace_points
    monkeypatch.setattr(workspace_points, "UNPROVEN_LIMIT", 2.)


def line(stat="longest_rush", role="RB", at=12.5, **kw):
    r = row(sport="nfl", app="underdog", stat=stat, history=hist(10, 2, 12.), inventory_only=True, research_only=True, slip_ok=False, view_only=False,
            scout={"read_rev": "line-only", "hold": {"short": "Research", "reason": "No forecast"}}, **kw)
    r["market"]["period"] = "full_game"
    r["event"]["id"] = "nfl:espn:1"
    r["player"].update(id="nfl:player:espn:2", role=role)
    r["offer"]["line"] = at
    r["point_estimate"] = {"model": "history-p1", "projection": 12., "n": 10}
    return r


def full(r, yards=62., carries=14.):
    k = r["event"]["id"], r["player"]["id"]
    return {(*k, "rush_yds"): yards, (*k, "rush_att"): carries}


@pytest.mark.parametrize("key", sorted(lf.fitted()))
def test_one_spread(key):
    for mu in ((13., 3.4), (46., 11.), (125., 26.)):
        c = [lf.over(key, mu, k + .5) for k in range(100)]
        assert all(a >= b for a, b in zip(c, c[1:])) and .005 <= c[-1] <= c[0] <= .995
        mid = lf.typical(key, mu)
        assert 0 < mid < mu[0]
        assert all((mid > k + .5) == (p > .5) for k, p in enumerate(c) if abs(mid - k - .5) > 1e-6)
    assert lf.typical(key, (46., 14.)) > lf.typical(key, (46., 9.)) * .9 and lf.typical(key, (80., 18.)) > lf.typical(key, (40., 9.))


def test_only_a_longest_rush_with_both_forecasts(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv(PERIOD, "0")
    r = line()
    assert df.attach(r, full(r), None) == [62., 14.]
    for bad in (line("longest_reception"), line("longest_completion"), line(role="WR"), line(role=None)):
        assert df.attach(bad, full(bad), None) is None and "period_forecast" not in bad["scout"]
    for gone in ("rush_yds", "rush_att"):
        r = line()
        f = {k: v for k, v in full(r).items() if k[2] != gone}
        assert df.attach(r, f, None) is None
    assert df.needs("nfl", "rush_att") and not df.needs("nfl", "rec") and not df.needs("nba", "points")
    monkeypatch.setenv(FLAG, "0")
    r = line()
    assert df.attach(r, full(r), None) is None and not df.on() and not df.needs("nfl", "rush_att")


@pytest.mark.parametrize("guard", ["0", "1"])
@pytest.mark.parametrize("unsupported", ["0", "1"])
@pytest.mark.parametrize("at", [2.5, 12.5, 40.5])
def test_always_no_stake(monkeypatch, guard, unsupported, at):
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", guard)
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", unsupported)
    r = line(at=at)
    df.attach(r, full(r), None)
    for rec in (shown(r), g.view(r)):
        s = rec["scout"]
        assert s["units"] == s["units_model"] == 0 and s["stake_reason"] == "Longest play projection for research. Stake 0U."
        assert rec["slip_ok"] is False and s["projection"] == round(lf.typical("nfl|longest_rush|RB", (62., 14.)), 2)
        assert (s["projection"] > at) == (s["side"] == "over") and "carries and rushing yards forecast" in s["validation"]["detail"]


def test_a_switched_off_family_is_not_read(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    r = line()
    df.attach(r, full(r), None)
    monkeypatch.setenv(FLAG, "0")
    monkeypatch.setenv(PERIOD, "1")
    s = g.view(r)["scout"]
    assert s["ap"] != "model" and s["units"] == 0


def test_backs_from_six_carries_only(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    assert list(lf.fitted()) == ["nfl|longest_rush|RB"]
    for bad, carries in ((line(role="QB"), 14.), (line(), 5.9), (line(role="QB"), 3.)):
        assert df.attach(bad, full(bad, carries=carries), None) is None and "period_forecast" not in bad["scout"]
    r = line()
    assert df.attach(r, full(r, carries=6.), None) == [62., 6.]
    # a block that should not exist is not read either
    for key, mu in (("nfl|longest_rush|QB", [62., 14.]), ("nfl|longest_rush|RB", [62., 5.9])):
        assert df.read({"model": lf.MODEL, "part": key, "mean": mu}) is None


@pytest.mark.parametrize("kw", [dict(point_estimate=None), dict(point_estimate={"projection": 12., "n": 2}), dict(point_estimate={"projection": 12.}),
                                dict(point_estimate={"projection": 12., "n": 10, "previous_clubs_only": True}), dict(history={"prior_only": True})])
def test_no_number_where_the_average_is_withheld(monkeypatch, kw):
    monkeypatch.setenv(FLAG, "1")
    r = line()
    r.update(kw)
    assert df.attach(r, full(r), None) is None and "period_forecast" not in r["scout"]


def test_no_better_letter_than_recent_games_could_give(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    r = line()
    df.attach(r, full(r), None)
    monkeypatch.setattr(lf, "over", lambda *a: .995)
    monkeypatch.setitem(g.WEIGHTS, "nfl", (.72, .11, .30))
    s = g.view(r)["scout"]
    assert s["grade"] == "B" and s["p_side"] > .6 and s["units"] == 0
    monkeypatch.setattr(lf, "PROVEN", True)
    assert g.view(r)["scout"]["grade"] == "A"
