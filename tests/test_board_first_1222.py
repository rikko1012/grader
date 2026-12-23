"""board-instant 2026-12-22, server part: /me does not wait for a sport it can already list (SCOUT_ME_NOWAIT), the first page of a board
as a small answer of its own (board_first.py, SCOUT_BOARD_FIRST), the page head that asks for both before any style sheet
(SCOUT_HEAD_FIRST) and the boards made once after a start (SCOUT_BOARD_WARM_BOOT). Contract: ops logs board_instant_1222/CONTRACT.md."""
import threading
import time

import pytest

import workspace_newsports as wn


# ---------------------------------------------------------------------------------------------------------------- S1: /me does not wait

@pytest.fixture
def stuck(monkeypatch):
    """Every new-sport read hangs. Three sports have a copy older than SNAP_TTL that may still be shown."""
    gate, calls = threading.Event(), []

    def snapshot(srv, sport):
        calls.append(sport)
        assert gate.wait(20)
        return wn._SNAP.get(sport)
    now = time.time()
    keep = {s: {"at": now - wn.SNAP_TTL - 20, "built_at": now - 60, "rows": 5, "open_until": now + 600} for s in ("nhl", "cfb", "cbb")}
    monkeypatch.setattr(wn, "_SNAP", keep)
    monkeypatch.setattr(wn, "_INVENTORY", {})
    monkeypatch.setattr(wn, "enabled", lambda env=None: ("nhl", "cfb", "cbb"))
    monkeypatch.setattr(wn, "snapshot", snapshot)
    monkeypatch.delenv("SCOUT_ME_NOWAIT", raising=False)
    yield keep, calls, gate
    gate.set()
    t0 = time.time()
    while wn._INVENTORY and time.time() - t0 < 5:
        time.sleep(.01)


def test_me_lists_a_kept_sport_at_once_and_reads_it_again_behind(stuck):
    keep, calls, gate = stuck
    for _ in range(50):
        t0 = time.perf_counter()
        assert wn.inventory(None, ["nhl", "cfb", "cbb"]) == ({"nhl", "cfb", "cbb"}, False)      # False: no phone asks /me again
        assert time.perf_counter() - t0 < .05
    assert sorted(calls) == ["cbb", "cfb", "nhl"]                                                # one read a sport, however many ask
    gate.set()
    t0 = time.time()
    while wn._INVENTORY and time.time() - t0 < 5:
        time.sleep(.01)
    assert wn._INVENTORY == {}                                                                   # a finished read keeps no old board


@pytest.mark.parametrize("why", ["empty", "expired", "old", "built long ago", "switched off", "never read"])
def test_a_copy_that_may_not_be_shown_is_waited_for_and_not_listed(stuck, monkeypatch, why):
    keep, calls, gate = stuck
    now = time.time()
    if why == "never read":
        keep.pop("nhl")
    elif why == "switched off":
        monkeypatch.setattr(wn, "enabled", lambda env=None: ("cfb", "cbb"))
    else:
        keep["nhl"].update({"empty": {"rows": 0}, "expired": {"open_until": now - 1}, "old": {"at": now - wn.SHOW_MAX_AGE_S - 1},
                            "built long ago": {"built_at": now - wn.SNAPSHOT_MAX_AGE_S - 1}}[why])
    listed, retry = wn.inventory(None, ["nhl", "cfb", "cbb"], .1)
    assert listed == {"cfb", "cbb"} and retry is (why != "switched off")


def test_me_waits_as_before_with_the_switch_off(stuck, monkeypatch):
    monkeypatch.setenv("SCOUT_ME_NOWAIT", "0")
    t0 = time.perf_counter()
    assert wn.inventory(None, ["nhl", "cfb", "cbb"], .2) == ({"nhl", "cfb", "cbb"}, True)
    assert time.perf_counter() - t0 >= .2
