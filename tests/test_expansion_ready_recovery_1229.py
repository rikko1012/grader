"""The first demand for a kept price-only board can recover the full research."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import board_first
import board_handoff
import league_ready as ready
import supplemental_quotes
import workspace_expansion as web
from tests.test_board_coverage_1212 import _doc


@pytest.fixture(params=web.SPORTS)
def board(monkeypatch, request):
    sport = request.param
    doc = _doc(sport)
    now = web.time.time()
    state = SimpleNamespace(now=now, calls=[], builds=0, hold=0, mode="fallback", gen=1)
    for name in ("_LINKED", "_TAG", "_SNAP", "_WATCH"):
        monkeypatch.setattr(web, name, {})
    for name in ("_READY", "_ASKED", "_FAILED", "_LATER", "WAITED"):
        monkeypatch.setattr(ready, name, {})
    monkeypatch.setattr(ready, "_DUE", set())
    monkeypatch.setattr(ready, "_USED", [now])
    monkeypatch.setattr(ready, "_WAKE", threading.Event())
    monkeypatch.setattr(ready, "_sources", lambda *a: (state.gen, set(), ()))
    monkeypatch.setattr(ready, "_slot", lambda s: web._SNAP.get(s))
    monkeypatch.setattr(ready, "time", SimpleNamespace(time=lambda: state.now))
    monkeypatch.setattr(web, "time", SimpleNamespace(time=lambda: state.now))
    monkeypatch.setattr(board_first, "note", lambda *a: None)
    monkeypatch.setattr(board_handoff, "on", lambda: False)
    monkeypatch.setattr(board_handoff, "drop", lambda s: None)
    monkeypatch.setattr(supplemental_quotes, "CACHE", {})
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setenv("SCOUT_LEAGUES_READY_WARM", "1")
    monkeypatch.setenv("EXPANSION_VIEW_ONLY", "1")
    monkeypatch.setattr(web.remote, "_hold", lambda path, query: {"until": state.hold})

    class Local:
        GZIP_MIN = 2**24
        memo = {}

        @staticmethod
        def compress_br(body, mime):
            return str(hash(body)), None

        @classmethod
        def shared(cls, key, fn, ttl, **kw):
            if key not in cls.memo or state.now - cls.memo[key][0] >= ttl:
                cls.memo[key] = state.now, fn()
            return cls.memo[key][1]

    def read(srv, path, query, **kw):
        assert path == "/api/sports/expansion/board" and query["sport"] == sport
        research = "research" in query
        state.calls.append(research)
        if research:
            assert state.now >= state.hold
            if state.mode != "full":
                raise web.Down(path + " 503")
        elif state.mode == "offline":
            state.on_failure()
            raise web.Down("TimeoutError")
        return doc, None

    def make(srv, s):
        state.builds += 1
        snap = web.snapshot(srv, s)
        if snap and state.builds > 1:
            state.after_read(snap)
        return (snap["body"], snap) if snap else (None, None)

    monkeypatch.setattr(web.remote, "call", read)
    state.get = lambda: ready.answer(Local, sport, make)
    state.on_failure = lambda: None
    state.after_read = lambda snap: None
    state.direct = lambda: web.snapshot(Local, sport)
    state.first = state.get()
    state.sport = sport
    assert state.calls == [True, False]
    _safe(state.first)
    return state


def _safe(entry):
    page = json.loads(entry["raw"])
    assert page["coverage"]["quote_only"] and page["records"]
    for r in page["records"]:
        assert r["inventory_only"] and r["view_only"] and not r["slip_ok"]
        assert not any(r["scout"].get(k) for k in ("grade", "units", "projection", "p_side"))


def _full(entry):
    page = json.loads(entry["raw"])
    assert not page["coverage"].get("quote_only") and page["coverage"]["with_history"] > 0


def test_first_demand_joins_one_research_retry_after_both_waits(board):
    board.mode = "full"
    board.now += 19
    assert board.get() is board.first
    board.hold = board.now + 6
    board.now += 5
    assert board.get() is board.first and board.calls == [True, False]
    board.now += 1
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(lambda _: board.get(), range(32)))
    assert board.calls == [True, False, True] and board.builds == 2
    assert all(e is results[0] for e in results)
    _full(results[0])
    board.now += 25
    assert board.get() is results[0] and len(board.calls) == 3


def test_new_full_snapshot_beats_the_kept_quote_without_repeating_the_read(board):
    board.mode = "full"
    board.now += web.remote.BREAK_S + 1
    assert board.direct()["index"]
    _full(board.get())
    assert board.calls == [True, False, True]


def test_second_research_failure_keeps_safe_prices_at_normal_cadence(board):
    board.now += 21
    fallback = board.get()
    assert board.calls == [True, False, True, False] and board.builds == 2
    _safe(fallback)
    assert fallback["hard"] == board.first["hard"]
    board.now += 22
    assert board.get() is fallback and len(board.calls) == 4


def test_repair_never_extends_a_quote_or_defers_a_changed_hold(board):
    board.now += 21
    board.mode = "offline"
    board.first["hard"] = board.now
    assert board.get() is None
    board.first["hard"] += 20
    board.gen += 1
    board.now += 1
    assert board.get() is None


@pytest.mark.parametrize("change", ["none", "clock", "hold"])
def test_failed_optional_recheck_revalidates_the_original_quote_after_waiting(board, change):
    board.now += 21
    board.mode = "offline"
    before = (board.first["at"], board.first["hard"], board.first["until"])

    def during_read():
        if change == "clock":
            board.now = board.first["hard"]
        if change == "hold":
            board.gen += 1

    board.on_failure = during_read
    result = board.get()
    assert board.calls == [True, False, True, False]
    if change == "none":
        assert result is board.first
        _safe(result)
        assert (result["at"], result["hard"], result["until"]) == before
        board.now += 23
        assert board.get() is result and len(board.calls) == 4
    else:
        assert result is None


@pytest.mark.parametrize("change", ["clock", "hold"])
def test_completed_repair_rechecks_the_holds_and_quote_clock_before_delivery(board, change):
    board.now += 21
    board.mode = "full"

    def after_read(snap):
        assert snap["index"]
        if change == "hold":
            board.gen += 1
        else:
            board.now = snap["price_due"]

    board.after_read = after_read
    assert board.get() is None
    assert board.calls == [True, False, True]
