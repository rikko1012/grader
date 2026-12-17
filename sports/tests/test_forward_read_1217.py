"""fwd-read-1217: the forecast run's slate copy is brought up to date from the rows written since, with the rows, order and times a full
read gives - whatever another job writes between or during the passes."""
import random
from contextlib import closing
from dataclasses import replace

import pytest

from sports import slate_read, store
from sports.model import forward_read
from sports.tests import helpers as h
from sports.tests.test_line_correctness import at, t

E = ["nba:espn:1", "nba:espn:2"]


def full(con, ids, cut, platforms=None):
    data, _ = slate_read.current(con, "nba", set(ids), cut, forward=True)
    data = [x for x in data if platforms is None or x[1].platform in platforms]
    return [(rid, o) for rid, o, _ in data], {rid: (m["last_seen_at"], m["last_source_updated_at"]) for rid, _, m in data}


def same(win, con, ids, cut, platforms=None):
    rows, times = full(con, ids, cut, platforms)
    assert win.read(ids, cut) == rows
    assert {rid: win.times(rid) for rid, _ in rows} == times


@pytest.mark.parametrize("seed", range(12))
def test_random_writes_by_another_job_equal_a_full_read(tmp_path, seed):
    rnd, db = random.Random(seed), tmp_path / "s.db"
    with closing(store.connect(db)) as con, closing(store.connect(db)) as other:
        base, now = h.offer(event_id=E[0]), 0

        def write(c, n):
            for _ in range(n):
                store.put(c, at(replace(base, offer_id=f"o{rnd.randrange(14)}", platform=rnd.choice(["prizepicks", "underdog", "betrivers"]),
                                        line=rnd.choice([10.5, 11.5, 12.5]), event_id=rnd.choice(E + ["nba:espn:off"]),
                                        availability=rnd.choice(["open", "open", "removed"])), max(0, now - rnd.choice([0, 0, 0, 3]))))
        write(other, 30)
        win = forward_read.Window(con, "nba")
        same(win, con, E, t(now))
        for step in range(8):
            now += rnd.choice([0, 1, 2])
            write(rnd.choice([con, other]), rnd.choice([0, 1, 6]))
            if step == 5:
                win.only(("prizepicks", "underdog"))
            same(win, con, E if step % 3 else E[:1], t(now), ("prizepicks", "underdog") if step >= 5 else None)
            assert not con.in_transaction
        assert win.full == 1 and win.delta >= 1


def test_a_write_during_the_first_read_keeps_the_copy_and_arrives_next(tmp_path, monkeypatch):
    db = tmp_path / "s.db"
    with closing(store.connect(db)) as con, closing(store.connect(db)) as other:
        base = h.offer(event_id=E[0])
        store.put(other, at(base, 0))
        real = slate_read.current

        def busy(*a, **k):
            store.put(other, at(replace(base, line=33.5), 2))              # the books job, mid-read
            return real(*a, **k)
        monkeypatch.setattr(slate_read, "current", busy)
        win = forward_read.Window(con, "nba")
        first = win.read(E, t(5))
        assert [o.line for _, o in first] == [base.line] and win.stamp is not None
        monkeypatch.setattr(slate_read, "current", real)
        same(win, con, E, t(5))
        assert [o.line for _, o in win.rows] == [33.5] and (win.full, win.delta) == (1, 1)


def test_anything_unproven_is_a_full_read(tmp_path, monkeypatch):
    db = tmp_path / "s.db"
    with closing(store.connect(db)) as con, closing(store.connect(db)) as other:
        base = h.offer(event_id=E[0])
        for n in range(4):
            store.put(other, at(replace(base, offer_id=f"k{n}"), n))
        win = forward_read.Window(con, "nba")
        same(win, con, E[:1], t(10))
        same(win, con, E, t(10))                                           # a wider slate
        assert win.full == 2
        same(win, con, E, t(1))                                            # an earlier cut-off
        assert win.full == 3
        same(win, con, E, t(10))                                           # rows past the last cut-off became current
        assert win.full == 4
        with store.write_tx(other):
            other.execute("DELETE FROM records WHERE source_key = (SELECT source_key FROM records LIMIT 1)")     # archived meanwhile
        same(win, con, E, t(10))
        assert win.full == 5
        monkeypatch.setattr(forward_read, "DELTA_MAX", 1)
        for n in range(3):
            store.put(other, at(replace(base, offer_id=f"m{n}"), 4))
        same(win, con, E, t(10))
        assert win.full == 6 and win.delta == 0


def test_switch_off_is_the_full_read_each_time(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_FORWARD_READ_DELTA", "0")
    db = tmp_path / "s.db"
    with closing(store.connect(db)) as con, closing(store.connect(db)) as other:
        base = h.offer(event_id=E[0])
        store.put(other, at(base, 0))
        win = forward_read.Window(con, "nba")
        same(win, con, E, t(5))
        store.put(other, at(replace(base, line=33.5), 2))
        same(win, con, E, t(5))
        assert (win.full, win.delta) == (2, 0)
