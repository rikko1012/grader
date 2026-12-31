"""last-1231 over the real handler: every sport's card has one kept answer, not only the NBA and NFL ones."""
import json
import threading
import time

import pytest

import card_ready as cr
import server
import workspace_listings as listings
import workspace_sports as sports
from tests.test_cards_ready_1222 import cards, env, every_prop_graded, raw, still  # noqa: F401


def _app_list(env, monkeypatch, sport):  # noqa: F811
    """The sports service also has the apps' own lists, as on the site: the board's lines and one more of every player."""
    assert cards(env, sport)
    now, rows = time.time(), {}
    for (book, _), x in sports._SNAP[sport]["index"].items():
        if book in listings.APPS and x["line_type"] == "standard":
            teams = json.loads(x["rec"])["event"]["teams"]
            base = [listings._ts(x["start"]), x["e"], x["pkey"], x["name"], x["team"], next((t for t in teams if t != x["team"]), ""), "G", x["st"],
                    "Points"]
            mine = rows.setdefault(book, {})
            mine[x["r"]] = [x["rid"], *base, x["scope"], x["l"], True, True, 0]
            mine[x["pkey"]] = ["half-" + x["pkey"], *base, "first_half", 4.5, True, True, 0]
    src = {"books": [dict(v=1, league=sport, at=now - 5, rows=list(r.values()), book=b) for b, r in rows.items()]}
    real = sports.call
    monkeypatch.setattr(sports, "call", lambda srv, path, params=None, **k: (src, "v1") if (params or {}).get("part") == "inventory"
                        else real(srv, path, params, **k))
    ids = listings._base_id                          # the fixture's own offer ids carry no app prefix
    monkeypatch.setattr(listings, "_base_id", lambda app, key: key if key.startswith("s-") else ids(app, key))
    monkeypatch.setattr(listings, "_SOURCES", {})
    server._RESULTS.clear()


@pytest.mark.parametrize("sport", ["cs2", "lol", "nba", "nfl"])
def test_a_card_answers_while_its_board_is_graded_again(env, monkeypatch, sport):  # noqa: F811
    grades = every_prop_graded(monkeypatch)
    if sport in ("nba", "nfl"):
        monkeypatch.setattr(listings, "LIVE", {})
        _app_list(env, monkeypatch, sport)
        monkeypatch.setattr(grades, "current_player_card", lambda *a: None)      # a card the one-player pass cannot answer
    if sport == "nfl":
        monkeypatch.setattr(cr, "_whole_line", lambda *a: True)                  # no NFL player of this fixture has a saved file
    for key in cards(env, sport):
        path = "line?sport={}&book={}&id={}".format(*key)
        status, first, _ = raw(env, path)
        assert status == 200
        if cr._LAST.get(key) is not None:
            break                                    # (a player without a saved file is never kept)
    assert cr._LAST.get(key) is not None, cr._NOT_KEPT
    make, hold, started = grades._make, threading.Event(), threading.Event()

    def blocked(*a, **k):
        started.set()
        assert hold.wait(60)
        return make(*a, **k)
    monkeypatch.setattr(grades, "_make", blocked)
    grades._OUT[sport, None]["funding"] = {"donor_until": 1.}
    assert grades.regrading(sport)
    out = []
    member = threading.Thread(target=lambda: out.append(raw(env, path)), daemon=True)
    try:
        member.start()
        member.join(20)
        assert started.is_set() and not hold.is_set()
        assert out and out[0][:2] == (200, first) and cr.STATS["last_served"] == 1
        assert raw(env, path, user=None)[0] != 200                   # a visitor never gets it
        research = raw(env, "player-research" + path[4:])
        assert research[0] == 200 and cr.STATS["last_served"] == 2 and not hold.is_set()
    finally:
        hold.set()
        member.join(30)
        for _ in range(600):
            if not cr._FLIGHTS:
                break
            threading.Event().wait(.05)
    assert not grades.regrading(sport)
    assert raw(env, path)[0] == 200 and cr.STATS["last_served"] == 2
