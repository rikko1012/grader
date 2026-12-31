"""last-1231: the other apps' lines and the sportsbook prices printed on a kept card, a card made without its saved forecast, and an older
read that ends after a newer one."""
import copy
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

import card_ready as cr
import dota_estimates
import dota_history
import grade_every as grades
import server
import workspace_api as api
import workspace_dota as dota
import workspace_expansion as expansion
import workspace_newsports as newsports
import workspace_sports as ws
from tests import test_new_sports_prices_1226_web as nhl
from tests.test_card_last_1231 import Slate
from tests.test_card_last_choices_1231 import _over, _renewal
from tests.test_cards_ready_1222 import cards, env, every_prop_graded, raw, still  # noqa: F401
from tests.test_expansion_ladder_1226 import data as soccer  # noqa: F401
from tests.test_workspace_dota_ud import build, feed, isolated, one_line, pp_ok, ud_loaded  # noqa: F401
from tests.test_workspace_newsports_1211 import board, ns  # noqa: F401

BUSY = type("Taken", (), {"_value": 0, "acquire": lambda *a, **k: False, "release": lambda s: None})


class Board:
    """One card read through the board in memory, and a renewal whose own read does not come back before the test ends."""

    def __init__(self, monkeypatch, key, module):
        self.key, self.hold, self.mp = key, threading.Event(), monkeypatch
        self.read = lambda: (200, json.dumps(module.line_doc(None, *key)[1], default=str).encode())
        monkeypatch.setattr(cr, "_renewing", lambda *a: False)

    def slow(self):
        assert self.hold.wait(20)
        return self.read()

    def ask(self):
        """(the answer while the renewal is held up, or None: this reader waits; the answer this reader ends with)"""
        self.mp.setattr(cr, "_renewing", lambda *a: True)
        out = []
        t = threading.Thread(target=lambda: out.append(cr.line(None, self.key, self.slow)), daemon=True)
        t.start()
        t.join(cr.LAST_WAIT_S + .8)
        early = out[0] if out else None
        self.hold.set()
        t.join(10)
        _over(self.hold)
        return early, out[0]


def _books(got):
    return sorted((b["platform"], b["line"]) for b in json.loads(got[1])["books"])


@pytest.fixture
def clean():
    cr.reset()
    yield
    _over(threading.Event())
    cr.reset()


@pytest.fixture
def two_apps(isolated, monkeypatch, clean):  # noqa: F811
    """Dota: the Underdog card, and PrizePicks' line of the same prop."""
    pp_ok(monkeypatch)
    start = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    doc = feed()
    doc["data"][0]["attributes"].update(start_time=start, description="Opponent")
    monkeypatch.setattr(dota_history, "board", lambda max_age=0: (copy.deepcopy(doc), datetime.now(timezone.utc).isoformat()))
    ud_loaded(one_line(name="Player", start=start))

    def card():
        _, body = build()
        rid = next(r["offer"]["offer_id"] for r in body["records"] if r["offer"]["platform"] == "underdog")
        return Board(monkeypatch, ("dota", "underdog", rid), dota)
    return doc, card


@pytest.mark.parametrize("how", ["same", "moved", "withdrawn", "new"])
def test_the_other_apps_line_on_a_dota_card(two_apps, how):
    doc, card = two_apps
    lines = doc["data"]
    if how == "new":
        doc["data"] = []
    b = card()
    first = b.read()
    assert cr.line(None, b.key, b.read) == first and cr._LAST.get(b.key) is not None, cr._NOT_KEPT
    assert _books(first) == ([] if how == "new" else [("prizepicks", 15.5)]) + [("underdog", 15.5)]
    if how == "moved":
        lines[0]["attributes"]["line_score"] += 2
    doc["data"] = [] if how == "withdrawn" else lines
    assert b.key == card().key                                   # the next Dota board; Underdog's own row is the same
    early, end = b.ask()
    if how == "same":
        assert early is not None and _books(early) == _books(first) and cr.STATS["last_served"] == 1
    else:
        assert early is None and cr.STATS["last_served"] == 0     # this reader waits for the ordinary read, as before the change
        assert _books(end) == {"moved": [("prizepicks", 17.5)], "withdrawn": [], "new": [("prizepicks", 15.5)]}[how] + [("underdog", 15.5)]


