"""A superseded NBA or NFL build can yield before composing the old board."""
import sqlite3

import pytest

from sports import board_keep, snapshots
from sports.tests.test_board_keep_1223 import _read, _underdog, clock  # noqa: F401


@pytest.mark.parametrize("marker", ["offers read", "offers + forecasts read", "forecast detail"])
@pytest.mark.parametrize("on", ["1", "0"])
def test_early_turn_skips_only_obsolete_work(clock, tmp_path, monkeypatch, marker, on):
    con, now = clock
    monkeypatch.setenv("SPORTS_BOARD_NEWEST_1223", "1")
    monkeypatch.setenv("SPORTS_BOARD_EARLY_NEWER_0102", on)
    real, stages = snapshots._stage, []

    def move(mem, name):
        stages.append(name)
        if name == marker and stages.count(marker) == 1:
            now["at"] = "2026-10-23T21:31:01Z"
            _read(now["at"], 25.5)
        return real(mem, name)

    monkeypatch.setattr(snapshots, "_stage", move)
    snapshots.build(con, "nba", base=tmp_path / "b")
    assert not con.in_transaction
    assert stages.count("events read") == 2
    assert stages.count("offers + forecasts read") == (1 if on == "1" and marker == "offers read" else 2)
    assert stages.count("board rows") == (1 if on == "1" and marker != "forecast detail" else 2)
    assert _underdog(tmp_path / "b")[:2] == ("2026-10-23T21:31:01Z", [25.5])


def test_tail_is_bounded_and_cannot_hide_a_move(monkeypatch):
    monkeypatch.setenv("SPORTS_BOARD_EARLY_NEWER_0102", "1")
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE records (rid INTEGER PRIMARY KEY, kind, league, platform, event_id, known_at)")
        monitor = board_keep.Watch(db, "nfl", board_keep.time.time())
        monitor.start(1000)
        put = "INSERT INTO records VALUES (?, 'offer', ?, 'underdog', ?, '2026-12-31T21:00:00Z')"
        db.execute(put, (1000, "nfl", "game"))  # Already part of the current view.
        db.execute(put, (1001, "nfl", "game"))
        db.execute(put, (1002, "nba", "game"))
        db.execute(put, (1257, "nfl", "another"))
        monitor.check_tail(["game"], {})
        with pytest.raises(board_keep.Newer):
            monitor.check(["game"], {})
        db.execute(put, (1258, "nfl", "game"))
        monitor.check_tail(["game"], {"underdog": "2026-12-31T20:59:00Z"})
        with pytest.raises(board_keep.Newer):
            monitor.check_tail(["game"], {})
        assert monitor.top == 1000
