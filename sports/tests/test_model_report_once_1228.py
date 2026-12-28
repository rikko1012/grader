"""One admin read, same ordered inputs and game-clustered report."""
from contextlib import closing, nullcontext
import heapq
import itertools
import json
import sqlite3

import pytest

from sports.model import learning, pipeline, shadow


AT = "2026-12-28T12:00:00+00:00"


def populate(tmp_path, monkeypatch, *, shadows=True):
    monkeypatch.setattr(learning.config, "DATA_DIR", tmp_path)
    with closing(learning.db()) as main, main:
        for i in range(93):
            key = f"forecast-{i}"
            model = ("sharp-2", "sm-1", "mc-1")[i % 3]
            market = ("points", "rebounds")[i % 2]
            status = ("win", "loss", "push", "void", "loss")[i % 5]
            main.execute("""INSERT INTO scorecard(forecast_id,settlement_id,model_version,league,stat,event_id,
                           p_side,p_push,status,superseded) VALUES(?,?,?,'nba',?,?,?,?,?,?)""",
                         (key, "r1", model, market, f"g{i%7}", .5+(i%9)/50, .02, status, int(i%11 == 0)))
            if i % 4 != 0:
                error = (-1)**i * (i % 8)
                main.execute("""INSERT INTO projection_reviews(forecast_id,settlement_id,error,absolute_error,squared_error)
                                VALUES(?,?,?,?,?)""", (key, "r1", error, abs(error), error**2))
    if shadows:
        with closing(shadow.db()) as other, other:
            for i in range(33):
                # A shadow can share a main group key but cannot enter the main scorecard.
                other.execute("""INSERT INTO shadow_scorecard(shadow_id,settlement_id,model_version,league,stat,event_id,
                                p_side,p_push,status,superseded) VALUES(?,'r2',?,'nba','points',?,?,0,?,?)""",
                              (f"shadow-{i}", "sm-1" if i%2 else "sm-2", f"g{i%3}", .57,
                               "win" if i%3 else "loss", int(i%7 == 0)))


def original(con, shadows):
    scored = learning.scorecard(con)
    rows = learning._report_rows(con, "scorecard")
    with closing(shadow.db()) if shadows else nullcontext() as other:
        if shadows:
            rows = heapq.merge(rows, learning._report_rows(other, "shadow_scorecard"), key=learning._group_key)
        bands = [r for _, group in itertools.groupby(rows, learning._group_key) for r in learning.grade_bands(group)]
    return scored, bands


@pytest.mark.parametrize("shadows", [True, False])
def test_one_ordered_read_with_byte_identical_scores_bands_and_corrections(tmp_path, monkeypatch, shadows):
    populate(tmp_path, monkeypatch, shadows=shadows)
    with closing(learning.db()) as con:
        statements = []
        con.set_trace_callback(statements.append)
        for corrected in (False, True):
            if corrected:
                con.execute("UPDATE scorecard SET superseded=1 WHERE forecast_id='forecast-1'")
                con.execute("UPDATE projection_reviews SET error=7,absolute_error=7,squared_error=49 WHERE forecast_id='forecast-6'")
                con.commit()
            expected = original(con, shadows)
            assert len([s for s in statements if "JOIN projection_reviews" in s]) == 2
            statements.clear()
            got = learning.admin_sections(con)
            assert json.dumps(got) == json.dumps(expected)
            assert len([s for s in statements if "FROM scorecard" in s]) == 1
            assert len([s for s in statements if "JOIN projection_reviews" in s]) == 1
            statements.clear()
            assert learning.grade_band_report(con) == expected[1]
            assert all("projection_reviews" not in s for s in statements)
            statements.clear()
        con.execute("DELETE FROM scorecard")
        con.commit()
        assert learning.admin_sections(con) == original(con, shadows)


def test_full_report_switch_and_failure_recovery_preserve_last_forward_record(tmp_path, monkeypatch):
    populate(tmp_path, monkeypatch)
    api = pipeline.api_dir()
    record = {"written_at": "earlier", "forecasts_added": 17}
    (api / "forecast_run.json").write_text(json.dumps(record))
    names = ("admin_learning.json", "model_meta.json")
    def write():
        pipeline.write_reports(now=AT)
        return [(api/name).read_bytes() for name in names]
    monkeypatch.setenv("SPORTS_MODEL_REPORT_ONCE_1228", "0")
    expected = write()
    saved = json.loads(expected[0])
    assert saved["forecast_run"] == record and saved["scorecard"] and saved["grade_bands"]
    monkeypatch.setenv("SPORTS_MODEL_REPORT_ONCE_1228", "1")
    with monkeypatch.context() as checks:
        checks.setattr(learning, "scorecard", lambda: pytest.fail("duplicate scorecard read"))
        checks.setattr(learning, "grade_band_report", lambda: pytest.fail("duplicate band read"))
        assert write() == expected
    def broken():
        raise sqlite3.OperationalError("unavailable combined pass")
    monkeypatch.setattr(learning, "admin_sections", broken)
    assert write() == expected


def test_long_run_guard_still_yields_until_settlement_and_history_have_their_turn(monkeypatch):
    from sports import scheduler
    from sports.tests.test_sports_stall_1108 import _j, _sched
    report = dict(scheduler.default_jobs()["model-report"], cap_mb=450, flag="SPORTS_API")
    jobs = {
        "model-report": report,
        "settle": _j("heavy", 600, 4, every=900, urgent_after_s=900, locks=("canonical", "model-daily")),
        "settle-post": _j("heavy", 270, 5, every=900, locks=("model-daily", "settle-post"), yields_to=("settle",)),
        "history": _j("heavy", 360, 6, every=900, locks=("canonical",)),
        "new-sports-member": _j("light", 180, 6, every=60, locks=("new-sports-member",)),
    }
    sch, clock = _sched(monkeypatch, jobs, budget=1200)
    state = scheduler.JOBS["model-report"]
    state.update(next_start=clock[0]-8737, recent_ran_s=[403.4, 639.1, 361.2])
    scheduler.JOBS["settle"]["next_start"] = clock[0]-901
    scheduler.JOBS["settle-post"]["next_start"] = clock[0]-794
    scheduler.JOBS["history"]["next_start"] = clock[0]-730
    sch.tick()
    assert set(sch.running) == {"settle", "new-sports-member"}
    assert state["deferred_by"]["yield"] and not state["starts"]
    sch.running["settle"][0].rc = 0
    clock[0] += 3
    sch.tick()
    assert set(sch.running) == {"settle-post", "history", "new-sports-member"}
    clock[0] += 1
    sch.tick()
    assert "model-report" not in sch.running  # model-daily is still held
    sch.running["settle-post"][0].rc = sch.running["history"][0].rc = 0
    sch.running["new-sports-member"][0].rc = 0
    clock[0] += 140
    sch.tick()
    assert "model-report" in sch.running and state["starts"] == 1
    clock[0] += 60
    sch.tick()
    assert "new-sports-member" in sch.running and sch.reserved() <= 1200
