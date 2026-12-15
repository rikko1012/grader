"""The 15-minute scoreboard pass must not replay all four days or manufacture a final."""

import argparse
import json
from dataclasses import replace

import pytest
from sports import worker, config, store, espn
from sports.tests import helpers as h
from sports.tests.test_fwd1214 import hist as hist, news_nba as news_nba
from sports.tests.test_audit1128_sportsettle import _fake_espn, _settled

GAME = "nba:espn:1"
ARG = argparse.Namespace(leagues=["nba"], since=None, no_post=True, bucket_min=60)


@pytest.fixture
def tick(monkeypatch):
    clock = ["2026-10-24T01:04:00Z"]
    monkeypatch.setenv("SPORTS_INGEST", "1")
    monkeypatch.delenv("SPORTS_FAST_FINALS_1214", raising=False)
    monkeypatch.delenv("SPORTS_FORECAST", raising=False)
    monkeypatch.setattr(worker, "now_utc", lambda: clock[0])
    bucket = worker.bucket
    monkeypatch.setattr(worker, "bucket", lambda m: bucket(m, worker.parse_utc(clock[0])))
    return clock


def stages():
    return json.loads((config.DATA_DIR / "settle_stages.json").read_text())


def test_live_then_final_then_correction_within_hour(tick, monkeypatch):
    scores = {GAME: 24.0}
    _fake_espn(monkeypatch, scores)
    calls = []
    final = [False]

    def get(lg, eid, refresh=False):
        calls.append((eid, refresh))
        return {"completed": final[0]}, None

    monkeypatch.setattr(espn, "summary_and_raw", get)
    with store.opened() as db:
        store.put(db, h.event(status="in_progress"))
        store.put(db, h.offer(oid="pp:fast"))
        # First pass is the normal hourly one.
        assert worker.cmd_settle(ARG, db)["nba"]["state"] == "done"
        assert not _settled(db, "pp:fast")
        tick[0] = "2026-10-24T01:19:00Z"
        final[0] = True
        worker.cmd_settle(ARG, db)
        assert len(_settled(db, "pp:fast")) == 2
        assert stages()["recent_finals"]["nba"]["finals"] == 1
        assert calls == [("1", False), ("1", True)]
        worker.cmd_settle(ARG, db)
        assert len(calls) == 2
        # No extra fetch for a settled event, even in a new 15-minute slot.
        tick[0] = "2026-10-24T01:40:00Z"
        scores[GAME] = 9.0
        worker.cmd_settle(ARG, db)
        assert len(calls) == 2 and all(s.source_value == 24 for s in _settled(db, "pp:fast"))
        # Full hourly correction still runs and appends revised evidence.
        tick[0] = "2026-10-24T02:05:00Z"
        worker.cmd_settle(ARG, db)
        assert len(calls) == 3
        rows = _settled(db, "pp:fast")
        assert sorted(s.source_value for s in rows) == [9, 9, 24, 24]
        assert all(s.source_value == 9 for s in rows if s.revision == max(x.revision for x in rows))
        assert db.execute("SELECT count(1) FROM records WHERE kind='settlement'").fetchone()[0] == 4


@pytest.mark.parametrize(
    "missing", ["not_final", "no_box", "off", "no_offer", "just_started", "old", "postponed", "cancelled"]
)
def test_quick_route_needs_current_evidence_and_does_not_read_history(tick, monkeypatch, missing):
    values = {} if missing == "no_box" else {GAME: 14.0}
    _fake_espn(monkeypatch, values)
    calls = []

    def get(lg, eid, refresh=False):
        calls.append(eid)
        return {"completed": missing != "not_final"}, None

    monkeypatch.setattr(espn, "summary_and_raw", get)
    with store.opened() as db:
        worker.cmd_settle(ARG, db)
        start = {"just_started": "2026-10-24T01:18:00Z", "old": "2026-10-22T03:00:00Z"}.get(missing, h.START)
        status = (
            missing
            if missing in ("postponed", "cancelled")
            else "final"
            if missing == "not_final"
            else "in_progress"
        )
        store.put(db, h.event(status=status, start=start))
        if missing != "no_offer":
            store.put(db, h.offer(oid="pp:try", listed_start_utc=start))
        if missing == "off":
            monkeypatch.setenv("SPORTS_FAST_FINALS_1214", "0")
        monkeypatch.setattr(worker, "_settled_events", lambda *a: pytest.fail("full scan"))
        tick[0] = "2026-10-24T01:19:00Z"
        worker.cmd_settle(ARG, db)
        assert calls == (["1"] if missing in ("not_final", "no_box") else [])
        assert not _settled(db, "pp:try")
        assert not db.execute("SELECT 1 FROM records WHERE kind='stat'").fetchone()


