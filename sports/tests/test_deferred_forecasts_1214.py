"""Repair tests for the private forecast ledger and queue."""

from contextlib import closing
import json
import sqlite3

from forecast_feedback import workload_evidence as evidence
from scripts.opportunity_report import _timing_groups
from sports.model import fwdrec, nop1, trial_queue
from sports import store
from sports.tests import test_fwd1214 as fixture
from sports.tests.test_fwd1214 import hist as hist, news_nba as news_nba


def test_timestamp_only_reissue_preserves_first_record(tmp_path, monkeypatch, hist, news_nba):
    rec, items, events, hcon, logs = fixture._harness(tmp_path, monkeypatch, hist, news_nba, 5)
    original = store.get(None, "sm1")
    assert rec.market("points", items, events) == 5
    before = rec.con.execute("SELECT row_json FROM nmr1_rows").fetchall()
    original.forecast_id = "different-native-id"
    original.forecast_at = "2026-03-17T20:00:04Z"
    assert rec.market("points", items, events) == 0 and rec.c["unchanged"] == 5
    # Also recognize a previous release's frozen hash without changing its row.
    rec.con.execute("UPDATE nmr1_last SET content_sha='previous_key'")
    assert rec.market("points", items, events) == 0 and rec.c["unchanged"] == 10
    assert rec.con.execute("SELECT row_json FROM nmr1_rows").fetchall() == before
    assert rec.con.execute("SELECT count(*) FROM fwd_pending").fetchone()[0] == 5
    original.projection_mean = 20.4
    assert rec.market("points", items, events) == 5, rec.error
    original.p_push = 0.02
    assert rec.market("points", items, events) == 5
    row = json.loads(before[0][0])
    for k, v in (
        ("revision", "42"),
        ("candidate_version", "new"),
        ("flags", ["new"]),
        ("cal_mi_on", "different"),
        ("raw_baseline_over", 0.5),
        ("quote", {}),
        ("line", 32),
        ("baseline", 16),
        ("candidate", -10),
    ):
        assert fwdrec._forecast_content(dict(row, **{k: v})) != fwdrec._forecast_content(row)
    monkeypatch.setenv("SPORTS_NMR1_MAX_ROWS", "15")
    original.projection_mean = 23.1
    assert rec.market("points", items, events) == 0
    report = rec.close()
    assert report["capacity"]["state"] == "full" and report["capacity"]["rows"] == 15
    assert logs[-1]["batch_skips"] == 5
    hcon.close()


def test_old_missing_component_late_zero_and_fairness(tmp_path, monkeypatch, hist, news_nba):
    rec, items, events, hcon, _ = fixture._harness(tmp_path, monkeypatch, hist, news_nba, 3)
    assert rec.market("points", items, events) == 3
    rec.close()
    hcon.close()
    # Use the same SQLite event key and lookup function as the live path.
    monkeypatch.undo()
    db = tmp_path / "shadow.db"
    with store.opened(tmp_path / "canonical.db") as con:
        L = fixture.LEAGUES["nba"]
        fixture._event(con, L, "nba", "scheduled", "2026-03-18T01:55:00Z")
        fixture._event(con, L, "nba", "final", "2026-03-18T04:45:00Z")
        with closing(sqlite3.connect(db)) as rc:
            frozen = rc.execute("SELECT row_json FROM nmr1_rows ORDER BY row_id").fetchall()
        assert fwdrec._event_facts(con, json.loads(frozen[0][0])["event"])["status"] == "final"
        eid = json.loads(frozen[0][0])["player"].rsplit(":", 1)[-1]
        fixture._stat(con, "nba", fixture.EVN, eid, "ast", 2.0, "2026-03-18T04:45:00Z")
        run = lambda now, n: fwdrec.settle(con, now=now, path=db, max_rows=n)
        assert run("2026-03-18T05:00:00Z", 1)["waiting"] == {"stat_missing": 1}
        assert run("2026-03-18T05:00:00Z", 1)["waiting"] == {"stat_missing": 1}
        old = run("2026-03-30T05:00:00Z", 10)
        assert old["gave_up"] == 3 and old["played"] == 0
        status, report = evidence.response(db.parent, "nba", {})
        assert status == 200
        assert all(
            r["follow_up"]["daily"] and r["follow_up"]["reason"] == "stat_missing" and r["result"] is None
            for r in report["rows"]
        )
        fixture._stat(con, "nba", fixture.EVN, eid, "pts", 0.0, "2026-03-30T06:00:00Z")
        assert not run("2026-03-30T08:00:00Z", 100)["played"]
        aged = run("2026-03-31T08:00:00Z", 100)
        assert aged["played"] == 1 and aged["requeued"] == 3 and not aged["errors"]
        assert not run("2026-04-01T09:00:00Z", 100)["played"]
    with closing(sqlite3.connect(db)) as rc:
        assert rc.execute("SELECT row_json FROM nmr1_rows ORDER BY row_id").fetchall() == frozen
        assert trial_queue.counts(rc) == {"nmr1": 2}
        (result,) = rc.execute("SELECT result_json FROM fwd_results").fetchall()
        assert json.loads(result[0])["actual"] == 0.0 and json.loads(result[0])["status"] == "played"


def test_private_line_control_does_not_enter_live_model_queue(tmp_path):
    with closing(fwdrec.db("nop1", tmp_path / "shadow.db")) as con:
        con.executescript(nop1.EXTRA_SCHEMA)
        past = "2026-12-16T00:00:00Z"
        latest = "2026-12-18T00:00:00Z"
        for n in range(39):
            trial_queue.defer(con, "nop1", str(n), "event", past, "stat_missing", past, aged=True)
        assert trial_queue.restore(con, latest, 1000) == 0
        assert trial_queue.restore(con, latest, 0, line=True) == 0
        assert trial_queue.restore(con, latest, 1000, line=True) == 32
        assert not trial_queue.events(con, latest, 60)
        assert trial_queue.events(con, latest, 60, line=True) == ["event"]
        assert len(trial_queue.pending(con, "event", latest, 12, line=True)) == 12
        assert not con.execute("SELECT count(*) FROM fwd_pending").fetchone()[0]


def test_timing_groups_are_visible_separately():
    data = [
        (
            {"candidate": 4, "baseline": 3, "line": 2, "event": "a"},
            {"verified": True, "status": "played", "actual": 4},
        ),
        (
            {"candidate": 5, "baseline": 4, "line": 6, "event": "b"},
            {"verified": False, "status": "played", "actual": 1},
        ),
        ({"event": "b"}, {"verified": False, "status": "void"}),
        ({"event": "c"}, None),
    ]
    g = _timing_groups(data)
    assert g["verified"]["errors"]["candidate"]["mae"] == 0
    assert g["unconfirmed"]["errors"]["candidate"]["mae"] == 4
    assert g["unconfirmed"]["voids"] == 1
