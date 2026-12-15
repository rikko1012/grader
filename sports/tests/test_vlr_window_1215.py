"""Delayed Valorant history only. Simulate cold reads with a deterministic time charge."""

import sqlite3
from contextlib import closing, contextmanager
from datetime import timedelta
from types import SimpleNamespace

import pytest

from sports.new_sports import (
    forecast,
    identity,
    member,
    nhl_sources,
    shadow,
    source_archive,
    store,
    vlr_shift,
)
from sports.tests.test_vlr_refresh_1215 import (
    EARLY,
    LATER,
    NOW,
    PID,
    catalog,
    games,
    inventory,
    offer,
    receipts,
)
from sports.tests.test_vlr_shift_1215 import AT, build, prepare


def slate(root, monkeypatch):
    event, players = catalog(root)
    people = [[r for n in range(6) for r in games(i, n)] for i in range(14)]
    for i, rows in enumerate(people):
        if i >= 5:
            for r in rows:
                r.update(team="ORG", opponent="BLUE")
    upcoming = []
    for i in range(8):
        old = dict(offer(), offer_id=f"line-{i}", player_id=f"valorant:underdog:{i + 10}", player=f"Player{i}")
        if i >= 5:
            old.update(team="ORG", team_name="Orange Club", opponent="BLUE", opponent_name="Blue Club")
        proof = identity.resolve(old, [event], players, now=NOW.isoformat())
        assert proof["resolved"] and proof["player_id"] == players[i]["id"]
        result = forecast.forecast(
            old, proof, people[i], [r for rows in people for r in rows], forecast_at=NOW.isoformat()
        )
        assert result["status"] == "ok"
        result["shadow"] = {"clock": "wall", "offer": {k: old.get(k) for k in shadow.OFFER_KEYS}}
        forecast.capture(root / forecast.DB_NAME, result, captured_at=NOW.isoformat())
        upcoming.append(dict(old, revision="changed", start=LATER, observed_at=AT.isoformat()))
    inventory(root, upcoming, AT)
    catalog(root, AT)
    monkeypatch.setattr(member, "source_success", lambda *_: AT.timestamp())
    store.append(root / "valorant" / "history.db", [r for rows in people for r in rows])


