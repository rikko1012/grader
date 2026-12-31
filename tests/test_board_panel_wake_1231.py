"""A newly published panel must not wait behind optional renewal."""
from types import SimpleNamespace
import threading

import pytest

import supplemental_books as sb
import workspace_ready as wr
import workspace_sports as ws
from tests.test_board_proof_warm_1231 import fake_pass


@pytest.fixture
def wake(monkeypatch):
    monkeypatch.setattr(wr, "_PANEL_WAKE", threading.Event())
    monkeypatch.setenv("SCOUT_BOARD_READY", "1")
    monkeypatch.setenv("SCOUT_BOARD_READY_WARM", "1")
    monkeypatch.setenv("SCOUT_PANEL_WAKE_1231", "1")
    monkeypatch.setattr(wr, "_READY", {"nfl": {"at": 995}})
    monkeypatch.setattr(wr, "_ASKED", {"nfl": 999})
    monkeypatch.setattr(wr, "time", SimpleNamespace(time=lambda: 1000.))
    return wr._PANEL_WAKE


@pytest.mark.parametrize("case", ["active", "disabled", "unasked", "warm_off", "no_answer", "other"])
def test_only_an_active_reader_wakes_the_worker(monkeypatch, wake, case):
    if case == "disabled":
        monkeypatch.setenv("SCOUT_PANEL_WAKE_1231", "0")
    if case == "warm_off":
        monkeypatch.setenv("SCOUT_BOARD_READY_WARM", "0")
    if case == "unasked":
        wr._ASKED["nfl"] = 1000. - wr.ASKED_S
    if case == "no_answer":
        wr._READY.clear()
    for _ in range(2):
        wr.panel_published("soccer" if case == "other" else "nfl")
    assert wake.is_set() == (case == "active")


@pytest.mark.parametrize("case", ["new", "empty", "failed", "older", "absent"])
def test_signal_follows_atomic_panel_replacement(monkeypatch, wake, case):
    monkeypatch.setattr(sb.all_props, "on", lambda: True)
    monkeypatch.setenv("SCOUT_SUPPLEMENTAL_BOOKS", "1")
    monkeypatch.setattr(sb, "_NEXT", {})
    old = sb._Publication((998., ()))
    monkeypatch.setattr(sb, "_PANEL", {} if case == "absent" else {"nfl": old})
    stamp = 997. if case == "older" else 999.
    monkeypatch.setattr(sb, "epoch", lambda raw: raw)
    def call(*args):
        if case == "failed":
            raise TimeoutError
        section = None if case in ("empty", "absent") else {"at": stamp, "offers": []}
        return {"sport": "nfl", "supplemental_books": section}, None
    monkeypatch.setattr(ws, "call", call)
    signal = wr.panel_published
    signals = []
    def changed(sport):
        signals.append((sport, sb._LOCK.locked(), sb._PANEL.get(sport)))
        signal(sport)
    monkeypatch.setattr(wr, "panel_published", changed)
    sb.refresh(None, "nfl", wait=True)
    assert not sb._NEXT["nfl"][1]
    assert wake.is_set() == (case in ("new", "empty"))
    if case in ("new", "empty"):
        assert signals == [("nfl", False, sb._PANEL.get("nfl"))]
        assert sb._PANEL.get("nfl") is not old
    else:
        assert signals == []
        assert sb._PANEL.get("nfl") is (None if case == "absent" else old)


@pytest.mark.parametrize("case", ["changed", "unchanged", "withdrawal", "floor", "pressure", "backoff", "busy", "inactive", "off"])
def test_one_turn_goes_to_the_changed_board_without_bypassing_guards(monkeypatch, wake, case):
    wall, runs, _ = fake_pass(monkeypatch)
    for e in wr._READY.values():
        e.update(until=1200., proof_until=None)
    wr._READY["nfl"]["stamp"] = "old"
    if case == "withdrawal":
        wr._READY["nba"]["listing_basis"] = "withdrawn"
    if case == "floor":
        wr._ENDED["nfl"] = wall[0] - wr.LEAST_S + .01
    if case == "backoff":
        wr._FAILED["nfl"] = wall[0] + .01
    if case == "busy":
        wr._RUNNING["nfl"] = object()
    if case == "inactive":
        wr._ASKED.pop("nfl")
    if case == "off":
        monkeypatch.setenv("SCOUT_PANEL_WAKE_1231", "0")
    why = wr._why_not
    def reason(srv, sport, e, now):
        if sport == "nfl" and case != "unchanged":
            return "switch or hold changed"
        return why(srv, sport, e, now)
    monkeypatch.setattr(wr, "_why_not", reason)
    monkeypatch.setattr(wr, "_due", lambda srv, sport, *a: sport == "nba")
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: not runs and case != "pressure")
    expected = [] if case == "pressure" else ["nfl" if case == "changed" else "nba"]
    assert wr.warm_once(None, None) == runs == expected
    assert wr._READY["nfl"]["stamp"] == "old"


def test_real_wait_consumes_a_single_signal(monkeypatch, wake):
    class Done(BaseException):
        pass
    observed = []
    def once(*args):
        observed.append(wake.is_set())
        raise Done
    monkeypatch.setattr(wr, "warm_once", once)
    wr.panel_published("nfl")
    with pytest.raises(Done):
        wr.warm_forever(None, None)
    assert observed == [False]
