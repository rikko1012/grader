"""A first major-sport inventory response belongs to its exact cold pass."""
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import board_handoff as handoff
import grade_every
import workspace_api as api
import workspace_listings as wl
import workspace_ready as wr
import workspace_sports as ws


@pytest.fixture
def cold(monkeypatch):
    srv = SimpleNamespace()
    now = time.time()
    view = {"gen": None, "cards": {("prizepicks", "x"): ()}, "at": now - 1, "stop": now + 30,
            "proof_until": now + 20, "body": b'{"records":[{"id":"x"}]}'}
    state = SimpleNamespace(srv=srv, view=view, called=Counter(), holds=0, runs=[])
    monkeypatch.setattr(ws, "_SNAP", {s: ws._empty() for s in wr.SPORTS})
    monkeypatch.setattr(wl, "LIVE", {"nba": view})
    monkeypatch.setattr(wl, "enabled", lambda: True)
    monkeypatch.setattr(handoff, "on", lambda: True)
    monkeypatch.setattr(handoff, "first", lambda *a: None)
    monkeypatch.setattr(wr, "_sources", lambda *a: (state.holds, set(), ()))
    monkeypatch.setattr(wr, "_cards", lambda *a: None)
    wr.reset()

    def snapshot(srv, sport):
        state.called["snapshot"] += 1
        return ws._SNAP[sport] if ws._SNAP[sport]["body"] is not None else None

    def listing(srv, sport, snap):
        state.called["inventory"] += 1
        return wl.LIVE.get(sport)

    def held(sport, body, snap):
        state.called["held"] += 1
        assert snap is None
        return body + b" held"

    def grade(sport, body, wait):
        state.called["grade"] += 1
        assert wait and body.endswith(b" held")
        return body + b" graded"

    wait_first = handoff.wait_first

    def wait(run):
        state.runs.append(run)
        wait_first(run)

    monkeypatch.setattr(handoff, "wait_first", wait)
    monkeypatch.setattr(ws, "snapshot", snapshot)
    monkeypatch.setattr(wl, "view", listing)
    monkeypatch.setattr(api, "_held_body", held)
    monkeypatch.setattr(grade_every, "board_body", grade)
    yield state
    wr.reset()


def test_first_waiters_receive_same_held_graded_bytes_once(cold, monkeypatch):
    # Exercise real leader/follower races with a small pool. Replay the rest of
    # the 700 event receipts deterministically without starting 700 threads.
    readers = 10
    waiters = threading.Barrier(readers + 1)
    original = handoff.wait_first

    def wait(run):
        waiters.wait(timeout=5)
        original(run)

    def make(srv, sport):
        waiters.wait(timeout=5)
        return api._league_board(srv, sport)

    monkeypatch.setattr(handoff, "wait_first", wait)
    with ThreadPoolExecutor(max_workers=readers) as pool:
        got = list(pool.map(lambda _: wr.answer(cold.srv, "nba", make), range(readers)))
    assert len(cold.runs) == readers and len(set(cold.runs)) == 1
    got.extend(wr._first_listing("nba", cold.runs[0]) for _ in range(700 - readers))
    assert all(x["body"] is got[0]["body"] for x in got)
    assert got[0] == {"body": cold.view["body"] + b" held graded", "etag": None, "br": None}
    assert cold.called == {"snapshot": 1, "inventory": 1, "held": 1, "grade": 1}
    assert not wr._READY and not wr._RUNNING
    assert not wr.missing_primary(cold.srv, "nba")


def test_real_outage_no_repeat_no_fake_empty_board(cold):
    assert wr.answer(cold.srv, "nfl", api._league_board) is None
    assert cold.called == {"snapshot": 1, "inventory": 1}
    assert not wr._READY and "nfl" in wr._FAILED
    # A new request may see newly published data, without extending a failure.
    wl.LIVE["nfl"] = cold.view
    assert wr.answer(cold.srv, "nfl", api._league_board)["body"].endswith(b" graded")
    assert cold.called["snapshot"] == 2


@pytest.mark.parametrize("change", ["expired", "future", "proof", "primary", "replaced", "withdrawn",
                                     "disabled", "no cards", "generation", "holds", "retry"])
def test_response_rechecked_at_delivery(cold, monkeypatch, change):
    if change == "retry":
        monkeypatch.setattr(grade_every, "failed_until", lambda *a: 0)
    wr.answer(cold.srv, "nba", api._league_board)
    if change == "expired":
        cold.view["stop"] = time.time()
    elif change == "future":
        cold.view["at"] = time.time() + 30
    elif change == "proof":
        cold.view["proof_until"] = time.time()
    elif change == "primary":
        ws._SNAP["nba"]["body"] = b"{}"
    elif change == "replaced":
        wl.LIVE["nba"] = dict(cold.view)
    elif change == "withdrawn":
        wl.LIVE.pop("nba")
    elif change == "disabled":
        monkeypatch.setattr(wl, "enabled", lambda: False)
    elif change == "no cards":
        cold.view["cards"].clear()
    elif change == "generation":
        cold.view["gen"] = 1
    elif change == "holds":
        cold.holds += 1
    assert wr._first_listing("nba", cold.runs[0]) is None


def test_primary_published_before_assembly_wins(cold):
    def make(srv, sport):
        assert wr.missing_primary(srv, sport)
        assert not wr.missing_primary(srv, "nfl")
        assert not wr.missing_primary(object(), sport)
        ws._SNAP[sport]["body"] = b'{"fresh":true}'
        assert not wr.missing_primary(srv, sport)
        return None, None, None

    assert not wr.refresh(cold.srv, "nba", make)
    assert not wr.missing_primary(cold.srv, "nba")


def test_denied_board_cannot_start_worker(cold, monkeypatch):
    h = SimpleNamespace(send=lambda status, payload: (status, payload))
    monkeypatch.setattr(api, "_sport_q", lambda *a: None)
    assert api.get_board(h, cold.srv, {"sport": "nba"}, None, False, "")[0] == 404
    assert not cold.called and not cold.runs
