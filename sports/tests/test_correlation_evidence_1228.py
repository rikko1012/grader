"""Synthetic fixtures verify arithmetic and refusal paths only. No fitted constants."""
from copy import deepcopy
import itertools
import statistics

import pytest

from sports.model import correlation as c

AT = "2026-12-20T00:00:00Z"


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    monkeypatch.setenv("SPORTS_CORRELATION_ENGINE", "1")


def leg(i=0, **fields):
    return dict(dict(sport="nba", event_id="target", period="full_game", team_id="x",
                     player_id=f"p{i}", stat="points", line=10, side="over",
                     start_utc="2026-12-21T00:00:00Z"), **fields)


def game(i, *points):
    stamp = f"2026-12-{i:02d}T"
    return dict(source="box", event_id=f"g{i}", status="final", sport="nba", period="full_game",
                start_utc=stamp+"10:00:00Z", final_at=stamp+"13:00:00Z", observed_at=stamp+"14:00:00Z",
                players=[dict(player_id=f"p{j}", team_id="x", played=True,
                              stats=dict(points=p, rebounds=20-p, assists=1)) for j, p in enumerate(points)])


def compare(games, legs=None):
    return c.correlated_slip_prob([leg(),leg(1)] if legs is None else legs, observations=games, as_of=AT)


def no_forecast(result):
    assert result["research_only"]
    assert all(result[k] is False for k in ("autobuild_eligible","stake_allowed","display_gradable"))
    assert all(result[k] is None for k in ("projection_mean","p_over","p_under","p_push","p_correlated",
                                          "p_independent","lift_pct","has_negative_trap"))


def test_off_by_default_and_no_legacy_predictions(monkeypatch):
    rows = [game(1,12,13), game(2,5,8)]
    for switch in (None, "0", "1"):
        if switch is None:
            monkeypatch.delenv("SPORTS_CORRELATION_ENGINE")
        else:
            monkeypatch.setenv("SPORTS_CORRELATION_ENGINE", switch)
        out = compare(rows)
        no_forecast(out)
        assert out["available"] is (switch == "1")
        for old in (c.combo_joint_projection("nba","pra",dict(points=34,rebounds=6,assists=7),21.5),
                    c.correlated_slip_prob([leg(p_win=.56),leg(1,p_win=.56)])):
            assert not old["available"]
            no_forecast(old)
        assert c.lookup_pair_correlation(leg(),leg(1)) is None


def test_variance_of_sum_and_aligned_push_counts_never_use_guesses():
    rows = [game(i,p) for i,p in enumerate((9,12,13),1)]
    target = leg(stat="pra",line=21)
    kwargs = dict(target=target,observations=rows,as_of=AT)
    a = c.combo_joint_projection("nba","pra",None,21,**kwargs)
    assert a == c.combo_joint_projection("nba","pra",dict(points=999),21,dict(points=1000),**kwargs)
    no_forecast(a)
    assert a["observed_mean"] == 21 and a["counts"] == dict(over=0,under=0,push=3)
    assert a["joint_variance"] == 0 and a["independent_variance"] > 0
    assert a["joint_variance"] == pytest.approx(a["independent_variance"]+2*sum(x["value"] for x in a["covariance"]))
    assert not c.combo_joint_projection("nba","pra",None,20.5,**kwargs)["available"]
    del rows[0]["players"][0]["stats"]["assists"]
    del rows[1]["players"][0]["stats"]["rebounds"]
    assert not c.combo_joint_projection("nba","pra",None,21,**kwargs)["available"]


def test_negative_nfl_yards_remain_in_the_historical_total():
    rows = [game(1,2),game(2,3),game(3,4)]
    for row, value in zip(rows,(-3,0,1)):
        row["sport"] = "nfl"
        row["players"][0]["stats"] = dict(rush_yds=value,rec_yds=3)
    t = leg(sport="nfl",stat="rush_rec_yds",line=3)
    a = c.combo_joint_projection("nfl","rush_rec_yds",None,3,target=t,observations=rows,as_of=AT)
    assert a["joint_variance"] == statistics.variance([0,3,4])
    assert a["counts"] == dict(over=1,under=1,push=1)


def test_pair_phi_uses_decided_pairs_only_and_no_imputed_values():
    rows = [game(1,10,2),game(2,11,4),game(3,9,11),game(4,15,7),game(5,10,10)]
    b = leg(1,side="under")
    result = compare(rows,[leg(),b])
    no_forecast(result)
    assert result["games_with_push"] == 2 and result["all_hit_games"] == 2
    assert result["observed_all_hit_fraction"] == .4
    assert result["pair_correlations"][0]["decided"] == 3
    assert c.lookup_pair_correlation(leg(),b,observations=rows,as_of=AT) == pytest.approx(1)
    assert c.lookup_pair_correlation(leg(),leg(1),observations=rows,as_of=AT) == pytest.approx(-1)
    assert c.lookup_pair_correlation(leg(line=99),b,observations=rows,as_of=AT) is None


