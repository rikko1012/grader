"""Current, resolved ESPN player identities for rotating history collection."""
from contextlib import closing
from dataclasses import replace

import pytest

from sports import history_ids, snapshots, store
from sports.tests import helpers as h
from sports.tests.test_line_correctness import at, t


def pid(i):
    return f"nba:player:espn:{i}"


def compare(c, clock, monkeypatch):
    with monkeypatch.context() as m:
        m.setenv("SPORTS_HISTORY_IDS_1213", "0")
        old = snapshots.board_player_ids(c, "nba", clock)
    with monkeypatch.context() as m:
        m.setenv("SPORTS_HISTORY_IDS_1213", "1")
        m.setattr(snapshots, "_slate_offers", lambda *_: pytest.fail("using old reader"))
        current = snapshots.board_player_ids(c, "nba", clock)
    assert old == current
    return current


def test_history_live_identity_movement(monkeypatch):
    with closing(store.connect()) as c:
        e = h.event()
        root = h.offer()
        store.put(c, at(e, 0))
        store.put(c, at(h.event("nba:espn:old", start=t(6)), 0))
        for i in range(7):
            store.put(c, at(replace(root, offer_id=f"pp:{i}", player_id=pid(i)), 1))
        store.put(c, at(h.offer(oid="pp:a", player_id=pid(1)), 2))
        store.put(c, at(h.offer(oid="pp:b", player_id=None), 3))
        store.put(c, at(h.offer(oid="pp:2", player_id=pid(2), event_id="nba:espn:off"), 4))
        store.put(c, at(h.offer(oid="pp:3", player_id=pid(3), event_id="nba:espn:old"), 5))
        store.put(c, at(h.offer(oid="pp:5", player_id=pid(55)), 8))
        store.put(c, at(replace(root, offer_id="pp:6", player_id=None), 10))
        for i in (0, 1):
            store.put(c, at(replace(root, player_id=pid(i), offer_id=f"pp:{i}", availability="removed"), 7))
        assert store.put(c, at(h.offer(oid="pp:1", player_id=pid(11)), 3))["status"] == "late"
        store.put(c, at(h.offer(oid="pp:0", player_id=pid(0)), 18))
        changes = c.total_changes
        for cut in range(21):
            result = compare(c, t(cut), monkeypatch)
            if cut == 11:
                assert result == [pid(1), pid(4), pid(55)]
        assert result == [pid(0), pid(1), pid(4), pid(55)]
        assert c.total_changes == changes
        assert not c.in_transaction


def test_current_many_ids_and_rollback(monkeypatch):
    with closing(store.connect()) as c:
        store.put(c, h.event())
        n = history_ids.PAGE + 7
        store.put_many(c, [h.offer(oid=f"pp:{i}", player_id=pid(i)) for i in range(n)])
        clock = t(30)
        events = [f"nba:espn:{i}" for i in range(2*n)]
        trace = []
        c.set_trace_callback(trace.append)
        result = history_ids.players(c, "nba", events, clock)
        c.set_trace_callback(None)
        assert result == sorted(pid(i) for i in range(n))
        queries = [q for q in trace if "SELECT x.rid" in q]
        assert len(queries) == 2
        for q in queries:
            plan = " ".join(r[3] for r in c.execute("EXPLAIN QUERY PLAN " + q))
            assert "records_offer_seen" in plan and "PRIMARY KEY" in plan
            assert "SCAN records" not in plan
        assert history_ids.players(c, "nfl", events, clock) == []
        assert history_ids.players(c, "nba", [], clock) == []
        monkeypatch.setattr(history_ids, "supported", lambda *_: False)
        assert snapshots.board_player_ids(c, "nba", clock) == result


def test_older_still_open_other_offers_and_external_tx(monkeypatch):
    with closing(store.connect()) as c:
        store.put(c, h.event())
        store.put(c, h.offer(oid="pp:old"))
        root = h.offer()
        n = history_ids.PAGE + 1
        store.put_many(c, [h.offer(oid=f"pp:{i}") for i in range(n)])
        store.put_many(c, [at(replace(root, offer_id=f"pp:{i}", availability="removed"), 10) for i in range(n)])
        c.execute("BEGIN")
        assert compare(c, t(20), monkeypatch) == [root.player_id]
        assert c.in_transaction
        c.rollback()
        assert not c.in_transaction


@pytest.mark.parametrize("seed", [109, 113, 1001, 4431])
def test_random_game_rosters_with_historical_cutoffs(seed, monkeypatch):
    from random import Random
    rng = Random(seed)
    with closing(store.connect()) as c:
        events = ["nba:espn:1", "nba:espn:2", "nba:espn:3", None]
        store.put(c, at(h.event(), 0))
        store.put(c, at(h.event(events[1], start=t(14)), 0))
        for ts in (1, 3, 7, 6, 9, 15, 20):
            records = []
            for i in range(36):
                if rng.random() < .25:
                    continue
                row = h.offer(platform=("underdog" if i%2 else "prizepicks"), oid=f"offer:{i//2}",
                              line=ts+0.5, event_id=rng.choice(events),
                              player_id=rng.choice([None, pid(rng.randint(1, 26))]))
                records.append(at(replace(row, availability=rng.choice(["open", "open", "removed"])), ts))
            outcome = store.put_many(c, records)
            assert not outcome["invalid"]
        for cut in range(23):
            compare(c, t(cut), monkeypatch)


def test_read_failure_leaves_connections_usable(monkeypatch):
    monkeypatch.setattr(history_ids, "from_dict", lambda *_: 1 / 0)
    with closing(store.connect()) as c:
        store.put(c, h.offer())
        for was_open in [False, True]:
            if was_open:
                c.execute("BEGIN")
            with pytest.raises(ZeroDivisionError):
                history_ids.players(c, "nba", [h.offer().event_id], t(20))
            assert c.in_transaction == was_open
            c.rollback()
