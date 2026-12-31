"""last-1231: the special and alternate lines printed on a kept card, an answer made without its history, and a fault behind a kept card."""
import json
import threading
import time

import pytest

import card_ready as cr
import grade_every as grades
import server
import workspace_api as api
import workspace_dota as dota
import workspace_expansion as expansion
import workspace_listings as listings
import workspace_newsports as newsports
from offer_contracts import new_sports_prices
from tests import test_new_sports_prices_1226_web as nhl
from tests.test_card_last_1231 import Slate
from tests.test_cards_ready_1222 import cards, env, every_prop_graded, raw, still  # noqa: F401
from tests.test_esports_alternates_1226 import offers
from tests.test_expansion_ladder_1226 import data as soccer  # noqa: F401
from tests.test_workspace_dota_ud import build, isolated, pp_ok, ud_loaded  # noqa: F401
from tests.test_workspace_newsports_1211 import board, ns  # noqa: F401

GOBLIN, DEMON = ["i-v-gob", "g1", "goblin", 9.5, 1], ["i-v-dem", "d1", "demon", 30.5, 1]


@pytest.fixture
def slate(monkeypatch):
    s = Slate(monkeypatch, "nba", "prizepicks")
    _put(s, [GOBLIN, DEMON])
    cr._LAST.clear()
    s.first = s.read()[1]
    assert _lines(s.first) == [9.5, 30.5] and cr._LAST.get(s.key) is not None, cr._NOT_KEPT
    yield s
    s.settle()
    cr.reset()


def _lines(body):
    return [c["line"] for c in json.loads(body).get("price_ladder", [])]


def _put(s, choices, main=None, ends=100, **view):
    """The app's newest list of this line's goblins and demons."""
    p, rec = s.p, json.loads(s.first)["record"]
    ident = [""] * 11
    ident[7], ident[9] = rec["market"]["stat"], rec["market"]["period"]
    group = [p.lg, p.now - 5, p.now + ends, ident, rec["event"], rec["player"], None, None, None,
             main or [p.key[1], rec["offer"]["line"], True, True], choices]
    listings.LIVE[p.lg] = dict(listings.LIVE[p.lg], ladders={p.key[1]: json.dumps(group).encode()} if choices else {}, **view)


@pytest.mark.parametrize("how", ["withdrawn", "one_withdrawn", "another", "side", "new_list", "primary"])
def test_a_choice_the_app_took_down_or_changed_is_never_sent_again(slate, how):
    s = slate
    if how == "new_list":
        _put(s, [], at=listings.LIVE[s.p.lg]["at"] + 1)
    elif how == "primary":
        _put(s, [GOBLIN, DEMON], [s.p.key[1], json.loads(s.first)["record"]["offer"]["line"], True, False])
    else:
        _put(s, {"withdrawn": [], "one_withdrawn": [DEMON], "another": [["i-v-new", "g2", "goblin", 11.5, 1]],
                 "side": [[*GOBLIN[:4], 3], DEMON]}[how])
    s.renew()
    assert s.waits() and cr.STATS["last_served"] == 0            # the reader waits for the ordinary read, as before the change
    s.settle()
    assert _lines(s.read()[1]) == {"withdrawn": [], "new_list": [], "one_withdrawn": [30.5], "another": [11.5]}.get(how, [9.5, 30.5])


def test_the_same_choices_on_a_newer_list_still_answer_at_once(slate):
    s = slate
    _put(s, [GOBLIN, DEMON], ends=160, at=listings.LIVE[s.p.lg]["at"] + 1)       # only their clocks moved
    s.renew()
    assert s.read() == (200, s.first) and cr.STATS["last_served"] == 1 and not s.hold.is_set()


def test_the_card_ends_with_the_first_of_its_choices(slate):
    s = slate
    _put(s, [GOBLIN], ends=30)
    cr._LAST.clear()
    s.read()
    assert cr._LAST.get(s.key)["until"] == s.p.now + 30


