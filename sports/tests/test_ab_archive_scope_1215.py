"""The cost of finding 128 known archived rows must not scale with every other game."""

import time
from types import SimpleNamespace

from sports import store
from sports import auto_build_results as ab
from sports.tests.test_autobuild_read_1215 import _archived


def _decoys(con, start, stop):
    con.executemany(
        "INSERT INTO arch_segs(id,kind,source,source_key,league,file,min_rev,max_rev) "
        "SELECT ?,kind,source,?,league,file,1,1 FROM arch_segs WHERE id=(SELECT min(id) FROM arch_segs)",
        ((i, f"cold-{i}") for i in range(start, stop)),
    )
    con.executemany(
        "INSERT INTO arch_revs(rid,seg,revision,h,known,late,ln) VALUES(?,?,1,1,1700000000,1,0)",
        ((i, i) for i in range(start, stop)),
    )
    con.commit()


def _lookup(con, ids):
    steps = 0

    def count():
        nonlocal steps
        steps += 1
        return 0

    con.set_progress_handler(count, 100)
    try:
        sample = SimpleNamespace(league="nfl")
        found = dict(ab._records(con, ids, "offer", time.monotonic() + 10, sample))
        assert set(found) == set(ids[:3])
        return steps
    finally:
        con.set_progress_handler(None, 0)


def test_archive_lookup_scales_with_requested_rows_only():
    _archived()
    with store.opened() as con:
        ids = [v[0] for v in con.execute("SELECT record_id FROM records_meta_all WHERE kind='offer'")]
        assert len(ids) == 3
        _decoys(con, 10_000, 10_125)
        ids.extend(v[0] for v in con.execute("SELECT record_id FROM records_meta_all WHERE rid >= 10000"))
        assert len(ids) == 128
        # Include late archive records in the lookup but never accept them.
        _lookup(con, ids)
        small = _lookup(con, ids)
        _decoys(con, 10_125, 30_125)
        expanded = _lookup(con, ids)
        assert expanded < 2 * small + 50, (small, expanded)
