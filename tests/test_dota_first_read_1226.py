"""Without a prior local receipt, use the same first cold read and never wait for it."""
import json
import threading
import time

import pytest

import dota_underdog as ud
import workspace_dota as board
from tests.test_workspace_dota_ud import one_line


@pytest.fixture
def cold(tmp_path, monkeypatch):
    for flag in ("SCOUT_DOTA_FORECAST_JOB", "SCOUT_DOTA_ENABLED", "SCOUT_DOTA_UD", "SCOUT_DOTA_RESTART_WARM"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "0")
    monkeypatch.setattr(board, "_ud_saved", lambda *a: ({}, False))
    monkeypatch.setattr(board, "_ud_preflight", lambda: None)
    ud.reset()
    board.reset()
    yield
    ud.reset()
    board.reset()


def empty_pp():
    return [], {}, {"state": "ok", "at": ud.stamp(time.time())}, [], time.time()


def test_first_underdog_read_runs_during_prizepicks_work(cold, monkeypatch):
    calls = []
    source = one_line()

    def fetch():
        calls.append("ud")
        return source

    def pp():
        assert ud._B["tried"]
        for t in threading.enumerate():
            if t.name == "dota-underdog":
                t.join(3)
        calls.append("pp")
        return empty_pp()

    monkeypatch.setattr(ud, "_fetch", fetch)
    monkeypatch.setattr(board, "_pp_part", pp)
    result = json.loads(board._build_both()[1])
    assert calls == ["ud", "pp"]
    row, = result["records"]
    assert result["feeds"]["underdog"]["state"] == "ok"
    assert row["offer"]["platform"] == "underdog" and row["slip_ok"] is False


@pytest.mark.parametrize("disabled", [False, True])
def test_one_attempt_even_if_the_shared_gate_reopens_during_pp(cold, monkeypatch, disabled):
    if disabled:
        monkeypatch.setenv("SCOUT_DOTA_RESTART_WARM", "0")
    calls = []

    class Held(Exception):
        held, wait, until = True, 1, 1

    def fetch():
        calls.append("ud")
        raise Held

    def pp():
        calls.append("pp")
        with ud._LOCK:
            if ud._B["tried"]:
                ud._B["tried"] -= 5
        return empty_pp()

    monkeypatch.setattr(ud.threading.Thread, "start", lambda t: t.run())
    monkeypatch.setattr(ud, "_fetch", fetch)
    monkeypatch.setattr(board, "_pp_part", pp)
    result = json.loads(board._build_both()[1])
    assert calls == (["pp", "ud"] if disabled else ["ud", "pp"])
    assert result["feeds"]["underdog"]["state"] == "loading" and not result["records"]


def test_hung_ud_never_blocks_pp_and_next_build_shares_same_attempt(cold, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def fetch():
        calls.append(1)
        entered.set()
        release.wait(4)
        return one_line()

    monkeypatch.setattr(ud, "_fetch", fetch)
    monkeypatch.setattr(board, "_pp_part", empty_pp)
    try:
        a = json.loads(board._build_both()[1])
        assert entered.wait(2)
        b = json.loads(board._build_both()[1])
        assert calls == [1] and ud._B["busy"]
        for doc in a, b:
            assert doc["feeds"]["prizepicks"]["state"] == "ok" and doc["feeds"]["underdog"]["state"] == "loading"
    finally:
        release.set()
        for t in threading.enumerate():
            if t.name == "dota-underdog":
                t.join(3)
