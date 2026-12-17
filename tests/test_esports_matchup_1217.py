"""Exercise production receipts, strict replay boundaries, and separate worker hooks."""

from contextlib import closing
import copy
import json
from pathlib import Path
import sqlite3
import time

import pytest

from forecast_feedback import cs2_matchup as cs, cs2_rounds, cs2_veto_marginals, dota_matchup as dm
from forecast_feedback import esports_trial_1217 as plan, moba_league as lm, moba_matchup as mm, opportunity as op
from lol import history
from lol.center import forecast, store, role_pressure
from lol.tests import test_map_exposure_1215 as league
from tests import test_cs2_opening_1214 as bo1, test_cs2_score_mixture_1215 as bo3
from tests import test_dota_exposure_1215 as dota
from tests.moba_exposure_fixture import read
from tests.moba_exposure_fixture import enabled as enabled  # noqa: PLC0414


def test_registration_and_budget():
    assert plan.plan["release"] is False
    assert plan.START == op.ts("2026-12-17T13:04:30Z")
    r = bo1.example()
    assert not cs._control(bo1.run(r)[1], "map1")
    source = Path("server.py").read_text(encoding="utf8")
    assert source.index("cs2_rounds.collect(current") < source.index("cs2_matchup.first(cs2_first_packets")
    assert source.index("cs2_score_mixture.finish(score_pairs") < source.index("cs2_matchup.finish(cs2_first_packets")


def test_won_and_lost_rounds_are_not_interchangeable():
    high, low = [cs.project(1, 17., 33., .5, chance)[0] for chance in (.72, .28)]
    assert high["evidence"]["rounds"] == pytest.approx(low["evidence"]["rounds"])
    assert high["candidate"] > low["candidate"]
    neutral, chance = cs.project(2, 34., 62., .42, .42)
    assert neutral["candidate"] == 34. and neutral["evidence"]["kill_variance"] == pytest.approx(62.)
    assert sum(chance(34)) == pytest.approx(1) and chance(34)[2] > 0 and chance(34.5)[2] == 0
    for shift in (.03, -.08):
        val, hs = cs.project(2, 34., 62., .42, .51, .5, .01, shift)
        assert val["candidate"] < val["evidence"]["expected_kills"] and sum(hs(12)) == pytest.approx(1)
        assert (val["candidate"] > .5 * val["evidence"]["expected_kills"]) == (shift > 0)
    with pytest.raises(ValueError):
        cs.project(1, 19, 1, .5, .5)


@pytest.mark.parametrize("stat", ["kills", "hs"])
def test_bo1_uses_current_live_player_snapshot_once(tmp_path, monkeypatch, stat):
    made = op.ts(bo1.NOW)
    monkeypatch.setattr(plan, "START", made)
    res = bo1.example(stat)
    current, queue = bo1.run(res), []
    original = copy.deepcopy((current, res))
    cs.first(queue, current, res, "control")
    assert len(queue) == 1
    f = tmp_path / "picks.db"
    result = cs.finish(queue, [], [], f, clock=lambda: made + 10)
    assert result["forecast"] == 1 and (current, res) == original
    row = read(tmp_path, "cs2")["rows"][0]["row"]
    assert row["baseline"] == current[1]["baseline"] and row["ref"] == current[1]["ref"]
    assert row["evidence"]["control_kills"] == res["grader_inputs"]["perf"]["lambda_kills"]
    assert row["candidate_version"] != current[1]["candidate_version"] and row["raw_candidate_push"] == 0
    assert not cs.finish(queue, [], [], f, clock=lambda: made + 11).get("forecast")
    res["grader_inputs"]["odds_provenance"]["match_id"] = "hltv:999999"
    cs.first(queue, current, res, "control")
    assert len(queue) == 1
    monkeypatch.setenv("SCOUT_CS2_MATCHUP_1217", "0")
    assert not cs.finish(queue, [], [], f, clock=lambda: made + 12)


