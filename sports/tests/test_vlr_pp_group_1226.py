"""The PP lane may read adjacent raw maps together. Every log still needs its own proof."""
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import timedelta
import sqlite3
import time
from types import SimpleNamespace

import pytest

from sports.new_sports import source_archive, store, vlr_history, vlr_pp
from sports.new_sports.identity import instant
from sports.tests.test_val_prior_pp_1226 import AS_OF, attach, data


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_VAL_PP_GROUP_1226", "1")
    monkeypatch.setenv("SPORTS_VALORANT_WINDOW_REUSE", "1")
    root = tmp_path / "valorant"
    root.mkdir()
    return root


def pressure(monkeypatch, delay):
    original = source_archive.history_snapshot
    costs = SimpleNamespace(elapsed=0, queries=0, delay=delay)

    def charge(sql):
        if "payload" in sql and "FROM observations" in sql:
            costs.queries += 1
            costs.elapsed += costs.delay

    @contextmanager
    def measured(*a, **kw):
        with original(*a, **kw) as db:
            db.set_trace_callback(charge)
            yield db

    clock = SimpleNamespace(monotonic=lambda: costs.elapsed)
    monkeypatch.setattr(source_archive, "history_snapshot", measured)
    monkeypatch.setattr(vlr_pp, "time", clock)
    monkeypatch.setattr(vlr_history, "time", clock)
    return costs


@pytest.mark.parametrize("delay", [.052, .09])
def test_last_players_keep_only_verified_logs_in_the_same_half_second(folder, monkeypatch, delay):
    costs = pressure(monkeypatch, delay)
    event, players, rows, maps = data()
    original = deepcopy(rows)
    assert attach(folder, event, players, rows, maps) == 10
    assert costs.queries == 4 and costs.elapsed < .5
    for row, p, old in zip(rows, players, original):
        assert {k: v for k, v in row.items() if k != "research_log"} == old
        log = row["research_log"]
        assert log["prior_only"] and log["player_id"] == p["id"] and log["games"][0][3] == 36
    costs.queries = 0
    again = deepcopy(original)
    assert vlr_history.attach(folder, again, AS_OF, 50000, 1) == 10
    assert costs.queries == 0 and again == rows
    wrong = deepcopy(original)
    wrong[2]["offer"]["team"] = "other"
    assert vlr_history.attach(folder, wrong, AS_OF, 50000, 1) == 0
    stale = (instant(AS_OF) + timedelta(seconds=301)).isoformat()
    assert vlr_history.attach(folder, original, stale, 50000, 1) == 0
    assert all("research_log" not in r for r in wrong + original)


def test_no_partial_window_after_interrupt(folder, monkeypatch):
    costs = pressure(monkeypatch, .26)
    event, players, rows, maps = data()
    original = deepcopy(rows)
    assert attach(folder, event, players, rows, maps) == 1
    assert costs.queries == 2 and rows[1:] == original[1:]
    costs.elapsed = costs.delay = costs.queries = 0
    assert vlr_history.attach(folder, original, AS_OF, 50000, 1) == 10
    assert costs.queries == 3
    assert all(r["research_log"]["games"][0][3] == 36 for r in original)


def test_import_tie_new_revision_and_club_are_checked_again(folder):
    event, players, rows, maps = data()
    attach(folder, event, players, rows, maps, budget=0)
    path = folder / "history.db"
    later = (instant(AS_OF) + timedelta(seconds=5)).isoformat()
    changed = deepcopy(maps[5])
    changed["stats"]["kills"] = 42
    store.append(path, [changed])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        db.execute("INSERT INTO import_availability SELECT revision,? FROM observations"
                   " WHERE rowid=(SELECT MAX(rowid) FROM observations)", (later,))

    def logs(at, expected=10):
        fresh = deepcopy(rows)
        assert vlr_history.attach(folder, fresh, at, 50000, 1) == expected
        return fresh

    for at, total in ((AS_OF, 36), (later, 67), (AS_OF, 36)):
        assert logs(at)[1]["research_log"]["games"][0][3] == total
    changed["stats"]["kills"] = 65
    store.append(path, [changed])
    assert logs(AS_OF)[1]["research_log"]["games"][0][3] == 90
    changed.update(observed_at=later, known_at=later, team="other")
    store.append(path, [changed])
    assert "research_log" not in logs(later, 9)[1]
    assert logs(AS_OF)[1]["research_log"]["games"][0][3] == 90


@pytest.mark.parametrize("case", ["complete", "overflow", "no_index", "disabled", "unpinned", "segmented"])
def test_group_requires_complete_source_and_identical_last_200(folder, monkeypatch, case):
    _, players, _, maps = data()
    people = [(p["id"], "FUT") for p in players[1:4]]
    path = folder / "history.db"
    store.append(path, maps[:5] + [dict(row, event_id=f"valorant:vlr:{702000 + i}")
                                   for i in range(52 if case == "overflow" else 41)
                                   for row in maps[5:20]])
    if case == "segmented":
        original = {p: store.history(path, "valorant", p, 200, as_of=AS_OF) for p, _ in people}
        result = source_archive.rotate(folder, "history", now=instant(AS_OF) + timedelta(days=450),
                                       max_rows=71, reserve_bytes=0)
        assert result["status"] == "archived"
    if case == "no_index":
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP INDEX revision_latest")
    if case == "disabled":
        monkeypatch.setenv("SPORTS_VALORANT_WINDOW_REUSE", "0")
    with store.history_batch(reuse_vlr=True, vlr_sample=200) as read:
        assert read(path, "valorant", players[0]["id"], 200, as_of=AS_OF)
        if case == "unpinned":
            next(iter(read.vlr_windows)).con.rollback()
        ready = vlr_pp._prime(read, folder, people, AS_OF, time.monotonic() + 2) or {}
        assert set(ready) == ({pid for pid, _ in people} if case == "complete" else set())
        for pid, _ in people:
            expected = store.history(path, "valorant", pid, 200, as_of=AS_OF)
            assert len(expected) == 200
            if case == "segmented":
                assert expected == original[pid]
            if pid in ready:
                assert store._unpack(ready[pid]) == expected
            assert read(path, "valorant", pid, 200, as_of=AS_OF) == expected


def test_lost_transaction_discards_fetched_results_even_in_the_same_group(folder, monkeypatch):
    event, players, rows, maps = data()
    prime = vlr_pp._prime
    dropped = []

    def interrupted(read, *a):
        result = prime(read, *a)
        if result and not dropped:
            db = next(iter(read.vlr_windows)).con
            db.rollback()
            dropped.append(True)
            # This revision would invalidate a result obtained on the old view.
            replacement = deepcopy(maps[5])
            replacement["stats"]["kills"] = 71
            store.append(folder / "history.db", [replacement])
        return result

    monkeypatch.setattr(vlr_pp, "_prime", interrupted)
    assert attach(folder, event, players, rows, maps) == 10
    assert dropped and rows[1]["research_log"]["games"][0][3] == 96