def test_bounded_worker_reaches_the_tail_without_reusing_a_forecast(tmp_path, monkeypatch):
    slate(tmp_path, monkeypatch)
    before = receipts(tmp_path)
    elapsed = [0.0]
    original = source_archive.history_snapshot

    def charge(sql):
        if "payload" in sql and "FROM observations" in sql:
            elapsed[0] += 0.21

    @contextmanager
    def timed_snapshot(path):
        with original(path) as db:
            assert db is not None
            db.set_trace_callback(charge)
            yield db

    monkeypatch.setattr(source_archive, "history_snapshot", timed_snapshot)
    monkeypatch.setattr(vlr_shift, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
    rounds = []
    for attempt in range(4):
        elapsed[0] = 0.0
        doc = build(tmp_path)
        rounds.append(len(doc["rows"]))
        assert doc["counts"]["withheld_transient"] == 8 and doc["counts"]["rows_joined"] == 0
        assert all(
            r["quote"]["missing_reason"] == "refresh_pending" and r["source_lock"] == EARLY for r in doc["rows"]
        )
        assert not any({"forecast", "link", "join", "identity", "policy"} & r.keys() for r in doc["rows"])
    assert rounds == [2, 5, 8, 8]
    assert elapsed[0] == 0
    assert (
        doc["counts"]["reschedule_candidates"]
        == doc["counts"]["reschedule_checked"]
        == doc["counts"]["reschedule_proved"]
        == 8
    )
    assert all(len(r["research_log"]["games"]) == 6 for r in doc["rows"])
    assert before == receipts(tmp_path)
    assert (tmp_path / "valorant" / ".valorant-card-sources-v1.bin").stat().st_size < nhl_sources.FILE_LIMIT


def warm(path, at=AT, limit=120):
    with store.history_batch(reuse_vlr=True) as read:
        return read(path, "valorant", PID, limit, as_of=at.isoformat())


def cold(path, at=AT, limit=120):
    return store.history(path, "valorant", PID, limit, as_of=at.isoformat())


def test_window_matches_120_map_read_with_ties_corrections_and_late_imports(tmp_path):
    path = tmp_path / "valorant" / "history.db"
    rows = [r for n in range(43) for r in games(0, n)]
    correction = games(0, 0)[0]
    correction["stats"]["kills"] = 42
    correction.update(observed_at=NOW.isoformat(), known_at=NOW.isoformat())
    latest = {**correction, "stats": {**correction["stats"], "kills": 49}}
    store.append(path, rows + [correction, latest])
    later = AT + timedelta(minutes=1)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        db.execute(
            "INSERT INTO import_availability SELECT revision,? FROM observations WHERE rowid=(SELECT MAX(rowid) FROM observations)",
            (later.isoformat(),),
        )
    assert warm(path) == cold(path) and len(cold(path)) == 120
    assert warm(path, later) == cold(path, later)
    assert warm(path, limit=40) == cold(path, limit=40)
    assert warm(path) == cold(path)

    def first_map(at):
        return next(g["stats"]["kills"] for g in warm(path, at) if g["scope"] == "map1")

    assert first_map(AT) == 42 and first_map(later) == 49


def test_warm_log_still_needs_a_live_clock_roster_and_identical_book_offer(tmp_path, monkeypatch):
    prepare(tmp_path, monkeypatch)
    assert len(build(tmp_path)["rows"]) == 1
    path = tmp_path / "valorant" / "history.db"
    assert path.with_name(".valorant-card-sources-v1.bin").is_file()
    inventory(tmp_path, [dict(offer(AT, LATER), line=50.5)], AT)
    assert not build(tmp_path)["rows"]
    inventory(tmp_path, [offer(AT, LATER)], AT)
    catalog(tmp_path, AT - timedelta(hours=7))
    assert not build(tmp_path)["rows"]
    catalog(tmp_path, AT)
    assert len(build(tmp_path)["rows"]) == 1
    assert not build(tmp_path, budget_s=0)["rows"]


def test_opt_out_damage_db_change_and_mixed_sports(tmp_path, monkeypatch):
    path = tmp_path / "valorant" / "history.db"
    cache = path.with_name(".valorant-card-sources-v1.bin")
    store.append(path, games(0, 1))
    monkeypatch.setenv("SPORTS_VALORANT_WINDOW_REUSE", "0")
    assert warm(path) == cold(path) and not cache.exists()
    monkeypatch.delenv("SPORTS_VALORANT_WINDOW_REUSE")
    assert warm(path) == cold(path) and cache.exists()
    cache.write_bytes(b"corrupt cache")
    assert warm(path) == cold(path)
    with closing(store.open_store(path)):
        before = warm(path)
        store.append(path, games(0, 0))
        assert before != warm(path) == cold(path)
    for sport in ("nhl", "cfb"):
        with (
            pytest.raises(ValueError, match="one sport"),
            store.history_batch(reuse_vlr=True, **{f"reuse_{sport}": True}),
        ):
            pass
        assert nhl_sources.start(path, sport=sport) is None
        assert nhl_sources.start(tmp_path / sport / "history.db", sport="valorant") is None
    with store.history_batch(reuse_vlr=True) as read, pytest.raises(ValueError, match="wrong sport"):
        read(path, "valorant", "nhl:nhl:400", 120, as_of=AT.isoformat())
    assert not list(tmp_path.rglob(".nhl-card-sources*"))
    assert not list(tmp_path.rglob(".cfb-card-sources*"))


def test_archive_rotation_and_large_histories_fall_back_without_a_partial_read(tmp_path, monkeypatch):
    path = tmp_path / "valorant" / "history.db"
    store.append(path, [r for n in range(10) for r in games(0, n)])
    with monkeypatch.context() as limited:
        limited.setattr(nhl_sources, "MAX_REVISIONS", 29)
        assert warm(path) == cold(path) and len(warm(path)) == 30
        assert not path.with_name(".valorant-card-sources-v1.bin").exists()
    original = warm(path)
    assert path.with_name(".valorant-card-sources-v1.bin").is_file()
    assert (
        source_archive.rotate(path.parent, "history", now=AT + timedelta(days=480), max_rows=12)["status"]
        == "archived"
    )
    monkeypatch.setattr(nhl_sources.Window, "single", lambda *_: pytest.fail("segmented store must read archives"))
    assert warm(path) == cold(path) == original
    fixed = games(0, 0)[1]
    fixed["stats"]["kills"] = 24
    fixed.update(observed_at=NOW.isoformat(), known_at=NOW.isoformat())
    store.append(path, [fixed])
    assert warm(path) == cold(path) != original
