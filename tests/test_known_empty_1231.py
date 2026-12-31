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
    got, _ = ask(1.5)
    assert got == (set(), False)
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


def test_no_copy_is_unfinished_and_the_old_switch_brings_the_wait_back(league, monkeypatch):
    kept, reads, _ = league
    assert ask()[0] == (set(), True)
    kept(60)
    monkeypatch.setenv("SCOUT_ME_NOWAIT", "0")
    assert ask()[0] == (set(), True)
