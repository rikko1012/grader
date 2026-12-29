"""Hot duplicate writes keep the original observation, clocks and public identity."""
from dataclasses import replace

import pytest

from sports import archive, store
from sports.tests import helpers as h
from sports.tests.test_archive import NOW, T_OLD
from sports.tests.test_line_correctness import at, t


def test_current_hot_row_reused_inside_the_batch_without_a_public_id_seek():
    with store.opened() as con:
        first = h.offer(line=21.5)
        other = replace(first, platform="underdog")
        a = store.put(con, at(first, 1))
        b = store.put(con, at(other, 2))
        store.put(con, at(replace(first, line=24.5), 3))
        latest = store.put(con, at(first, 4))  # returning content (A-B-A)
        late = store.put(con, at(replace(first, line=20.5), 2))
        assert late["status"] == "late"
        before = [tuple(r) for r in con.execute("SELECT * FROM records ORDER BY rid")]
        con.execute("BEGIN IMMEDIATE")
        trace = []
        con.set_trace_callback(trace.append)
        result = store.put_many(con, [at(first, 5), at(other, 7), at(first, 6)])
        con.set_trace_callback(None)
        assert result["record_ids"] == [latest["record_id"], b["record_id"], latest["record_id"]]
        assert result["duplicate"] == 3
        for key, count, seen in ((a, 1, 1), (b, 2, 7), (latest, 3, 6), (late, 1, 2)):
            meta = store.row_meta(con, key["record_id"])
            assert (meta["seen_count"], meta["last_seen_at"]) == (count, t(seen))
        assert store.get(con, latest["record_id"]) == at(first, 4)
        updates = [q for q in trace if q.startswith("UPDATE records")]
        assert len(updates) == 3
        for sql in updates:
            plan = " ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql))
            assert "INTEGER PRIMARY KEY" in plan and "records_rid" not in plan
        assert con.in_transaction
        con.rollback()
        assert [tuple(r) for r in con.execute("SELECT * FROM records ORDER BY rid")] == before


@pytest.mark.parametrize("missing", [None, ""])
def test_old_payload_clock_wins_over_an_earlier_source_even_after_resighting(missing):
    with store.opened() as con:
        a = h.offer()
        initial = at(a, 6, src=t(5))
        saved = store.put(con, initial)
        row = store._current_row(con, "offer", *a.identity())
        assert row["payload"] is None and store.current_times(row) == (t(6), t(5))
        # Legacy row with the only source timestamp in the immutable payload.
        with con:
            con.execute("UPDATE records SET source_updated_at=?, last_source_updated_at=?", (missing, missing))
        row = store._current_row(con, "offer", *a.identity())
        assert row["payload"] and store.current_times(row) == (t(6), t(5))
        again = store.put(con, at(a, 9, src=t(4)))
        assert again == dict(saved, status="duplicate")
        changed = replace(a, line=18.5)
        assert store.put(con, at(changed, 10, src=t(4)))["status"] == "late"
        assert store.put(con, at(changed, 8, src=t(7)))["status"] == "revision"
        assert store.get(con, saved["record_id"]) == initial
        meta = store.row_meta(con, saved["record_id"])
        assert (meta["known_at"], meta["last_seen_at"], meta["last_source_updated_at"]) == (t(6), t(9), t(5))


def test_archived_return_keeps_its_own_sightings():
    with store.opened() as con:
        old = store.put(con, h.offer(observed_at=T_OLD))
        assert archive.run_pass(con, now=NOW)["rows"] == 1
        back = store.put(con, at(h.offer(), 10))
        assert back["revision"] == 2
        assert store.put(con, at(h.offer(), 12)) == dict(back, status="duplicate")
        assert store.row_meta(con, back["record_id"])["seen_count"] == 2
        assert store.row_meta(con, old["record_id"])["seen_count"] == 1
