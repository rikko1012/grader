"""Active quote paging must not resurrect an old game or skip earlier forecast IDs."""

from dataclasses import replace
from contextlib import closing

import pytest
from sports import snapshots, slate_read, store
from sports.tests import helpers as h
from sports.tests.test_line_correctness import at, t


def check(c, events, asof):
    old = [
        x
        for x in snapshots._slate_offers(c, "nba", events, asof)
        if x[1].event_id in events and x[1].availability == "open"
    ]
    ledger = snapshots._offer_revisions(c, "nba", asof, events)
    assert slate_read.current(c, "nba", events, asof) == (old, ledger)


@pytest.mark.parametrize("cut", [1, 6, 11, 19, 23, 28, 40])
def test_remaps_off_slate_and_out_of_order_returns(cut):
    with closing(store.connect()) as c:
        root = h.offer()
        off = "nba:espn:unlisted"
        events = [root.event_id, "nba:espn:2"]
        for oid in ("kept", "withdrawn", "reopened", "remap", "late", "other", "off"):
            store.put(c, at(replace(root, offer_id=oid), 0))
        for oid in ("reopened", "withdrawn"):
            store.put(c, at(replace(root, offer_id=oid, availability="removed"), 5))
        store.put(c, at(replace(root, offer_id="reopened", line=3.5), 20))
        store.put(c, at(replace(root, offer_id="remap", event_id=off), 10))
        store.put(c, at(replace(root, offer_id="remap", event_id=events[1]), 25))
        store.put(c, at(replace(root, offer_id="kept", line=15.5), 5))
        store.put(c, at(replace(root, offer_id="late", line=8), 15))
        assert store.put(c, at(replace(root, offer_id="late", line=9), 10))["status"] == "late"
        store.put(c, at(replace(root, offer_id="other", event_id=events[1]), 22))
        store.put(c, at(replace(root, offer_id="off", event_id=None), 22))
        store.put(c, at(replace(root, offer_id="added", event_id=off), 3))
        store.put(c, at(replace(root, offer_id="added"), 15))
        changes = c.total_changes
        for slate in ([], events, events[:1], events[1:], events * 2):
            check(c, slate, t(cut))
        assert c.total_changes == changes


def test_lookup_count_follows_batches_instead_of_player_lines():
    with closing(store.connect()) as c:
        n = slate_read.BATCH + 2
        small = [h.offer(oid=f"pp:{i}") for i in range(n)]
        store.put_many(c, small)
        trace = []
        c.set_trace_callback(trace.append)
        offers, revs = slate_read.current(c, "nba", [small[0].event_id], t(30))
        c.set_trace_callback(None)
        assert len(offers) == len(revs) == n
        sql = [s for s in trace if "FROM records" in s]
        assert len(sql) == 3
        plans = [" ".join(r[3] for r in c.execute("EXPLAIN QUERY PLAN " + q)) for q in sql]
        assert "records_event" in plans[0]
        assert all("records_current" in plan and "PRIMARY KEY" in plan for plan in plans[1:])
        assert not any("SCAN records" in plan for plan in plans)
        check(c, [small[0].event_id], t(30))


def test_read_rollback(monkeypatch):
    monkeypatch.delenv("SPORTS_SLATE_READ_1213", raising=False)
    assert slate_read.enabled()
    monkeypatch.setenv("SPORTS_SLATE_READ_1213", "0")
    assert not slate_read.enabled()
