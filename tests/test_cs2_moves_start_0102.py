"""Underdog restart must not iterate every old match on the shared board path."""
from contextlib import closing
import sqlite3
import time

import pytest

import underdog as ud


def offer(player, start, scope="12", line=14.5):
    return dict(player=player, team="A", opponent="B", start=start, prop="hs", line=line,
                higher=1.1, lower=0.93, id=f"{player}-{scope}", scope=scope, alt=False)


def insert(db, rows):
    with closing(sqlite3.connect(db)) as con, con:
        ud._moves_db(con)
        con.executemany("INSERT INTO moves VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (("2026-01-01T01:00:00Z", r["player"], "A", "B", r["start"], r["prop"],
                          r["line"], r["higher"], r["lower"], r["id"], r["scope"]) for r in rows))


@pytest.fixture
def history(monkeypatch, tmp_path):
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_UD_SEED_0102", "1")
    monkeypatch.setattr(ud, "_LAST_SEEN", {})
    monkeypatch.setattr(ud, "_OPEN", {"by": None})
    db = tmp_path / ".cache" / "ud_moves.db"
    db.parent.mkdir()
    stale = "2000-01-01T00:00:00Z"
    insert(db, [offer(f"archive{i}", stale) for i in range(2500)])
    seen = []
    norm = ud.norm
    def count(name):
        seen.append(name)
        return norm(name)
    monkeypatch.setattr(ud, "norm", count)
    return db, seen


def count(db):
    with closing(sqlite3.connect(db)) as con, con:
        return con.execute("SELECT count(*) FROM moves").fetchone()[0]


def test_cold_seed_skips_retired_matches_and_keeps_exact_prices(history, monkeypatch):
    db, seen = history
    now = 1800000000
    monkeypatch.setattr(ud.time, "time", lambda: now)
    ago = lambda seconds: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now - seconds))
    old = offer("Óld", ago(500000))
    current = offer("new", ago(-30000))
    recent = offer("not-listed-now", ago(3*86400) + ".123Z")
    single = offer("new", current["start"], "1", 9.5)
    insert(db, [old, dict(current, line=11.5), single, current, recent, offer("past", ago(3*86400+1)),
                dict(current, scope=None, line=55.)])
    n = count(db)
    ud._log_moves([old, current, single, dict(current, alt=True, line=99)])
    assert count(db) == n
    assert not any(name.startswith("archive") for name in seen)
    assert len(ud._LAST_SEEN) == 5  # four distinct markets plus the seeded flag
    assert ud._LAST_SEEN[("notlistednow", "hs", "12", recent["start"])] == (14.5, 1.1, .93)
    ud._log_moves([old, dict(current, higher=1.07), single])
    assert count(db) == n+1
    ud._LAST_SEEN.clear()
    ud._log_moves([old, dict(current, higher=1.07), single])
    assert count(db) == n+1


def test_first_opening_finds_earliest_record_only_for_current_games(history):
    db, seen = history
    row = offer("Álias", "2099-01-01T00:00:00Z")
    insert(db, [dict(row, player="alias", line=10.5), dict(row, player="alias")])
    ud._opening([row])
    assert not any(name.startswith("archive") for name in seen)
    assert row["open_line"] == 10.5
    assert count(db) == 2502


def test_same_old_board_time_is_filtered_by_full_key_and_normalization(history):
    db, _ = history
    exact = offer("archive3", "2000-01-01T00:00:00Z")
    ud._log_moves([exact])
    assert len(ud._LAST_SEEN) == 2
    assert count(db) == 2500


def test_rollback_and_live_seed_are_identical_even_for_unusual_clocks(history, monkeypatch):
    db, _ = history
    keep = [offer("two", None), offer("blank", ""), offer("soon", "2099-09-09T10:00:00Z")]
    insert(db, keep)
    outputs = []
    for flag in ("0", "1"):
        monkeypatch.setenv("SCOUT_UD_SEED_0102", flag)
        ud._LAST_SEEN.clear()
        ud._log_moves(keep)
        outputs.append(ud._LAST_SEEN.copy())
        assert count(db) == 2503
    assert outputs[0] == outputs[1]
