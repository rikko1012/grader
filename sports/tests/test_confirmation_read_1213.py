from contextlib import closing
import sqlite3
from sports import confirmation_read as cr, store
from sports.tests.test_fc_confirmed_1204 import _fc, _offer, T1, T2, T3, T4
from sports.tests import slip_world as sw


def test_identical_order_fast_slow_and_time_bounds(monkeypatch):
    with closing(store.connect()) as c:
        store.put(c, sw.ev(1))
        o, rid = _offer(c)
        a, b = _fc(rid, o, T1), _fc(rid, o, T2, 0.62)
        store.put(c, a)
        store.put(c, b)
        store.put(c, _fc(rid, o, T3))
        items = [(a, (rid, i)) if i % 2 else (b, (rid, i)) for i in range(2 * cr.SIZE + 1)]
        for now in [None, T1, T2, T3, T4]:
            monkeypatch.setenv("SPORTS_CONFIRM_BATCH_1213", "0")
            full = list(cr.attach(c, items, now, True))
            monkeypatch.delenv("SPORTS_CONFIRM_BATCH_1213")
            queries = []
            writes = c.total_changes
            c.set_trace_callback(queries.append)
            assert list(cr.attach(c, iter(items), now, True)) == full
            assert c.total_changes == writes
            assert len(queries) == 3
            assert "SCAN forecast_keys" not in str(
                [tuple(r) for r in c.execute("EXPLAIN QUERY PLAN " + queries[0])]
            )
            c.set_trace_callback(None)
        # A confirmation for an older forecast using the same inputs belongs only to the indexed ID.
        dup = _fc(rid, o, T2)
        assert [x[2] for x in cr.attach(c, [(dup, ()), (a, ())], T4, True)] == [None, T3]
        assert all(x[2] is None for x in cr.attach(c, items, T4, False))


def test_absent_schema_and_empty():
    with closing(sqlite3.connect(":memory:")) as c:
        assert list(cr.attach(c, [], T1, True)) == []
        o = sw.offer("1", "A1", 1, platform="prizepicks")
        a = _fc("unlinked", o, T1)
        assert list(cr.attach(c, [(a, ("x",))], T4, True)) == [(a, ("x",), None)]