def test_a_dota_card_built_before_the_other_line_moved_is_not_kept(two_apps):
    """Its shared answer can be from the board before: the board now is the proof for every line on it."""
    doc, card = two_apps
    b = card()
    old = b.read()
    doc["data"][0]["attributes"]["line_score"] += 2
    card()
    assert cr.line(None, b.key, lambda: old) == old
    assert cr._LAST.get(b.key) is None and cr._NOT_KEPT == {"books": 1}


def test_a_dota_estimate_withdrawn_between_two_boards_is_not_sent(two_apps, monkeypatch):
    _, card = two_apps
    b = card()
    rec = dota._SNAP["index"][b.key[1:]]
    dota._SNAP["estimates"] = {b.key[1:]: {"projection": 14.0, "identity": {}}}
    stands = [True]
    monkeypatch.setattr(dota_estimates, "show_enabled", lambda: True)
    monkeypatch.setattr(dota_estimates, "bound_current", lambda *a: stands[0])
    monkeypatch.setattr(dota, "_alias_bound", lambda *a: True)
    monkeypatch.setattr(dota, "_history_conflict", lambda *a: False)
    cr.line(None, b.key, b.read)
    assert not rec.get("stale") and "dota" in json.loads(cr._LAST.get(b.key)["piece"].raw()), cr._NOT_KEPT
    assert cr._last(b.key) is not None
    stands[0] = False
    assert "dota" not in json.loads(b.read()[1]) and cr._last(b.key) is None


def test_a_dota_companion_whose_proof_ended_is_not_sent(two_apps, monkeypatch):
    """Team tag here, full name there: only the DLTV receipts tie the two lines, and those can end between two boards."""
    _, card = two_apps
    b = card()
    proven = [True]
    monkeypatch.setattr(dota, "same_prop", lambda *a: False)
    monkeypatch.setattr(dota, "_same_dltv_market", lambda *a: proven[0])
    first = cr.line(None, b.key, b.read)
    assert _books(first) == [("prizepicks", 15.5), ("underdog", 15.5)] and cr._last(b.key) is not None, cr._NOT_KEPT
    proven[0] = False
    assert _books(b.read()) == [("underdog", 15.5)] and cr._last(b.key) is None


def test_a_card_from_the_apps_own_list_is_kept_without_a_board(monkeypatch):
    """An NBA / NFL list can be there before the first board: its rows have no sportsbook prices to compare."""
    s = Slate(monkeypatch, "nba", "prizepicks")
    try:
        head = json.dumps({"record": json.loads(s.first)["record"]}).encode()
        ws._SNAP["nba"] = None
        assert cr._choices("nba", "prizepicks", "i-made-up", head, time.time())[2] == [[], []]
    finally:
        ws._SNAP["nba"] = s.p.snap
        s.settle()
        cr.reset()


@pytest.mark.parametrize("sport", ["dota", "soccer", "nhl"])
def test_a_graded_card_is_kept(sport, request, monkeypatch, clean):
    """The grade put on after the board never hides that the lines on the card are the board's own."""
    every_prop_graded(monkeypatch)
    if sport == "dota":
        key = request.getfixturevalue("two_apps")[1]().key
        read = lambda: dota.line_doc(None, *key)
    elif sport == "soccer":
        snap = request.getfixturevalue("soccer")[2]()[0]
        key = "soccer", *list(snap["index"])[0]
        read = lambda: expansion.line_doc(None, *key, snap)
    else:
        srv = request.getfixturevalue("ns")
        key = "nhl", nhl.PP, nhl.fixture(monkeypatch)[1]
        assert board(srv, "nhl")[0] == 200
        read = lambda: newsports.line_doc(None, *key)
    cr._keep(None, key, grades.card_body(*key, json.dumps(read()[1], default=str).encode()), cr.signature(*key), time.time())
    assert cr._LAST.get(key) is not None, cr._NOT_KEPT


