"""One current-slate read, no season scan and no change in slipped decisions."""

from contextlib import closing
import pytest

from sports import store
from sports.tests import slip_world as w
from sports.slips import pool

FLAG = "SPORTS_SLIP_READ_1213"


def _frozen(b):
    return {**b, "legs": [leg.to_dict() for leg in b["legs"]]}


@pytest.mark.parametrize("policy", ["research", "member"])
@pytest.mark.parametrize("confirm", ["0", "1"])
def test_compare_all_decisions_not_just_counts(monkeypatch, policy, confirm):
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", confirm)
    monkeypatch.setenv("SPORTS_CONFIRM_BATCH_1213", "1")
    with closing(store.connect()) as con:
        w.world(con, [(f"a{n}", f"H{n}", n, "over", 0.61) for n in range(1, 5)])
        w.put_leg(con, w.offer("other", "H2", 2, platform="prizepicks"))
        first = w.offer("moved", "H3", 3, line=8.5, oid="ud:changed")
        w.put_leg(con, first)
        store.put(con, w.offer("moved", "H3", 3, line=11.5, oid="ud:changed"))
        w.put_leg(
            con,
            w.offer("old", "H4", 4, observed_at="2026-10-23T19:00:00Z"),
            forecast_at="2026-10-23T19:00:00Z",
        )
        w.put_leg(con, w.offer("research", "H2", 2), research_only=True)
        monkeypatch.setenv(FLAG, "0")
        original = _frozen(pool.build(con, "nba", "underdog", now=w.NOW, policy=policy))
        assert original["legs"] and original["excluded"]
        sql = []
        con.set_trace_callback(sql.append)
        monkeypatch.setenv(FLAG, "1")
        new = _frozen(pool.build(con, "nba", "underdog", now=w.NOW, policy=policy))
        con.set_trace_callback(None)
        assert original == new
        assert not any("SELECT record_id, revision, last_seen_at FROM records" in s for s in sql)
        forecast = [s for s in sql if "kind='forecast'" in s and "payload" in s]
        assert forecast and all("records_event" in s for s in forecast)
        assert len([s for s in sql if "FROM forecast_keys" in s]) <= 1


def test_selection_conflicts_time_ties_empty_keep_and_older_db(monkeypatch):
    with closing(store.connect()) as con:
        store.put(con, w.ev(1))
        o = w.offer("twins", "H1", 1)
        rid, _ = w.put_leg(con, o)
        store.put(con, w.forecast(rid, o, model="test-m2"))

        def selected():
            return pool._forecasts_by_offer(con, "nba", w.NOW, [o.event_id], want={rid})

        monkeypatch.setenv(FLAG, "0")
        control = selected()
        assert len(control[rid]) == 2
        monkeypatch.setenv(FLAG, "1")
        assert selected() == control
        sql = []
        con.set_trace_callback(sql.append)
        assert not pool._forecasts_by_offer(con, "nba", w.NOW, [o.event_id], want=set())
        assert not sql
        con.set_trace_callback(None)
        con.execute("DROP INDEX records_event")
        assert selected() == control
        assert not pool._forecasts_by_offer(con, "nfl", w.NOW, [o.event_id], want={rid})
