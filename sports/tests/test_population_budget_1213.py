"""Keep expensive shadow reads inside their budget without changing any forecast inputs."""
from contextlib import closing
from datetime import timedelta
import sqlite3
import pytest

from sports.new_sports import forecast, settle, shadow, shadow_population as sp, store
from sports.tests.test_new_sports_shadow_1211 import (
    ON, NOW, START, iso, game, build, offer, receipts,
)


def test_one_event_read_for_both_sides_and_all_markets_in_pass(tmp_path, monkeypatch):
    # This test measures one lookup per fixture. A multi-thousand-test
    # pytest process can already exceed a fresh job's RSS limit before it
    # starts. Exercise that stop independently with the same input below.
    build(tmp_path, [offer(f"o{i}", 10.5 + i) for i in range(7)])
    seeded = shadow.run(tmp_path, env=ON, rss=lambda:40.0, now=iso(NOW))
    assert seeded["capture"]["inserted:ok"]==7
    store.append(tmp_path / "wnba" / "history.db", [game("p1", 0, pts=19, event="wnba:espn:E1", start=START)])
    seen, real = [], settle.event_rows

    def counted(*a, **kw):
        seen.append(a[1:])
        return real(*a, **kw)
    monkeypatch.setattr(settle, "event_rows", counted)
    first = START + timedelta(hours=5)
    result = shadow.run(tmp_path, env=ON, rss=lambda:40.0, now=iso(first))
    assert result["settle"] == {"inserted:win":7, "inserted:loss":7}
    assert len(seen) == 1
    # Do not preserve any event cache across passes or corrections.
    corrected = game("p1", 0, pts=1, event="wnba:espn:E1", start=START)
    corrected.update(known_at=iso(first+timedelta(minutes=1)), observed_at=iso(first+timedelta(minutes=1)))
    store.append(tmp_path / "wnba" / "history.db", [corrected])
    result = shadow.run(tmp_path, env=ON, rss=lambda:40.0, now=iso(first+timedelta(days=1)))
    assert result["settle"] == {"correction:win":7, "correction:loss":7}
    assert len(seen) == 2


@pytest.mark.parametrize("mode", ("observed","replay_event_start"))
def test_snapshot_join_matches_frozen_population_with_future_imports(tmp_path, monkeypatch, mode):
    path = tmp_path / "wnba" / "history.db"
    rows = [game(f"p{p}",i,pts=10+i) for i in range(20) for p in range(31)]
    store.append(path, list(reversed(rows)))
    change = game("p2",1,pts=999)
    change.update(known_at=iso(NOW),observed_at=iso(NOW))
    store.append(path,[change])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL, sha256 TEXT)")
        db.execute("INSERT INTO import_availability SELECT revision,observed,revision FROM observations WHERE rowid%3=0")
        db.execute("INSERT OR REPLACE INTO import_availability SELECT revision,?,revision FROM observations WHERE rowid%5=0 OR observed=?",
                   (iso(NOW+timedelta(hours=2)),iso(NOW)))
    for lib in (forecast,sp):
        monkeypatch.setattr(lib,"POPULATION_LIMIT",517)
    for now in (NOW,NOW+timedelta(hours=3)):
        at = iso(now)
        expected = forecast.population_rows(path, "wnba", at, mode=mode)
        assert sp.stream_rows(path, "wnba", at, mode=mode) == expected
        assert sp.population_keys(path, "wnba", at, mode=mode) == [(r["_revision"],r.get("imported_at")) for r in expected]


def test_no_table_wide_random_import_lookup(tmp_path, monkeypatch):
    from contextlib import contextmanager
    path = tmp_path / "wnba" / "history.db"
    store.append(path, [game("p",i) for i in range(4)])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL)")
    log, real = [], sp._view
    @contextmanager
    def tracked(*args):
        with real(*args) as reader:
            reader.set_trace_callback(log.append)
            yield reader
    monkeypatch.setattr(sp, "_view", tracked)
    assert len(sp.stream_rows(path,"wnba",iso(NOW))) == 4
    assert not any("i.revision=observations.revision" in q for q in log)


def test_interrupted_population_cannot_create_a_partial_forecast(tmp_path, monkeypatch):
    build(tmp_path, [offer()])
    normal = sp.stream_rows
    def stopped(*args, **kw):
        raise sp.ReadBudget()
    monkeypatch.setattr(sp, "stream_rows", stopped)
    result = shadow.run(tmp_path, env=ON, rss=lambda:40.0, now=iso(NOW))
    assert not result["errors"] and result["status"] == "budget"
    assert not (tmp_path/forecast.DB_NAME).exists() or not receipts(tmp_path)
    monkeypatch.setattr(sp, "stream_rows", normal)
    assert shadow.run(tmp_path, env=ON, rss=lambda:40.0, now=iso(NOW))["capture"]["inserted:ok"] == 1


def test_sql_watchdog_expired_before_query_is_not_empty_history(tmp_path):
    path = tmp_path / "wnba" / "history.db"
    store.append(path,[game("p",i) for i in range(3)])
    with pytest.raises(sp.ReadBudget):
        sp.stream_rows(path,"wnba",iso(NOW),deadline=-1)
    assert len(sp.stream_rows(path,"wnba",iso(NOW))) == 3


def test_process_already_over_budget_never_publishes_partial_data(tmp_path):
    build(tmp_path, [offer()])
    result = shadow.run(tmp_path, env=ON, rss=lambda:shadow.MAX_RSS_MB+1.0, now=iso(NOW))
    assert result["status"] == "memory" and not result["errors"]
    assert not (tmp_path/forecast.DB_NAME).exists() or not receipts(tmp_path)
