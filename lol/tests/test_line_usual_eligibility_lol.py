"""lc-3 for LoL (owner 2026-11-29, items 2 and 5): a prior series counts toward the usual line only when c_series has it
complete and neither nullified nor forfeited; each series' status is its own append-only record; the closing comparison keeps
its own record, label and timestamps apart from the usual-line side rows. Every name / number is a TEST FIXTURE."""
import sqlite3
from datetime import timedelta

import pytest

from lol.center import line_usual_store as L
from lol.tests.test_line_usual_lol import db, world  # noqa: F401
from lol.tests.test_line_usual_lu2_lol import close, graded

S1 = "lol:series:000001"


@pytest.mark.parametrize("status,nul,ff,want", [
    ("complete", None, None, "complete"),
    ("complete", 0, 0, "complete"),
    ("complete", None, 1, "forfeit"),          # build.py marks a forfeit 'complete': ff is checked on its own
    ("complete", 1, None, "nullified"),
    ("scheduled", None, None, "not_completed"),
    ("in_progress", None, None, "not_completed"),
    (None, None, None, "not_completed"),
    ("scheduled", 1, 1, "nullified"),
])
def test_series_status_rules(status, nul, ff, want):
    assert L.series_status(status, nul, ff)[0] == want


@pytest.mark.parametrize("sql,why", [
    ("UPDATE c_series SET status = 'scheduled' WHERE sid = ?", "not_completed"),     # past its start, never played
    ("UPDATE c_series SET status = 'in_progress' WHERE sid = ?", "not_completed"),
    ("UPDATE c_series SET ff = 1 WHERE sid = ?", "forfeit"),
    ("UPDATE c_series SET nullified = 1 WHERE sid = ?", "nullified"),
])
def test_each_ineligible_series_is_left_out_of_the_usual(db, tmp_path, sql, why):
    world(db)
    db.execute(sql, (S1,))
    db.commit()
    st = L.cycle(db, path=tmp_path / "lu.db")
    assert st["with_usual"] == 0 and st["coverage"]["ineligible_events"] == {why: 1}
    assert st["coverage"]["fewer_than_3_events"] == 1                                   # two series left
    con = sqlite3.connect(tmp_path / "lu.db")
    n = con.execute("SELECT COUNT(*) FROM closings").fetchone()[0]
    assert n > 0                                                                        # the closings stay stored
    assert con.execute("SELECT status FROM eligibility WHERE event = ? ORDER BY id DESC LIMIT 1", (S1,)).fetchone()[0] == why
    con.close()


def test_complete_series_count_and_a_status_change_is_appended(db, tmp_path):
    world(db)
    p = tmp_path / "lu.db"
    st = L.cycle(db, path=p)
    assert st["with_usual"] == 1 and st["coverage"]["ineligible_events"] == {} and st["eligibility_written"] == 3
    assert L.cycle(db, path=p)["eligibility_written"] == 0                              # unchanged: no row
    db.execute("UPDATE c_series SET nullified = 1 WHERE sid = ?", (S1,))                # a correction in the rebuilt c_series
    db.commit()
    st = L.cycle(db, path=p)
    assert st["with_usual"] == 0 and st["eligibility_written"] == 1
    con = sqlite3.connect(p)
    assert [r[0] for r in con.execute("SELECT status FROM eligibility WHERE event = ? ORDER BY id", (S1,))] == ["complete", "nullified"]
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE eligibility SET status = 'complete'")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM eligibility")
    con.close()
    s = L.summary(p)
    assert s["eligibility"]["by_status"] == {"complete": 2, "nullified": 1}
    assert s["eligibility"]["latest_not_counted"][0]["event"] == S1


def test_summary_keeps_the_two_comparisons_apart_with_their_own_records(db, tmp_path):
    p = graded(db, tmp_path)
    ul, st = close(db, p)
    ul.close()
    L.REPORT.update(mono=None, doc=None)
    try:
        s = L.summary(p, con=db, now=(st + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        again = L.summary(p, con=db, now=(st + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), every_s=0)
    finally:
        L.REPORT.update(mono=None, doc=None)
    c = s["comparisons"]
    assert c["usual_line"]["label"] == "current line versus prior games' closing lines"
    assert c["closing_comparison"]["label"] == "this pick's original line versus this event's closing line"
    assert s["kind"] == "usual_line" and s["compares"] == c["usual_line"]["label"]
    cc = s["closing_comparison"]
    assert cc["kind"] == "closing_comparison" and cc["compares"] == c["closing_comparison"]["label"]
    assert cc["available"] == 1 and cc["records_written"] == 1 and cc["records"] == 1
    # lc-4: close() completes the series (an incomplete one is excluded: test_line_usual_lc4_lol.py)
    assert cc["by_event_status"] == {"complete": 1} and cc["excluded"] == 0 and cc["counted"] == 1
    assert again["closing_comparison"]["records_written"] == 0   # unchanged: no new row
    con = sqlite3.connect(p)
    row = con.execute("SELECT status, graded_at, closing_seen, last_seen, compared_at, event_status FROM closing_compare").fetchone()
    side_at = con.execute("SELECT MAX(at) FROM side").fetchone()[0]
    con.close()
    assert row[0] == "available" and row[1] == side_at and row[2] <= row[3] < row[4] and row[5] == "complete"
