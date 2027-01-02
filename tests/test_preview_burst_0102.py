"""Keep the one preview producer responsive across simultaneous sport changes."""
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import board_first as bf
import membudget


@pytest.fixture
def backlog(monkeypatch):
    state = SimpleNamespace(now=1., scans=[], has_room=True, waits=[])
    for name in ("_KEPT", "_SEEN", "_PENDING", "_FAILED", "_FETCHING", "_CUTTING"):
        monkeypatch.setattr(bf, name, {})
    monkeypatch.setattr(bf, "_WORKER", [object()])
    monkeypatch.setattr(bf, "STATS", {**bf.STATS, "last_ms": {}, "why": {}})
    monkeypatch.setattr(bf, "time", SimpleNamespace(time=lambda: state.now, monotonic=lambda: state.now, perf_counter=lambda: state.now))
    monkeypatch.setenv("SCOUT_PREVIEW_JOIN_1229", "1")
    monkeypatch.setenv("SCOUT_PREVIEW_BURST_0102", "1")
    monkeypatch.setattr(membudget, "process_memory", lambda: {"container_limit_mb": 4295,
                        "container_anon_mb": 1700 if state.has_room else 4285, "container_mb": 4290})

    @contextmanager
    def turn(seconds):
        state.waits.append(seconds)
        state.now += seconds
        yield False
    def scan(sport, *args, **kwargs):
        if state.now < args[-1]:
            state.scans.append(sport)
        else:
            raise bf.NoPack("expired")
    monkeypatch.setattr(bf.background_turn, "turn", turn)
    monkeypatch.setattr(bf, "_one", scan)
    def queue(sports, span):
        for sport in sports:
            bf._PENDING[sport] = (None, b"{}", {"at": 1.}, (), set(), state.now + span)
    state.queue = queue
    return state


def test_fourteen_previews_share_one_contention_window(backlog):
    sports = "nba nfl cbb nhl cs2 lol tennis cfb soccer dota valorant cod wnba mlb".split()
    backlog.queue(sports, 6.)
    before = membudget._OPTIONAL_RESERVED
    bf._work()
    assert backlog.scans == sports
    assert sum(backlog.waits) <= bf.TURN_S
    assert membudget._OPTIONAL_RESERVED == before


@pytest.mark.parametrize("mode", ["switch", "pressure"])
def test_preview_relief_never_uses_more_memory_or_overrides_pressure(backlog, mode, monkeypatch):
    if mode == "pressure":
        backlog.has_room = False
    else:
        monkeypatch.setenv("SCOUT_PREVIEW_BURST_0102", "0")
    backlog.queue(["nhl", "nfl"], 25.)
    bf._work()
    assert backlog.waits == [bf.TURN_S] * 2
    assert backlog.scans == ["nhl", "nfl"]


def test_expired_item_is_rejected_and_does_not_delay_next_league(backlog):
    backlog.queue(["nfl"], -1.)
    backlog.queue(["cs2", "lol"], 8.)
    bf._work()
    assert backlog.scans == ["cs2", "lol"]
    assert sum(backlog.waits) <= bf.TURN_S
    assert not bf._PENDING and not bf._CUTTING and not bf._WORKER[0]


def test_another_publication_starts_a_new_wait(backlog, monkeypatch):
    scan = bf._one

    def refill(sport, *args, **kwargs):
        scan(sport, *args, **kwargs)
        if sport == "nfl":
            backlog.queue(["nba"], 20.)
    monkeypatch.setattr(bf, "_one", refill)
    backlog.queue(["nba", "nfl"], 20.)
    bf._work()
    assert backlog.scans == ["nba", "nfl", "nba"]
    assert backlog.waits == [bf.TURN_S, 0., bf.TURN_S]