@pytest.mark.parametrize("held_back", [True, False], ids=["pending", "board"])
@pytest.mark.parametrize("how", ["same", "moved", "withdrawn", "new"])
def test_the_other_apps_line_on_a_soccer_card(soccer, monkeypatch, clean, held_back, how):  # noqa: F811
    doc, now, make = soccer
    snap = make()[0]
    key, = snap["index"]
    x = snap["index"][key]
    prop = x["rec"]["event"]["id"], x["rec"]["player"]["key"], x["rec"]["market"]["stat"], x["rec"]["market"]["period"]
    other = copy.deepcopy(x)
    other["offer"].update(platform="underdog", variant="balanced")
    other["rec"]["offer"].update(platform="underdog", offer_id="e-other", line=3.5)
    ou = "underdog", "e-other"

    def publish(n, line):
        y = copy.deepcopy(other)
        y["rec"]["offer"]["line"] = line
        index = {**({} if held_back else {key: x}), **({ou: y} if line else {})}
        expansion._SNAP["soccer"] = dict(snap, at=now + n, index=index, props={prop: list(index)}, pending_cards={key: x} if held_back else {})
    publish(0, None if how == "new" else 3.5)
    b = Board(monkeypatch, ("soccer", *key), expansion)
    mine = [] if held_back else [("prizepicks", 2.5)]            # a row held back is not in its own list
    first = cr.line(None, b.key, b.read)
    assert cr._LAST.get(b.key) is not None, cr._NOT_KEPT
    assert _books(first) == mine + ([] if how == "new" else [("underdog", 3.5)])
    line = {"moved": 4.5, "withdrawn": None}.get(how, 3.5)
    publish(1, line)
    early, end = b.ask()
    assert _books(end) == mine + ([("underdog", line)] if line else [])
    assert (early is not None) == (how == "same") and cr.STATS["last_served"] == (how == "same")


def test_a_soccer_card_ends_with_the_first_history_clock_of_its_rows(soccer, clean):  # noqa: F811
    doc, now, make = soccer
    snap = make()[0]
    key, = snap["index"]
    x = snap["index"].pop(key)
    snap.update(pending_cards={key: x}, props={})
    doc = expansion.line_doc(None, "soccer", *key, snap)[1]
    assert cr._ends("soccer", ("soccer", *key), doc, [], now) == now + 100      # its lock
    x["retry_log"] = (now + 30, None, [])
    assert cr._ends("soccer", ("soccer", *key), doc, [], now) == now + 30


# ------------------------------------------------------------------------------------------------ sportsbooks and exchanges
def _price(line, over, under, seen="2026-12-31T00:00:00Z"):
    return {"platform": "examplebook", "platform_label": "Example Book", "line": line, "kind": "devig", "chance": .5, "over": over, "under": under,
            "variant": None, "seen_at": seen, "in_consensus": False}


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("how", ["same", "repriced", "withdrawn", "moved", "new"])
def test_a_sportsbook_price_on_a_kept_card(monkeypatch, sport, how):
    s = Slate(monkeypatch, sport, "underdog")
    p = s.p
    try:
        line = p.x["l"]
        shown = lambda got: [(b["line"], b["over"]) for b in json.loads(got[1])["market_books"]["other"]]

        def publish(n, *books):
            x = dict(p.x, books=([], list(books)))
            ws._SNAP[p.lg] = dict(p.snap, gen=p.snap["gen"] + n, index={**p.snap["index"], p.key: x})
            p.srv.__init__()                                     # the fake server's own 15 s copy is over
        publish(1, *([] if how == "new" else [_price(line + 1, 1.91, 1.91)]))
        cr._LAST.clear()
        first = s.read()
        assert cr._LAST.get(s.key) is not None, cr._NOT_KEPT
        after = {"same": [_price(line + 1, 1.91, 1.91, "2026-12-31T00:01:00Z")], "repriced": [_price(line + 1, 1.5, 2.6)], "withdrawn": [],
                 "moved": [_price(line + 2, 1.91, 1.91)], "new": [_price(line + 1, 1.91, 1.91)]}[how]
        publish(2, *after)
        s.renew()
        if how == "same":                                        # only its read clock moved
            assert s.read() == first and cr.STATS["last_served"] == 1 and not s.hold.is_set()
        else:
            assert s.waits() and cr.STATS["last_served"] == 0
            s.settle()
        assert shown(s.read()) == [(b["line"], b["over"]) for b in after]
    finally:
        s.settle()
        cr.reset()