def test_new_finals_do_not_swallow_next_league_on_timeout(tick, monkeypatch):
    seen = []

    def run(self, key, job, fn):
        seen.append(key)
        return (
            {"state": "failed", "still_running": True}
            if "recent" in key
            else {"state": "skipped", "result": {}}
        )

    monkeypatch.setattr(worker.Jobs, "run", run)
    with store.opened() as db:
        both = argparse.Namespace(since=None, leagues=["nba", "nfl"], no_post=True, bucket_min=60)
        r = worker.cmd_settle(both, db)
    assert r["still_running"] and r["nfl"]["state"] == "not_run"
    assert all("nfl" not in b for b in seen)


def test_candidate_bound_and_final_first(tick, monkeypatch):
    calls = []

    def get(lg, eid, refresh=False):
        calls.append(eid)
        return {"completed": False}, None

    monkeypatch.setattr(espn, "summary_and_raw", get)
    with store.opened() as db:
        worker.cmd_settle(ARG, db)
        for i in range(9):
            eid = f"nba:espn:{i}"
            store.put(db, h.event(eid=eid, status="final" if i == 8 else "in_progress"))
            store.put(db, h.offer(oid=f"pp:{i}", event_id=eid))
        tick[0] = "2026-10-24T01:20:00Z"
        worker.cmd_settle(ARG, db)
        assert 1 <= len(calls) <= 6 and calls[0] == "8"
        assert stages()["recent_finals"]["nba"]["candidates"] == 9


def test_nfl_quick_game_and_no_made_up_stats(tick, monkeypatch):
    args = argparse.Namespace(since=None, leagues=["nfl"], no_post=True, bucket_min=60)
    calls = []

    def get(lg, eid, refresh=False):
        calls.append((lg["key"], eid, refresh))
        return {"completed": False}, None

    monkeypatch.setattr(espn, "summary_and_raw", get)
    with store.opened() as db:
        worker.cmd_settle(args, db)
        store.put(db, replace(h.event(), league="nfl", event_id="nfl:espn:53"))
        store.put(db, h.offer(oid="pp:53", league="nfl", event_id="nfl:espn:53", stat="pass_yds"))
        tick[0] = "2026-10-24T01:20:00Z"
        worker.cmd_settle(args, db)
        assert calls == [("nfl", "53", True)]
        assert not _settled(db, "pp:53")


def test_bounded_comparison_wakeup_respects_switches_and_isolates_failures(tick, monkeypatch):
    from sports.model import fwdrec

    _fake_espn(monkeypatch, {GAME: 22.0})
    calls = []

    def broken(scon, **kw):
        calls.append(kw)
        assert not scon.in_transaction
        raise RuntimeError("never show this error in diagnostics")

    monkeypatch.setattr(fwdrec, "settle", broken)
    monkeypatch.setenv("SPORTS_FORECAST", "1")
    monkeypatch.setenv("SPORTS_FWD_SETTLE", "1")
    with store.opened() as db:
        store.put(db, h.event())
        store.put(db, h.offer(oid="pp:w"))
        r = worker.cmd_settle(ARG, db)
        assert r["nba"]["state"] == "done" and len(_settled(db, "pp:w")) == 2
        assert len(calls) == 1 and 0 < calls[0]["budget_s"] <= 10
        assert stages()["after_final"]["error"] == "RuntimeError"
        assert "never show" not in str(stages())
        worker.cmd_settle(ARG, db)
        assert len(calls) == 1
        tick[0] = "2026-10-24T02:04:00Z"
        monkeypatch.setenv("SPORTS_FWD_SETTLE", "0")
        worker.cmd_settle(ARG, db)
        assert len(calls) == 1


