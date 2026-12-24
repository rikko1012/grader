"""sports-fast-1223: the slate copy the forecast job keeps from run to run gives the rows, order and times a full read
gives, whatever was written, re-sighted, moved, archived or damaged between two runs. No network; test fixtures only."""
import random
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from sports import slate_read, store
from sports.model import forward_read, forward_slate, pipeline
from sports.tests import helpers as h

E = ["nba:espn:1", "nba:espn:2", "nba:espn:3"]
T0 = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
PLATFORMS = ["prizepicks", "underdog", "betrivers", "fanduel", "unibet_au"]


def ts(minutes):
    return (T0 + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def at(o, minutes, src=None):
    return replace(o, observed_at=ts(minutes), known_at=ts(minutes), source_updated_at=ts(src) if src is not None else None,
                   source_time_unknown=src is None)


def full(con, ids, cut):
    data, _ = slate_read.current(con, "nba", set(ids), cut, forward=True)
    data = [x for x in data if x[1].platform not in forward_slate.UNUSED]
    return [(rid, o) for rid, o, _ in data], {rid: (m["last_seen_at"], m["last_source_updated_at"]) for rid, _, m in data}


def same(win, con, ids, cut):
    rows, times = full(con, ids, cut)
    assert win.read(ids, cut) == rows
    assert {rid: win.times(rid) for rid, _ in rows} == times
    assert not con.in_transaction
    return rows


def run(con, ids, cut):
    """One forecast run's first read: a new process, a new window."""
    win = forward_slate.open_window(con, "nba")
    assert isinstance(win, forward_slate.KeptWindow)
    return win, same(win, con, ids, cut)


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "canonical.db"
    with closing(store.connect(p)):
        pass
    return p


@pytest.mark.parametrize("seed", range(10))
def test_random_days_equal_a_full_read_at_every_run(db, seed):
    rnd, base, now = random.Random(seed), h.offer(event_id=E[0]), 0
    with closing(store.connect(db)) as con, closing(store.connect(db)) as other:
        last = {}

        def write(n):
            for _ in range(n):
                k = f"o{rnd.randrange(30)}"
                p = rnd.choice(PLATFORMS)
                if (p, k) in last and rnd.random() < .5:
                    o = last[p, k]                                       # listed again, unchanged: times move in place
                else:
                    o = replace(base, offer_id=k, platform=p, line=rnd.choice([10.5, 11.5, 12.5]),
                                event_id=rnd.choice(E + ["nba:espn:off"]), availability=rnd.choice(["open", "open", "removed"]))
                last[p, k] = o
                m = max(0, now - rnd.choice([0, 0, 0, 3, 20]))
                store.put(rnd.choice([con, other]), at(o, m, rnd.choice([None, max(0, m - 1), max(0, m - 9)])))

        write(60)
        ids, kept = list(E), 0
        for step in range(14):
            now += rnd.choice([10, 30, 30, 90, 1500])
            write(rnd.choice([0, 3, 25]))
            if step == 9:
                ids = ids[1:]                                            # its first game started
            if rnd.random() < .3:                                        # the archive takes identities unseen for 72 h
                with store.write_tx(other):
                    other.execute("DELETE FROM records WHERE (source, source_key) IN (SELECT source, source_key FROM records "
                                  "GROUP BY source, source_key HAVING MAX(COALESCE(last_seen_at, known_at)) < ?)",
                                  (ts(now - 72 * 60),))
            win, rows = run(con, ids, ts(now))
            kept += win.report["kept"]
            got = forward_slate.current(con, "nba", ids, ts(now))
            want = {rid for rid in pipeline.current_offer_ids(con, "nba", ids) if ":unibet_au:" not in rid}
            assert set(got) == want == {rid for rid, _ in rows}
            assert all(con.execute("SELECT rid FROM records WHERE record_id=?", (r,)).fetchone()[0] == n for r, n in got.items())
            write(rnd.choice([0, 4]))                                    # the books job, during the run
            same(win, con, ids, ts(now + 1))
            now += 1
            if step % 4 == 3:
                win.only(("prizepicks", "underdog"))
                write(3)
                want = [x for x in full(con, ids, ts(now))[0] if x[1].platform in ("prizepicks", "underdog")]
                assert win.read(ids, ts(now)) == want
        assert kept >= 12, kept                                          # only the first run read the whole slate


def test_a_quiet_store_is_answered_without_reading_one_offer_row(db):
    with closing(store.connect(db)) as con:
        for n in range(50):
            store.put(con, at(replace(h.offer(event_id=E[0]), offer_id=f"o{n}"), 0))
        run(con, E, ts(1))
        run(con, E, ts(120))                                             # past the margin: nothing seen since
        seen = []
        con.set_trace_callback(seen.append)
        win = forward_slate.open_window(con, "nba")
        assert len(win.read(E, ts(240))) == 50 and win.report == {"kept": 1, "full": 0, "checked": 0, "mismatch": 0}
        con.set_trace_callback(None)
        assert not [q for q in seen if "payload" in q or "records_current_league" in q or "records_event" in q], seen


def test_what_cannot_be_proven_is_a_full_read(db, monkeypatch):
    with closing(store.connect(db)) as con:
        base = h.offer(event_id=E[0])
        for n in range(6):
            store.put(con, at(replace(base, offer_id=f"o{n}", event_id=E[n % 2]), n))
        why = lambda ids, cut: (lambda w: (w.report["full"], w.why))(run(con, ids, ts(cut))[0])     # noqa: E731
        assert why(E[:1], 10) == (1, "no file")
        assert why(E[:1], 11) == (0, None)
        assert why(E, 12) == (1, "wider slate")
        assert why(E, 9) == (1, "earlier cut-off")
        store.put(con, at(replace(base, offer_id="ahead"), 20))
        assert why(E, 15) == (1, "row dated ahead")
        assert why(E, 25) == (1, "row dated ahead")
        assert why(E, 26) == (0, None)
        monkeypatch.setattr(forward_slate, "DELTA_MAX", 1)
        for n in range(3):
            store.put(con, at(replace(base, offer_id=f"m{n}"), 27))
        assert why(E, 28) == (1, "too many new rows")
        p = forward_slate.path("nba")
        good = p.read_bytes()
        for bad in (b"", b"not a database" * 90, good[:len(good) // 2]):
            p.write_bytes(bad)
            assert why(E, 29)[0] == 1
            assert why(E, 29) == (0, None)
        with closing(sqlite3.connect(p)) as side, side:                 # one damaged payload: read from the store
            side.execute("UPDATE pay SET v = x'00' WHERE rid = (SELECT MIN(rid) FROM pay)")
            side.execute("UPDATE pay SET v = (SELECT v FROM pay ORDER BY rid DESC LIMIT 1) WHERE rid = "
                         "(SELECT MIN(rid) FROM pay WHERE rid > (SELECT MIN(rid) FROM pay))")
        assert why(E, 30) == (0, None)
        with store.write_tx(con):                                       # a restored / replaced store
            con.execute("UPDATE records SET record_id = record_id || 'x' WHERE rid = (SELECT MAX(rid) FROM records)")
        assert why(E, 31) == (1, "another store")


def test_the_full_read_every_few_hours_compares_the_kept_copy(db, monkeypatch):
    with closing(store.connect(db)) as con:
        for n in range(5):
            store.put(con, at(replace(h.offer(event_id=E[0]), offer_id=f"o{n}"), 0))
        run(con, E, ts(1))
        clock = forward_slate.time.time()
        monkeypatch.setattr(forward_slate.time, "time", lambda: clock + 4.1 * 3600)
        assert run(con, E, ts(300))[0].report == {"kept": 0, "full": 1, "checked": 1, "mismatch": 0}
        assert run(con, E, ts(301))[0].report["kept"] == 1
        monkeypatch.setattr(forward_slate.time, "time", lambda: clock + 9 * 3600)
        with store.write_tx(con):                                       # a change no writer makes: found and put right
            con.execute("UPDATE records SET last_source_updated_at = ? WHERE source_key = 'o1'", (ts(0),))
        assert run(con, E, ts(600))[0].report == {"kept": 0, "full": 1, "checked": 1, "mismatch": 1}


def test_switch_off_is_the_previous_window_and_keeps_nothing(db, monkeypatch):
    monkeypatch.setenv("SPORTS_FORWARD_SLATE_KEEP", "0")
    with closing(store.connect(db)) as con:
        store.put(con, at(h.offer(event_id=E[0]), 0))
        win = forward_slate.open_window(con, "nba")
        assert type(win) is forward_read.Window and len(win.read(E, ts(1))) == 1
        assert not forward_slate.path("nba").exists() and forward_slate.current(con, "nba", E, ts(1)) is None
