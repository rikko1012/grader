"""cr-1 capture (cr1_capture.py, flag CS2_CR1_CAPTURE, default off): a shadow logger of the cr-1 candidate's inputs.
Checks: flag off adds nothing and creates no file; on, the live pick / forecast rows are byte-identical to off; the rank
read runs outside the pick-log lock; an unchanged forecast writes no capture; member rows are never captured; a failing
rank read or store never breaks a write; the rank rule is 'latest snapshot strictly before the match day'; bounded
retention and paging. Nothing here touches a grade."""
import copy
import datetime as dt
import sqlite3

import pytest

import cr1_capture
import picklog
from tests import test_forecast_record as tfr

NOW = dt.datetime.now(dt.timezone.utc)
START = (NOW + dt.timedelta(hours=6)).isoformat(timespec="seconds")
RETRIEVED = NOW.isoformat(timespec="seconds")     # one fixed odds time for every mode (the fixture stamps the wall clock)
PERF = {"version": "perf-2", "lambda": 9.1, "lambda_kills": 16.2, "hs_per_kill": 0.56, "spread_c_kills": 1.442,
        "round_share": {"team": 0.51, "team_id": 4608, "opp": 0.49, "opp_id": 9565}, "hltv_opp_team": 9565}
LIVE_COLS = ("line, pick, p_pick, p_more, grade, units, lambda, p_win, model_version, inputs, probs_raw, odds_source, "
             "odds_sig, match_start, kind")
PICK_COLS = "key, player, prop, line, line_type, pick, p_pick, grade, units, p_win, test, on_board, scope, model_version"


def _res():
    res = tfr.mk_res(copy.deepcopy(tfr.tp_answer(retrieved_at=RETRIEVED)), nm_over={"slug": "hltv-2400124", "start": START})
    res["grader_inputs"]["perf"] = copy.deepcopy(PERF)
    res["grader_inputs"]["bo"] = 3
    return res


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    monkeypatch.setattr(picklog, "data_revision", lambda: "matches=1")
    monkeypatch.setattr(cr1_capture, "_INIT", [None])
    monkeypatch.setattr(cr1_capture, "_CACHE", {})
    reads = []
    monkeypatch.setattr(cr1_capture, "_read_ranks",
                        lambda day, ids: (reads.append((day, ids, picklog._LOCK.locked())), (dt.date(2026, 12, 1), {4608: 12, 9565: 3}))[1])
    return tmp_path, reads


def _write(res, test=2):
    return picklog.write_row(picklog.pick_row(res, tfr.verdict(res["grade"]), test=test))


def _live(db, pid):
    con = sqlite3.connect(db)
    try:
        f = con.execute(f"SELECT {LIVE_COLS} FROM forecasts WHERE pick_id = ? ORDER BY id", (pid,)).fetchall()
        p = con.execute(f"SELECT {PICK_COLS} FROM picks WHERE id = ?", (pid,)).fetchall()
        return f, p
    finally:
        con.close()


def test_flag_off_adds_nothing_and_on_leaves_every_live_row_identical(store, monkeypatch):
    tmp, reads = store
    out = {}
    for mode in ("off", "on", "read_fails", "save_fails"):
        (tmp / mode).mkdir()
        monkeypatch.setattr(picklog, "DB", tmp / mode / "picks.db")      # each mode its own folder (capture file sits beside it)
        monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
        monkeypatch.setattr(cr1_capture, "_INIT", [None])
        monkeypatch.setattr(cr1_capture, "_CACHE", {})
        with monkeypatch.context() as m:
            if mode == "off":
                m.delenv(cr1_capture.FLAG, raising=False)
            else:
                m.setenv(cr1_capture.FLAG, "1")
            if mode == "read_fails":
                m.setattr(cr1_capture, "_read_ranks", lambda day, ids: 1 / 0)
            if mode == "save_fails":
                m.setattr(cr1_capture, "_connect", lambda: 1 / 0)
            res = _res()
            row = picklog.pick_row(res, tfr.verdict(res["grade"]), test=2)
            assert ("_cr1" in row) == (mode != "off")
            pid = picklog.write_row(row)
        out[mode] = _live(picklog.DB, pid)
        cap = cr1_capture.db_path()
        if mode in ("off", "save_fails"):
            assert not cap.exists()
        else:
            con = sqlite3.connect(cap)
            rows = con.execute("SELECT forecast_id, pick_id, own_rank, opp_rank, snap_date, reason, team_id, opp_id, bo, prop, scope "
                               "FROM cr1_capture").fetchall()
            fid = sqlite3.connect(picklog.DB).execute("SELECT id FROM forecasts WHERE pick_id = ?", (pid,)).fetchone()[0]
            con.close()
            assert len(rows) == 1 and rows[0][0] == fid and rows[0][1] == pid
            if mode == "on":
                assert rows[0][2:5] == (12, 3, "2026-12-01") and rows[0][5] is None
                assert rows[0][6:] == (4608, 9565, 3, "kills", "12")
            else:
                assert rows[0][2] is None and rows[0][5] == "rank read failed (ZeroDivisionError)"
    # every live column of the pick and its forecast is identical with the capture off, on, or failing
    strip = lambda f: [tuple(x) for x in f]
    assert len({(tuple(strip(v[0])), tuple(strip(v[1]))) for v in out.values()}) == 1
    assert reads and not any(r[2] for r in reads)            # the rank read happened outside the pick-log lock


