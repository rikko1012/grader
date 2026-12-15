"""Read one exact event without ranking the entire sport in SQLite."""

import json
import sqlite3
from contextlib import closing, contextmanager

import pytest

from sports.new_sports import settle, source_archive, store
from sports.tests.test_new_sports_settle_1211 import SETTLED, basketball_row


def test_index_work_is_bounded_on_cold_and_repeated_connections(tmp_path, monkeypatch):
    path = tmp_path / "history.db"
    target = basketball_row()
    store.append(path, [target])
    with closing(sqlite3.connect(path)) as c, c:
        # A player-first scan would touch all these unrelated event rows.
        c.executemany(
            "INSERT INTO observations SELECT ?,sport,?,?,scope,start,observed,payload "
            "FROM observations WHERE rowid=1",
            ((f"decoy-{n}", f"wnba:espn:{n}", f"wnba:espn:else-{n}") for n in range(12000)),
        )
    old = source_archive.view
    events = []

    @contextmanager
    def counted(*args, **kwargs):
        with old(*args, **kwargs) as db:
            steps = []

            def progress():
                steps.append(1)
                return int(len(steps) > 100)

            db.set_progress_handler(progress, 100)
            db.set_trace_callback(events.append)
            yield db
            db.set_progress_handler(None, 0)
            db.set_trace_callback(None)

    monkeypatch.setattr(source_archive, "view", counted)
    readings = [settle.event_rows(path, "wnba", target["event_id"], SETTLED) for _ in range(3)]
    assert readings[0] == readings[1] == readings[2]
    assert len(readings[0]) == 1 and readings[0][0]["player_id"] == target["player_id"]
    assert settle.event_rows(path, "wnba", "wnba:espn:missing", SETTLED) == []
    assert sum("INDEXED BY event_history" in sql for sql in events) == 4


@pytest.mark.parametrize("field", ["event_id", "sport", "player_id", "scope", "start", "observed_at"])
def test_indexed_identity_is_not_enough_when_payload_disagrees(tmp_path, field):
    path = tmp_path / "history.db"
    base = basketball_row()
    store.append(path, [base])
    bad = dict(base)
    bad[field] = "wnba:espn:moved" if field == "event_id" else "other"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE observations SET payload=?", (json.dumps(bad),))
    with pytest.raises(ValueError, match="indexed identity"):
        settle.event_rows(path, "wnba", base["event_id"], SETTLED)


@pytest.mark.parametrize("legacy", ["normal", "missing", "wrong", "partial", "union"])
def test_cutoff_revisions_scopes_and_import_order_unchanged(tmp_path, legacy, monkeypatch):
    path = tmp_path / "history.db"
    base = basketball_row()
    moved = dict(base, event_id="wnba:espn:e2", start="2026-07-02T00:00:00+00:00")
    multiple = dict(base, scope="other_period")
    changed = basketball_row(pts=22)
    corrected = basketball_row(pts=24)
    corrected["known_at"] = corrected["observed_at"] = "2026-07-02T14:00:00+00:00"
    store.append(path, [base, moved, multiple, changed, corrected])
    imported = "2026-07-05T00:00:00+00:00"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE import_availability (revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL, sha256 TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO import_availability SELECT revision,?,? FROM observations WHERE observed=?",
            (imported, "digest", corrected["observed_at"]),
        )
        if legacy in ("wrong", "missing", "partial"):
            db.execute("DROP INDEX event_history")
        if legacy == "wrong":
            db.execute("CREATE INDEX event_history ON observations(player,scope)")
        if legacy == "partial":
            db.execute("CREATE INDEX event_history ON observations(sport,event) WHERE scope='other_period'")
    if legacy == "union":
        monkeypatch.setattr(source_archive, "FORCE_COPY", True)

    def facts(at):
        return {r["scope"]: r for r in settle.event_rows(path, "wnba", base["event_id"], at)}

    first = facts(SETTLED)
    assert set(first) == {"full_game", "other_period"}
    assert first["full_game"]["stats"]["pts"] == 22
    assert first["other_period"]["stats"]["pts"] == 20
    latest = facts(imported)["full_game"]
    assert latest["stats"]["pts"] == 24
    assert latest["known_at"] == latest["imported_at"] == imported
    assert latest["source_known_at"] == corrected["known_at"]
    assert settle.event_rows(path, "wnba", moved["event_id"], SETTLED)[0]["start"] == moved["start"]