@pytest.mark.parametrize("field,value", [
    ("team_id",None), ("event_id","other"), ("player_id","p0"), ("period","first_half"),
    ("sport","nfl"), ("side","unknown"), ("stat","unknown"), ("line",float("nan")),
    ("line",True), ("line",10.25), ("start_utc",AT), ("start_utc","2026-12-21T00:00:00"),
    ("start_utc","2026-12-21T00:00:01Z"),
])
def test_incompatible_target_is_unavailable(field,value):
    assert not compare([game(1,12,7), game(2,5,4)], [leg(),leg(1,**{field:value})])["available"]


@pytest.mark.parametrize("issue", [
    "target","bad_source","started","late","tie","naive","premature","status","scope","sport","wrong_player",
    "team_change","missing_stat","dnp","bool","unconfirmed","duplicate_player","bad_final","bad_input",
])
def test_invalid_history_never_enters_the_complete_game_set(issue):
    bad = game(1,12,13)
    p = bad["players"][1]
    if issue == "target": bad["event_id"] = "target"
    elif issue == "bad_source": bad["source"] = ""
    elif issue == "started": bad["final_at"] = bad["start_utc"]
    elif issue == "late": bad["observed_at"] = "2026-12-20T00:00:00.001Z"
    elif issue == "tie": bad["observed_at"] = "2026-12-19T19:00:00-05:00"
    elif issue == "naive": bad["observed_at"] = bad["observed_at"][:-1]
    elif issue == "premature": bad["observed_at"] = bad["start_utc"]
    elif issue == "status": bad["status"] = "cancelled"
    elif issue == "scope": bad["period"] = "first_half"
    elif issue == "sport": bad["sport"] = "nfl"
    elif issue == "wrong_player": p["player_id"] = "impostor"
    elif issue == "team_change": p["team_id"] = "other"
    elif issue == "missing_stat": del p["stats"]["points"]
    elif issue == "dnp": p["played"] = False
    elif issue == "bool": p["stats"]["points"] = True
    elif issue == "unconfirmed": p["played"] = "true"
    elif issue == "duplicate_player": bad["players"].append(p)
    elif issue == "bad_final": bad["final_at"] = "unknown"
    elif issue == "bad_input": bad = None
    result = compare([bad,game(2,14,14),game(3,3,2)])
    assert result["event_ids"] == ["g2","g3"]


def test_duplicates_corrections_and_clock_collisions_are_order_invariant():
    originals = [game(1,14,16),game(2,12,13),game(3,9,10)]
    result = compare(originals)
    assert result == compare(originals*4)
    collision = dict(originals[0],event_id="alias")
    assert compare([*originals,collision])["n_games"] == 2
    revision = game(2,2,3)
    assert compare([revision,*originals]) == compare([*originals,revision])
    assert compare([revision,*originals])["event_ids"] == ["g1","g3"]
    revision["observed_at"] = AT
    assert compare([revision,*originals]) == result


def test_six_legs_have_one_joint_sample_and_respect_all_subset_bounds():
    legs = [leg(i,sport="cs2",period="maps12",stat="kills",line=10.5,p_win=.56,team_id=str(i//3)) for i in range(6)]
    rows = [game(i,*values) for i,values in enumerate(((12,)*6,(12,12,9,9,8,8),(13,)*5+(7,),(3,)*6),1)]
    for r in rows:
        r.update(sport="cs2",period="maps12")
        for i,p in enumerate(r["players"]):
            p.update(team_id=str(i//3),stats=dict(kills=p["stats"]["points"]))
    original = deepcopy(rows)
    result = compare(rows,legs)
    assert result["observed_all_hit_fraction"] == .25 and len(result["pair_correlations"]) == 15
    for n in range(2,6):
        for subset in itertools.combinations(legs,n):
            assert result["all_hit_games"] <= compare(rows,subset)["all_hit_games"]
    assert rows == original


@pytest.mark.parametrize("field,value", [
    ("scope", "first_quarter"), ("status", "cancelled"), ("availability", "suspended"),
    ("lock_utc", AT), ("expires_at", AT), ("known_at", AT), ("observed_at", "invalid"),
    ("team_id", "nfl:espn:abc"), ("player_id", "VALORANT:abc"), ("hold", "medical"),
])
def test_expired_wrong_scope_and_unbound_target_rejected(field, value):
    out = compare([game(1, 10, 14), game(2, 14, 13)], [leg(**{field: value}), leg(1)])
    assert not out["available"]
    no_forecast(out)


@pytest.mark.parametrize("field,value", [
    ("known_at", AT), ("known_at", "2026-12-01T13:00:00Z"), ("scope", "first_quarter"),
    ("actor_sport", "cfb"), ("actor_period", "first_half"), ("actor_scope", "map1"),
    ("actor_event_id", "g2"), ("event_id", "NFL:wrong")
])
def test_nested_receipts_are_verified_before_computing_correlation(field, value):
    g = game(1, 10, 14)
    if field.startswith("actor_"):
        g["players"][0][field[6:]] = value
    else:
        g[field] = value
    out = compare([g, game(2, 14, 13)])
    assert not out["available"] and out["event_ids"] == ["g2"]


def test_component_sum_cannot_disagree_with_the_recorded_value():
    g = game(1, 10)
    g["players"][0]["stats"]["pra"] = 77
    out = c.combo_joint_projection("nba", "pra", None, 21, target=leg(stat="pra", line=21),
                                   observations=[g, game(2, 14)], as_of=AT)
    assert not out["available"] and out["event_ids"] == ["g2"]