def test_a_newer_answer_takes_the_place_of_a_young_kept_card(slate):
    s, real = slate, grades.card_body
    e = cr._LAST.get(s.key)
    s.read()
    assert cr._LAST.get(s.key) is e                              # the same bytes again: nothing is made
    s.mp.setattr(grades, "card_body", lambda *a: real(*a).replace(b'"record":', b'"fresh":1,"record":', 1))
    e["at"] += 5
    s.read()
    assert cr._LAST.get(s.key) is e                              # a read that began before the kept one is not a newer one
    e["at"] -= 5
    assert b'"fresh":1' in s.read()[1]
    s.renew()
    assert b'"fresh":1' in s.read()[1] and cr.STATS["last_served"] == 1


def test_a_fault_behind_a_kept_card_is_counted_and_named(slate, capsys):
    s = slate
    s.renew()

    def broken(*a, **k):
        raise KeyError(s.p.key[1])
    s.mp.setattr(api, "_line_answer", broken)
    for n in range(1, 6):
        assert s.read() == (200, s.first)
        s.settle()
        assert cr.STATS["last_failed"] == cr.stats()["last_failed"] == n
    s.mp.setattr(api, "_line_answer", lambda *a, **k: (503, b"{}"))
    assert s.read() == (200, s.first)
    s.settle()
    said = capsys.readouterr().out.splitlines()
    assert [x.split("failed: ")[1] for x in said if x.startswith("[card-last] nba ")] == ["KeyError", "status 503"]     # each once a minute
    assert s.p.key[1] not in "".join(said) and cr.STATS["last_failed"] == 6


# ------------------------------------------------------------------------------------------------ the other sports' own sources
def _same(key, doc, n=1):
    head = json.dumps({"record": doc["record"]}).encode()
    now = lambda: cr._choices(*key, head, time.time())
    assert len(doc["price_ladder"]) == n and now() == cr._printed(json.loads(json.dumps(doc)))
    return now, now()


def test_dota_choices_come_from_the_board_in_memory(isolated, monkeypatch):  # noqa: F811
    pp_ok(monkeypatch)
    ud_loaded(offers("DOTA"))
    _, body = build()
    rid, = (r["offer"]["offer_id"] for r in body["records"] if r["offer"]["platform"] == "underdog")
    now, was = _same(("dota", "underdog", rid), dota.line_doc(None, "dota", "underdog", rid)[1])
    price, = dota._SNAP["ud_ladders"].values()
    price[0]["over_multiplier"] = .5
    assert now() != was
    dota._SNAP["ud_ladders"] = {}
    assert now()[:2] == ([], [None] * 4)


def test_soccer_choices_come_from_the_board_in_memory(soccer):  # noqa: F811
    snap, page = soccer[2]()
    rid = page["records"][0]["offer"]["offer_id"]
    doc = expansion.line_doc(None, "soccer", "prizepicks", rid, snap)[1]
    now, was = _same(("soccer", "prizepicks", rid), doc)
    assert was[1][0] == rid
    x = snap["index"]["prizepicks", rid]
    x["primary"] = [rid, 99.5, True, True]
    assert now() != was
    x["ladder"] = []
    assert now()[:2] == ([], [None] * 4)


def test_new_sports_choices_and_ends_come_from_the_board_in_memory(ns, monkeypatch):  # noqa: F811
    _, rid, _, at = nhl.fixture(monkeypatch)
    assert board(ns, "nhl")[0] == 200
    key, doc = ("nhl", nhl.PP, rid), nhl.get(ns, rid)[1]
    now, was = _same(key, doc, 2)
    x = newsports._SNAP["nhl"]["index"][key[1:]]
    assert cr._ends("nhl", key, doc, [], time.time()) <= at + 200
    row = x["row"]
    x["row"] = dict(row, period_until=at + 20)                   # a borrowed history that ends first ends the card
    assert cr._ends("nhl", key, doc, [], time.time()) == at + 20
    x["row"], choices = row, [["goblin", 1.5, 3]]
    x["price_data"] = [new_sports_prices.seal(row["offer"], choices), choices]
    assert now() != was


