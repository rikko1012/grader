"""edge-open-1224: opening Edge shows the last price sheet at once while one build runs behind it; a slip waits for a current sheet."""
import json
import threading
import time

import pytest

import server
import workspace_live_prices
import workspace_markets as wm


@pytest.fixture
def sheet(monkeypatch):
    built, gate = [], threading.Event()
    gate.set()

    def build(_srv):
        gate.wait(10)
        built.append(1)
        return {"n": len(built)}
    monkeypatch.setattr(wm, "build", build)
    monkeypatch.setattr(wm, "_log", lambda doc: None)
    monkeypatch.setattr(workspace_live_prices, "suffix", lambda srv, now: ("edge-open-test", id(built)))
    monkeypatch.delenv("SCOUT_EDGE_OPEN", raising=False)
    key = ("ws_market_sheet", "edge-open-test", id(built))
    try:
        yield built, gate, key
    finally:
        # A stale page intentionally returns before its refresh. Wait for
        # this key before removing the fake builder, source and log.
        gate.set()
        with server._RG:
            flight = server._INFLIGHT.get(key)
        if flight is not None:
            assert flight.wait(5)


def older(key, seconds):
    with server._RG:
        hit = server._RESULTS[key]
        server._RESULTS[key] = (hit[0] - seconds, hit[1], hit[2], hit[3] - seconds) + tuple(hit[4:])


def n(got):
    assert got[0] == 200
    return json.loads(got[1])["n"]


def test_the_page_gets_the_last_sheet_at_once_and_the_new_one_after(sheet):
    built, gate, key = sheet
    assert n(wm.shared(server, view=True)) == 1
    older(key, 120)
    gate.clear()                                       # the next build takes long: nobody opening Edge waits for it
    t = time.time()
    assert [n(wm.shared(server, view=True)) for _ in range(20)] == [1] * 20 and time.time() - t < 2
    gate.set()
    end = time.time() + 5
    while len(built) < 2 and time.time() < end:
        time.sleep(.01)
    time.sleep(.1)
    assert len(built) == 2 and n(wm.shared(server, view=True)) == 2      # one build behind twenty readers


def test_a_slip_is_never_priced_from_an_older_sheet(sheet):
    built, _gate, key = sheet
    assert n(wm.shared(server, view=True)) == 1
    older(key, 120)
    assert n(wm.shared(server)) == 2


def test_a_sheet_the_slip_builder_made_opens_the_page_too(sheet):
    built, _gate, key = sheet
    assert n(wm.shared(server)) == 1
    older(key, 300)
    assert n(wm.shared(server, view=True)) == 1


def test_past_ten_minutes_and_with_the_switch_off_the_page_waits(sheet, monkeypatch):
    built, _gate, key = sheet
    assert n(wm.shared(server, view=True)) == 1
    older(key, 700)
    assert n(wm.shared(server, view=True)) == 2
    older(key, 120)
    monkeypatch.setenv("SCOUT_EDGE_OPEN", "0")
    assert n(wm.shared(server, view=True)) == 3
