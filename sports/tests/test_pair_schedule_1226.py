"""Read one canonical head per identity, holding the worker cutoff and receipt clocks fixed."""
from dataclasses import replace

import pytest
from sports import store
from sports.model import slate_scope
from sports.tests.test_pair_forms_1214 import seed, ISO, NOW


def scope(db, sport):
    return slate_scope.current(db, sport, NOW, ["85", "84"])


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("change", [
    "unchanged", "postponed", "future", "late", "stale", "seen_again", "clock_ahead",
    "wrong_league", "conflict", "other_source", "closed", "ambiguous", "legacy",
])
def test_pair_slate_keeps_exact_revision_and_source(tmp_path, monkeypatch, sport, change):
    seed(tmp_path, sport, monkeypatch)
    monkeypatch.setenv("SPORTS_BOARD_READ_1217", "1")
    with store.opened(tmp_path / "canonical.db") as db:
        event = store._rec(db.execute("SELECT * FROM records WHERE kind='event'").fetchone())
        athlete = store._rec(db.execute(
            "SELECT * FROM records WHERE kind='membership' AND player_id LIKE '%:85'"
        ).fetchone())
        now = ISO(NOW + 1 if change == "future" else NOW - 2)
        if change in ("postponed", "future", "late", "conflict", "other_source"):
            revised = replace(event, status="final", observed_at=now, known_at=now)
            if change == "conflict":
                revised = replace(revised, status="scheduled", event_id=sport + ":espn:123")
            elif change == "other_source":
                # start_source is part of an identity, even if the event_id shares the ESPN prefix.
                revised = replace(revised, start_source="league")
            store.put(db, revised)
            if change == "late":
                db.execute("UPDATE records SET late=1 WHERE kind='event' AND revision=2")
        elif change in ("stale", "seen_again", "clock_ahead"):
            seen = {"stale": NOW - 86400, "seen_again": NOW - 1, "clock_ahead": NOW + 1}[change]
            db.execute("UPDATE records SET observed_at=?, known_at=?, last_seen_at=? WHERE kind='event'",
                       (ISO(NOW - 86500), ISO(NOW - 86500), ISO(seen)))
        elif change == "wrong_league":
            db.execute("UPDATE records SET league='other' WHERE kind='event'")
        elif change == "legacy":
            db.execute("DROP INDEX records_current_league")
        elif change in ("closed", "ambiguous"):
            modified = replace(athlete, valid_to=now) if change == "closed" else replace(
                athlete, team_id=event.away_team_id)
            store.put(db, replace(modified, observed_at=now, known_at=now))
        db.commit()
        seen_sql = []
        db.set_trace_callback(seen_sql.append)
        fast = scope(db, sport)
        db.set_trace_callback(None)
        monkeypatch.setenv("SPORTS_BOARD_READ_1217", "0")
        assert fast == scope(db, sport)
        members, events = fast
        assert (athlete.player_id in members) == (change not in ("closed", "ambiguous"))
        assert sum(map(len, events.values())) == (
            2 if change == "conflict" else int(change not in ("postponed", "wrong_league", "stale", "clock_ahead"))
        )
        queries = [q for q in seen_sql if "INDEXED BY records_current_league" in q]
        assert len(queries) == int(change != "legacy")
        if queries:
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + queries[0])]
            assert any("COVERING INDEX records_current_league" in line for line in plan), plan
            assert not any("SCAN records" in line for line in plan), plan
        assert any("event_id GLOB" in q for q in seen_sql) == (change in ("future", "legacy"))


def test_archive_and_unavailable_index_use_original_schedule(tmp_path, monkeypatch):
    seed(tmp_path, "nfl", monkeypatch)
    with store.opened(tmp_path / "canonical.db") as db:
        wanted = scope(db, "nfl")
        with db:
            db.execute("INSERT OR REPLACE INTO meta VALUES('archived_kinds', 'event')")
        seen = []
        db.set_trace_callback(seen.append)
        assert scope(db, "nfl") == wanted
        assert not any("INDEXED BY records_current_league" in q for q in seen)
        assert any("records_meta_all" in q for q in seen)
        db.execute("UPDATE meta SET v='event,membership' WHERE k='archived_kinds'")
        with pytest.raises(ValueError, match="membership archive unsupported"):
            scope(db, "nfl")


def test_schedule_tied_at_limit_never_recovers_the_4098th_event(tmp_path, monkeypatch):
    seed(tmp_path, "nfl", monkeypatch)
    with store.opened(tmp_path / "canonical.db") as db:
        event = store._rec(db.execute("SELECT * FROM records WHERE kind='event'").fetchone())
        # The scheduled fixture with suffix 987 sorts after these tied identities.
        store.put_many(db, (replace(event, event_id=f"nfl:espn:{100000 + i}", status="final")
                            for i in range(4097)))
        assert db.execute("SELECT COUNT(*) FROM records WHERE kind='event'").fetchone()[0] == 4098
        monkeypatch.setenv("SPORTS_BOARD_READ_1217", "1")
        assert not scope(db, "nfl")[1]
        monkeypatch.setenv("SPORTS_BOARD_READ_1217", "0")
        assert not scope(db, "nfl")[1]