def _renewal(monkeypatch, sport):
    """The next grading of this sport does not come back until the returned event is set."""
    make, hold = grades._make, threading.Event()
    monkeypatch.setattr(grades, "_make", lambda *a, **k: (hold.wait(30), make(*a, **k))[1])
    grades._OUT[sport, None]["funding"] = {"donor_until": 1.}
    assert grades.regrading(sport)
    return hold


def _over(hold):
    hold.set()
    for _ in range(600):
        if not cr._FLIGHTS:
            return
        time.sleep(.05)


@pytest.mark.parametrize("sport", ["cs2", "lol"])
def test_an_underdog_multiplier_that_moved_is_never_sent_again(env, monkeypatch, sport):  # noqa: F811
    import underdog
    import workspace_lol
    every_prop_graded(monkeypatch)
    price = dict(platform="underdog", line_type="alternate", line=9.5, over=True, under=False, over_multiplier=1.25,
                 seen_at="2020-01-01T00:00:00+00:00", expires_at="2099-01-01T00:00:00+00:00")
    monkeypatch.setattr(underdog, "price_ladder", lambda x, now=None: [dict(price)])
    key = next(k for k in cards(env, sport, 30) if k[1] == "underdog")
    if sport == "lol":
        workspace_lol._SNAP["index"][key[1:]]["prices"] = [price]
    server._RESULTS.clear()
    path = "line?sport={}&book={}&id={}".format(*key)
    shown = lambda: json.loads(raw(env, path)[1])["price_ladder"][0]["over_multiplier"]
    assert shown() == 1.25 and cr._LAST.get(key) is not None, cr._NOT_KEPT
    hold = _renewal(monkeypatch, sport)
    try:
        assert shown() == 1.25 and cr.STATS["last_served"] == 1
        price["over_multiplier"] = 1.05
        assert cr._last(key) is None
    finally:
        _over(hold)


def test_a_card_without_its_history_is_never_the_kept_one(env, monkeypatch):  # noqa: F811
    every_prop_graded(monkeypatch)
    build = api._line_body

    def marked(*a):
        st, doc = build(*a)
        return st, dict(doc, short=bool(api._LINE_TL.hist_busy))
    monkeypatch.setattr(api, "_line_body", marked)
    key = cards(env, "cs2", 30)[0]
    path = "line?sport={}&book={}&id={}".format(*key)
    short = lambda: json.loads(raw(env, path)[1])["short"]
    kept = lambda: cr._LAST.get(key) and json.loads(cr._LAST.get(key)["piece"].raw())["short"]
    taken = type("Taken", (), {"_value": 0, "acquire": lambda *a, **k: False, "release": lambda s: None})()
    free = api._HIST_SLOTS
    server._RESULTS.clear()
    monkeypatch.setattr(api, "_HIST_SLOTS", taken)
    assert short() and kept() is None
    assert short() and kept() is None and cr._NOT_KEPT["history"]          # another reader gets the shared copy, which says nothing itself
    assert cr.prepare(server, key) == "later" or kept() is None
    monkeypatch.setattr(api, "_HIST_SLOTS", free)
    server._RESULTS.clear()
    cr._LINE_CUT[key] -= api.LINE_BUSY_TTL + 1                             # that copy is over
    assert not short() and kept() is False
    monkeypatch.setattr(api, "_HIST_SLOTS", taken)
    server._RESULTS.clear()
    assert short() and short() and kept() is False                         # and it never takes the place of a whole card
    monkeypatch.setenv("SCOUT_CARD_LAST_1231", "0")
    cr._LINE_CUT.clear()
    server._RESULTS.clear()
    assert short() and not cr._LINE_CUT
