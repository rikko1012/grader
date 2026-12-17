"""Check LoL positioning against verified pregame player and opponent identities."""
from contextlib import closing
import json
import time

import pytest

from forecast_feedback import esports_trial_1217 as plan, moba_league as lm, opportunity as op
from lol import history
from lol.center import forecast, store, role_pressure
from lol.tests import test_map_exposure_1215 as league
from tests.moba_exposure_fixture import enabled as enabled, read  # noqa: PLC0414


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
