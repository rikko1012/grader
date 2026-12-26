"""Sustained churn must make progress inside the same reader and time limits."""
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from sports import listed_research as lr
from sports.tests.test_listing_continuity_1213 import base, line, send, UD, NOW
from sports.tests.test_research_budget_1213 import football, instrument


def both(root, at):
    send(root, UD, at, [line("points")])
    football(root, at)


def note(root):
    return json.loads((root / "period-research.json").read_text())["leagues"]


def test_continuous_line_churn_eventually_gets_a_full_attempt(base, monkeypatch):
    root, _ = base
    for i, market in enumerate(("rec", "rec_yds", "rush_yds")):
        send(root, UD, NOW + i, [line("points")])
        football(root, NOW + i, market)
        calls = instrument(monkeypatch)
        states = lr.run(root, NOW + i)
        if i < 2:
            assert states == {"nba": "TimeoutError", "nfl": 1}
            assert note(root)["nba"]["misses"] == i + 1
            assert calls[0][-1] == pytest.approx(4.29)
        else:
            assert states == {"nba": 1, "nfl": 1}
            assert note(root)["nba"]["catchup"] and "misses" not in note(root)["nba"]
            assert calls == [("nba", 0., 11.), ("nfl", 5., 11.)]


def test_live_double_timeout_rotates_without_waiting_for_stable_quotes(base, monkeypatch):
    root, _ = base
    elapsed = [0.]
    monkeypatch.setattr(lr, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
    attempts = []

    def compute(db, sport, rows, now, deadline, **kw):
        attempts.append((sport, elapsed[0], deadline))
        cost = {"nba": 7.3, "nfl": 7.0}[sport]
        if elapsed[0] + cost > deadline:
            elapsed[0] = deadline
            if sport == "nba":
                err = sqlite3.OperationalError("interrupted")
                err.sqlite_errorname = "SQLITE_INTERRUPT"
                raise err
            raise TimeoutError
        elapsed[0] += cost
        return {lr.binding(sport, rows[0]): ["77", [], None]}

    monkeypatch.setattr(lr, "compute", compute)
    both(root, NOW)
    assert lr.run(root, NOW) == {"nba": "TimeoutError", "nfl": "TimeoutError"}
    assert note(root)["nba"]["sqlite_code"] == "SQLITE_INTERRUPT"
    assert not list(root.glob("*-stats.json"))
    assert elapsed[0] == 11.
    assert lr.run(root, NOW + 60) == {"nba": 1, "nfl": "TimeoutError"}
    assert elapsed[0] == 22.
    last_full = (root / "listed-nba-stats.json").read_bytes()
    send(root, UD, NOW + 120, [line("assists")])
    assert lr.run(root, NOW + 120) == {"nfl": 1, "nba": "TimeoutError"}
    assert attempts[-2] == ("nfl", 22., 33.)
    assert elapsed[0] == 33.
    assert (root / "listed-nba-stats.json").read_bytes() == last_full
    assert lr.run(root, NOW + 180) == {"nba": 1, "nfl": "current"}
    assert elapsed[0] <= 44.
    assert not list(root.glob("*.part"))


@pytest.mark.parametrize("at,active", [(NOW-2, True), (NOW+1, False), (NOW-lr.CACHE_AGE, False)])
def test_stuck_reads_rotate_and_notes_expire(base, monkeypatch, at, active):
    root, _ = base
    both(root, NOW)
    data = {"at": at, "leagues": {"nba": {"state": "TimeoutError", "misses": 3, "catchup": True},
                                    "nfl": {"state": "OperationalError"}}}
    path = root / "period-research.json"
    path.write_text(json.dumps(data))
    calls = instrument(monkeypatch)
    lr.run(root, NOW)
    assert calls[0][0] == ("nfl" if active else "nba")
    assert calls[-1][2] <= 11
    path.write_text("corrupt")
    assert not lr._recent(root, NOW)
    path.write_text(json.dumps(data))
    monkeypatch.setenv("SPORTS_HISTORY_CATCHUP", "off")
    assert not lr._recent(root, NOW)


def test_same_legacy_key_cannot_contaminate_two_players(base):
    _, db = base
    with db:
        db.execute("UPDATE sports_game_players SET player_key='retired'")
        db.execute("UPDATE sports_game_players SET athlete_id='88',player='Second Player' WHERE event_id='2'")
    first = line("points")
    second = line("points")
    second[4] = "Second Player"
    rows = lr.compute(db, "nba", [first, second], NOW, time.monotonic() + 3)
    assert rows[lr.binding("nba", first)][0] == "77"
    assert rows[lr.binding("nba", second)][0] == "88"


def test_truncated_output_does_not_suppress_same_slate_repair(base):
    root, _ = base
    send(root, UD, NOW, [line("points")])
    assert lr.run(root, NOW) == {"nba": 1}
    path = root / "listed-nba-stats.json"
    before = json.loads(path.read_bytes())
    path.write_bytes(path.read_bytes()[:170])
    assert lr.run(root, NOW + 1) == {"nba": 1}
    after = json.loads(path.read_bytes())
    assert after["series"] == before["series"]
    assert after["at"] == NOW + 1
