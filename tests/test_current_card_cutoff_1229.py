"""One expired listing may overlap its normal refresh at a game cutoff."""
from concurrent.futures import Future, ThreadPoolExecutor
import gzip
import json
import threading

import pytest

import grade_every
import self_audit
import workspace_api as api
import workspace_listings as wl
import workspace_sports as ws
from tests.test_market_ladders_1226 import NOW, PP, clock, slate  # noqa: F401


def _board(lg):
    return dict(gen=3, at=NOW - 1, ua=ws.units_all.key(), exchange_on=ws._exchange_on(),
                index={}, body=b'{"records":[]}', as_of=wl._iso(NOW - 30),
                feeds={PP: {"state": "ok"}})


def _publish(monkeypatch, lg):
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    snap = _board(lg)
    view = wl.build(lg, snap, slate(lg, False), NOW)
    monkeypatch.setitem(ws._SNAP, lg, snap)
    monkeypatch.setattr(wl, "LIVE", {lg: view})
    monkeypatch.setattr(ws, "snapshot", lambda *a: pytest.fail("joined the full league build"))
    monkeypatch.setattr(wl, "view", lambda *a: pytest.fail("joined the full listing build"))
    monkeypatch.setattr(grade_every, "mark", lambda *a: 1)
    monkeypatch.setattr(grade_every, "card_body", lambda *a: a[-1])
    monkeypatch.setattr(self_audit, "card_body", lambda *a: a[-1])
    return snap, view, next(iter(view["ladder_cards"]))


@pytest.mark.parametrize("lg", ["nba", "nfl"])
def test_current_visible_alternate_uses_its_exact_resolver_without_rebuilding(monkeypatch, lg):
    snap, view, key = _publish(monkeypatch, lg)
    expected = wl.line(view, *key)
    assert api._line_answer(None, lg, *key) == expected
    rec = json.loads(expected[1])["record"]
    assert rec["view_only"] and rec["price_ladder_only"] and rec["slip_ok"] is False
    assert rec["offer"] == json.loads(view["body"])["records"][0]["offer"]
    for rid in view["ladders"]:
        if rid != key[1]:
            assert not ws.current_line(lg, PP, rid)


@pytest.mark.parametrize("case", ["gen", "snap", "list", "proof", "clock", "expired", "changed",
                                  "moved", "missing", "withdrawn", "price", "off", "unlinked", "locked", "sides"])
def test_unconfirmed_alternates_take_no_shortcut(monkeypatch, case):
    snap, view, key = _publish(monkeypatch, "nba")
    assert ws.current_line("nba", *key)
    def change_group():
        group = json.loads(view["ladders"][key[1]])
        if case == "locked":
            group[4]["lock_utc"] = wl._iso(NOW)
        else:
            next(row for row in group[-1] if row[0] == key[1])[4] = 1
        view["ladders"][key[1]] = view["ladder_cards"][key] = wl._dump(group)

    {
        "gen": lambda: snap.update(gen=4),
        "snap": lambda: snap.update(at=NOW - ws.BOARD_TTL),
        "list": lambda: view.update(at=NOW - wl.READ_TTL),
        "proof": lambda: view.update(proof_until=NOW),
        "clock": lambda: view["stats"][PP].update(read_at=NOW - wl.FRESH),
        "expired": lambda: view.update(stop=NOW),
        "changed": lambda: view["stats"][PP].update(read_at=NOW),
        "moved": lambda: view["moved"].update({key: "another"}),
        "missing": lambda: view["missing"].update({key: NOW}),
        "withdrawn": lambda: view["omit"].add(key),
        "price": lambda: snap.update(price_due=NOW),
        "off": lambda: monkeypatch.setenv("SCOUT_PP_LADDERS", "0"),
        "unlinked": lambda: view["ladders"].pop(key[1]),
        "locked": change_group,
        "sides": change_group,
    }[case]()
    assert ws.current_line("nba", *key) is None


def test_alternate_pulled_during_grade_discards_the_response(monkeypatch):
    snap, view, key = _publish(monkeypatch, "nba")
    assert ws.current_line("nba", *key)
    def withdraw(*args):
        wl.LIVE["nba"] = dict(view, ladders={}, ladder_cards={})
        return args[-1]
    monkeypatch.setattr(grade_every, "card_body", withdraw)
    monkeypatch.setattr(ws, "snapshot", lambda *a: snap)
    monkeypatch.setattr(wl, "view", lambda *a: wl.LIVE["nba"])
    assert api._line_answer(None, "nba", *key) is None


@pytest.mark.parametrize("case", ["same", "crossed", "newer", "withdrawn", "failed"])
def test_expiry_and_ordinary_refresh_share_only_still_valid_work(monkeypatch, case):
    snap = _board("nfl")
    previous = wl.build("nfl", snap, slate("nfl", False), NOW)
    previous["stop"] = NOW + 1
    monkeypatch.setattr(wl, "LIVE", {"nfl": previous})
    raw = gzip.compress(wl._dump(slate("nfl", False)))
    replacement = gzip.compress(wl._dump({"books": []} if case == "withdrawn" else slate("nfl", True)))
    monkeypatch.setattr(wl, "_SOURCES", {"nfl": ("new", raw)})
    start, joined, release = threading.Event(), threading.Event(), threading.Event()
    old = wl.build
    attempts, keys = [], []

    class Flight(Future):
        def result(self, *args, **kwargs):
            joined.set()
            return super().result(*args, **kwargs)

    class Server:
        def shared(self, key, make, ttl):
            if key[-1] == "source":
                return 200, wl._SOURCES["nfl"][1]
            keys.append(key)
            return make()

    def build(*args):
        attempts.append(args[-1])
        if args[-1] != NOW:
            return old(*args)
        start.set()
        assert release.wait(5)
        if case == "failed":
            raise ValueError("invalid inventory")
        answer = old(*args)
        if case == "crossed":
            answer.update(stop=NOW + 1, hold=NOW + 1)
        return answer

    monkeypatch.setattr(wl, "Future", Flight)
    monkeypatch.setattr(wl, "build", build)
    srv = Server()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(wl.view, srv, "nfl", snap)
        try:
            assert start.wait(5)
            monkeypatch.setattr(wl.time, "time", lambda: NOW + 1)
            if case in ("newer", "withdrawn"):
                wl._SOURCES["nfl"] = "replacement", replacement
            second = pool.submit(wl.view, srv, "nfl", snap)
            if case == "withdrawn":
                assert second.result(timeout=5) is None
            elif case == "newer":
                assert second.result(timeout=5)["tag"] == "replacement"
            else:
                assert joined.wait(5)
        finally:
            release.set()
        a, b = first.result(), second.result()
    assert len(keys) == 2 and keys[0] != keys[1]
    assert not wl._MERGES
    if case == "failed":
        assert a is b is None and attempts == [NOW]
    elif case == "withdrawn":
        assert a is b is wl.LIVE["nfl"] is None and attempts == [NOW, NOW + 1]
    elif case == "crossed":
        assert attempts == [NOW, NOW + 1] and b["at"] == NOW + 1
        assert b is wl.LIVE["nfl"] and b["stop"] > NOW + 1
    elif case == "newer":
        assert attempts == [NOW, NOW + 1] and b["at"] == NOW + 1
        assert a is b is wl.LIVE["nfl"] and b["tag"] == "replacement"
    else:
        assert attempts == [NOW]
        assert a is b is wl.LIVE["nfl"] and a is not previous
        assert a["at"] == NOW and a["stop"] > NOW + 1
