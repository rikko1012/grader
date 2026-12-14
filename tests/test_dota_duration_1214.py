"""Use pregame Dota inputs only, protect historical roles, lane pairing and map identity."""
from contextlib import closing
import json
import sqlite3
import copy
import pytest
from forecast_feedback import opportunity as op, dota_duration as d
from dota_forecast_worker import _opponent_record

T = op.ts("2026-12-17T10:00:00Z")


def fixture():
    ps = [dict(team_id="home" if x <= 5 else "away", player_id=x, role=1+(x-1)%5) for x in range(1,11)]
    doc = dict(id="r", identity=dict(platform="underdog", stat="Kills", line=15.5,
               scope="Maps 1-2", model_version="m", artifact_id="a", offer_id="o", revision="v"),
               start_utc=op.iso(T+3600), dltv=dict(series_id="next", team_id="home", player_id=1,
               series_start=op.iso(T+3600)), projection=13.5, made_at=op.iso(T),
               offered_sides=["over","under"], provenance=dict(all_inputs_before_made_at=True,
               offer=dict(listed_at=op.iso(T-80))))
    return _opponent_record(doc, dict(players=ps)), ps


def game(ps, j):
    start = T-86400*(j+1)
    players = [dict(p, kills=(8+j if p["player_id"]==1 else 3), deaths=3+j%6, assists=10,
                    hero_id=(j % 3) + 1) for p in ps]
    lanes = {p["player_id"]:dict(lane_role={1:1,2:2,3:3,4:3,5:1}[p["role"]], lh_10=90-p["role"],
                  gold_10=3000+(200*j if p["player_id"]==1 else 0), xp_10=3000) for p in ps}
    return dict(players=players, lanes=lanes, timing_verified=True, duration_seconds=1800+j*30,
                started_at=op.iso(start), ended_at=op.iso(start+4000), observed_at=op.iso(start+4200),
                lanes_available=op.iso(start+6000), patch=17 if j<6 else 16, series_id=str(j),
                map_id=str(j*2), number=1)


def build(doc, games):
    a, b, _ = d._index(games, [doc], T+1)
    return d.prediction(doc, a, b)


@pytest.mark.parametrize("stat", ["Kills","Deaths","Assists","Kills + Assists"])
def test_factors_and_lookahead(stat):
    doc, ps = fixture()
    doc["identity"]["stat"] = stat
    games = [game(ps,j) for j in range(12)]
    p = build(doc, games)
    assert p["candidate"] > 0
    e = p["evidence"]
    assert e["opposite_players"] == ["8","9"] and e["opposite"] == "off"
    assert e["patch_games"] == 6 and e["hero_count"] == 3 and e["lane_games"] == 12
    late = dict(game(ps,21), observed_at=op.iso(T+3600))
    same_event = dict(game(ps,23), series_id="next")
    assert build(doc, games+[late, same_event]) == p
    future_lane = [dict(g, lanes_available=op.iso(T+800)) for g in games]
    assert build(doc, future_lane)["evidence"]["lane_games"] == 0
    with pytest.raises(ValueError):
        build(dict(doc,lineup=doc["lineup"][:-1]), games)
    assert build(doc, [dict(g, timing_verified=False) for g in games])["missing"]
    assert build(dict(doc, offered_sides=["over"]), games) is None
    altered = copy.deepcopy(games)
    for g in altered[:5]:
        for q in g["players"][5:]:
            q.update(kills=22, deaths=22)
    assert build(doc, altered)["candidate"] != p["candidate"]


def test_matchup_rotations():
    doc, ps = fixture()
    games = [game(ps,j) for j in range(12)]
    assert build(doc, games)["evidence"]["lane_adjusted"]
    for pid, vs in [(2, ["7"]), (3, ["6","10"]), (4, ["6","10"]), (5, ["8","9"])]:
        assert build(dict(doc,dltv={**doc["dltv"],"player_id":pid}), games)["evidence"]["opposite_players"] == vs


def test_worker_ingest_corrected_series(tmp_path):
    doc, ps = fixture()
    games = [game(ps,j) for j in range(12)]
    with closing(sqlite3.connect(tmp_path/"forecasts.db")) as con:
        con.execute("CREATE TABLE forecasts(id TEXT PRIMARY KEY, body TEXT)")
        con.execute("INSERT INTO forecasts VALUES (?,?)",("r",json.dumps(doc)))
        assert d.observe(tmp_path, con, games,[doc],clock=lambda:T+1)["forecast"] == 1
        series = [dict(game(ps,j), series_id="next", number=j, started_at=op.iso(T+3600),
                  ended_at=op.iso(T+8000), observed_at=op.iso(T+9000), map_id=100+j) for j in (1,2)]
        assert d.observe(tmp_path, con, games+series,[],clock=lambda:T+10000)["settled"] == 1
        series[0]["players"][0]["kills"] += 1
        assert d.observe(tmp_path, con, games+series,[],clock=lambda:T+14000)["corrected"] == 1
        with closing(op.reader(tmp_path)) as src:
            assert src.execute("SELECT actual FROM results ORDER BY id").fetchall() == [(19,), (20,)]

def test_complete_series_for_dota_probability_and_duplicate_guard():
    doc,ps = fixture()
    doc.update(p_over=.6, p_under=.4, p_push=0)
    maps = [game(ps,j) for j in range(6)]
    assert build(doc,maps)["tail_missing"]=="few_complete_series"
    second = [dict(g, number=2, map_id=g["map_id"]+"b", started_at=op.iso(op.ts(g["started_at"])+5000),
                   ended_at=op.iso(op.ts(g["ended_at"])+5000), observed_at=op.iso(op.ts(g["observed_at"])+5000))
              for g in maps]
    row = build(doc,maps+second)
    assert 0<row["raw_candidate_over"]<1 and row["raw_candidate_push"]==0
    assert row["tail_method"]=="paired_two_maps" and row["raw_baseline_over"]==.6
    assert build(doc,maps+second+[second[0]])["tail_missing"]=="few_complete_series"
