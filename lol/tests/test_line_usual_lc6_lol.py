"""lc-6 (owner 2026-11-30 "one-sided lines") and r5 settlement corrections for LoL (lol/center/line_usual_store.py): one side
reader for the current line and history (listed_sides), a closing's category from the market's LAST stored revision before the
start (closing_sides, append-only, bounded and resumable), the usual line counts only same-category closings, the closing
comparison is verified / excluded (side_category_differs) / uncertain (counted apart), and a settlement correction at any age
reaches the usual line and the comparison records exactly once with every earlier record kept. Every name / number is a TEST
FIXTURE."""
import json
import sqlite3
from datetime import timedelta

import pytest

from lol import line_usual as lu
from lol.center import forecast as fc
from lol.center import line_usual_store as L
from lol.tests.test_line_usual_lc4_lol import PP_OVER_ONLY, set_sides, settle
from lol.tests.test_line_usual_lol import NOW, db, event, iso, link, series, world  # noqa: F401
from lol.tests.test_line_usual_lu2_lol import KEY, SID, close, graded, side_rows, start_of

G1 = "pp:7|Kills|standard|g1"


def add_old_series(db):
    """A fourth prior series 30 days ago (closing 22.5): the usual line of four is 21.0."""
    start = NOW - timedelta(days=30)
    sid, key = "lol:series:000000", "pp:7|Kills|standard|g0"
    series(db, sid, start, 3)
    link(db, "prizepicks", key, sid)
    event(db, "prizepicks", key, 22.5, start - timedelta(hours=1))
    db.commit()
    return sid


def _q(p, sql, args=()):
    con = sqlite3.connect(p)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


# ------------------------------------------------------------------------------------------------ the reader

@pytest.mark.parametrize("sides", [{"higher": {"status": "active"}, "lower": {"status": "active"}},
                                   {"higher": {"status": "active"}},
                                   {"lower": {"status": "active"}},
                                   {"higher": {"status": "suspended"}, "lower": {"status": "active"}}])
def test_the_underdog_reader_is_the_one_sided_rule(sides):
    cat = L.side_category("underdog", sides)
    one = fc.one_sided("underdog", sides)
    assert cat == {None: lu.TWO_SIDED, "over": lu.ONE_SIDED_OVER, "under": lu.ONE_SIDED_UNDER}[one]
    assert L.side_category("underdog", json.dumps(sides)) == cat                           # stored text reads the same


def test_prizepicks_flags_the_feed_does_not_state_are_not_established():
    assert L.side_category("prizepicks", {"higher": {"offered": True}, "lower": {"offered": True}}) == lu.TWO_SIDED
    assert L.side_category("prizepicks", PP_OVER_ONLY) == lu.ONE_SIDED_OVER
    assert L.side_category("prizepicks", {"higher": {"offered": True}, "lower": {"offered": None}}) == lu.UNVERIFIED_SIDES
    assert L.side_category("prizepicks", "{}") == L.side_category("prizepicks", "not json") == lu.UNVERIFIED_SIDES


# ------------------------------------------------------------------------------------------------ the usual line

def test_a_sides_only_change_before_lc4_is_read_from_the_stored_revisions(db, tmp_path):
    world(db)
    st1 = db.execute("SELECT scheduled_utc FROM c_series WHERE sid = 'lol:series:000001'").fetchone()[0]
    from datetime import datetime
    start = datetime.fromisoformat(st1.replace("Z", "+00:00"))
    # 30 min before the start the book made that same 20.5 line Over-only (a sides-only change)
    eid = event(db, "prizepicks", G1, 20.5, start - timedelta(minutes=30), sides=PP_OVER_ONLY, event="change")
    db.commit()
    p = tmp_path / "lu.db"
    L.collect(db, L.connect(p))
    # the store as the pre-lc-4 collector left it: no sides recorded and no closings row for a sides-only change
    with sqlite3.connect(p) as ul:
        ul.execute("DELETE FROM closings WHERE ev_id = ?", (eid,))
        ul.execute("UPDATE closings SET sides = NULL")
    st = L.cycle(db, path=p)
    used = _q(p, "SELECT sides FROM closings WHERE market_key = ? AND line = 20.5", (G1,))
    assert used == [(None,)]                                                                  # the closing row says nothing
    assert f"prizepicks|{KEY}" not in L.LAST["blocks"]                                     # 2 same-category series left
    assert st["coverage"]["side_excluded"] == {"unverified_sides": 0, "other_side_category": 1}
    assert ("one_sided_over", "last_revision_before_start") in _q(p, "SELECT category, basis FROM closing_sides")


