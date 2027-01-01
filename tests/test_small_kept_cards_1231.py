"""small-1231: the copy of a newer sport's card, and the Lines block that travels with it, end with the first price they print. The board row
can stay as it was past that second; the copy is never sent then."""
import json
import time
from types import SimpleNamespace

import pytest

import card_books
import card_ready as cr
import server
import workspace_newsports as web
from tests import test_new_sports_prices_1226_web as nhl
from tests.test_workspace_all_sports import env  # noqa: F401
from tests.test_workspace_newsports_1211 import board, ns  # noqa: F401


@pytest.fixture
def hockey(ns, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cr, "_may_build", lambda srv, sport: True)
    doc, rid, _, at = nhl.fixture(monkeypatch)
    assert board(ns, "nhl")[0] == 200
    cr.reset()
    yield SimpleNamespace(key=("nhl", nhl.PP, rid), at=at, doc=doc)
    cr.reset()


def test_a_kept_card_ends_with_its_price(hockey):
    assert cr.prepare(server, hockey.key) in ("ok", "partly")
    e = cr._STORE.get(hockey.key)
    rec = json.loads(e["parts"]["cards"].raw())["record"]
    end = cr._epoch(rec["offer"]["expires_at"])
    assert end <= hockey.at + 200 and e["until"] <= end < cr._epoch(rec["event"]["start_utc"])
    e["life"] = 9000                                              # only the end of the price is asked about here
    real = cr.signature
    cr.signature = lambda *k, now=None: (e["sig"], e["full"], None)      # the row on the board says the same as before
    try:
        assert cr.ready(hockey.key, e["until"] - 1) is e
        assert cr.ready(hockey.key, e["until"]) is None and cr.ready(hockey.key, end + 5) is None
    finally:
        cr.signature = real


def test_the_first_price_on_the_card_counts(hockey):
    now, iso = time.time(), web.prices.iso
    doc = {"record": {"offer": {"expires_at": iso(now + 90)}}, "books": [{"expires_at": iso(now + 60)}, {"expires_at": iso(now - 5)}, {}],
           "price_ladder": [{"expires_at": iso(now + 30)}]}
    assert abs(cr._price_end("nhl", hockey.key, doc, now) - (now + 30)) <= 1
    doc["price_ladder"] = []
    assert abs(cr._price_end("nhl", hockey.key, doc, now) - (now + 60)) <= 1      # one that was over already is not the end of this card
    doc["books"] = [{"expires_at": "soon"}]
    assert cr._price_end("nhl", hockey.key, doc, now) == 0                        # a time that cannot be read: nothing is kept
    assert cr._price_end("cs2", ("cs2", "underdog", "1"), doc, now) is None and cr._price_end("nba", ("nba", "underdog", "1"), doc, now) is None


def test_a_price_that_is_over_is_not_kept(hockey, monkeypatch):
    monkeypatch.setattr(cr, "_price_end", lambda *a: time.time() - 1)
    assert cr.prepare(server, hockey.key) == "later" and cr._STORE.get(hockey.key) is None


@pytest.mark.parametrize("sport,book,ends", [("nhl", "underdog", True), ("valorant", "prizepicks", True), ("cfb", "sleeper", True), ("nba", "underdog", True),
                                             ("nba", "sleeper", False), ("cs2", "underdog", False)])
def test_the_lines_block_ends_with_its_first_price(monkeypatch, sport, book, ends):
    now = time.time()
    stop = web.prices.iso(now + 12)
    monkeypatch.setattr(cr, "_may_build", lambda srv, s: True)
    monkeypatch.setattr(card_books, "on", lambda: True)
    monkeypatch.setattr(card_books, "ready", lambda srv, s: ({}, now))
    monkeypatch.setattr(card_books, "card", lambda srv, s, prop: (200, {"lines": [{"book": book, "expires_at": stop}, {"book": "x", "expires_at": None}]}))
    e = {"prop": "p"}
    cr._books(None, sport, e)
    assert cr._part(e, "books", now + 5) is not None
    assert (cr._part(e, "books", cr._epoch(stop)) is None) is ends
