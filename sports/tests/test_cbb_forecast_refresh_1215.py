"""The CBB refresh must not read every box score to decide which 60k revisions qualify."""
from contextlib import closing, contextmanager
from datetime import timedelta
import json
import sqlite3

import pytest

from sports.new_sports import forecast, shadow, shadow_population as sp, source_archive, store
from sports.tests.test_new_sports_shadow_1211 import ON, NOW, build, game, iso, offer, receipts


def college(root):
    path = root / "cbb" / "history.db"
    rows = [game(f"p{p}", i, pts=p+i, sport="cbb") for i in range(18) for p in range(23)]
    store.append(path, rows[::-1])
    return path


@contextmanager
def tracing(monkeypatch):
    log, view = [], sp._view

    @contextmanager
    def tracked(*args):
        with view(*args) as reader:
            reader.set_trace_callback(log.append)
            yield reader

    with monkeypatch.context() as patch:
        patch.setattr(sp, "_view", tracked)
        yield log


def test_cbb_key_read_skips_payload_pages(tmp_path, monkeypatch):
    path = college(tmp_path)
    with tracing(monkeypatch) as sql:
        keys = sp.population_keys(path, "cbb", iso(NOW))
    assert len(keys) == 414
    reads = [q for q in sql if "FROM observations" in q]
    assert reads and all("INDEXED BY" in q for q in reads), reads
    with closing(sqlite3.connect(path)) as db:
        for q in reads:
            steps = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + q) if "observations" in r[3]]
            assert steps and all("COVERING INDEX" in step for step in steps), steps


@pytest.mark.parametrize("cap", [1, 21, 247, 60000])
def test_exact_cut_ties_revisions_and_late_imports(tmp_path, monkeypatch, cap):
    path = college(tmp_path)
    for lib in forecast, sp:
        monkeypatch.setattr(lib, "POPULATION_LIMIT", cap)
    # Same player, same event, equal correction times. One late import
    # must leave the earlier revision eligible until it becomes available.
    for pts in (80, 82, 84):
        g = game("p0", 0, sport="cbb", pts=pts)
        g.update(known_at=iso(NOW), observed_at=iso(NOW))
        store.append(path, [g])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL)")
        db.execute("INSERT INTO import_availability SELECT revision,observed FROM observations WHERE rowid%5=0")
        db.execute("INSERT OR REPLACE INTO import_availability SELECT revision,? FROM observations ORDER BY rowid DESC LIMIT 1",
                   (iso(NOW + timedelta(minutes=2)),))
    for now in (NOW-timedelta(minutes=1), NOW, NOW+timedelta(minutes=2), NOW+timedelta(days=382)):
        at = iso(now)
        ref = forecast.population_rows(path, "cbb", at)
        assert sp.population_keys(path, "cbb", at) == [(r["_revision"], r.get("imported_at")) for r in ref]
        assert sp.stream_rows(path, "cbb", at) == ref


def test_cold_warm_receipts_identical_to_reference(tmp_path, monkeypatch):
    books = [offer(str(i), stat=stat, sport="cbb") for i, stat in enumerate((
        "points", "pr", "pra", "pa", "assists", "rebounds", "threes"))]
    results = []
    for flag in ("0", "1"):
        root = tmp_path / flag
        monkeypatch.setenv("SPORTS_CBB_INDEX_READ", flag)
        build(root, books, sport="cbb")
        college(root)
        for minutes in (0, 5):
            out = shadow.run(root, env=ON, now=iso(NOW + timedelta(minutes=minutes)), rss=lambda: 25)
            assert not out["errors"], out["errors"]
            if not minutes:
                assert out["capture"]["inserted:ok"] == len(books)
                with closing(sqlite3.connect(root / shadow.LEDGER)) as db, db:
                    db.execute("UPDATE capture_attempts SET last_attempt=?", (iso(NOW-timedelta(hours=2)),))
            else:
                assert out["population"]["cbb"]["loads"] == 0
        results.append([json.dumps(r, sort_keys=True) for r in receipts(root)])
    assert results[0] == results[1] and len(results[0]) == len(books)


def test_fallback_without_index_or_room(tmp_path, monkeypatch):
    path = college(tmp_path)
    at = iso(NOW)
    expected = forecast.population_rows(path, "cbb", at)
    with monkeypatch.context() as patch:
        patch.setattr(sp, "CBB_KEYS_MAX", 20)
        assert sp.stream_rows(path, "cbb", at) == expected
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP INDEX revision_latest")
    assert sp.stream_rows(path, "cbb", at) == expected


def test_moved_events_scope_and_availability_checked_before_ranking(tmp_path):
    path = college(tmp_path)
    # Two later corrections must stay out at this cutoff. An available
    # correction exactly 400 days back counts, one outside must not erase
    # the preceding eligible version.
    for p, when in (("p1", NOW), ("p2", NOW + timedelta(days=1)),
                    ("p3", NOW - timedelta(days=400)), ("p4", NOW - timedelta(days=401))):
        row = game(p, 0, pts=55, sport="cbb", start=when)
        stamp = iso(max(when + timedelta(hours=4), NOW))
        row.update(known_at=stamp, observed_at=stamp)
        store.append(path, [row])
    # Include a second scope for one player/event and a different sport in
    # this synthetic store. Neither may erase an eligible full-game row.
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO observations SELECT 'period',sport,player,event,'half',start,observed,"
                   "replace(payload,'full_game','half') FROM observations WHERE rowid=1")
        db.execute("INSERT INTO observations SELECT 'other','wnba',player,event,scope,start,observed,payload"
                   " FROM observations WHERE rowid=1")
    at = iso(NOW)
    ref = forecast.population_rows(path, "cbb", at)
    assert sp.stream_rows(path, "cbb", at) == ref
    assert len(ref) == 415 and sum(r["stats"]["pts"] == 55 for r in ref) == 1


def test_cutoff_during_index_pass_never_returns_partial_history(tmp_path, monkeypatch):
    path = college(tmp_path)
    with monkeypatch.context() as patch:
        checks = iter((1, 2, 3, 4))
        patch.setattr(sp.time, "monotonic", lambda: next(checks, 5))
        with pytest.raises(sp.ReadBudget):
            sp.stream_rows(path, "cbb", iso(NOW), deadline=3)
    assert len(sp.population_keys(path, "cbb", iso(NOW))) == 414


def test_cbb_index_never_runs_for_replay_or_another_league(tmp_path, monkeypatch):
    path = college(tmp_path)
    other = tmp_path / "wnba" / "history.db"
    store.append(other, [game("p1", 1)])
    with tracing(monkeypatch) as sql:
        for p, sport, mode in ((path, "cbb", "replay_event_start"), (other, "wnba", "observed")):
            assert sp.stream_rows(p, sport, iso(NOW), mode=mode) == forecast.population_rows(p, sport, iso(NOW), mode=mode)
    assert not any("INDEXED BY player_history" in q for q in sql)


def test_segment_union_and_deadline(tmp_path):
    path = college(tmp_path)
    at = iso(NOW)
    expected = forecast.population_rows(path, "cbb", at)
    report = source_archive.rotate(path.parent, "history", now=NOW + timedelta(days=450), max_rows=70,
                                   reserve_bytes=0)
    assert report["status"] == "archived", report
    assert sp.stream_rows(path, "cbb", at) == expected
    with pytest.raises(sp.ReadBudget):
        sp.population_keys(path, "cbb", at, deadline=-1)