def test_targeted_only_same_immutable_forecast_and_real_zero(tmp_path, monkeypatch, hist, news_nba):
    from sports.model import fwdrec
    from sports.tests import test_fwd1214 as data
    import sqlite3
    from contextlib import closing

    path = tmp_path / "shadow.db"
    with monkeypatch.context() as m:
        rec, items, events, hc, _ = data._harness(tmp_path, m, hist, news_nba, 3)
        assert rec.market("points", items, events) == 3
        rec.close()
        hc.close()
    with closing(sqlite3.connect(path)) as rc, store.opened(tmp_path / "canonical.db") as con:
        before = rc.execute("SELECT row_json FROM nmr1_rows ORDER BY row_id").fetchall()
        row = json.loads(before[0][0])
        k = row["player"].rsplit(":", 1)[-1]
        lg = data.LEAGUES["nba"]
        data._event(con, lg, "nba", "scheduled", "2026-03-18T01:55:00Z")
        data._event(con, lg, "nba", "final", "2026-03-18T04:45:00Z")
        data._stat(con, "nba", data.EVN, k, "pts", 0.0, "2026-03-18T04:45:00Z")

        def run(ids, **kw):
            return fwdrec.settle(con, now="2026-03-18T05:01:00Z", path=path, only_events=ids, **kw)

        assert not run(["nba:espn:other"])["played"]
        assert not run([row["event"]], max_events=0)["played"]
        assert not run([row["event"]], max_rows=0)["played"]
        assert not run([])["played"]
        assert rc.execute("SELECT COUNT(*) FROM trial_wait").fetchone()[0] == 0
        a = run([row["event"], row["event"]])
        assert a["played"] == a["events"] == 1 and a["waiting"] == {"stat_missing": 2} and not a["errors"]
        assert run([row["event"]])["played"] == 0
        assert json.loads(rc.execute("SELECT result_json FROM fwd_results").fetchone()[0])["actual"] == 0
        assert before == rc.execute("SELECT row_json FROM nmr1_rows ORDER BY row_id").fetchall()
        assert rc.execute("SELECT count(*) FROM fwd_pending").fetchone()[0] == 2


def test_standalone_and_backfills_always_use_original_jobs(tick, monkeypatch):
    seen = []

    def run(self, key, job, fn):
        seen.append(key)
        return {"state": "skipped", "result": {}}

    monkeypatch.setattr(worker.Jobs, "run", run)
    monkeypatch.setattr(worker, "_post_settle", lambda *a, **kw: {})
    with store.opened() as db:
        for no_post, mins, since in [(True, 60, "2026-10-21"), (False, 60, None), (True, 5, None)]:
            worker.cmd_settle(
                argparse.Namespace(since=since, leagues=["nba"], no_post=no_post, bucket_min=mins), db
            )
    assert len(seen) == 3 and all("recent" not in key for key in seen)


def test_settlement_reads_single_file_field_and_matches_unfiltered_view(monkeypatch):
    from sports import archive
    from sports.tests.test_archive import NOW, _world

    with store.opened() as db:
        _world(db)
        a = archive.run_pass(db, now=NOW)
        assert a["rows"] > 20 and not a["error"]
        first = archive.FILES.rows
        calls = []

        def count(*args, **kw):
            calls.append(1)
            return first(*args, **kw)

        monkeypatch.setattr(archive.FILES, "rows", count)
        reference = [(rid, o) for rid, o in store.offers(db, event_id=GAME) if worker.settles_here(o)]
        full_reads = len(calls)
        calls.clear()
        assert worker._settle_candidates(db, GAME) == reference
        assert 0 < len(calls) <= len(reference) < full_reads
