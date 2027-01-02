"""Replays for a soccer renewal taking longer than the phone request budget."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import board_handoff as bh
import league_ready as lr
import server
import workspace_expansion as we
from tests.test_restart_boards_0101 import _seed_expansion, _text, restart_env  # noqa: F401


@pytest.fixture(params=("soccer", "tennis"))
def game(request, restart_env, monkeypatch):
    sport = request.param
    clock = restart_env["now"]
    monkeypatch.setenv("SCOUT_EXPANSION_WAIT_0102", "1")
    monkeypatch.setenv("SCOUT_RESTART_BOARDS_0101", "1")
    snap = _seed_expansion(sport, clock[0], price_due_offset=300)

    def make(srv, league):
        return snap["body"], snap

    entry = lr.answer(server, sport, make)
    assert entry
    clock[0] += 126
    return sport, clock, snap, entry


def test_fresh_confirmation_avoids_another_build_but_moves_no_deadline(game):
    sport, now, snap, entry = game
    before = dict(entry)
    snap["at"] = now[0] - 12
    assert lr.answer(server, sport, lambda *_: pytest.fail("redundant build")) is entry
    assert entry == before and sport in lr._DUE
    assert _text(entry) == snap["body"]


@pytest.mark.parametrize("invalid", ("old", "future", "withdrawn", "deadline", "price", "grade", "body", "hold", "partial", "policy", "source"))
def test_new_timestamp_does_not_override_any_other_check(game, invalid):
    sport, now, snap, entry = game
    snap["at"] = now[0] - 5
    if invalid == "old":
        snap["at"] = now[0] - lr.BOARD_S
    elif invalid == "future":
        snap["at"] = now[0] + 1
    elif invalid == "withdrawn":
        we._SNAP.pop(sport)
    elif invalid == "deadline":
        entry["hard"] = now[0]
    elif invalid == "price":
        snap["price_due"] = now[0]
    elif invalid == "grade":
        entry["proof_until"] = now[0]
    elif invalid == "body":
        snap["body"] += b" "
    elif invalid == "hold":
        snap["hold_rev"] += 1
    elif invalid == "partial":
        snap["quote_only"] = True
    elif invalid == "policy":
        snap["ua"] = object()
    elif invalid == "source":
        entry["have"] = {"secondary"}
    assert not lr._expansion_confirmed(sport, entry, now[0])


def test_expiry_all_readers_share_one_bounded_repair_then_see_new_publication(game, monkeypatch):
    sport, clock, snap, entry = game
    entry["hard"] = clock[0] - 5
    started, release = threading.Event(), threading.Event()
    calls = []
    monkeypatch.setattr(bh, "FIRST_WAIT_S", .08)

    def slow(*_):
        calls.append(1)
        started.set()
        assert release.wait(5)
        fresh = _seed_expansion(sport, clock[0], size=3200)
        return fresh["body"], fresh

    with ThreadPoolExecutor(12) as pool:
        reads = [pool.submit(lr.answer, server, sport, slow) for _ in range(12)]
        try:
            assert started.wait(2)
            run = lr._RUNS[sport]
            for reader in reads:
                with pytest.raises(bh.NotYet):
                    reader.result(timeout=2)
            assert len(calls) == 1 and not run.is_set()
        finally:
            release.set()
    assert run.wait(3)
    answer = lr.answer(server, sport, slow)
    assert answer is not entry and _text(answer) != snap["body"]
    assert len(calls) == 1 and sport not in lr._RUNS


def test_rollback_uses_the_synchronous_builder(game, monkeypatch):
    sport, clock, snap, entry = game
    snap["at"] = clock[0]
    monkeypatch.setenv("SCOUT_EXPANSION_WAIT_0102", "0")
    threads = []
    def make(*_):
        threads.append(threading.get_ident())
        return snap["body"], snap
    assert lr.answer(server, sport, make) is not entry
    assert threads == [threading.get_ident()]