def test_category_lookups_are_bounded_resumable_and_stored_once(db, tmp_path, monkeypatch):
    world(db)
    p = tmp_path / "lu.db"
    monkeypatch.setattr(L, "SIDES_LOOKUPS", 1)
    for n in (1, 2):
        st = L.cycle(db, path=p)
        assert st["coverage"]["sides_pending"] == 1 and f"prizepicks|{KEY}" not in L.LAST["blocks"]   # waits, never a guess
        assert _q(p, "SELECT COUNT(*) FROM closing_sides")[0][0] == n
    real = L.side_write
    monkeypatch.setattr(L, "side_write", lambda con, rows: (_ for _ in ()).throw(sqlite3.OperationalError("interrupted")))
    with pytest.raises(sqlite3.OperationalError):
        L.cycle(db, path=p)                                                                  # interrupted after its lookup
    monkeypatch.setattr(L, "side_write", real)
    st = L.cycle(db, path=p)
    assert st["coverage"]["sides_pending"] == 0 and L.LAST["blocks"][f"prizepicks|{KEY}"]["n"] == 3
    assert _q(p, "SELECT COUNT(*) FROM closing_sides")[0][0] == 3                          # once per closing, no duplicate
    with pytest.raises(sqlite3.DatabaseError):
        with sqlite3.connect(p) as ul:
            ul.execute("UPDATE closing_sides SET category = 'two_sided_standard'")         # append-only


def test_a_one_sided_line_uses_only_closings_of_its_own_side(db, tmp_path):
    world(db)
    for k in (KEY, G1, "pp:7|Kills|standard|g2", "pp:7|Kills|standard|g3"):
        set_sides(db, k, PP_OVER_ONLY)
    p = tmp_path / "lu.db"
    L.cycle(db, path=p)
    assert L.LAST["blocks"][f"prizepicks|{KEY}"]["n"] == 3
    assert side_rows(p)[-1]["side_category"] == lu.ONE_SIDED_OVER


# ------------------------------------------------------------------------------------------------ the closing comparison

def _closing_event_id(db, st):
    return db.execute("SELECT MAX(id) FROM market_events WHERE market_key = ? AND observed_at < ? AND event != 'removed'",
                      (KEY, iso(st))).fetchone()[0]


def test_comparison_verified_differs_and_uncertain(db, tmp_path):
    p = graded(db, tmp_path)
    ul, st = close(db, p)
    out = L.closing_compare(db, ul, iso(st + timedelta(hours=1)))
    assert out["counted"] == 1 and out["uncertain"]["n"] == 0                              # same category: verified
    ul.close()
    db.execute("UPDATE market_events SET sides = ? WHERE id = ?", (json.dumps(PP_OVER_ONLY), _closing_event_id(db, st)))
    db.commit()
    ul = L.connect(p)
    res = []
    out = L.closing_compare(db, ul, iso(st + timedelta(hours=1)), results_out=res)
    assert out["counted"] == 0 and out["toward_side"]["n"] == 0                            # never a line move
    assert out["side_category_differs"] == {f"{lu.TWO_SIDED}|{lu.ONE_SIDED_OVER}": 1} and res[0]["sides_check"] == "differs"
    db.execute("UPDATE market_events SET sides = '{}' WHERE market_key = ? AND id < ?", (KEY, _closing_event_id(db, st)))
    db.execute("UPDATE market_events SET sides = ? WHERE id = ?", (json.dumps(L.json.loads('{"higher": {"offered": true}, '
                                                                                         '"lower": {"offered": true}}')),
                                                                   _closing_event_id(db, st)))
    db.commit()
    res = []
    out = L.closing_compare(db, ul, iso(st + timedelta(hours=1)), results_out=res)
    assert out["counted"] == 0 and out["uncertain"]["n"] == 1                              # graded revision states no sides
    assert out["uncertain"]["by_reason"] == {"graded_sides_not_recorded": 1} and out["uncertain"]["toward_side"]["n"] == 1
    assert L.compare_write(ul, res, iso(st + timedelta(hours=1))) == 1
    assert ul.execute("SELECT sides_check, excluded FROM closing_compare").fetchall() == [("uncertain", "unverified_sides")]
    ul.close()


def test_summary_splits_verified_moved_lines_from_rows_before_the_rule(db, tmp_path):
    world(db)
    p = tmp_path / "lu.db"
    L.cycle(db, path=p)
    with sqlite3.connect(p) as ul:                                                           # a row written before lc-6
        ul.execute("INSERT INTO side (version, sport, key, event, line, usual, n, gap, dir, explained, codes, at, start) VALUES "
                   "('lu-1', 'lol', 'old|kills|123|prizepicks', 'lol:series:old', 30.5, 25.0, 3, 5.5, 'above', 0, '', ?, ?)",
                   (iso(NOW), iso(NOW + timedelta(hours=2))))
    doc = L.summary(p)
    assert doc["moved_lines"]["verified"]["moved"] == 1 and doc["moved_lines"]["excluded"] == {"computed_before_side_rule": 1}
    assert doc["closing_sides"]["by_category"] == {lu.TWO_SIDED: 3}