@pytest.mark.parametrize("stat", ["kills", "hs"])
def test_two_maps_require_exact_offer_and_earlier_veto(tmp_path, monkeypatch, stat):
    now = op.ts(bo3.MADE)
    monkeypatch.setattr(plan, "START", now)
    r = bo3.fixture(stat)
    gi = r["grader_inputs"]
    gi.update(kpr=.65, hs_pct=46, map_stats={"mirage": dict(maps_played=22, kpr=.73, hs_pct=53)})
    seed = cs2_rounds.prediction(r, {"state": "GRADE"}, "active123", bo3.MADE, bo3.EVENT)
    item = bo3.prepare(r)
    info = dict(record="x", seen=bo3.READ)
    pos = cs2_veto_marginals._point(r, seed, gi, "positions-1", ([{"mirage": 1}, {"dust2": 1}], info))
    old = copy.deepcopy((item, pos))
    path = tmp_path / "picks.db"
    bad = [dict(pos, offer="x"), dict(pos, known=op.iso(now + 1)), dict(pos, revision="x"), dict(pos, line=42)]
    assert not cs.finish([], [item], bad, path, clock=lambda: now + 1).get("forecast")
    assert cs.finish([], [item], [pos], path, clock=lambda: now + 1)["forecast"] == 1
    row = read(tmp_path, "cs2")["rows"][0]["row"]
    assert row["ref"] == pos["ref"] and row["evidence"]["kpr_effect"] > 0
    assert row["evidence"]["map_win"] != pos["evidence"]["elo_map"]
    assert (item, pos) == old and 0 < row["raw_candidate_over"] < 1
    assert cs.finish([], [item], [pos], path, clock=lambda: now + 3601)["excluded"]["expired"] == 1


