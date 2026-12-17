"""The settlement reader must exactly reproduce the full event lookup."""
from dataclasses import replace

import pytest

from sports import archive, store, worker
from sports.tests import helpers as h
from sports.tests.test_audit1128_sportsettle import _fake_espn

FIRST = "nba:espn:1"
MOVED = "nba:espn:2"
END = "2026-10-24T06:00:00Z"
FLAG = "SPORTS_SETTLE_NARROW_1215"


def save_part(con):
    ids = [r[0] for r in con.execute("SELECT rid FROM records WHERE kind='offer'")]
    old = con.isolation_level
    try:
        con.isolation_level = None
        archive._archive_part(con, "nba", "2026-10-21", ids, END, preset=1)
    finally:
        con.isolation_level = old


def offer(hour, line, key="shared", event=FIRST, book="prizepicks"):
    return h.offer(oid=key, event_id=event, platform=book, line=line,
                   observed_at=f"2026-10-21T{hour:02}:00:00Z")


def oracle(con, event, limit):
    rows = store.offers(con, event_id=event, limit=limit)
    return [(rid, row) for rid, row in rows if worker.settles_here(row)]


@pytest.mark.parametrize("narrow", ["1", "0"])
def test_exact_heads_keep_ties_moves_nulls_archive_and_post_limit_filter(monkeypatch, narrow):
    monkeypatch.setenv(FLAG, narrow)
    monkeypatch.setenv("SPORTS_SETTLE_COMPACT_1213", "1")
    with store.opened() as con:
        for row in (offer(9, 10.5), offer(10, 11.5), offer(8, 12.5),
                    offer(10, 13, book="underdog"), offer(11, 12.5, "all-late"),
                    offer(11, 17, "other"), offer(10, 10, "outside", event=MOVED)):
            store.put(con, row)
        con.execute("UPDATE records SET late=1 WHERE source_key='all-late'")
        con.execute("UPDATE records SET known_at='2026-10-21T11:00:00.200Z' WHERE source_key='other'")
        con.commit()
        save_part(con)
        rows = worker._settle_candidates(con, FIRST)
        assert len(rows) == 3 and rows == oracle(con, FIRST, 100)
        assert next(row.line for _, row in rows if row.platform == "prizepicks"
                    and row.offer_id == "shared") == 11.5
        assert con.execute("SELECT count(*) FROM arch_text").fetchone()[0] > 0
        for row in (offer(14, 9.5), offer(13, 18), offer(14, 16, "moved"), offer(13, 21, "ref", book="bovada")):
            store.put(con, row)
        save_part(con)
        for row in (offer(15, 11, event=MOVED), offer(15, 14, "moved", event=None),
                    offer(17, 11, "unresolved"), offer(16, 12, "other"), offer(15, 19, "other"),
                    offer(22, 25, book="fanduel"), offer(20, 12, "fresh", book="betrivers")):
            store.put(con, replace(row, player_id=None) if row.offer_id == "unresolved" else row)
        assert con.execute("SELECT count(*) FROM arch_revs WHERE late=1").fetchone()[0] >= 3
        for event in (FIRST, MOVED, "no-such-event"):
            for limit in (0, 1, 2, 3, 4, 5, 10, 100000):
                assert worker._settle_candidates(con, event, limit) == oracle(con, event, limit)
        assert not worker._settle_candidates(con, FIRST, 2)


