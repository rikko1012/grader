"""listed-keep (Dec 23, 2026): an app's lines stay on the NBA / NFL board until a newer list says they are gone. They left 225 seconds after
their list was read, although the lists are read every 120 s and a kept answer is sent for a while: 3,005 of 7,403 NFL rows arrived past
their own end and the page hid them."""
import json
import time
from types import SimpleNamespace

import pytest

import server
import supplemental_quotes as sq
import self_audit
import workspace_listings as lists
import workspace_ready as wr
import workspace_sports as ws


def source(now, **ages):
    """The sports service's answer: one line per app, its list read `age` seconds ago."""
    start = int(now) + 7200
    return {"books": [dict(v=1, league="nfl", book=app, at=now - age, rows=[
        ["k-" + app, start, "g", "p", "Fixture player", "SEA", "SF", "WR", "rec_yds", "Rec yards", "q1", 9.5, True, True, 0]])
        for app, age in ages.items()]}


def rows(v):
    return {r["offer"]["platform"]: r for r in json.loads(v["body"])["records"]} if v else {}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(lists, "LIVE", {})
    monkeypatch.setattr(lists, "_SOURCES", {})
    monkeypatch.delenv("SCOUT_LISTED_KEEP", raising=False)


def test_a_late_read_keeps_the_apps_lines_and_an_old_list_ends(monkeypatch):
    now = time.time()
    for age in (30, 264, 600, 890):                          # 264 s: the Underdog list in the live answer of 22:39:39Z
        got = rows(lists.build("nfl", None, source(now, underdog=age), now))
        assert set(got) == {"underdog"} and got["underdog"]["inventory_until"] > now + 200, age
    assert lists.build("nfl", None, source(now, underdog=901), now) is None
    monkeypatch.setenv("SCOUT_LISTED_KEEP", "0")
    assert rows(lists.build("nfl", None, source(now, underdog=30), now))["underdog"]["inventory_until"] == int(now - 30 + 225)
    assert lists.build("nfl", None, source(now, underdog=226), now) is None


def test_an_answer_sent_late_never_holds_a_row_past_its_end(monkeypatch):
    """The way of a board to the page: the kept answer ends with its list and is sent up to GRACE_S longer while the next one is made; the
    page then stands until its next question (120 s, asked for every 30 s)."""
    t0 = time.time()
    clock = {"now": t0}
    monkeypatch.setattr(time, "time", lambda: clock["now"])
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_inputs", lambda sport, now: ((), (), None, None, ()))
    monkeypatch.setattr(self_audit, "enabled", lambda: False)
    monkeypatch.setattr(wr, "_start", lambda *a, **kw: True)          # the next pass is still running
    ws.reset()
    wr.reset()
    try:
        for age in (30, 264, 880):
            clock["now"] = t0
            wr.reset()
            v = lists.build("nfl", None, source(t0, prizepicks=age, underdog=30), t0)
            ws._SNAP["nfl"] = dict(ws._SNAP["nfl"], body=b"{}", gen=1, at=t0)
            srv = SimpleNamespace(compress_br=server.compress_br, _board_stale=lambda key: 60)
            kept = wr.keep(srv, "nfl", v["body"], ws._SNAP["nfl"], v, wr._sources("nfl", t0))
            sent = 0
            for clock["now"] in range(int(t0) + 1, int(t0) + 110):
                if wr._why_not(srv, "nfl", kept, clock["now"]) and not wr._late_ok(kept, wr._why_not(srv, "nfl", kept, clock["now"]), clock["now"]):
                    continue
                sent += 1
                body = wr.answer(srv, "nfl", None)["body"]
                for r in json.loads(body)["records"]:
                    assert r["inventory_until"] > clock["now"] + 150, (age, clock["now"] - t0, r["offer"]["platform"])
            assert sent > 50
    finally:
        ws.reset()
        wr.reset()


def test_an_app_missing_from_one_answer_keeps_its_last_list(monkeypatch):
    """The sports service leaves a list out 225 s after its read; the web keeps the last one until it is 15 minutes old."""
    t0 = time.time()
    clock, sent = {"now": t0}, {}
    monkeypatch.setattr(time, "time", lambda: clock["now"])

    def shared(key, make, ttl=None):
        if key[-1] == "source":
            return make()
        make()
        return 200, b""
    monkeypatch.setattr(lists.core, "call", lambda srv, path, q, etag=None, timeout=None: (sent["doc"], sent["tag"]))
    srv, snap = SimpleNamespace(shared=shared), {"gen": 1, "index": {}}

    def read(at, tag, doc):
        clock["now"], sent["doc"], sent["tag"] = at, doc, tag
        lists.LIVE.clear()
        return set(rows(lists.view(srv, "nfl", snap)))
    both = source(t0, prizepicks=20, underdog=100)
    assert read(t0, "a", both) == {"prizepicks", "underdog"}
    alone = {"books": [both["books"][0]]}
    assert read(t0 + 160, "b", alone) == {"prizepicks", "underdog"}                    # Underdog's list is 260 s old and was left out
    assert read(t0 + 300, "none", {"books": []}) == {"prizepicks", "underdog"}         # both late: the service sends no list at all
    newer = {"books": [source(t0 + 700, prizepicks=20)["books"][0]]}
    assert read(t0 + 700, "c", newer) == {"prizepicks", "underdog"}
    assert read(t0 + 810, "d", newer) == {"prizepicks"}                                # 910 s
    monkeypatch.setenv("SCOUT_LISTED_KEEP", "0")
    lists._SOURCES.clear()
    assert read(t0, "a", both) == {"prizepicks", "underdog"} and read(t0 + 160, "b", alone) == {"prizepicks"}