# ------------------------------------------------------------------------------------------------ r5 settlement corrections

def test_a_did_not_play_correction_weeks_later_reaches_the_usual_line_once(db, tmp_path):
    world(db)
    add_old_series(db)
    p = tmp_path / "lu.db"
    settle(db, "prizepicks|g1|20.5", "lol:series:000001", "graded", version=1)
    L.cycle(db, path=p)
    assert (L.LAST["blocks"][f"prizepicks|{KEY}"]["usual"], L.LAST["blocks"][f"prizepicks|{KEY}"]["n"]) == (21.0, 4)
    settle(db, "prizepicks|g1|20.5", "lol:series:000001", "dnp", version=2)               # corrected 23 days after the series
    st = L.cycle(db, path=p)
    b = L.LAST["blocks"][f"prizepicks|{KEY}"]
    assert (b["usual"], b["n"]) == (21.17, 3) and st["coverage"]["ineligible_events"]["player_did_not_play"] == 1
    assert st["side_written"] == 1
    settle(db, "prizepicks|g1|20.5", "lol:series:000001", "dnp", version=3)               # the same correction again
    assert L.cycle(db, path=p)["side_written"] == 0
    L.LAST.update(blocks={}, at=None)                                                        # a restart (memory gone)
    assert L.cycle(db, path=p)["side_written"] == 0 and L.LAST["blocks"][f"prizepicks|{KEY}"]["n"] == 3
    assert [(r["n"], r["usual"]) for r in side_rows(p)] == [(4, 21.0), (3, 21.17)]          # the earlier revision is kept


def test_a_correction_to_a_line_older_than_the_report_window_is_appended_once(db, tmp_path):
    p = graded(db, tmp_path)
    ul, st = close(db, p)
    ul.close()
    L.REPORT.update(mono=None, doc=None)
    first = L.summary(p, con=db, now=iso(st + timedelta(hours=1)))["closing_comparison"]
    assert first["counted"] == 1 and first["records_written"] == 1
    later = iso(st + timedelta(days=L.REPORT_DAYS + 5))                                     # the line has left the window
    settle(db, f"prizepicks|{KEY}|24.5", SID, "void", version=1)                            # ... when the correction lands
    L.REPORT.update(mono=None, doc=None)
    doc = L.summary(p, con=db, now=later)["closing_comparison"]
    assert doc["compared"] == 0 and doc["reconcile"]["series"] == 1 and doc["reconcile"]["appended"] == 1
    rows = _q(p, "SELECT status, excluded FROM closing_compare ORDER BY id")
    assert rows == [("available", None), ("available", "void_settlement")]                 # appended, the first record kept
    for v in (None, 2):                                                                      # no news, then a duplicate correction
        if v:
            settle(db, f"prizepicks|{KEY}|24.5", SID, "void", version=v)
        L.REPORT.update(mono=None, doc=None)
        doc = L.summary(p, con=db, now=later)["closing_comparison"]
        assert doc["reconcile"]["appended"] == 0
    assert len(_q(p, "SELECT id FROM closing_compare")) == 2
    cur = _q(p, "SELECT v FROM meta WHERE k = 'recon_settlement_id'")[0][0]
    assert int(cur) == db.execute("SELECT MAX(id) FROM lol_settlements").fetchone()[0]     # the cursor resumes from here


# ------------------------------------------------------------------------------------------------ r5: reconcile() resilience

def _old_world(db, tmp_path):
    """A graded, closed line whose series has left the 45-day report window, with its first comparison recorded."""
    p = graded(db, tmp_path)
    ul, st = close(db, p)
    ul.close()
    L.REPORT.update(mono=None, doc=None)
    L.summary(p, con=db, now=iso(st + timedelta(hours=1)))
    return p, iso(st + timedelta(days=L.REPORT_DAYS + 5))


def _recon(p, db, later, **kw):
    w = L.connect(p)
    try:
        return L.reconcile(db, w, later, **kw)
    finally:
        w.close()


def _cursor(p):
    got = _q(p, "SELECT v FROM meta WHERE k = 'recon_settlement_id'")
    return int(got[0][0]) if got else 0