def test_old_database_without_one_index_keeps_reading_every_offer(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    with store.opened() as con:
        store.put(con, offer(9, 9.5))
        save_part(con)
        store.put(con, offer(10, 12, "current"))
        con.execute("DROP INDEX arch_segs_event")
        expected = oracle(con, FIRST, 100)
        assert len(expected) == 2
        assert worker._settle_candidates(con, FIRST) == expected


@pytest.mark.parametrize("run", ["1", "0"])
def test_settle_reader_has_bounded_work_and_reports_separate_costs(monkeypatch, run):
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv("SPORTS_SETTLE_SPEED_1217", run)
    monkeypatch.setenv("SPORTS_SETTLE_COMPACT_1213", "1")
    monkeypatch.setenv("SPORTS_SETTLE_REUSE_1215", "1")
    _fake_espn(monkeypatch, {FIRST: 22})
    with store.opened() as con:
        store.put(con, h.event())
        for hour in range(22):
            store.put(con, offer(hour, hour + 1.5))
        save_part(con)
        assert con.execute("SELECT count(*) FROM arch_revs").fetchone()[0] == 22
        seen = []
        con.set_trace_callback(seen.append)
        report = worker.settle_league(con, "nba", now=END)
        con.set_trace_callback(None)
        assert report["settlements"]["inserted"] == 2
        metrics = report["settle_io"]["archive"]
        assert metrics["narrow_events"] == 1 and metrics["fallback_events"] == 0
        assert metrics["select_s"] >= 0 and metrics["payload_s"] >= 0
        sqls = [v for v in seen if "settle_heads_1215" in v]
        if run == "1":                                    # the run's own reads: marks, walk and archive arms
            assert not sqls and report["settle_io"]["selection"]["indexed"] == 1
            sqls = [v for v in seen if "INDEXED BY records_event" in v or "JOIN main.arch_text" in v]
        plan = "\n".join(r[3] for sql in sqls for r in con.execute("EXPLAIN QUERY PLAN " + sql))
        for key in ("records_event", "archive_rows_event", "arch_segs_event", "arch_revs_seg"):
            assert key in plan
        assert "SCAN rr" not in plan
        # The fast path still picks up a corrected final box after reading the same offer file.
        _fake_espn(monkeypatch, {FIRST: 30})
        assert worker.settle_league(con, "nba", now=END)["settlements"]["revision"] == 2


def test_first_archive_format_with_newer_and_older_winners(monkeypatch):
    from sports import settle_heads
    monkeypatch.setenv(FLAG, "1")
    with store.opened() as con:
        for key in ("first", "second", "third"):
            store.put(con, offer(12, 15.5, key))
        save_part(con)
        # Index rows in the original archive format. No payload is read here.
        con.execute("""INSERT INTO archive_rows
            (rid,kind,source,source_key,revision,h10,event_id,known_at,file,ln,late,seen_count)
            SELECT g.id + 100000, g.kind, g.source, g.source_key, 2, '0123456789',
                   g.event_id, '2026-10-21T13:00:00Z', 1, g.id, g.source_key='third', 1
            FROM arch_segs g""")
        store.put(con, offer(14, 18, "current"))
        for limit in (0, 1, 2, 3, 4, 100000):
            selected = settle_heads.current(con, FIRST, limit, store.CURRENT_SQL)
            general = store._archive_heads(
                con, "kind=? AND late=0 AND event_id=?", ["offer", FIRST], limit
            )
            assert [tuple(r) for r in selected] == [tuple(r) for r in general]
        assert [r[3] for r in selected] == ["current", "first", "second", "third"]
        # Future changes to the selection rule must use the general query.
        assert settle_heads.current(con, FIRST, 10, "late < 1") is None


def test_many_revisions_read_bounded_work_per_segment(monkeypatch):
    from sports import settle_heads

    monkeypatch.setenv(FLAG, "1")
    with store.opened() as con:
        store.put(con, offer(8, 10))
        save_part(con)
        seg = con.execute("SELECT id FROM arch_segs").fetchone()[0]

        def cost():
            steps = [0]

            def count():
                steps[0] += 1
                return 0

            con.set_progress_handler(count, 100)
            try:
                rows = settle_heads.current(con, FIRST, 100, store.CURRENT_SQL)
            finally:
                con.set_progress_handler(None, 0)
            assert rows is not None and len(rows) == 1
            return tuple(rows[0]), steps[0]

        cost()
        initial, before = cost()
        con.executemany("""INSERT INTO arch_revs (rid,seg,revision,h,known,late,ln)
            VALUES (?,?,?,0,1792659600,?,?)""",
            ((i, seg, i, int(i >= 3000), i) for i in range(2, 3003)))
        con.execute("UPDATE arch_segs SET max_rev=3002 WHERE id=?", (seg,))
        final, after = cost()
        general = store._archive_heads(con, "kind=? AND late=0 AND event_id=?", ["offer", FIRST], 100)
        assert initial[4] == 1 and final[4] == 2999
        assert final == tuple(general[0])
        assert after < before + 10  # fewer than 1000 extra VM operations, independent of wall clock
