"""Read-only settlement shortcuts. SQLite data versions are local to a connection."""
import sqlite3
from contextlib import closing

import pytest

from sports import settle_run
from sports.model import learning


def _fixture(path=":memory:"):
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE records (rid INTEGER PRIMARY KEY, kind TEXT, event_id TEXT, known_at TEXT);
        CREATE INDEX records_event ON records (kind,event_id,known_at);
    """)
    return con


def _put(db, ev, kind="settlement", stamp="2026-12-20"):
    db.execute("INSERT INTO records(kind,event_id,known_at) VALUES (?,?,?)", (kind, ev, stamp))


def test_window_discovery_preserves_cutoffs_empty_events_nulls_and_legacy_index(monkeypatch):
    with closing(_fixture()) as db:
        assert learning._settled_events(db, "2025") == set()
        with db:
            for ev in [None, "", "nba:espn:1", "N", "n", "a:β", "0", "nfl:2", "nba:1:late"]:
                _put(db, ev, "settlement", "2026-10-01")
                _put(db, ev, "settlement", "2026-10-02")
                _put(db, ev, "forecast", "2027-10-02")
            _put(db, "only-settled", stamp="2026-11-10")
            _put(db, "only-forecast", "forecast")
            for i in range(1250):
                _put(db, f"event:{i}", stamp="2026-10-03")
        cutoffs = ["2026-09-01", "2026-10-02", "2026-10-03", "2026-11-10", "2026-12-01"]
        monkeypatch.setenv("SPORTS_SETTLE_READ_ONCE_1221", "0")
        old = [learning._settled_events(db, stamp) for stamp in cutoffs]
        monkeypatch.setenv("SPORTS_SETTLE_READ_ONCE_1221", "1")
        assert [learning._settled_events(db, stamp) for stamp in cutoffs] == old
        plan = db.execute("EXPLAIN QUERY PLAN " + learning._SETTLED_EVENTS, (cutoffs[0],))
        scans = [r[-1] for r in plan if "records" in r[-1]]
        assert len(scans) == 3 and all("COVERING INDEX records_event" in r for r in scans)
        db.execute("DROP INDEX records_event")
        assert [learning._settled_events(db, stamp) for stamp in cutoffs] == old


def test_same_pass_reuse_only_while_database_and_connection_are_unchanged(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    with closing(_fixture(path)) as db, closing(sqlite3.connect(path)) as writer:
        db.execute("PRAGMA journal_mode=WAL")
        with db:
            _put(db, "nba:a")
        cache = learning._SharedSignatures(db)
        first = cache.get(db, "nba:a")
        assert cache.get(db, "nba:a") == first and cache.hits == 1
        with writer:
            _put(writer, "nba:a")
        # Late settlement, same known_at. A time-based cache would silently reuse first.
        second = cache.get(db, "nba:a")
        assert second == learning.event_sig(db, "nba:a") != first and cache.hits == 1
        assert cache.get(writer, "nba:a") == second and cache.hits == 1
        with db:
            _put(db, "nba:a", "forecast")
        third = cache.get(db, "nba:a")
        assert third == learning.event_sig(db, "nba:a") != second and cache.hits == 1
        _put(db, "nba:a")
        assert cache.get(db, "nba:a") != third
        db.rollback()
        assert cache.get(db, "nba:a") == third
        assert cache.get(db, "nba:a") == third and cache.hits == 2
        monkeypatch.setenv("SPORTS_SETTLE_READ_ONCE_1221", "0")
        fresh = learning._SharedSignatures(db)
        assert fresh.get(db, "nba:a") == fresh.get(db, "nba:a") == third
        assert fresh.hits == 0


def test_race_during_first_read_does_not_store_a_mixed_signature(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    with closing(_fixture(path)) as db, closing(sqlite3.connect(path)) as writer:
        raw = learning.event_sig
        cache = learning._SharedSignatures(db)

        def competing_read(con, ev):
            value = raw(con, ev)
            with writer:
                _put(writer, ev)
            return value

        monkeypatch.setattr(learning, "event_sig", competing_read)
        cache.get(db, "nfl:a")
        assert not cache.values
        monkeypatch.setattr(learning, "event_sig", raw)
        assert cache.get(db, "nfl:a") == raw(db, "nfl:a")
        for i in range(900):
            cache.get(db, f"nba:{i}")
        assert len(cache.values) == cache.LIMIT


def test_interrupt_does_not_hide_as_a_successful_empty_sweep():
    with closing(_fixture()) as db:
        db.set_progress_handler(lambda: 1, 1)
        with pytest.raises(sqlite3.OperationalError, match="interrupt"):
            learning._settled_events(db, "2026")


@pytest.mark.parametrize("times", [1, 4, 8, 12, 100])
def test_hot_offer_times_match_in_sparse_and_dense_events(monkeypatch, times):
    with closing(_fixture()) as db:
        with db:
            for i in range(4800):
                _put(db, "a" if i % 2 == 0 else "b", "offer", str(i))
        ids = list(range(1, 4801, 2 * times))
        monkeypatch.setenv("SPORTS_SETTLE_READ_ONCE_1221", "0")
        expected = settle_run._known_times(db, "a", ids, 2400)
        monkeypatch.setenv("SPORTS_SETTLE_READ_ONCE_1221", "1")
        sql = []
        db.set_trace_callback(sql.append)
        assert settle_run._known_times(db, "a", ids, 2400) == expected
        if times <= 8:
            assert len(sql) == 1 and 'INDEXED BY records_event' in sql[0]
            assert any("COVERING INDEX records_event" in r[-1]
                       for r in db.execute("EXPLAIN QUERY PLAN " + sql[0]))
        else:
            assert all('NOT INDEXED' in q for q in sql)
        assert len(expected) == len(ids)
        with db:
            db.execute("DELETE FROM records WHERE rid=?", (ids[0],))
        # A row migrated to archive. Missing row must be visible to Run.current,
        # which rejects the stale selection and calls the full reader.
        expected.pop(ids[0])
        assert settle_run._known_times(db, "a", ids, 2400) == expected
