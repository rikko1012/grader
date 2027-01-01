"""A real withdrawal or a new hockey publication can retire a just-made answer."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import league_ready as lr
import server
import workspace_newsports as wn
import workspace_ready as wr
from tests.test_league_ready_1223 import site, text  # noqa: F401
from tests.test_board_withdrawal_1229 import _case, _merge, _keys


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_a_confirmed_withdrawal_does_not_wait_out_the_soft_backoff(sport, monkeypatch):
    p = _case(monkeypatch, sport)
    now = p.now
    monkeypatch.setattr(wr, "_ASKED", {sport: now})
    monkeypatch.setattr(wr, "_ENDED", {sport: now - wr.LEAST_S + 1})
    monkeypatch.setattr(wr, "_FAILED", {})
    monkeypatch.setattr(wr, "_RUNNING", {})
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: True)
    import img_index
    monkeypatch.setattr(img_index, "index", lambda *a, **kw: None)
    assert _merge(p, now - 58, p.rows)["omit"] == {p.key}
    assert wr.warm_once(p.srv, p.make, now) == []  # never hammer a just-ended attempt
    wr._ENDED[sport] -= 1
    assert wr.warm_once(p.srv, p.make, now) == [sport]
    assert _keys(wr._READY[sport]) == _keys(p.old) - {p.key}
    assert wr.warm_once(p.srv, p.make, now) == []
    assert p.made == [sport]


def test_readers_new_hockey_history_takes_precedence_over_an_ordinary_refresh(site, monkeypatch):
    monkeypatch.setattr(lr, "_open", lambda s: s in ("cfb", "nhl"))
    site["get"]("cfb")
    old = site["get"]("nhl")
    site["now"][0] += wr.LEAST_S
    body = site["put"]("nhl", 2)
    wn._SNAP["nhl"]["hold_rev"] = 1
    lr._DUE.add("cfb")
    assert lr._why_not("nhl", old, site["now"][0]) == "switch or hold changed"
    assert site["warm"]() == ["nhl", "cfb"]
    assert text(site["get"]("nhl")) == body
    assert site["warm"]() == []


@pytest.mark.parametrize("change", ["heartbeat", "heartbeat_off", "future", "older", "empty", "recent", "backoff", "quiet"])
def test_no_speculation_on_a_heartbeat_or_an_ineligible_hockey_board(site, monkeypatch, change):
    if change == "heartbeat_off":
        monkeypatch.setenv("SCOUT_NHL_FOLLOW_PUB_0101", "0")
    monkeypatch.setattr(lr, "_open", lambda sport: sport == "nhl")
    old = site["get"]("nhl")
    site["now"][0] += wr.LEAST_S - (change == "recent")
    t = site["now"][0]
    if change == "heartbeat":
        # A true 304 heartbeat refreshes `at` without a new publication body/built_at.
        wn._SNAP["nhl"] = dict(wn._SNAP["nhl"], at=t)
    else:
        site["put"]("nhl", 2)
    slot = wn._SNAP["nhl"]
    if change not in ("heartbeat", "heartbeat_off"):
        slot["hold_rev"] = 2
    if change == "future":
        slot["at"] = t + 1
    if change == "older":
        slot["at"] = old["snap_at"] - 1
    if change == "empty":
        slot["body"] = None
    if change == "backoff":
        lr._LATER["nhl"] = t + 1
    if change == "quiet":
        lr._ASKED.clear()
    assert site["warm"]() == []
    assert lr._READY["nhl"] is old


def test_scheduled_hockey_does_not_park_the_shared_assembler_behind_an_active_reader(site, monkeypatch):
    monkeypatch.setattr(lr, "_open", lambda sport: sport == "nhl")
    monkeypatch.setattr(wr, "ONE", threading.Lock())
    lr._ASKED["nhl"] = site["now"][0]
    lr._DUE.add("nhl")
    snap_read = threading.Event()
    def snapshot(*a):
        snap_read.set()
        return site["snapshot"](*a)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with lr._LOCKS["nhl"]:
            job = pool.submit(lr.warm_once, server, site["make"], snapshot)
            assert snap_read.wait(2)
            assert job.result(1) == []
            assert not wr.ONE.locked()
            assert "nhl" in lr._DUE and site["n"] == 0
    assert site["warm"]() == ["nhl"]
    assert site["n"] == 1
