"""Hockey workload reads must match the exact historical clock, not today's leaderboard."""

from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import sqlite3

import pytest

from sports.new_sports import member_rate, nhl_rate_batch, source_archive, store
from sports.tests import test_workload_1214 as sample

NOW = datetime(2026, 12, 26, 16, tzinfo=timezone.utc)
PLAYERS = tuple(f"nhl:nhl:{100+i}" for i in range(16))


def when(offset=0):
    return (NOW + timedelta(seconds=offset)).isoformat()


def observations(players, n=10):
    templates = sample.data("nhl")[1]
    for j in range(n):
        start = -(j+2)*86400
        for p in players:
            r = deepcopy(templates[j % len(templates)])
            r.update(player_id=p, event_id=f"nhl:nhl:{900+j}", team="18", start=when(start),
                     observed_at=when(start + 3600), known_at=when(start + 3600))
            r["stats"].update(goals=j%3, assists=j%2, points=j%3+j%2)
            yield r


def slate(players=PLAYERS, clocks=(0, 50), two=8):
    pending, doc = {}, dict(sport="nhl", counts={}, rows=[])
    for offset in clocks:
        for j, p in enumerate(players):
            key = f"{p}_{offset}"
            pending[key] = p, when(offset), "nhl:nhl:2026", "18", "shots_on_goal", key
            sides = {"over": {}, "under": {}} if j < two else {"over": {}}
            doc["rows"].append({"offer": {"sides": sides}, "forecast": {"id": key}})
    return doc, pending


def compare_at(read, path, keys):
    order, read_page = nhl_rate_batch.prepare(read, path, keys, 8, {}, lambda: 0)
    return {(p, t): read_page(path, "nhl", p, 500, as_of=t) for (p, t), _ in order}


def test_corrections_imports_late_receipts_and_distinct_scopes_match_sql(tmp_path):
    db, p = tmp_path/"history.db", PLAYERS[0]
    rows = list(observations([p], 55))
    base = rows[0]
    for i in range(2):
        rows.append(dict(base, stats={"shots_on_goal": 17+i}, observed_at=when(10), known_at=when(10)))
    rows.append(dict(base, scope="first_period", stats={"shots_on_goal": 2}))
    store.append(db, rows)
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        con.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE rowid=57", (when(30),))
    marks = [when(t) for t in [-10, 0, 9, 10, 29, 30, 31, 40, 45, 50]]
    truth = {(p, t): store.history(db, "nhl", p, 500, as_of=t) for t in marks}
    assert len(truth[p, when(0)]) == 56
    assert truth[p, when(10)][1]["stats"]["shots_on_goal"] == 17
    assert truth[p, when(30)][1]["stats"]["shots_on_goal"] == 18
    keys = {k: [({"offer": {"sides": {}}}, None)] for k in truth}
    with store.history_batch() as read:
        first = compare_at(read, db, keys)
        assert first == truth
        store.append(db, [dict(base, stats={"shots_on_goal": 23}, observed_at=when(40), known_at=when(40))])
        assert compare_at(read, db, keys) == first
    with store.history_batch() as read:
        assert compare_at(read, db, keys)[p, when(45)][1]["stats"]["shots_on_goal"] == 23


@pytest.mark.parametrize("fallback", ["off", "size", "rows", "archive", "segmented", "sql", "none"])
def test_exact_offer_seals_and_fallbacks(monkeypatch, tmp_path, fallback):
    db = tmp_path/"history.db"
    store.append(db, list(observations(PLAYERS)))
    monkeypatch.setattr(member_rate.contract, "seal", lambda r, point: (r["forecast"]["id"], point["evidence"]))
    def run():
        doc, pending = slate()
        member_rate.attach(db, doc, pending, 400_000, 15)
        assert doc["counts"]["workload"]["errors"] == 0
        assert doc["counts"]["workload"]["display"] == len(pending)
        return doc
    monkeypatch.setenv("SPORTS_NHL_WORKLOAD_BATCH", "0")
    reference = run()
    if fallback != "off":
        monkeypatch.delenv("SPORTS_NHL_WORKLOAD_BATCH")
    if fallback == "size":
        monkeypatch.setattr(nhl_rate_batch, "MAX_BYTES", 64)
    if fallback == "rows":
        monkeypatch.setattr(nhl_rate_batch, "MAX_ROWS", 5)
    if fallback == "archive":
        monkeypatch.setattr(source_archive, "FORCE_COPY", True)
    if fallback == "segmented":
        result = source_archive.rotate(db.parent, "history", now=NOW + timedelta(days=450),
                                       max_rows=71, reserve_bytes=0)
        assert result["status"] == "archived"
    if fallback == "sql":
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("DROP INDEX revision_latest")
    actual = run()
    assert actual["rows"] == reference["rows"]
    counts = actual["counts"]["workload"]
    assert counts.get("batch_hits", 0) == (32 if fallback == "none" else 0)
    if fallback == "none":
        assert counts["batch_pages"] == 2
        assert counts["reads"] == 32


def test_two_sided_first_and_no_late_write(monkeypatch, tmp_path):
    db = tmp_path/"history.db"
    store.append(db, list(observations(PLAYERS)))
    doc, pending = slate()
    doc["rows"].reverse()
    now = [0.0]
    monkeypatch.setattr(member_rate, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(member_rate.contract, "seal", lambda row, point: "test")
    calls = []
    def candidate(f, rows):
        calls.append(f["player_id"])
        now[0] += .36
        return {"candidate": 2.1, "evidence": {"games": 10, "history": "test"}}
    monkeypatch.setattr(member_rate.fitted, "candidate", candidate)
    member_rate.attach(db, doc, pending, 400_000, 2.5)
    assert all(p in PLAYERS[:8] for p in calls)
    assert len(calls) == 6 and doc["counts"]["workload"]["limited"] == 1
    assert sum("workload" in r for r in doc["rows"]) == 5


def test_interrupted_page_cannot_turn_into_empty_history(monkeypatch, tmp_path):
    db = tmp_path/"history.db"
    store.append(db, list(observations(PLAYERS)))
    def boom(*args):
        raise sqlite3.OperationalError("interrupted")
    monkeypatch.setattr(nhl_rate_batch, "_page", boom)
    doc, _ = slate()
    keys = {(p, when()): [(row, None)] for p, row in zip(PLAYERS, doc["rows"])}
    with store.history_batch() as read:
        loaded = compare_at(read, db, keys)
    assert all(len(r) == 10 for r in loaded.values())
