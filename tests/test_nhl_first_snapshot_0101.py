"""The first NHL snapshot can finish after the 9s wait but inside the 13s limit."""
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from types import SimpleNamespace

import pytest

import board_handoff as bh
import board_nowait as nw
import league_cut
import league_ready as lr
import server
import workspace_newsports as wn
import workspace_ready as wr
from tests.test_league_ready_1223 import site  # noqa: F401


@pytest.fixture
def cold(site, monkeypatch):
    s = site
    now = s["now"][0]
    monkeypatch.setenv("SCOUT_LEAGUE_CUT_1231", "1")
    monkeypatch.setenv("SCOUT_BOARD_HANDOFF", "1")
    monkeypatch.setenv("SCOUT_LEAGUES_READY", "1")
    monkeypatch.setattr(wn, "enabled", lambda: {"nhl"})
    monkeypatch.setattr(lr, "_first_page", lambda *_: None)
    monkeypatch.setattr(lr, "_RUNS", {})
    monkeypatch.setattr(bh, "first", lambda *_: None)
    monkeypatch.setattr(league_cut, "serve", lambda *_: None)
    monkeypatch.setattr(bh, "FIRST_WAIT_S", 9.)
    monkeypatch.setattr(league_cut, "MORE_S", 4.)
    snap = wn._SNAP["nhl"]
    snap.update(pub=18, log=(), hold_rev=7, price_flags=wn._price_flags("nhl"),
                price_due=now + 30, history_until=now + 8)
    return s, snap


def test_cold_readers_finish_one_active_build_without_new_requests(cold, monkeypatch):
    s, snap = cold
    gate = s["gate"] = threading.Event()
    started = threading.Event()
    members = 12
    passes = []
    joined = threading.Barrier(members, action=gate.set)

    def counted_wait():
        owner, = set(passes)
        wait = owner.wait
        def complete(timeout):
            joined.wait(3)
            return wait(timeout)
        owner.wait = complete
    all_waiting = threading.Barrier(members, action=counted_wait)

    def prepare(*args):
        wr.phase("snapshot")
        started.set()
        return s["make"](*args)

    def first(run):
        # All members have reached the end of the first wait.
        assert started.wait(3)
        passes.append(run)
        all_waiting.wait(4)
        raise bh.NotYet()

    monkeypatch.setattr(bh, "wait_first", first)
    try:
        with ThreadPoolExecutor(max_workers=members) as pool:
            answers = list(pool.map(lambda _: lr.answer(server, "nhl", prepare), range(members)))
    finally:
        gate.set()
        for run in tuple(lr._RUNS.values()):
            assert threading.Event.wait(run, 3)
    assert len(set(passes)) == s["n"] == 1
    assert all(answer is lr._READY["nhl"] for answer in answers)
    assert answers[0]["proof_until"] == snap["history_until"]


@pytest.mark.parametrize("case", [
    "ready", "before_signal", "expired", "retired", "changed", "unknown", "lost_price", "lost_source",
    "changed_while_reading", "aged_while_reading", "changed_after_read", "budget",
    "missing", "no_clock", "no_primary", "not_started", "still_building", "other", "disabled",
])
def test_first_join_honors_all_deadlines_and_original_worker(cold, case, monkeypatch):
    s, snap = cold
    now = s["now"][0]
    lr._ASKED["nhl"] = now
    sport = "cfb" if case == "other" else "nhl"
    if case == "disabled":
        monkeypatch.setenv("SCOUT_NHL_FIRST_JOIN_0101", "0")
    pending = bh.NotYet()
    first = time.monotonic()
    waits = []

    def join(left):
        waits.append(left)
        if case == "still_building":
            return False
        if case == "missing":
            return True
        if case == "no_clock":
            del snap["price_due"]
        result = lr._keep(server, "nhl", snap["body"], snap, lr._sources("nhl", now))
        if case == "expired":
            s["now"][0] = result["proof_until"]
        if case == "retired":
            result["nhl_retired"] = True
        if case == "changed":
            snap["hold_rev"] += 1
        if case == "unknown":
            result["unknown_prices"] = True
        if case == "lost_price":
            result["comparisons_end"] = now
        if case == "lost_source":
            result["have"] = {"gone"}
        if case in ("changed_while_reading", "aged_while_reading", "changed_after_read"):
            sources = lr._sources
            def update(*args):
                src = sources(*args)
                if case == "changed_while_reading":
                    snap["hold_rev"] += 1
                elif case == "aged_while_reading":
                    s["now"][0] = result["proof_until"]
                else:
                    wn._SNAP["nhl"] = dict(snap)
                return src
            monkeypatch.setattr(lr, "_sources", update)
        return case != "before_signal"

    run = SimpleNamespace(wait=join, stage="snapshot")
    if case != "no_primary":
        bh.mark_primary(server, sport, run)
    if case == "not_started":
        run.stage = "league queue"
    lr._RUNS[sport] = run

    def unexpected(*args, **kw):
        pytest.fail("a second board build was started")
    monkeypatch.setattr(lr, "_first", unexpected)
    with nw.within(0 if case == "budget" else 1.5):
        got = lr._instead(server, sport, unexpected, None, pending, first - 9.5)
    if case in ("ready", "before_signal"):
        assert got is lr._READY["nhl"]
    else:
        assert got is None
    if case in ("disabled", "other", "no_primary", "not_started", "budget"):
        assert not waits
    else:
        assert len(waits) == 1 and 0 < waits[0] <= 1.5
