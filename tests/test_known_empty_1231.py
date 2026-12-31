"""speed-08: a league that listed nothing a moment ago is read again behind /me, and the sign-in answer neither waits for it nor calls it
unfinished. Anything less certain than a complete, recent zero still counts as unfinished."""
import threading
import time

import pytest

import workspace_newsports as wn


@pytest.fixture
def league(monkeypatch):
    monkeypatch.setattr(wn, "enabled", lambda: ("mlb",))
    monkeypatch.setattr(wn, "_SNAP", {})
    monkeypatch.setattr(wn, "_INVENTORY", {})
    gate, reads = threading.Event(), []

    def readable(srv, sport):
        reads.append(sport)
        gate.wait(5)
        return False
    monkeypatch.setattr(wn, "_readable", readable)

    def kept(age, **kw):
        now = time.time()
        wn._SNAP["mlb"] = dict(dict(rows=0, index={}, open_until=0, body=b"{}", at=now - age, built_at=now - age,
                                    feeds={"prizepicks": {"state": "empty"}, "underdog": {"state": "empty"}}), **kw)
    yield kept, reads, gate
    gate.set()


def ask(budget=.2):
    t = time.monotonic()
    return wn.inventory(None, ("mlb",), budget), time.monotonic() - t


def test_a_recent_zero_is_read_again_behind_the_answer(league):
    kept, reads, gate = league
    kept(60)
    got, took = ask(1.5)
    assert got == (set(), False) and took < .5
    again = set()
    assert wn.inventory(None, ("mlb",), 1.5, again) == (set(), False) and again == {"mlb"}      # named, so a link to it can wait
    future = wn._INVENTORY["mlb"]
    gate.set()
    future.result(5)
    assert reads == ["mlb"]                                    # one read under way serves every member who asks meanwhile


@pytest.mark.parametrize("age,change", [
    (400, {}), (-5, {}), (60, {"feeds": {}}), (60, {"feeds": {"prizepicks": {"state": "failed"}}}),
    (60, {"feeds": {"prizepicks": {"state": "empty"}, "underdog": {"state": "stale"}}}),
    (60, {"rows": 1}), (60, {"index": {("prizepicks", "x"): {}}})],
    ids=["old", "ahead", "no-feed", "failed", "aged-out", "rows-ended", "lines-kept"])
def test_anything_less_certain_is_waited_for_and_unfinished(league, age, change):
    kept, reads, _ = league
    kept(age, **change)
    got, took = ask()
    assert got == (set(), True) and took >= .15 and len(reads) <= 1
    again = set()
    wn.inventory(None, ("mlb",), 0, again)
    assert not again


def test_a_zero_read_this_moment_is_not_read_again(league):
    kept, reads, _ = league
    kept(5)
    again = set()
    assert wn.inventory(None, ("mlb",), 1.5, again) == (set(), False) and not again and not reads


def test_no_copy_is_unfinished_and_the_old_switch_brings_the_wait_back(league, monkeypatch):
    kept, reads, _ = league
    assert ask()[0] == (set(), True)
    kept(60)
    monkeypatch.setenv("SCOUT_ME_NOWAIT", "0")
    assert ask()[0] == (set(), True)


from tests.test_upgrade_browser import env  # noqa: E402,F401
from tests.test_workspace_newsports_1211 import SW, ns, publish  # noqa: E402,F401


def test_a_zero_the_real_builder_read_counts_and_a_feed_that_failed_does_not(ns, monkeypatch):  # noqa: F811
    """Not a hand-made copy: an app's own file without a single line, through the member job, the board route and the web's own read."""
    import server
    monkeypatch.setenv(SW["mlb"], "1")
    publish(ns, monkeypatch, "mlb", [])
    snap = wn.snapshot(server, "mlb")
    assert snap["rows"] == 0 and {f["state"] for f in snap["feeds"].values()} == {"empty"}, snap["feeds"]
    now = time.time()
    snap.update(at=now - 60, built_at=now - 60)
    ns.ns["down"] = True                                       # the read behind the answer fails: still only a zero of a minute ago
    assert wn.inventory(server, ("mlb",), .2) == (set(), False)
    wn._INVENTORY["mlb"].result(20)
    assert wn._SNAP["mlb"]["at"] == now - 60
    snap["at"] = now - 400
    assert wn.inventory(server, ("mlb",), .2) == (set(), True)
    # the app's file cannot be read: no rows either, and never a zero
    ns.ns["down"] = False
    wn.reset()
    next((ns.root / "mlb").glob("*offers*.json")).write_text("{", encoding="utf-8")
    from sports.new_sports import member
    member.run(ns.root, sports=["mlb"])
    member._READ.clear(), member._BOARD.clear()
    broken = wn.snapshot(server, "mlb")
    assert broken is None or not wn._known_empty(dict(broken, at=time.time() - 60), time.time()), broken and broken["feeds"]
