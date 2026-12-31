"""Independent calculations for the provider-specific DFS component display."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
DK, FD = "draftkings", "fanduel"


def stat(mean, line=None, over=None, push=None, lo=None, hi=None):
    return dict(mean=mean, line=line, over=over, push=push, lo=lo, hi=hi, source="game board")


def evaluate(sport, site, role, stats, /, **attributes):
    node = shutil.which("node")
    if not node:
        pytest.skip("Requires Node")
    raw = {k: v if isinstance(v, dict) else stat(v) for k, v in stats.items()}
    inputs = [sport, site, {"positions": role.split("/"), **attributes}, raw]
    proc = subprocess.run([node, "-e", """
        const assert = require('node:assert/strict');
        const {score} = require('./web/v3/dfs-score.js');
        assert.equal(score, globalThis.PGDfsScore.score);
        const args = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
        const before = JSON.stringify(args);
        const result = score(...args);
        assert.equal(JSON.stringify(args), before);
        assert.deepEqual(score(...args), result);
        console.log(JSON.stringify(result));
    """], cwd=ROOT, text=True, encoding="utf8", input=json.dumps(inputs), capture_output=True, timeout=12)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    if data["points"] is not None:
        assert data["points"] == pytest.approx(sum(x["points"] for x in data["parts"]), abs=.0001)
    assert len({x["stat"] for x in data["parts"]}) == len(data["parts"])
    assert len(set(data["missing"])) == len(data["missing"])
    return data


@pytest.mark.parametrize("sport,site,total", [
    ("nba", DK, 47.68), ("cbb", DK, 47.68), ("nba", FD, 45.8), ("cbb", FD, 43.8),
])
def test_scoring_uses_the_contest_not_the_prop_source(sport, site, total):
    result = evaluate(sport, site, "PG/SG", dict(
        points=25, rebounds=9, assists=4, threes=3, steals=1.2, blocks=.8, turnovers=2,
        triple_double=.1, double_double=stat(.9, .5, .42, 0), stocks=10,
        pra=74, ra=80, pr=200, pa=300, pp_fantasy=72, fantasy=78,
    ), average=130, captain_salary=12000)
    assert result["type"] == "projection" and result["points"] == pytest.approx(total)
    parts = {p["stat"]: p for p in result["parts"]}
    assert all(k not in parts for k in ("pra", "stocks", "pp_fantasy", "fantasy"))
    if site == DK:
        assert parts["double_double"] == dict(stat="double_double", label="Double-double", probability=True,
                                            mean=.42, line=.5, weight=1.5, points=.63, source="game board")
    else:
        assert not {"threes", "double_double", "triple_double"} & set(parts)


def test_exact_equivalent_combo_can_replace_missing_components_once():
    result = evaluate("nba", FD, "C", dict(points=18, rebounds=9, assists=3, blocks=1, stocks=4))
    assert result["points"] == pytest.approx(18+9*1.2+3*1.5+4*3)
    assert [p["stat"] for p in result["parts"]] == ["points", "rebounds", "assists", "stocks"]


@pytest.mark.parametrize("sport,site,total", [
    ("nfl", DK, 26.3), ("cfb", DK, 26.3), ("nfl", FD, 26.2), ("cfb", FD, 25),
])
def test_qb_passing_touchdowns_do_not_use_rushing_weights(sport, site, total):
    r = evaluate(sport, site, "QB", dict(
        pass_yds=stat(295, 299.5, .4, 0), pass_td=2.5, pass_int=.6, rush_yds=stat(25, 49.5, .2),
        rush_rec_td=.25, rush_td=.05, fumbles_lost=.1, pass_rush_rec_td=9, pass_rush_yds=711,
    ))
    assert r["type"] == "projection" and r["points"] == pytest.approx(total)
    assert ("pass_yds_300_plus" in {p["stat"] for p in r["parts"]}) == (site == DK or sport == "nfl")


@pytest.mark.parametrize("sport,site,total", [
    ("nfl", DK, 15.75), ("cfb", DK, 15.75), ("nfl", FD, 14.75), ("cfb", FD, 14),
])
def test_rushing_and_receiving_do_not_duplicate_yards_or_scores(sport, site, total):
    r = evaluate(sport, site, "RB", dict(
        rush_yds=stat(80, 100, .15, .05), rec_yds=stat(20, 99, .05, .02), rec=2, rush_td=.4,
        rec_td=.1, rush_rec_yds=270, rush_rec_td=.9, first_td_scorer=1, pp_anytime_td=1,
    ))
    assert r["points"] == pytest.approx(total)
    assert r["type"] == "projection"
    assert not {"rush_rec_yds", "rush_rec_td", "first_td_scorer", "pp_anytime_td"} & {p["stat"] for p in r["parts"]}


@pytest.mark.parametrize("role", ["WR", "TE"])
def test_one_combined_receiving_stat_substitutes_only_for_equal_weights(role):
    r = evaluate("nfl", DK, role, dict(rec_yds=78, rush_rec_yds=80, rec=6, rush_rec_td=.4, pass_rush_yds=105))
    assert r["points"] == 16.4 and r["type"] == "projection"


@pytest.mark.parametrize("site,total", [(DK, 15.99), (FD, 17.85)])
def test_hockey_skater_bonuses_and_no_second_goal_credit(site, total):
    r = evaluate("nhl", site, "LW", dict(
        goals=stat(.4, 2.5, .01), assists=.6, shots_on_goal=stat(4, 4.5, .45),
        blocked_shots=stat(1, 3, .1, .05), points=stat(1, 2, .07, .16),
        short_handed_points=.05, power_play_points=.3, shootout_goals=.1, pp_skater_fantasy=60,
    ))
    assert r["type"] == "projection" and r["points"] == pytest.approx(total)
    assert "points" not in [p["stat"] for p in r["parts"]]


@pytest.mark.parametrize("site,total", [(DK, 12.1), (FD, 16)])
def test_hockey_goalie_never_receives_skater_points(site, total):
    r = evaluate("nhl", site, "G", dict(
        saves=stat(27, 34.5, .1), goals_against=3, win=.5, shutout=.05, overtime_loss=.1, goals=5, shots_on_goal=15,
    ))
    assert r["points"] == pytest.approx(total) and r["type"] == "projection"
    assert not {"goals", "shots_on_goal"} & {p["stat"] for p in r["parts"]}


def test_kicking_points_already_cover_field_goals_and_extra_points():
    r = evaluate("nfl", DK, "K", dict(kicking_points=7, field_goals=2, extra_points=1))
    assert r["points"] == 7 and r["type"] == "partial"
    assert any("50+" in name for name in r["missing"])
    detailed = evaluate("nfl", FD, "K", dict(field_goals=2, extra_points=1, field_goals_40_49=.6,
                                              field_goals_50_plus=.1))
    assert detailed["points"] == 7.8 and detailed["type"] == "projection"


def test_defense_cannot_apply_points_allowed_tiers_to_a_mean():
    r = evaluate("nfl", DK, "DST", dict(points_allowed=13, sacks=2, defensive_ints=1, fumble_recoveries=.2),
                 average=6.1)
    assert r["type"] == "average" and r["points"] == 6.1 and "Points allowed tiers" in r["missing"]
    detailed = evaluate("nfl", DK, "DST", dict(points_allowed_score=1.4, sacks=2, defensive_ints=1,
                                                 fumble_recoveries=.2, blocked_kicks=.1))
    assert detailed["points"] == 6 and detailed["type"] == "projection"


@pytest.mark.parametrize("role,values", [
    ("PG", dict(assists=11)), ("PG", dict(points=29)), ("RB", dict(rush_rec_td=.4)),
    ("QB", dict(pass_att=50, pass_yds=300)), ("WR", dict(rec=4, longest_reception=22)),
    ("G", dict(saves=30)), ("LW", dict(assists=1.2, points=1.8)), ("DST", dict(sacks=4)),
])
def test_sparse_stats_preserve_average_provenance_or_withhold_points(role, values):
    sport = "nba" if role == "PG" else "nhl" if role in ("G", "LW") else "nfl"
    r = evaluate(sport, DK, role, values, average=9.2)
    assert r["points"] == 9.2 and r["type"] == "average"
    assert r["missing"] and len(r["parts"]) == 1 and r["parts"][0]["source"] == "DraftKings"
    blank = evaluate(sport, DK, role, values)
    assert blank["points"] is None and blank["type"] == "none"


@pytest.mark.parametrize("sport,role,values", [
    ("nba", "PF", dict(points=23, rebounds=6)), ("nfl", "WR", dict(rec_yds=44, rec=5)),
    ("nhl", "C", dict(goals=.31, shots_on_goal=3.2)), ("nfl", "QB", dict(pass_yds=267, rush_yds=30)),
])
def test_explicit_partial_core(sport, role, values):
    r = evaluate(sport, FD, role, values)
    assert r["type"] == "partial" and r["missing"] and r["points"] > 0


def test_range_requires_each_scored_term_and_inverts_signed_terms():
    values = dict(points=stat(20, lo=15, hi=25), rebounds=stat(7, lo=6, hi=9),
                  assists=stat(4, lo=3, hi=5), turnovers=stat(2, lo=.5, hi=3))
    r = evaluate("nba", DK, "PF", values)
    assert r["low"] == 25.5 and r["high"] == 43.5 and r["rangeKind"] == "components"
    values["steals"] = 1
    r = evaluate("nba", DK, "PF", values)
    assert "low" not in r and "high" not in r


@pytest.mark.parametrize("sample", [stat(340, 280, .9), stat(340, 300, .9),
                                    stat(340, 300, .9, .2), stat(340, 299.5, .9, .1)])
def test_hitting_threshold_in_mean_never_implies_bonus(sample):
    r = evaluate("nfl", DK, "QB", dict(pass_td=2, pass_yds=sample))
    assert r["points"] == pytest.approx(.04*340 + 8)
    assert "300+ passing yards" in r["missing"]


def test_bad_or_unrelated_sources_do_not_project():
    data = dict(assists=1, points=dict(mean=20, period="quarter_1"), rebounds="5", pra=26, pp_fantasy=48)
    assert evaluate("nba", FD, "SG", data)["type"] == "none"
    assert evaluate("nba", "other", "SG", data, average=20)["type"] == "none"
    assert evaluate("nba", DK, "SG", data, average=20, out=True)["type"] == "none"
    certain = dict(points=18, rebounds=4, assists=5)
    assert evaluate("nba", DK, "SG", certain, average=20, sport="cbb")["type"] == "none"
    assert evaluate("nba", DK, "SG", certain, average=20, site=FD)["type"] == "none"
    assert evaluate("nba", DK, "SG", dict(points=18, rebounds=4), average=20)["type"] == "partial"


@pytest.mark.parametrize("role,stats", [
    ("WR", dict(rec_yds=70, rec=5, rush_td=.09)),
    ("RB", dict(rush_yds=80, rec=1.5, rec_td=.05)),
])
def test_opposite_role_touchdowns_alone_are_not_full_receiver_or_rusher_projections(role, stats):
    assert evaluate("nfl", DK, role, stats)["type"] == "partial"


@pytest.mark.parametrize("sport,site,total", [("nba",DK,9), ("nba",FD,6), ("cbb",DK,9), ("cbb",FD,6)])
def test_basketball_core_and_exact_stat_coverage(sport, site, total):
    stats = dict(points=24, rebounds=6, assists=6)
    thin = evaluate(sport, site, "PG", stats, average=19)
    assert thin["type"] == "partial" and thin["average"] == 19
    assert thin["points"] == pytest.approx(40.5 if site == DK else 40.2)
    assert thin["coverage"] == {"count":3, "total":total, "core":False, "complete":False}
    for missing in ["steals","blocks","turnovers"]:
        other = dict(stats, steals=1, blocks=.5, turnovers=3)
        del other[missing]
        assert evaluate(sport,site,"PG",other)["type"] == "partial"
    core = evaluate(sport,site,"PG",dict(stats, stocks=1.5, turnovers=0))
    assert core["type"] == "projection"
    assert core["coverage"] == {"count":6, "total":total, "core":True, "complete":site==FD}
    assert len(core["parts"]) == 5


@pytest.mark.parametrize("sport,site", [("nfl",DK), ("nfl",FD), ("cfb",DK), ("cfb",FD)])
def test_role_core_is_required_before_a_partial_can_become_a_projection(sport, site):
    qb = dict(pass_yds=200, pass_td=2)
    thin = evaluate(sport,site,"QB",qb, average=12)
    assert thin["points"] == 16 and thin["type"] == "partial"
    assert thin["coverage"]["count"] == 2 and thin["coverage"]["total"] == (9 if sport=="cfb" and site==FD else 11)
    for stat in ["pass_int","rush_yds","rush_td"]:
        fields = dict(qb,pass_int=.8,rush_yds=33,rush_td=.2)
        del fields[stat]
        assert evaluate(sport,site,"QB",fields)["type"] == "partial"
    rb = dict(rush_yds=81, rush_td=.4)
    assert evaluate(sport,site,"RB",rb)["type"] == "partial"
    assert evaluate(sport,site,"RB",dict(rush_rec_yds=97, rush_rec_td=.5,rec=3))["type"] == "projection"