def test_unchanged_forecast_writes_no_capture_and_members_never_captured(store, monkeypatch):
    tmp, reads = store
    monkeypatch.setenv(cr1_capture.FLAG, "1")
    res = _res()
    pid = _write(res)
    pid2 = _write(_res())                                  # same line / side / grade: the pick log appends no forecast
    assert pid == pid2
    con = sqlite3.connect(cr1_capture.db_path())
    assert con.execute("SELECT count(*) FROM cr1_capture").fetchone()[0] == 1
    con.close()
    member = _res()
    row = picklog.pick_row(member, tfr.verdict(member["grade"]), test=False)
    assert "_cr1" not in row


def test_rank_rule_is_strictly_before_the_match_day(monkeypatch):
    calls = []

    class Cur:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def execute(self, sql, params=None):
            calls.append((sql, params))

        def fetchone(self):
            return (dt.date(2026, 12, 2),)

        def fetchall(self):
            return [(4608, 12)]

    class Con:
        def cursor(self):
            return Cur()

        def close(self):
            pass

    import hltv
    monkeypatch.setattr(hltv, "_connect", lambda: Con())
    snap, ranks = cr1_capture._read_ranks(dt.date(2026, 12, 3), (4608, 9565))
    assert snap == dt.date(2026, 12, 2) and ranks == {4608: 12}          # 9565 absent from the snapshot = unranked
    sql = " ".join(c[0] for c in calls)
    assert "date < %s" in sql and calls[1][1] == (dt.date(2026, 12, 3),)
    assert "date = %s AND teamid = ANY(%s)" in calls[2][0]
    for col in ("date", "rank", "teamid"):                              # team_rankings(date, rank, teamid, points)
        assert col in sql


def test_prefetch_never_raises_and_records_why():
    assert cr1_capture.prefetch(None) is None
    assert cr1_capture.prefetch({"match_start": None})["reason"] == "no match start"
    assert cr1_capture.prefetch({"match_start": START, "team_id": 1})["reason"] == "team or opponent not identified in HLTV"
    assert cr1_capture.inputs_of(None, None, None, 2) is None


def test_retention_and_bounded_pages(store, monkeypatch):
    monkeypatch.setattr(cr1_capture, "MAX_ROWS", 5)
    old = (NOW - dt.timedelta(days=cr1_capture.RETENTION_DAYS + 1)).isoformat(timespec="seconds")
    pre = {"in": {"prop": "kills", "scope": "1", "team_id": 1, "opp_id": 2}, "read_at": NOW.isoformat(), "own_rank": 1, "opp_rank": 2}
    for i in range(12):
        assert cr1_capture.save(100 + i, 7, old if i < 3 else NOW.isoformat(timespec="seconds"), pre)
    assert cr1_capture.save(100, 7, NOW.isoformat(), pre)            # same forecast id again: ignored, never duplicated
    con = sqlite3.connect(cr1_capture.db_path())
    cr1_capture.prune(con)
    con.commit()
    ids = [r[0] for r in con.execute("SELECT forecast_id FROM cr1_capture ORDER BY id")]
    con.close()
    assert ids == [107, 108, 109, 110, 111]                        # old rows gone, newest MAX_ROWS kept
    p = cr1_capture.page(after_id=0, limit=2)
    assert len(p["rows"]) == 2 and not p["done"]
    seen = [r["forecast_id"] for r in p["rows"]]
    while not p["done"]:
        p = cr1_capture.page(after_id=p["next_after"], limit=2)
        seen += [r["forecast_id"] for r in p["rows"]]
    assert seen == ids
    assert len(cr1_capture.page(after_id=0, limit=10 ** 9)["rows"]) <= cr1_capture.PAGE_MAX
