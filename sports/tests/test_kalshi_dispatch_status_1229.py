"""Offline admin evidence from the existing gate, without reserving a turn."""
from contextlib import closing
import json
import sqlite3

import pytest

from sports import kalshi_cycle as cycle, kalshi_pace as pace, kalshi_window as window, net
from sports.tests.test_kalshi_cycle_1213 import clock, pace_clock  # noqa: F401


@pytest.fixture(autouse=True)
def live(monkeypatch):
    for flag in ("SPORTS_KALSHI_WINDOW_1215", "SPORTS_KALSHI_PLAYERS_1221", "SCOUT_KALSHI_RECOVERY_1214"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.delenv("SCOUT_HISTORY_PACE_1214", raising=False)


def test_queued_retry_outlives_its_original_time_when_a_peer_is_limited(clock):
    with pytest.raises(net.HttpError):
        clock.call(429)
    cycle.finish(clock.t - 1, 20)
    credit = cycle.last_cycle()
    clock.t = credit["next_retry"] + 44
    with pace.expansion_read("soccer"), pytest.raises(net.HttpError):
        clock.call(429, "240")
    net._HOLD.clear()
    until = clock.t + 240
    clock.t += 214
    before = pace._path().read_bytes()
    snapshot = pace.status()
    assert snapshot["hold_s"] == 26 and snapshot["props"]["next_retry"] < clock.t
    info = snapshot["dispatch"]
    assert info["last_expansion"] == "soccer"
    assert info["expansion_sent_at"] == {"soccer": clock.sent[-1]}
    assert info["retry_not_before"] == until and info["retry_wait_s"] == 26
    job = {}
    assert window.waiting(job, clock.t) and job["hold_until"] == until
    clock.t = until
    assert not window.waiting(job, clock.t) and pace.status()["dispatch"]["retry_wait_s"] == 0
    assert cycle.last_cycle() == credit and len(clock.sent) == 2 and not clock.waits
    assert pace._path().read_bytes() == before


def test_player_reservation_is_not_evidence_of_an_outbound_request(clock, monkeypatch):
    monkeypatch.setattr(pace, "_owner", lambda: "private-process-id")
    with pace.expansion_read("tennis"):
        clock.call()
    clock.t += 10
    with pace.player_turn():
        info = pace.status()["dispatch"]
        assert info["player_turn_at"] == clock.t and info["last_expansion"] == "tennis"
        assert "private-process-id" not in json.dumps(info)
        clock.call()
    info = pace.status()["dispatch"]
    assert info["last_expansion"] is None and info["expansion_sent_at"] == {"tennis": clock.sent[0]}
    assert "retry_not_before" not in info
    assert len(clock.sent) == 2


def test_recovery_minute_keeps_its_own_admission_floor_after_a_short_hold(clock):
    with pytest.raises(net.HttpError):
        clock.call(429)
    cycle.finish(clock.t - 1, 20)
    clock.t = cycle.last_cycle()["next_retry"] + 1
    for _ in range(3):
        clock.call()
    with pytest.raises(net.HttpError):
        clock.call(429, "5")
    clock.t += 6
    job = {}
    assert window.waiting(job, clock.t)
    snapshot = pace.status()
    assert snapshot["hold_s"] == 0
    assert snapshot["dispatch"]["retry_not_before"] == job["hold_until"] == clock.sent[-4] + 60
    assert len(clock.sent) == 5


def test_no_table_no_guess_and_no_writes(clock):
    with closing(sqlite3.connect(pace._path())) as c:
        c.execute(pace.TABLE)
        c.execute("INSERT INTO kalshi_gate(id,sent_at) VALUES(1,?)", (clock.t,))
        c.execute("CREATE TABLE holds(host TEXT, until REAL)")
        c.commit()
    before = pace._path().read_bytes()
    info = pace.status()["dispatch"]
    assert info["expansion_sent_at"] == {} and info["last_expansion"] is None
    assert info["player_turn_at"] is None and not clock.sent
    assert pace._path().read_bytes() == before


def test_ambiguous_or_untrusted_owner_hints_are_not_reported(clock):
    with pace.expansion_read("soccer"):
        clock.call()
    with closing(sqlite3.connect(pace._path())) as c, c:
        c.execute("INSERT INTO kalshi_expansion_recent VALUES ('tennis',?)", (clock.t,))
        c.execute("INSERT INTO kalshi_expansion_recent VALUES ('private-path',?)", (clock.t,))
        c.execute("INSERT INTO kalshi_player_turn VALUES(1, 'private-owner', ?, ?)", (clock.t+1, clock.t+2))
    status = pace.status()
    info = status["dispatch"]
    assert info["last_expansion"] is None and info["player_turn_at"] is None
    assert "private" not in json.dumps(status)
    with closing(sqlite3.connect(pace._path())) as c, c:
        c.execute("UPDATE kalshi_expansion_recent SET at=? WHERE sport='tennis'", (clock.t+1,))
        c.execute("UPDATE kalshi_expansion_recent SET at='invalid' WHERE sport='soccer'")
    info = pace.status()["dispatch"]
    assert info["expansion_sent_at"] == {} and info["last_expansion"] is None