def test_a_card_with_the_book_prices_of_an_earlier_board_is_not_kept(monkeypatch):
    s = Slate(monkeypatch, "nba", "underdog")
    try:
        p = s.p
        x = dict(p.x, books=([_price(p.x["l"], 1.8, 2.0)], []))
        ws._SNAP[p.lg] = dict(p.snap, gen=p.snap["gen"] + 1, index={**p.snap["index"], p.key: x})
        cr._LAST.clear()
        cr._NOT_KEPT.clear()
        cr._keep(p.srv, s.key, s.first, cr.signature(*s.key), p.now, json.loads(s.first), cr.Piece(s.first))
        assert cr._LAST.get(s.key) is None and cr._NOT_KEPT == {"choices": 1}
    finally:
        s.settle()
        cr.reset()


# ------------------------------------------------------------------------------------------------ an older read, a missing forecast
def test_an_older_renewal_never_replaces_a_newer_card(monkeypatch):
    s = Slate(monkeypatch, "nba", "underdog")
    try:
        s.renew()
        gate = threading.Event()
        old, new = (s.first.replace(b'"record":', b'"made":"%s","record":' % w, 1) for w in (b"old", b"new"))

        def slow():
            assert gate.wait(10)
            return 200, old
        assert cr.line(s.p.srv, s.key, slow) == (200, s.first)    # the renewal is under way
        grades._OUT[s.p.lg, None]["funding"] = {}                 # the league's grades are ready again
        later = time.time() + 1
        monkeypatch.setattr(time, "time", lambda: later)
        cr._read_and_keep(s.p.srv, s.key, lambda: (200, new))
        made = lambda: json.loads(cr._LAST.get(s.key)["piece"].raw()).get("made")
        assert made() == "new"
        gate.set()
        s.settle()
        assert made() == "new" and cr._NOT_KEPT["older"] == 1
    finally:
        s.settle()
        cr.reset()


@pytest.mark.parametrize("what", ["forecast", "inputs"])
def test_a_card_without_its_saved_forecast_is_never_the_kept_one(env, monkeypatch, what):  # noqa: F811
    """Every place for reading the saved forecast is taken: the card has no forecast block, or not the inputs saved with it."""
    every_prop_graded(monkeypatch)
    free = api._FC_SLOTS

    def fresh():
        server._RESULTS.clear()
        cr._LINE_CUT.clear()
    for key in cards(env, "cs2", 30):
        path = "line?sport={}&book={}&id={}".format(*key)
        fresh()
        cr._LAST.clear()
        if json.loads(raw(env, path)[1])["forecast"]:
            break
    else:
        raise AssertionError("no card with a saved forecast in this fixture")
    whole = cr._LAST.get(key)
    assert whole is not None, cr._NOT_KEPT

    def taken():
        fresh()
        if what == "forecast":
            monkeypatch.setattr(api, "_FC_SLOTS", BUSY())
        else:
            monkeypatch.setattr(api, "_saved_read", lambda *a: None)
    read = lambda: json.loads(raw(env, path)[1])
    real = api._saved_read
    cr._LAST.clear()
    taken()
    assert bool(read()["forecast"]) == (what == "inputs") and cr._LAST.get(key) is None
    assert read() and cr._LAST.get(key) is None and cr._NOT_KEPT["history"] >= 2       # nor its shared copy, which says nothing itself
    assert cr._LINE_CUT[key] > time.time() + api.LINE_TTL - 5                         # that copy lives LINE_TTL
    monkeypatch.setattr(api, "_FC_SLOTS", free)
    monkeypatch.setattr(api, "_saved_read", real)
    fresh()
    assert read()["forecast"] and cr._LAST.get(key) is not None, cr._NOT_KEPT
    kept = cr._LAST.get(key)["piece"].raw()
    taken()
    hold = _renewal(monkeypatch, "cs2")
    try:
        assert raw(env, path)[1] == kept and cr.STATS["last_served"] == 1            # a renewal sends the whole card
    finally:
        _over(hold)
    e = cr._LAST.get(key)
    assert e is None or json.loads(e["piece"].raw())["forecast"]
