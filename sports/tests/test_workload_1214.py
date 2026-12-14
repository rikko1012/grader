"""Pregame trials must not be a path to member grades."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from forecast_feedback import opportunity as op
from sports.new_sports import store, workload

BASE = op.ts("2026-12-16T12:00:00Z")
T = op.iso(BASE)
KICK = op.iso(BASE + 3600)
STATS = {"cbb": "points", "wnba": "pra", "nhl": "shots_on_goal", "cfb": "pass_cmp",
         "mlb": "hits", "cod": "kills", "valorant": "kills"}


def data(sport):
    maps = sport in ("cod", "valorant")
    period = "maps1_2" if maps else "full_game"
    i = dict(event_id=sport + ":z:next", player_id=sport + ":z:p", team_id=1,
             opponent_id=2, source_start=KICK, resolved=True)
    f = dict(status="ok", sport=sport, market=STATS[sport], forecast_at=T, platform="prizepicks",
             availability_mode="observed", identity=i, event_id=i["event_id"], player_id=i["player_id"],
             quote=dict(variant="standard", sides=["over", "under"], fresh=True), offer_id="o",
             period=period, quote_known_at=T, quote_hash="aa", start_at=KICK, line=9.5, version="v",
             prior=[dict(shrunk_rate=.47)], inputs_known_through=T, projection=10, artifact_sha256="a")
    rows = []
    for j in range(10):
        for k in ([1, 2] if maps else [0]):
            c = dict(completed=True, starter=j < 4, batting_order="100" if j < 4 else "900",
                     role="skater", map_position=k, map_name="B" if j > 4 else "A", agents=["J" if j > 4 else "K"],
                     title_id=3, mode="Hardpoint" if k == 1 else "Search & Destroy")
            stats = dict(pts=23-j, reb=4, ast=2, fga=17-j, fta=3, fouls=5 if j == 1 else 3, min=29-j,
                         minutes=12+j, pass_cmp=11+j, pass_att=23+j, shifts=14+j, hits=j%3,
                         plate_appearances=5-j%2, kills=(20-j if k == 1 else 7), rounds=14+j,
                         shots_on_goal=j%6)
            when = BASE - (j+1)*86400
            rows.append(dict(sport=sport, event_id=sport + ":z:" + str(j), player_id=i["player_id"],
                             scope="map" + str(k) if maps else "full_game", start=op.iso(when), team="one",
                             known_at=op.iso(when+8000), observed_at=op.iso(when+8000),
                             stats=stats, context=c))
    return f, rows


def outcome(s, status="win", y=12, t=4000):
    return workload.resolution(data(s)[0], dict(status=status, value=y, settled_at=op.iso(BASE+t)))


def test_protocol_and_times():
    assert op.digest(json.loads(Path("gradecore/opportunity_1214.json").read_text())) == op.PROTOCOL
    with pytest.raises(ValueError):
        op.ts("2026-12-14T22:00:00")


@pytest.mark.parametrize("sport", list(STATS))
def test_candidate_through_native_resolution(sport, tmp_path):
    f, rows = data(sport)
    p = workload.prediction(f, rows, 3)
    assert p["candidate"] > 0 and p["candidate"] != p["baseline"]
    bad = dict(rows[0], event_id="archive", known_at=op.iso(BASE+1), stats={"pts": 200, "min": 25})
    reverse = rows[::-1]+[bad, dict(rows[0], event_id=f["event_id"])]
    assert workload.prediction(f, reverse, 3) == p
    assert op.write(tmp_path, [p], clock=lambda: BASE+1)["forecast"] == 1
    assert op.write(tmp_path, [dict(p, revision="new", line=10)], clock=lambda: BASE+2)["repeat"] == 1
    with closing(op.reader(tmp_path)) as db:
        raw = db.execute("SELECT body,receipt FROM pairs").fetchone()
        record = op.verified(*raw)["forecasts"][0]
        assert record["line"] == 9.5 and record["revision"] == "aa"
        with pytest.raises(ValueError, match="changed"):
            op.verified(raw[0], "different")
    with closing(sqlite3.connect(tmp_path / op.FILE)) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM pairs")
    assert op.write(tmp_path, outcomes=[outcome(sport, t=20)], clock=lambda: BASE+5000)["outcome_timing"]
    assert op.write(tmp_path, outcomes=[outcome(sport)]*2, clock=lambda: BASE+5000)["same_outcome"]
    assert op.write(tmp_path, outcomes=[outcome(sport, "void", None, 4500)], clock=lambda: BASE+5000)["corrected"]
    assert op.write(tmp_path, outcomes=[outcome(sport)], clock=lambda: BASE+6000)["older_outcome"]
    with closing(op.reader(tmp_path)) as db:
        assert db.execute("SELECT actual FROM results ORDER BY id").fetchall() == [(12,), (None,)]


def test_starters_and_competition_rules():
    f, rows = data("mlb")
    f["market"] = "pitcher_strikeouts"
    for j, row in enumerate(rows):
        row["stats"].update(pitch_count=95-j, pitcher_strikeouts=9, batters_faced=19+j)
        row["context"]["pitcher_started"] = j >= 2
    b = workload.candidate(f, rows)
    assert b["evidence"]["starts"] == 8
    rows[0]["stats"]["pitch_count"] = 1000
    assert workload.candidate(f, rows)["candidate"] == b["candidate"]
    f, rows = data("nhl")
    f["market"] = "saves"
    for j, row in enumerate(rows):
        row["stats"].update(shots_against=29, saves=25)
        row["context"]["role"] = "goalie"
    assert workload.candidate(f, rows)["missing"] == "goalie_starts_unconfirmed"
    for r in rows[:4]:
        r["context"]["goalie_started"] = True
    assert workload.candidate(f, rows)["evidence"]["starts"] == 4
    f, rows = data("cod")
    assert workload.candidate(f, rows, title=1)["missing"]
    pos = workload.candidate(f, rows, title=3)["evidence"]["positions"]
    assert [p["mix"] for p in pos] == [{"Hardpoint": 1}, {"Search & Destroy": 1}]


def test_prospective_only(tmp_path, monkeypatch):
    f, rows = data("cbb")
    for val in ({"sides": ["over"]}, {"variant": "goblin"}, {"fresh": False}):
        assert workload.prediction(dict(f, quote={**f["quote"], **val}), rows, None) is None
    assert workload.prediction(dict(f, availability_mode="replay_event_start"), rows, None) is None
    assert workload.prediction(dict(f, inputs_known_through=KICK), rows, None) is None
    assert workload.prediction(dict(f, quote_known_at=op.iso(BASE-1900)), rows, None) is None
    with pytest.raises(ValueError, match="prospective"):
        workload.prediction(dict(f, forecast_at=op.REGISTERED, quote_known_at=op.REGISTERED,
                                 inputs_known_through=op.REGISTERED, start_at=op.REGISTERED), rows, None)
    p = workload.prediction(f, rows, 3)
    assert op.write(tmp_path, [p], clock=lambda: BASE-1)["outside_window"]
    assert op.write(tmp_path, [p], clock=lambda: BASE+3600)["late"]
    monkeypatch.setenv("SCOUT_OPPORTUNITY_TRIALS", "0")
    assert op.write(tmp_path, [p]) == {}
    monkeypatch.setenv("SCOUT_OPPORTUNITY_TRIALS", "1")
    monkeypatch.setattr(op, "MIN_FREE", 10**18)
    assert op.write(tmp_path, [p])["paused"] == "disk_reserve"


def test_worker_uses_store_asof(tmp_path, monkeypatch):
    f, rows = data("cbb")
    db = tmp_path / "cbb" / "history.db"
    store.append(db, rows)
    save = op.write
    monkeypatch.setattr(op, "write", lambda *a: save(*a, clock=lambda:BASE+1))
    report = workload.submit(tmp_path, [(f, None)], [])
    assert report.get("forecast") == 1, report
    assert workload.submit(tmp_path, [(f, None)], [], budget=0)["excluded"]["budget:cbb"] == 1


def _add_forecast(tmp_path, source="wall", sport="cbb"):
    from sports.new_sports import forecast
    f, rows = data(sport)
    f.update(version=forecast.VERSION, artifact_sha256=forecast.ARTIFACT_SHA256, evidence="prospective",
             inputs_hash="inputs-a", shadow={"clock":source,"title_id":3})
    store.append(tmp_path / sport / "history.db", rows)
    assert forecast.capture(tmp_path / forecast.DB_NAME, f, captured_at=op.iso(BASE+1)) == "inserted"
    return f


def test_lost_work_recovers_without_replay_or_forged_capture_time(tmp_path):
    from sports.new_sports import workload_recovery as retry, settle
    f = _add_forecast(tmp_path)
    assert not retry.recover(tmp_path, budget=0)
    run = lambda at:retry.recover(tmp_path,budget=4,clock=lambda:BASE+at)
    assert run(25)["capture"]["forecast"] == 1
    assert not run(60)["capture"]
    with closing(op.reader(tmp_path)) as db:
        batch = op.verified(*db.execute("SELECT body,receipt FROM pairs").fetchone())
    row, = batch["forecasts"]
    assert op.ts(row["issued"]) == BASE+25 and row["baseline_at"] == f["forecast_at"]
    receipt = dict(settle_version=settle.VERSION,
                   sport="cbb",platform=f["platform"],offer_id=f["offer_id"],line=f["line"],
                   event_id=f["event_id"],player_id=f["player_id"],stat=f["market"],scope=f["period"],
                   side="over",value=13,status="win",settled_at=op.iso(BASE+4500),
                   outcome=1,revisions=[],reason=None,rule=None,
                   shadow=dict(clock="wall",forecast_inputs_hash=f["inputs_hash"]))
    path = tmp_path / settle.DB_NAME
    settle.record(path,receipt)
    assert run(4600)["results"]["settled"] == 1
    settle.record(path,dict(receipt,settled_at=op.iso(BASE+5000),value=15))
    assert run(7000)["results"]["corrected"] == 1
    settle.record(path,dict(receipt,settled_at=op.iso(BASE+7100),player_id="changed",value=99))
    assert run(9000)["results"]["rejected"] == 1
    with closing(op.reader(tmp_path)) as db:
        assert db.execute("SELECT actual FROM results ORDER BY id").fetchall() == [(13,),(15,)]


@pytest.mark.parametrize("clock,age", [("supplied",60), ("wall",1801), ("wall",3700)])
def test_workload_retry_refuses_fake_clock_or_old_receipt(tmp_path,clock,age):
    from sports.new_sports import workload_recovery as retry
    _add_forecast(tmp_path,clock)
    report = retry.recover(tmp_path,budget=3,clock=lambda:BASE+age)
    assert not report["capture"].get("forecast")
    with closing(op.reader(tmp_path)) as db:
        assert db.execute("SELECT count(*) FROM pairs").fetchone()[0] == 0


def test_same_day_import_does_not_backdate_a_box_score():
    f, rows = data("cbb")
    assert workload.candidate(f, [dict(r,imported_at=op.iso(BASE+1)) for r in rows])["candidate"] is None

@pytest.mark.parametrize("sport", list(STATS))
def test_raw_private_probability_uses_full_pmf_on_each_sport(sport):
    f, rows = data(sport)
    f.update(pmf=[1/81]*81, outcome_probs=dict(over=71/81,under=10/81,push=0))
    row = workload.prediction(f,rows,3)
    assert row["tail_method"]=="pmf_workload" and "tail_missing" not in row
    assert 0 < row["raw_candidate_over"] < 1 and row["raw_candidate_push"] == 0
    assert row["raw_baseline_over"] == pytest.approx(71/81)
    f["outcome_probs"].update(over=.4,under=.6)
    bad = workload.prediction(f,rows,3)
    assert bad["candidate"] == row["candidate"] and bad["tail_missing"] == "baseline_pmf_mismatch"