def test_an_interrupted_reconcile_keeps_its_cursor_and_the_rerun_appends_nothing(db, tmp_path, monkeypatch):
    p, later = _old_world(db, tmp_path)
    settle(db, f"prizepicks|{KEY}|24.5", SID, "void", version=1)
    before = len(_q(p, "SELECT id FROM closing_compare"))
    real = L._set_meta

    def crash(con, k, v):                                         # the process dies after the records, before the cursor
        if k == "recon_settlement_id":
            raise sqlite3.OperationalError("disk I/O error")
        return real(con, k, v)
    monkeypatch.setattr(L, "_set_meta", crash)
    with pytest.raises(sqlite3.OperationalError):
        _recon(p, db, later)
    assert len(_q(p, "SELECT id FROM closing_compare")) == before + 1 and _cursor(p) == 0
    monkeypatch.setattr(L, "_set_meta", real)
    out = _recon(p, db, later)                                    # restart: the same page again
    assert out["appended"] == 0 and out["read"] == 1 and _cursor(p) == out["cursor"] > 0
    assert len(_q(p, "SELECT id FROM closing_compare")) == before + 1                     # exactly once
    assert _recon(p, db, later)["read"] == 0                                              # caught up


def test_reconcile_resumes_page_by_page_and_records_each_correction_once(db, tmp_path):
    """Each call compares the series' CURRENT latest settlement: a duplicate version appends nothing, a reversal appends one."""
    p, later = _old_world(db, tmp_path)
    before = len(_q(p, "SELECT id FROM closing_compare"))
    for v in (1, 2):                                                                      # a correction and its duplicate
        settle(db, f"prizepicks|{KEY}|24.5", SID, "void", version=v)
    reads = [_recon(p, db, later, page=1) for _ in range(2)]                              # one row per call: resumes
    settle(db, f"prizepicks|{KEY}|24.5", SID, "graded", version=3)                        # reversed a week later
    reads += [_recon(p, db, later, page=1) for _ in range(2)]
    assert [r["read"] for r in reads] == [1, 1, 1, 0] and [r["appended"] for r in reads[:3]] == [1, 0, 1]
    assert reads[0]["cursor"] < reads[1]["cursor"] < reads[2]["cursor"] == reads[3]["cursor"] == _cursor(p)
    rows = _q(p, "SELECT excluded FROM closing_compare ORDER BY id")[before - 1:]
    assert rows == [(None,), ("void_settlement",), (None,)]                              # every revision kept, in order


def test_a_failing_page_halves_then_a_single_bad_row_is_skipped_and_listed(db, tmp_path, monkeypatch):
    p, later = _old_world(db, tmp_path)
    for v in range(1, 5):
        settle(db, f"prizepicks|{KEY}|24.5", SID, "void", version=v)
    real = L.closing_compare

    def slow(*a, **k):
        raise L.Budget()
    monkeypatch.setattr(L, "closing_compare", slow)
    sizes = []
    for _ in range(3 + L.RECON_SKIP_AFTER):
        out = _recon(p, db, later, page=4)
        sizes.append(out["page"])
        if out.get("skipped"):
            break
    assert sizes == [4, 2, 1, 1, 1] and out["error"] == "Budget" and out["skipped_total"] == 1
    first = db.execute("SELECT MIN(id) FROM lol_settlements WHERE sid = ? AND version = 1", (SID,)).fetchone()[0]
    skipped = json.loads(_q(p, "SELECT v FROM meta WHERE k = 'recon_skipped'")[0][0])
    assert [s["id"] for s in skipped] == [first] and _cursor(p) == first                 # listed, the cursor moves past it
    monkeypatch.setattr(L, "closing_compare", real)
    out = _recon(p, db, later, page=4)
    assert out["page"] == 4 and out["read"] == 3 and "error" not in out                  # the fail state is cleared


def test_the_summary_keeps_its_window_report_when_reconcile_fails_and_caches_within_every_s(db, tmp_path, monkeypatch):
    p, later = _old_world(db, tmp_path)

    def broken(*a, **k):
        raise sqlite3.OperationalError("no such table: lol_settlements")
    monkeypatch.setattr(L, "reconcile", broken)
    L.REPORT.update(mono=None, doc=None)
    doc = L.summary(p, con=db, now=later)["closing_comparison"]
    assert doc["reconcile"] == {"error": "OperationalError"} and "records_written" in doc and not doc.get("stale")
    calls = []
    monkeypatch.setattr(L, "reconcile", lambda *a, **k: calls.append(1) or {"read": 0})
    assert L.summary(p, con=db, now=later, every_s=3600)["closing_comparison"] is L.REPORT["doc"] and calls == []
    L.summary(p, con=db, now=later, every_s=0)
    assert calls == [1]                                                                    # rebuilt after every_s
