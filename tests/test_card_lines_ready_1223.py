"""ready-1223 (owner: "player cards load too slow, everything should be ready"): the first NBA card after a quiet minute waited 15.4 s for
every book's board. Now the kept lines are sent at once, the next copy is made behind them, and the card asks once more."""
import json
import threading
import time

import pytest

import card_books as cb
import workspace_ready as ready
from tests.test_card_books_1222 import ln
from tests.test_card_books_1222_browser import PHONE, browser, clean, env, l3_page, open3, setup  # noqa: F401


class Srv:
    """server.shared's rules this block uses: single flight, ttl, then the stale window."""
    def __init__(self):
        import server
        self.shared = server.shared


@pytest.fixture(autouse=True)
def kept(monkeypatch):
    import server
    monkeypatch.setattr(cb, "_IDX", {})
    monkeypatch.setattr(cb, "_MAKING", set())
    monkeypatch.setattr(server, "_RESULTS", type(server._RESULTS)())
    monkeypatch.delenv("SCOUT_CARD_LINES_READY", raising=False)


@pytest.fixture
def slow(monkeypatch):
    """Making the index takes until `go` is set; each finished one has the line 6.5."""
    go, made = threading.Event(), []

    def collect(srv, sport, recs, s, now):
        assert go.wait(20)
        made.append(sport)
        return {"p": [ln("fanduel", 6.5, end=time.time() + 900)]}
    monkeypatch.setattr(cb.wb, "records", lambda srv, sport: ([], {}))
    monkeypatch.setattr(cb, "collect", collect)
    return go, made


def old(age, line=5.5, end=900):
    return ({"p": [ln("fanduel", line, end=time.time() + end)]}, time.time() - age)


def until(what, limit=10):
    stop = time.time() + limit
    while not what():
        assert time.time() < stop
        time.sleep(0.01)


@pytest.mark.parametrize("age", [45, 280])
def test_the_kept_lines_come_at_once_and_the_next_copy_is_made_behind(slow, age):
    go, made = slow
    cb._IDX["nba"] = old(age)
    t = time.time()
    got = [cb.card(Srv(), "nba", "p") for _ in range(20)]
    assert time.time() - t < 1 and all(st == 200 and d["lines"][0]["line"] == 5.5 and d["again"] == cb.AGAIN_S for st, d in got)
    assert not made
    go.set()
    until(lambda: made and not cb._MAKING)
    st, d = cb.card(Srv(), "nba", "p")
    assert st == 200 and d["lines"][0]["line"] == 6.5 and "again" not in d and made == ["nba"]                # one pass for twenty readers


def test_a_kept_quote_past_its_own_expiry_is_never_sent(slow):
    cb._IDX["nba"] = old(200, end=-1)
    assert cb.card(Srv(), "nba", "p")[1]["lines"] == []
    slow[0].set()
    until(lambda: not cb._MAKING)


@pytest.mark.parametrize("age,env_", [(cb.READY_S + 5, "1"), (200, "0"), (None, "1")])
def test_nothing_kept_too_old_or_switched_off_waits_as_before(slow, monkeypatch, age, env_):
    monkeypatch.setenv("SCOUT_CARD_LINES_READY", env_)
    if age:
        cb._IDX["nba"] = old(age)
    slow[0].set()
    st, d = cb.card(Srv(), "nba", "p")
    assert st == 200 and d["lines"][0]["line"] == 6.5 and "again" not in d and slow[1] == ["nba"]


def test_a_failure_keeps_the_copy_and_the_next_ask_tries_again(monkeypatch):
    calls = []

    def fails(srv, sport):
        calls.append(sport)
        raise OSError("no board")
    monkeypatch.setattr(cb, "index", fails)
    cb._IDX["nba"] = old(100)
    for n in (1, 2):
        assert cb.card(None, "nba", "p")[1]["lines"][0]["line"] == 5.5
        until(lambda: len(calls) == n and not cb._MAKING)


def test_opening_a_board_prepares_its_cards_one_sport_at_a_time(monkeypatch):
    asked, busy, most = [], [], []

    def index(srv, sport):
        busy.append(sport)
        most.append(len(busy))
        time.sleep(0.05)
        asked.append(busy.pop())
        return {}
    monkeypatch.setattr(cb, "index", index)
    t = time.time()
    for sport in ("nba", "nfl", "nba"):
        ready._cards(None, sport)
    assert time.time() - t < 0.05 or not asked                                                   # the board's answer never waits
    until(lambda: not cb._MAKING)
    assert sorted(asked) == ["nba", "nfl"] and max(most) == 1
    cb._IDX["nba"] = old(cb.WARM_S - 5)
    ready._cards(None, "nba")
    assert not cb._MAKING and len(asked) == 2                                                    # still new enough: nothing is made
    cb._IDX["nba"] = old(cb.WARM_S + 5)
    ready._cards(None, "nba")
    until(lambda: len(asked) == 3 and not cb._MAKING)
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "0")
    cb._IDX.clear()
    assert not cb.prepare(None, "nba")


def test_the_card_on_screen_swaps_in_the_newest_lines_by_itself(browser, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, PHONE)
    asks = []

    def answer(route):
        asks.append(1)
        r = route.fetch()
        d = json.loads(r.body())
        assert r.status == 200 and d["lines"]
        for x in d["lines"]:
            if x["book"] == "fanduel":
                x["line"] = 77.5 if len(asks) == 1 else 88.5
                x.pop("id", None)                                                                # a line that is a row of the board says the row's own line
        d.pop("again", None)
        if len(asks) == 1:
            d["again"] = 1
        route.fulfill(status=200, headers={"content-type": "application/json"}, body=json.dumps(d))
    p.route("**/api/upgrade/card-lines**", answer)
    try:
        open3(p, "nba", "Karl Anders")
        box = p.locator("#hub-detail > .v3p-lines")
        box.locator(".bl-row", has_text="77.5").first.wait_for(timeout=15000)
        box.locator(".bl-row", has_text="88.5").first.wait_for(timeout=6000)
        p.wait_for_timeout(1500)
        assert len(asks) == 2                                                                    # once more, not a loop
        clean(p)
    finally:
        c.close()
