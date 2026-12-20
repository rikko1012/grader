"""grades-nhl-1220: nhl-g1 count projection (sports/new_sports/nhl_proj.py). Synthetic box rows only."""
import math

import pytest

from sports.new_sports import nhl_proj as P

DAY = 86400.0


def _skater(player, ev, t, team, opp, mins, sog, pos="C", goals=0.0):
    return {"player": player, "event": ev, "t": t, "team": team, "opp": opp, "role": "skater", "pos": pos,
            "stats": {"minutes": mins, "shots_on_goal": sog, "goals": goals, "assists": 0.0, "points": goals,
                      "hits": 1.0, "blocked_shots": 1.0}}


def _goalie(player, ev, t, team, opp, sa, sv, mins=60.0):
    return {"player": player, "event": ev, "t": t, "team": team, "opp": opp, "role": "goalie", "pos": "G",
            "stats": {"minutes": mins, "shots_against": sa, "saves": sv}}


def _league(n_games=30, sog=2.0):
    rows = []
    for g in range(n_games):
        t = g * DAY
        ev = f"e{g}"
        for team, opp in (("1", "2"), ("2", "1")):
            for i in range(10):
                rows.append(_skater(f"p{team}{i}", ev, t, team, opp, 15.0, sog, pos="D" if i >= 7 else "C"))
            rows.append(_goalie(f"g{team}", ev, t, team, opp, 30.0, 27.0))
    return rows


def test_chances_sum_and_push():
    for d in (1.0, 1.4):
        po, pu, pp = P.chances(2.1, d, 2.5)
        assert pp == 0 and abs(po + pu - 1) < 1e-12
        po, pu, pp = P.chances(2.1, d, 2.0)
        assert pp > 0 and abs(po + pu + pp - 1) < 1e-12
    # Poisson at d = 1: P(Y <= 1 | mu = 2) = 3 e^-2
    assert abs(P._nb_cdf(1, 2.0, 1.0) - 3 * math.exp(-2)) < 1e-12
    # wider dispersion puts more mass in the zero cell
    assert P._nb_cdf(0, 2.0, 2.0) > P._nb_cdf(0, 2.0, 1.0)


def test_skater_forecast_and_availability():
    rows = _league()
    box = P.Box(rows)
    pop = P.population(box, 30 * DAY)
    assert abs(pop["rate"][("F", "shots_on_goal")] - 2.0 / 15.0) < 1e-12
    f = P.forecast(box, pop, "p10", "shots_on_goal", 1.5, 30 * DAY, "2", "1")
    assert f["version"] == P.VERSION and abs(f["mean"] - 2.0) < 1e-9          # everyone identical: allowance 1, rate 2/15
    assert abs(f["p_over"] + f["p_under"] + f["p_push"] - 1) < 1e-12
    # a game that started less than AVAILABLE_AFTER_H hours before the forecast is not an input
    hot = rows + [_skater("p10", "late", 30 * DAY - 3600, "1", "2", 25.0, 9.0)]
    box2 = P.Box(hot)
    f2 = P.forecast(box2, pop, "p10", "shots_on_goal", 1.5, 30 * DAY, "2", "1")
    assert abs(f2["mean"] - f["mean"]) < 1e-9
    f3 = P.forecast(box2, pop, "p10", "shots_on_goal", 1.5, 30 * DAY + 7 * 3600, "2", "1")
    assert f3["mean"] > f["mean"]


def test_missing_is_never_zero_and_thin_history():
    rows = _league(4)
    box = P.Box(rows)
    pop = P.population(box, 10 * DAY)
    assert P.forecast(box, pop, "p10", "shots_on_goal", 1.5, 10 * DAY, "2", "1")["status"] == "insufficient_history"
    rows = _league()
    for r in rows:
        if r["player"] == "p10" and r["event"] in {f"e{i}" for i in range(26)}:
            r["stats"]["shots_on_goal"] = None                       # not recorded: excluded, not counted as 0
    box = P.Box(rows)
    pop = P.population(box, 30 * DAY)
    f = P.forecast(box, pop, "p10", "shots_on_goal", 1.5, 30 * DAY, "2", "1")
    assert f["status"] == "insufficient_history"                       # 4 recorded games < MIN_GAMES
    assert P.forecast(box, pop, "p10", "faceoffs_won", 1.5, 30 * DAY, "2", "1")["status"] == "unsupported_stat"


def test_opponent_allowance_is_clipped():
    rows = _league()
    for r in rows:
        if r["team"] == "1" and r["role"] == "skater":
            r["stats"]["shots_on_goal"] = 8.0                        # team 2 concedes 4x the league rate
    box = P.Box(rows)
    pop = P.population(box, 30 * DAY)
    f = P.forecast(box, pop, "p10", "shots_on_goal", 3.5, 30 * DAY, "2", "1")
    assert f["detail"]["allowance"] == pytest.approx(P.OPP_CLIP[1])


def test_goalie_saves():
    box = P.Box(_league())
    pop = P.population(box, 30 * DAY)
    assert pop["shots_pg"] == pytest.approx(20.0) and pop["sv_rate"] == pytest.approx(0.9)
    f = P.forecast(box, pop, "g1", "saves", 17.5, 30 * DAY, "2", "1")
    # shots for/against in the box: 10 skaters x 2 = 20 a game; goalie saves 27 of 30 -> rate shrinks toward 0.9 league
    assert f["detail"]["shots_against"] == pytest.approx(20.0) and f["mean"] == pytest.approx(18.0)
    assert 0 < f["p_over"] < 1 and abs(f["p_over"] + f["p_under"] + f["p_push"] - 1) < 1e-12