def _dota():
    doc, maps = dota.dota()
    maps += [dict(copy.deepcopy(g), map_id="z" + g["map_id"], series_id="z" + g["series_id"],
                  started_at=op.iso(op.ts(g["started_at"]) - 12 * 86400),
                  ended_at=op.iso(op.ts(g["ended_at"]) - 12 * 86400)) for g in maps[:8]]
    for n, game in enumerate(maps):
        # Different opponents across series. All five roles stay verified.
        is_home = n < len(maps) // 2
        side = "away" if is_home else "home"
        for p in game["players"]:
            if p["team_id"] == side:
                p["team_id"] = "other"
                p["player_id"] += 100 + 10 * (n // 2)
                if p["role"] == 1:
                    p["kills"] = 2 if is_home else 9
                    p["assists"] = 4
        if game["winner_team_id"] == side:
            game["winner_team_id"] = "other"
    return doc, maps


@pytest.mark.parametrize("stat", ["Kills", "Deaths", "Kills + Assists", "Assists"])
def test_counter_lane_requires_opposing_pair_without_draft_or_hindsight(monkeypatch, stat):
    monkeypatch.setattr(plan, "START", dota.T)
    doc, games = _dota()
    doc["identity"]["stat"] = stat
    t = dm.exposure.target(doc)
    index, boxes = dm._history(games, [doc])
    defenders = {"3": "8", "4": "9"}
    raw, dist = mm.project(index, t, boxes, defenders=defenders)
    assert raw["evidence"]["defenders"] == defenders and len(dist) == 12
    if stat == "Kills":
        assert raw["candidate"] > raw["evidence"]["control_exposure"]
    with pytest.raises(mm.Missing, match="thin_positional_history"):
        mm.project(index, t, boxes, defenders={"3": "8", "4": "88"})
    added = [dict(games[0], map_id="later", series_id="late", observed_at=doc["made_at"]),
             dict(games[-1], map_id="now", series_id="next")]
    assert mm.project(*_to_inputs(games + added, doc), defenders=defenders)[0] == raw


def _to_inputs(games, doc):
    index, boxes = dm._history(games, [doc])
    return index, dm.exposure.target(doc), boxes


def test_dota_immutable_control_and_same_resolution(tmp_path, monkeypatch):
    monkeypatch.setattr(plan, "START", dota.T)
    doc, maps = _dota()
    with closing(sqlite3.connect(tmp_path / "forecasts.db")) as db:
        assert dm.first.observe(tmp_path, db, maps, [doc], clock=lambda: dota.T + 1)["forecast"] == 1
        prev = read(tmp_path, "dota")
        assert not dm.observe(tmp_path, maps, [dict(doc, projection=10)], clock=lambda: dota.T + 2).get("forecast")
        assert dm.observe(tmp_path, maps, [doc], clock=lambda: dota.T + 3)["forecast"] == 1
        a, b = read(tmp_path, "dota")["rows"]
        assert a == prev["rows"][0] and a["digest"] == b["row"]["evidence"]["verified_control"]
        assert a["row"]["ref"] == b["row"]["ref"] and 0 < b["row"]["raw_candidate_over"] < 1
        assert len(op.due(tmp_path, "dota", clock=lambda: dota.T + 6000)) == 1
        assert not dm.observe(tmp_path, maps, [doc], clock=lambda: dota.T + 4).get("forecast")


def _league_map(i, at):
    game, old = league.game_rows(i)
    game.update(played_at=op.iso(at - (i + 3) * 86400), fetched_at=op.iso(at - 3700))
    for player in old:
        player["played_at"] = game["played_at"]
    players = []
    opponents = (("a", "c"), ("d", "b"))[int(i >= 12)]
    game.update(blue_team_id=opponents[0], red_team_id=opponents[1], patch="16.8")
    for side, row in enumerate(old):
        kills = row["team_kills"]
        top = min(kills, 8 if i >= 12 else 3) if not side else 1
        for j, role in enumerate(("top", "mid", "jungle", "bot", "support")):
            pid = "p" if (not side and i < 12 and j == 0) else f"{opponents[side]}_{role}_{i}"
            v = top if j == 0 else (kills - top) // 4 + int(j <= (kills - top) % 4)
            players.append(dict(row, player_key=pid, player_id=pid, player=pid, team_id=opponents[side],
                                opponent_id=opponents[1-side], role=role, kills=v, assists=min(2, kills - v)))
    return game, players


def _league_setup(con, db, made):
    history.save_games(db, [_league_map(i, made) for i in range(24)])
    row = league.league()
    row["inputs"]["data_version"]["export_at"] = op.iso(made - 3600)
    row.update(quote_observed_at=op.iso(made - 100), series_start=op.iso(made + 3600))
    con.execute("INSERT INTO market_state(platform,market_key,last_event_id,open,last_seen) VALUES('prizepicks','mk',1,1,?)",
                (op.iso(made - 1),))
    con.execute("""INSERT INTO market_events(id,platform,market_key,team,opponent,observed_at,line,sport,event,data)
                 VALUES(1,'prizepicks','mk',?,?,?,7.5,'lol','update','{"line":7.5}')""",
                (*league.CLUBS, row["quote_observed_at"]))
    con.execute("""INSERT INTO market_links(platform,market_key,status,sid,pid,tid,opp_tid,role,linked_at)
                 VALUES('prizepicks','mk','matched','next','p','a','b','top',?)""", (op.iso(made - 100),))
    val = {k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in row.items() if k != "season"}
    val.update(forecast_at=op.iso(made - 75), state_sha=forecast._sha(row))
    con.execute(f"INSERT INTO lol_forecasts ({', '.join(val)}) VALUES ({','.join('?' * len(val))})", list(val.values()))
    con.commit()
    return row


def test_unchanged_league_offer_rechecked_in_native_worker_settles_once(tmp_path, monkeypatch):
    at = int(time.time())
    monkeypatch.setattr(plan, "START", at - 10)
    monkeypatch.setattr(forecast, "lpf1_state", lambda *args: None)
    monkeypatch.setattr(forecast, "archive_news", lambda news: {})
    monkeypatch.setattr(forecast, "fit_json", lambda: {})
    with closing(store.connect(tmp_path / "lol.db")) as con, closing(history.DB(dsn="", path=tmp_path / "history.db")) as db:
        f = _league_setup(con, db, at)
        monkeypatch.setattr(forecast, "forecast_one", lambda *args: f)
        counts = forecast.run(con, db=db)
        assert counts["unchanged"] == 1 and counts["_position_trials"]["forecast"] == 1, counts
        row = read(tmp_path, "lol")["rows"][0]["row"]
        ev = row["evidence"]
        assert ev["reconfirmed"] and op.ts(ev["saved_at"]) < op.ts(row["baseline_at"])
        assert ev["opponents"] == 12 and ev["controls"] == 12
        assert row["candidate"] > row["baseline"] == f["lambda"]
        assert row["tail_method"] == "counter_lane_lol" and 0 < row["raw_candidate_over"] < 1
        assert forecast.run(con, db=db)["_position_trials"]["recorded"] == 1
        assert con.execute("SELECT COUNT(*) FROM lol_forecasts").fetchone()[0] == 1
        con.execute("""INSERT INTO lol_settlements(unit_key,version,sid,pid,stat,scope,status,actual,settled_at)
                       VALUES('prizepicks|mk|7.5',1,'next','p','kills','maps_1_2_3','graded',11,?)""",
                    (op.iso(at + 12000),))
        result = role_pressure.observe(con, None, [], clock=lambda: at + 12001)
        assert result["settled"] == 1


@pytest.mark.parametrize("why", ["closed", "stale", "changed", "calibration", "moved_player"])
def test_recheck_requires_the_saved_control_and_open_quote(tmp_path, monkeypatch, why):
    at = int(time.time())
    monkeypatch.setattr(plan, "START", at - 10)
    with closing(store.connect(tmp_path / "lol.db")) as con, closing(history.DB(dsn="", path=tmp_path / "history.db")) as db:
        f = _league_setup(con, db, at)
        if why == "closed":
            con.execute("UPDATE market_state SET open=0")
        if why == "stale":
            con.execute("UPDATE market_state SET last_seen=?", (op.iso(at - 901),))
        if why == "changed":
            f["model_version"] = "not-saved"
        if why == "calibration":
            f["cal_version"] = "different"
        if why == "moved_player":
            f["tid"] = "third"
        info = lm.observe(con, None, [], [(op.iso(at), f)], clock=lambda: at + 1)
        assert not info.get("forecast") and sum(info["excluded"].values()) == 1
        assert not (tmp_path / op.FILE).exists()


def test_relative_position_change_preserves_neutral_native_distribution_and_push():
    dist = dict(counts=[4, 7, 3, 2, 9, 1], games=2, scope="12", bo=3)
    native = (.49, .41, .10)
    evidence = dict(control_exposure=8, position_exposure=8)
    assert mm.relative_tails("lol", 7, native, evidence, dist) == pytest.approx(native)
    evidence["position_exposure"] = 8.5
    raised = mm.relative_tails("lol", 7, native, evidence, dist)
    assert raised[0] > native[0] and raised[2] > 0 and sum(raised) == pytest.approx(1.)
    data = mm.relative(op.estimate(8.5, control_exposure=8), 5)
    assert data["candidate"] == pytest.approx(5 * 8.5 / 8)


def test_dota_production_feedback_calls_position_trial(tmp_path, monkeypatch):
    import dota_feedback
    import dota_forecast_worker as worker
    from forecast_feedback import quality

    monkeypatch.setattr(worker.cap, "journal_dir", lambda: tmp_path)
    monkeypatch.setattr(worker, "_opponents", lambda *args: None)
    monkeypatch.setattr(dota_feedback, "cycle", lambda *args: {})
    monkeypatch.setattr(quality, "after_traces", lambda *args, **kwargs: None)
    now = time.time()
    monkeypatch.setattr(plan, "START", now - 60)
    doc, games = _dota()
    doc["made_at"] = op.iso(now - 1)
    doc["provenance"]["offer"]["listed_at"] = op.iso(now - 120)
    doc["start_utc"] = doc["dltv"]["series_start"] = doc["verified_start"] = op.iso(now + 7200)
    # Rebase historical clocks for this real-time worker fixture.
    offset = now - dota.T
    for g in games:
        for k in ("started_at", "ended_at", "observed_at", "lanes_available"):
            g[k] = op.iso(op.ts(g[k]) + offset)
    doc["provenance"]["player_history"]["source_read_at"] = op.iso(now - 3600)
    doc["provenance"]["roster"].update(available_at=op.iso(now - 600), source_read_at=op.iso(now - 500))
    with closing(sqlite3.connect(tmp_path / "forecasts.db")) as db:
        before = copy.deepcopy((doc, games))
        status = {}
        worker._feedback(status, db, games, [doc], None)
        assert status["position_trials"].get("forecast") == 1, status
        assert (doc, games) == before
        monkeypatch.setenv("SCOUT_DOTA_MATCHUP_1217", "0")
        next_status = {}
        worker._feedback(next_status, db, games, [doc], None)
        assert "position_trials" not in next_status


def test_bo1_absent_opponent_requires_separate_verified_empty_history(monkeypatch):
    from tests import test_cs2_new_opponent_1215 as absent
    monkeypatch.setattr(plan, "START", op.ts(bo1.NOW))
    res = absent.fixture()
    seeds, queue = bo1.run(res), []
    cs.first(queue, seeds, res, "control")
    assert queue == []
    absent.m.extend(seeds, 0, res, "control")
    cs.first(queue, seeds, res, "control")
    assert len(queue) == 1 and queue[0][3]["opponent_history"] == "verified_empty"
    res["grader_inputs"]["perf"]["lambda_kills"] += 1
    cs.first(queue, seeds, res, "control")
    assert len(queue) == 1
