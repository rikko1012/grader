"""Delayed VLR history should make progress for a full season of map rows."""

from contextlib import closing, contextmanager
from datetime import timedelta
from types import SimpleNamespace
import sqlite3

from sports.new_sports import nhl_sources, source_archive, store, vlr_shift
from sports.tests.test_vlr_window_1215 import AT, build, cold, games, receipts, slate, warm


def season(path, players):
    # A three-map match has three distinct corrections/availability keys.
    # Field lengths mimic a complete provider stat row rather than an empty map.
    for i in range(players):
        rows = []
        for n in range(6, 78):
            for r in games(i, n):
                if i >= 5:
                    r.update(team="ORG", opponent="BLUE")
                r["context"]["detail"] = "v" * 358
                rows.append(r)
        store.append(path, rows)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        db.execute("INSERT INTO import_availability SELECT revision,observed FROM observations")


def test_long_series_make_progress_under_cold_read_deadline(tmp_path, monkeypatch):
    slate(tmp_path, monkeypatch)
    path = tmp_path / "valorant" / "history.db"
    season(path, 8)
    before = receipts(tmp_path)
    clock = [0.0]
    original = source_archive.history_snapshot

    @contextmanager
    def slow(source):
        with original(source) as db:
            def tick(sql):
                if "payload" in sql and "FROM observations" in sql:
                    clock[0] += 0.21

            db.set_trace_callback(tick)
            yield db

    monkeypatch.setattr(source_archive, "history_snapshot", slow)
    monkeypatch.setattr(vlr_shift, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    visits = []
    for _ in range(5):
        clock[0] = 0.0
        doc = build(tmp_path)
        visits.append(len(doc["rows"]))
        assert doc["counts"]["rows_joined"] == 0
        assert doc["counts"]["withheld_transient"] == 8
        assert all("forecast" not in x and "policy" not in x for x in doc["rows"])
    assert visits[-2:] == [8, 8], visits
    assert clock[0] == 0
    assert doc["counts"]["reschedule_reused"] == 8
    assert doc["counts"]["reschedule_loaded"] == 0
    assert len({r["research_log"]["player_id"] for r in doc["rows"]}) == 8
    assert all(len(r["research_log"]["games"]) == 20 for r in doc["rows"])
    assert receipts(tmp_path) == before
    assert path.with_name(".valorant-card-sources-v1.bin").stat().st_size < nhl_sources.FILE_LIMIT


def test_big_window_checks_import_time_and_correction_on_every_build(tmp_path):
    path = tmp_path / "valorant" / "history.db"
    season(path, 1)
    later = AT + timedelta(minutes=1)
    fix = games(0, 6)[0]
    fix["stats"]["kills"] = 45
    fix.update(observed_at=AT.isoformat(), known_at=AT.isoformat())
    store.append(path, [fix])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO import_availability SELECT revision,? FROM observations ORDER BY rowid DESC LIMIT 1",
                   (later.isoformat(),))
    assert len(warm(path)) == 120
    assert path.with_name(".valorant-card-sources-v1.bin").is_file()
    for at in (AT, later, AT):
        obs = warm(path, at)
        assert obs == cold(path, at)
        first = next(x for x in obs if x["scope"] == "map1")
        assert (first["stats"]["kills"] == 45) == (at == later)


def test_unchanged_other_sport_limits_and_oversized_career_falls_back(tmp_path):
    # The NHL and CFB readers keep 192 KiB, even in the same process.
    for sport in ("nhl", "cfb", "valorant"):
        path = tmp_path / sport / "history.db"
        path.parent.mkdir()
        with closing(store.open_store(path)) as con:
            wnd = nhl_sources.Window(path, [], con)
            assert wnd.player_bytes == (384 if sport == "valorant" else 192) * 1024
    rows = [r for n in range(80) for r in games(0, n)]
    for r in rows:
        r["context"]["padding"] = "q" * 1350
    store.append(path, rows)
    assert len(cold(path)) == 120
    assert warm(path) == cold(path)
    assert not path.with_name(".valorant-card-sources-v1.bin").exists()


def test_opt_out_does_not_cache_or_label_cold_reads_as_reuse(tmp_path, monkeypatch):
    slate(tmp_path, monkeypatch)
    monkeypatch.setenv("SPORTS_VALORANT_WINDOW_REUSE", "0")
    doc = build(tmp_path)
    assert doc["counts"]["reschedule_proved"] > 0
    assert doc["counts"]["reschedule_reused"] == doc["counts"]["reschedule_loaded"] == 0
    assert not (tmp_path / "valorant" / ".valorant-card-sources-v1.bin").exists()
    assert not any("forecast" in x for x in doc["rows"])


def test_rebuild_uses_spare_time_without_copying_old_rows_or_hooks(tmp_path, monkeypatch):
    from sports.new_sports import member

    slate(tmp_path, monkeypatch)
    monkeypatch.setenv("SPORTS_VALORANT_WINDOW_REUSE", "0")
    elapsed = [0.0]
    original = source_archive.history_snapshot

    @contextmanager
    def slow(source):
        with original(source) as db:
            def tick(sql):
                if "payload" in sql and "FROM observations" in sql:
                    elapsed[0] += 0.34

            db.set_trace_callback(tick)
            yield db

    monkeypatch.setattr(source_archive, "history_snapshot", slow)
    monkeypatch.setattr(vlr_shift, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
    snap = tmp_path / "valorant" / member.SNAPSHOT_NAME
    initial = build(tmp_path)
    assert len(initial["rows"]) == 1
    initial["rows"][0]["research_log"]["games"][0][-1] = 999
    member.write(snap, initial)
    for _ in range(2):
        doc = build(tmp_path)
        assert len(doc["rows"]) == 8
        assert doc["counts"]["reschedule_loaded"] == doc["counts"]["reschedule_reused"] == 0
        assert all("forecast" not in row and row["research_log"]["games"][0][-1] != 999 for row in doc["rows"])
        member.write(snap, doc)
    limited = build(tmp_path, budget_s=0.4, clock=lambda: 0)
    assert len(limited["rows"]) == 1
    monkeypatch.setenv("SPORTS_VALORANT_WINDOW_RECOVERY", "0")
    assert len(build(tmp_path)["rows"]) == 1
    monkeypatch.delenv("SPORTS_VALORANT_WINDOW_RECOVERY")
    doc.update(built_at=(AT - timedelta(minutes=10)).isoformat())
    member.write(snap, doc)
    assert len(build(tmp_path)["rows"]) == 1
    snap.write_text("partial")
    assert len(build(tmp_path)["rows"]) == 1
