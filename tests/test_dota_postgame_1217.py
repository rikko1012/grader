"""Postgame DLTV research only. Exercise real pregame pairs, immutable journals and report gates."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3

import pytest

import dota_forecast_worker as worker
from forecast_feedback import dota_duration as duration, dota_postgame as final
from forecast_feedback import event_clock, esports_single, opportunity as op, workload_evidence
from scripts import opportunity_report
from tests import test_esports_single_1214 as single_fixtures, test_dota_duration_1214 as fixtures

T = fixtures.T
NOW = T + 4 * 3600


class Cursor:
    def __init__(self, rows):
        self.rows = rows
        self.called = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def execute(self, sql, args=()):
        if sql.startswith("SET LOCAL statement_timeout="):
            assert 0 < int(sql.split("=")[1]) <= 350
            return
        assert sql == final.SQL and "g.started_at" in sql and "s.status='finished'" in sql
        assert "is_remake" in sql and "forfeit" in sql and "LIMIT 11" in sql
        assert args == ([417], 41)
        self.called += 1

    def fetchall(self):
        return deepcopy(self.rows)


def source():
    records, history = [], []
    for n in (1, 2):
        box = [[i, 1 if i <= 5 else 2, i+4, i+3, i+1] for i in range(1,11)]
        match = dict(series_id=417, number=n, map_id=100+n, best_of=3,
                     ended_at=op.iso(T+10800), winner_team_id=1, duration_seconds=3000)
        records.append(dict(match, team1_id=1, team2_id=2, score1=2, score2=0,
                            started_at=op.iso(T+3600+4200*(n-1)), series_start=op.iso(T+3604),
                            scraped_at=op.iso(T+11000), status="finished", abnormal=False, scoreboard=box))
        history.append(dict(match, started_at=op.iso(T+3604), timing_verified=n == 2,
                            observed_at=op.iso(T+11000), maps_played=2, radiant_team_id=1, dire_team_id=2,
                            players=[dict(zip(("player_id","team_id","kills","deaths","assists"),p)) for p in box]))
    return history, records


def seed(folder, single=False, *, made=T, line=10.5, stat="Kills"):
    doc, ps = single_fixtures.dota() if single else fixtures.fixture()
    for p in ps:
        p["team_id"] = 1 if p["player_id"] <= 5 else 2
    doc.update(dltv=dict(doc["dltv"], series_id=417, team_id=1), made_at=op.iso(made))
    doc["identity"].update(line=line,stat=stat)
    doc["provenance"]["offer"]["listed_at"] = op.iso(made-1)
    if single:
        doc["one_way_source"].update(line=line, stat=stat)
    saved = {k:v for k,v in doc.items() if k not in ("id","roles","lineup","verified_start","one_way_source")}
    saved.update(kind="dota_prematch_forecast_v1",
                 inputs={"lineup":[[str(p["player_id"]), str(p["team_id"]), p["role"]] for p in ps]})
    saved["id"] = op.digest(saved)
    doc.update(id=saved["id"],lineup=[(p["player_id"],p["team_id"]) for p in ps])
    games = [fixtures.game(ps,j) for j in range(12)]
    with closing(sqlite3.connect(folder/"forecasts.db")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS forecasts(id TEXT PRIMARY KEY,series_id TEXT,body TEXT)")
        db.execute("INSERT INTO forecasts VALUES (?,?,?)",(doc["id"],"417",json.dumps(saved)))
        counts = duration.observe(folder,db,games,[doc],single=single,clock=lambda:made+1)
        assert counts["forecast"] == 1
    return doc


def ledger(folder):
    with closing(op.reader(folder)) as con:
        return con.execute("SELECT ref,status,actual,available,observed FROM results ORDER BY id").fetchall()


@pytest.mark.parametrize("single", [False, True])
@pytest.mark.parametrize("stat,expected", [("Kills",10),("Assists",4),("Deaths",8),("Kills + Assists",14)])
def test_finished_reconfirmation_keeps_exact_scope_and_clock(tmp_path,monkeypatch,single,stat,expected):
    monkeypatch.setenv("RENDER_SERVICE_ID","fixture")
    doc = seed(tmp_path,single,stat=stat,line=expected)
    folder = tmp_path/esports_single.STORE if single else tmp_path
    history, rows = source()
    prior = deepcopy(history)
    saved = (tmp_path/"forecasts.db").read_bytes()
    with closing(op.reader(folder)) as db:
        initial = db.execute("SELECT * FROM pairs").fetchall()
    with closing(sqlite3.connect(tmp_path/"forecasts.db")) as con:
        duration.observe(tmp_path,con,history,[],single=single,clock=lambda:NOW-1)
    assert not ledger(folder)
    assert final.observe(Cursor(rows),tmp_path,history,clock=lambda:NOW)["settled"] == 1
    assert history == prior and history[0]["timing_verified"] is False
    assert (tmp_path/"forecasts.db").read_bytes() == saved
    assert ledger(folder) == [(op.digest(["dota",doc["id"]]),"played",expected,NOW,NOW)]
    with closing(op.reader(folder)) as db:
        assert db.execute("SELECT * FROM pairs").fetchall() == initial
        evidence, digest = db.execute("SELECT doc,digest FROM dota_final_observations JOIN dota_final_boards USING(digest)").fetchone()
        assert op.digest(json.loads(evidence)) == digest
        assert json.loads(evidence)["read"] == NOW
    basis = "single" if single else "production"
    code, page = workload_evidence.response(tmp_path,"dota",{"basis":basis})
    assert code == 200
    f, = page["rows"]
    assert f["result"]["timing"]["source"]["start"] == op.iso(T+3600)
    assert event_clock.confirmed(f,f["result"])
    report = opportunity_report.evaluate([page],now=NOW+1)
    assert not report["automatic_release"] and report["groups"][0]["played"] == 1


def test_corrections_and_replays_are_append_only(tmp_path):
    seed(tmp_path)
    h, r = source()
    assert final.observe(Cursor(r), tmp_path, h, clock=lambda:NOW)["settled"] == 1
    assert final.observe(Cursor(r), tmp_path, h, clock=lambda:NOW+50)["same_outcome"] == 1
    assert len(ledger(tmp_path)) == 1
    previous = deepcopy((h,r))
    r[1]["scoreboard"][0][2] = h[1]["players"][0]["kills"] = 0
    for x in r:
        x["scraped_at"] = op.iso(NOW+70)
    h[0]["observed_at"] = op.iso(NOW+70)
    assert final.observe(Cursor(r), tmp_path, h, clock=lambda:NOW+100)["corrected"] == 1
    assert final.observe(Cursor(previous[1]), tmp_path, previous[0], clock=lambda:NOW+150)["revision_conflict"] == 1
    assert [v[2] for v in ledger(tmp_path)] == [10,5]
    with closing(sqlite3.connect(tmp_path/op.FILE)) as c:
        assert c.execute("SELECT count(*) FROM dota_final_observations").fetchone()[0] == 2
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("DELETE FROM dota_final_observations")


@pytest.mark.parametrize("defect", [
    "remake","forfeit","duplicate_map","no_result","development_clock","future_fetch","future_map",
    "stale","absent","sub","replaced_both","wrong_team","wrong_event","no_start","no_kills",
    "overlap","clock_disagrees","missing_game","wrong_winner","roster_change","request_overflow",
    "bad_key","missing_map","forecast_digest","conflicting_proof","no_proof","clock_disabled",
    "no_scope","native_path","opportunity_off","postgame_off","over_budget","low_disk",
])
def test_abstains_instead_of_guessing(tmp_path,monkeypatch,defect):
    seed(tmp_path)
    h, r = source()
    if defect == "remake": r[1]["abnormal"] = True
    if defect == "forfeit": r[1]["status"] = "forfeit"
    if defect == "duplicate_map": r.append(r[0])
    if defect == "no_result": r[0]["score1"] = None
    if defect == "development_clock": r[0]["series_start"] = op.iso(T+3700)
    if defect == "future_fetch": r[1]["scraped_at"] = op.iso(NOW+1)
    if defect == "future_map": r[0]["started_at"] = op.iso(NOW+1)
    if defect == "stale": h[1]["players"][0]["kills"] += 1
    if defect == "absent": r[0]["scoreboard"].pop(0)
    if defect == "sub": r[1]["scoreboard"][0][0] = h[1]["players"][0]["player_id"] = 100
    if defect == "replaced_both":
        for i in range(2):
            r[i]["scoreboard"][2][0] = h[i]["players"][2]["player_id"] = 100
    if defect == "wrong_team": r[1]["team2_id"] = 3
    if defect == "wrong_event": r[0]["series_id"] = 418
    if defect == "no_start": r[0]["started_at"] = None
    if defect == "no_kills": r[1]["scoreboard"][0][2] = h[1]["players"][0]["kills"] = None
    if defect == "overlap": r[1]["started_at"] = op.iso(T+3900)
    if defect == "clock_disagrees": h[0]["started_at"] = op.iso(T+9800)
    if defect == "missing_game": r.pop()
    if defect == "wrong_winner": r[1]["winner_team_id"] = h[1]["winner_team_id"] = 2
    if defect == "roster_change": r[1]["scoreboard"][0][1] = 2
    if defect == "request_overflow": r *= 30
    if defect == "bad_key":
        with closing(sqlite3.connect(tmp_path/op.FILE)) as c, c:
            c.execute("UPDATE pending SET ref='different'")
    if defect == "missing_map": h.pop()
    if defect == "forecast_digest":
        with closing(sqlite3.connect(tmp_path/"forecasts.db")) as c, c:
            c.execute("UPDATE forecasts SET body=replace(body,'417','418')")
    if defect == "conflicting_proof":
        g = dict(h[0],timing_verified=True)
        assert event_clock.game_clocks(tmp_path,"dota",[g],clock=lambda:NOW-1)==1
    if defect == "no_proof": monkeypatch.setattr(event_clock,"_persist",lambda *args,**kwargs:0)
    if defect == "clock_disabled": monkeypatch.setenv("SCOUT_OPPORTUNITY_CLOCKS","0")
    if defect == "no_scope": h[1]["number"] = r[1]["number"] = 3
    if defect == "native_path": h[0]["timing_verified"] = True
    if defect == "postgame_off": monkeypatch.setenv("SCOUT_DOTA_POSTGAME","0")
    if defect == "opportunity_off": monkeypatch.setenv("SCOUT_OPPORTUNITY_DOTA","0")
    if defect == "over_budget": monkeypatch.setattr(final,"BUDGET",-1)
    if defect == "low_disk": monkeypatch.setattr(op,"MIN_FREE",10**18)
    if defect == "over_budget":
        with pytest.raises((sqlite3.OperationalError,TimeoutError)):
            final.observe(Cursor(r),tmp_path,h,clock=lambda:NOW)
    else:
        final.observe(Cursor(r),tmp_path,h,clock=lambda:NOW)
    assert not ledger(tmp_path)


def test_worker_uses_original_read_only_connection_and_still_returns_maps(tmp_path,monkeypatch):
    import dota_projection_data
    seed(tmp_path)
    history, rows = source()
    cur = Cursor(rows)
    class Conn:
        done = False
        def cursor(self,**kwargs):
            return cur
        def close(self):
            self.done = True
    conn = Conn()
    monkeypatch.setattr(worker.cap,"ro_connect",lambda:conn)
    monkeypatch.setattr(worker.cap,"journal_dir",lambda:tmp_path)
    monkeypatch.setattr(dota_projection_data,"export_maps",lambda *args:history)
    observe = final.observe
    monkeypatch.setattr(final,"observe",lambda *args:observe(*args,clock=lambda:NOW))
    assert worker.read_maps() is history and cur.called == 0
    status = {}
    assert worker.read_maps(status=status) is history
    assert status["postgame_trials"]["settled"] == 1 and cur.called == 1 and conn.done
    def timeout(*args):
        raise TimeoutError()
    monkeypatch.setattr(final,"observe",timeout)
    assert worker.read_maps(status=status) is history
    assert status["postgame_trials"] == {"error":"TimeoutError"}

def test_several_markets_on_one_series_share_one_audit_copy(tmp_path):
    seed(tmp_path)
    seed(tmp_path,stat="Assists")
    history,rows = source()
    assert final.observe(Cursor(rows),tmp_path,history,clock=lambda:NOW)["settled"] == 2
    with closing(op.reader(tmp_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM dota_final_boards").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM dota_final_observations").fetchone()[0] == 2


def test_late_seal_is_not_eligible_even_when_schedule_appears_later(tmp_path):
    seed(tmp_path)
    history,rows = source()
    history[0]["started_at"] = history[1]["started_at"] = op.iso(T+4)
    rows[0]["series_start"] = rows[1]["series_start"] = op.iso(T+4)
    rows[0]["started_at"] = op.iso(T+1)
    assert final.observe(Cursor(rows),tmp_path,history,clock=lambda:NOW)["unmatched_receipt"] == 1
    assert not ledger(tmp_path)


def test_mutable_pointer_is_insufficient(tmp_path):
    seed(tmp_path)
    history, rows = source()
    with closing(sqlite3.connect(tmp_path/op.FILE)) as db, db:
        rid = json.loads(db.execute("SELECT locator FROM pending").fetchone()[0])[0]
        db.execute("UPDATE pending SET locator=?",(json.dumps([rid,"9999"]),))
    assert final.observe(Cursor(rows),tmp_path,history,clock=lambda:NOW)["invalid_receipt"] == 1
    assert not ledger(tmp_path)
