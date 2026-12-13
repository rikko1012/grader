"""The speed path only shares identical canonical inputs, never forecasts."""

from contextlib import closing
from dataclasses import replace

import pytest

from sports import snapshots, store
from sports.model import forward, forward_read, pipeline
from sports.tests import helpers as h
from sports.tests.test_line_correctness import at, t


def offered(c, ids, when):
    return [(rid, o) for rid, o, meta in snapshots._slate_offers(c, "nba", ids, when) if o.event_id in ids]


@pytest.mark.parametrize("minute", [0, 4, 8, 11, 14, 19, 30])
def test_scoped_including_remaps_late_withdrawals_and_returns(minute):
    with closing(store.connect()) as c:
        base = h.offer()
        one = base.event_id
        two = "nba:espn:2"
        for rid in ("held", "moving", "other", "late", "unchanged", "back"):
            store.put(c, at(replace(base, offer_id=rid), 0))
        store.put(c, at(replace(base, offer_id="held", availability="removed"), 3))
        store.put(c, at(replace(base, offer_id="late", line=10), 9))
        assert store.put(c, at(replace(base, offer_id="late", line=8), 5))["status"] == "late"
        for rid in ("back", "moving"):
            store.put(c, at(replace(base, offer_id=rid, event_id=two), 6))
        store.put(c, at(replace(base, offer_id="back", line=6), 12))
        store.put(c, at(replace(base, offer_id="held", line=7), 15))
        before = c.total_changes
        for ev in ([], [one], [two], [one, two, one]):
            expect = offered(c, ev, t(minute))
            win = forward_read.Window(c, "nba")
            out = win.read(ev, t(minute))
            assert out == expect
            for rid, _ in out:
                full = store.row_meta(c, rid)
                assert win.times(rid) == (full.get("last_seen_at"), full.get("last_source_updated_at"))
            assert win.read(ev[:1], t(minute)) == offered(c, ev[:1], t(minute))
        assert c.total_changes == before


def test_three_passes_one_load_and_later_cutoff(monkeypatch):
    with closing(store.connect()) as c:
        base = h.offer()
        one = [base.event_id]
        store.put(c, at(base, 0))
        store.put(c, at(replace(base, line=13.5), 17))
        win = forward_read.Window(c, "nba")
        clock = [t(1)]
        monkeypatch.setattr(forward, "now_utc", lambda: clock[0])
        sql = []
        c.set_trace_callback(sql.append)
        result = list(forward._slate_offers(c, "nba", one, window=win))
        clock[0] = t(3)
        assert list(forward._slate_offers(c, "nba", one, window=win)) == result
        assert forward._target_slate_by_market(c, "nba", one, [base.stat], window=win) == {base.stat: result}
        c.set_trace_callback(None)
        reads = [s for s in sql if "INDEXED BY records_event" in s]
        assert len(reads) == 1
        assert all(
            "SCAN records" not in str(list(map(tuple, c.execute("explain query plan " + s))))
            for s in sql
            if "FROM records" in s
        )
        assert win.read(one, t(18)) == offered(c, one, t(18)) != result
        assert win.read(one, t(1)) == result
        store.put(c, at(replace(base, line=14.5), 14))
        assert win.read(one, t(30)) == offered(c, one, t(30))


def test_second_writer_invalidates_current_and_moved(tmp_path):
    db = tmp_path / "player.db"
    with closing(store.connect(db)) as c, closing(store.connect(db)) as other:
        x = h.offer()
        e = [x.event_id]
        store.put(c, at(x, 1))
        win = forward_read.Window(c, "nba")
        y = win.read(e, t(15))
        store.put(other, at(replace(x, line=19.5), 2))
        assert win.read(e, t(15)) == offered(c, e, t(15)) != y
        store.put(c, at(replace(x, event_id="nba:espn:second"), 8))
        assert win.read(e, t(15)) == []
        assert win.read(["nba:espn:second"], t(15)) == offered(c, ["nba:espn:second"], t(15))


def test_switch(monkeypatch):
    monkeypatch.setenv("SPORTS_FORWARD_READ_1213", "0")
    assert forward_read.open_window(None, "nba") is None
    monkeypatch.delenv("SPORTS_FORWARD_READ_1213")
    with closing(store.connect()) as db:
        assert forward_read.open_window(db, "nba") is not None
        assert forward_read.open_window(db, "nfl") is not None
        assert forward_read.open_window(db, "mlb") is None


def test_snapshot_ids_identical_for_remaps_withdrawals_batches(monkeypatch):
    with closing(store.connect()) as c:
        base = h.offer()
        e1 = base.event_id
        e2 = "nba:espn:2"
        store.put(c, at(base, 0))
        store.put(c, at(replace(base, event_id=e2), 2))
        store.put(c, at(replace(base, offer_id="held"), 0))
        store.put(c, at(replace(base, offer_id="held", availability="removed"), 5))
        store.put(c, at(replace(base, offer_id="late"), 5))
        store.put(c, at(replace(base, offer_id="late", line=6), 4))
        changes = c.total_changes
        for ids in ([], [e1], [e2], [e1, e2], [e1] + ["nba:espn:miss"] * 399 + [e2]):
            monkeypatch.setenv("SPORTS_FORWARD_READ_1213", "0")
            old = pipeline.current_offer_ids(c, "nba", ids)
            monkeypatch.delenv("SPORTS_FORWARD_READ_1213")
            trace = []
            c.set_trace_callback(trace.append)
            assert pipeline.current_offer_ids(c, "nba", ids) == old
            c.set_trace_callback(None)
            assert not any("CROSS JOIN" in q for q in trace)
            assert c.total_changes == changes
