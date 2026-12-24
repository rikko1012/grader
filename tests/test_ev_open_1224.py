"""evopen-1224: opening the EV page. The last answer comes at once with the time it was built while ONE build behind it makes the next; the
minute read, generating and the recheck keep reading the current answer. A member who chose no entry opens on a size today's games can
fill, a chosen one is never changed. 700 members opening at once cost one build; the kept answers stay under 5 MB. Fixture data only."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import workspace_api as wa
import workspace_books as wb
import workspace_ev as we
from tests.test_pickem_ev import ALL, book, rec, reference_tables, snap  # noqa: F401 (fixture)

PP = {"app": "prizepicks", "open": "1"}


def reset():
    wb.reset()
    for d in (we._FAIR, we._LEGS, we._LAST, we._FIT, we._BUSY):
        d.clear()


def board(monkeypatch, games, good, per=3):
    """`games` NBA games with `per` PrizePicks lines each; in the first `good` games both books make the Over about 69%."""
    items = []
    for g in range(games):
        for i in range(per):
            r = rec(f"g{g}p{i}", 10.5 + i)
            r["event"] = dict(r["event"], id=f"e{g}", label=f"A{g} at B{g}")
            hot = g < good and i == 0
            items.append((r, [book("fanduel", 10.5 + i, *((1.40, 3.05) if hot else (1.91, 1.91)), 60),
                              book("betrivers", 10.5 + i, *((1.40, 3.05) if hot else (1.90, 1.92)), 90)]))
    s = snap(items)
    monkeypatch.setattr(wb, "records", lambda srv, sport: ([r for r, _ in items], s) if sport == "nba" else (None, None))
    # the slip pool: every listed leg may go in a slip
    monkeypatch.setattr(wa, "ev_supported", lambda srv, app, sports, doc, horizon=None:
                        [{"sport": r["sport"], "event": r["event"], "prop": r["key"]} for r in doc["rows"] if r["ev"] and r["ev"] > 0])


@pytest.fixture
def srv(monkeypatch, reference_tables):  # noqa: F811
    import server
    from tests.book_rules_fixture import like_the_app
    like_the_app(monkeypatch)
    reset()
    with server._RG:
        server._RESULTS.clear()
    monkeypatch.setattr("workspace_live_prices.suffix", lambda srv, now: ())
    yield server
    for t in threading.enumerate():
        if t.name == "ev-open":
            t.join(10)
    reset()


def ask(srv, **q):
    st, body = we.shared(srv, {**PP, **q}, ALL)
    assert st == 200
    return json.loads(body)


def older(srv, s):
    """Every kept answer is s seconds older: the shared window has run out, the last answer stands."""
    with we._LOCK:
        for k, v in list(we._LAST.items()):
            we._LAST[k] = (v[0] - s, v[1])
        for d in (we._LEGS, we._FAIR):
            d.clear()
    with srv._RG:
        srv._RESULTS.clear()


@pytest.mark.parametrize("games,good,n", [(8, 6, 6), (8, 5, 5), (8, 3, 3), (4, 0, 3), (3, 0, 3), (2, 0, 2), (3, 2, 2)])
def test_a_member_without_a_choice_opens_on_a_size_the_games_can_fill(monkeypatch, srv, games, good, n):
    board(monkeypatch, games, good)
    d = ask(srv)
    assert d["n"] == n and d["n"] <= games, (d["entry"], d["n"])
    if good >= 2:
        assert d["eligibility"]["all"]["supported"]["games"] >= d["n"]
    # a chosen entry is never changed, and a read that is not an opening keeps the entry it always had
    assert ask(srv, entry="flex", n="6")["n"] == 6
    assert ask(srv, open="")["n"] == we.default_entry("prizepicks")[1]


def test_opening_gets_the_last_answer_at_once_and_everything_else_the_current_one(monkeypatch, srv):
    board(monkeypatch, 8, 6)
    first = ask(srv)
    older(srv, 120)
    gate, builds, real = threading.Event(), [], we.build

    def slow(*a, **k):
        builds.append(1)
        assert gate.wait(20)
        return dict(real(*a, **k), as_of="2099-01-01T00:00:00+00:00")
    monkeypatch.setattr(we, "build", slow)
    t = time.time()
    again = ask(srv)
    assert time.time() - t < 1 and again["as_of"] == first["as_of"] and again["rows"] == first["rows"]
    for _ in range(5):
        ask(srv)
    got = {}
    minute = threading.Thread(target=lambda: got.update(ask(srv, open="", entry=first["entry"], n=str(first["n"]))))
    minute.start()
    time.sleep(.2)
    assert not got                                        # the minute read waits for the current answer, as before
    gate.set()
    minute.join(20)
    assert got["as_of"].startswith("2099") and len(builds) == 1, builds
    assert ask(srv)["as_of"].startswith("2099")


def test_the_last_answer_is_never_older_than_its_limit(monkeypatch, srv):
    board(monkeypatch, 8, 6)
    first = ask(srv)
    older(srv, we.LAST_S + 1)
    monkeypatch.setattr(we, "build", lambda *a, _b=we.build, **k: dict(_b(*a, **k), as_of="2099-01-01T00:00:00+00:00"))
    assert ask(srv)["as_of"] != first["as_of"]


def test_a_filtered_view_never_opens_on_a_kept_answer(monkeypatch, srv):
    board(monkeypatch, 8, 6)
    ask(srv, req="fanduel")
    ask(srv, min_books="3")
    assert not we._LAST


@pytest.mark.parametrize("cold", [True, False])
def test_700_members_opening_at_once_cost_one_build(monkeypatch, srv, cold):
    board(monkeypatch, 8, 6)
    if not cold:
        ask(srv)
        older(srv, 120)
    builds, real, lock = [], we.build, threading.Lock()

    def count(*a, **k):
        with lock:
            builds.append(1)
        time.sleep(.05)
        return real(*a, **k)
    monkeypatch.setattr(we, "build", count)
    with ThreadPoolExecutor(max_workers=700) as ex:
        out = list(ex.map(lambda i: we.shared(srv, dict(PP), ALL)[0], range(700)))
    for t in threading.enumerate():
        if t.name == "ev-open":
            t.join(10)
    assert out == [200] * 700 and len(builds) == 1, len(builds)


def test_a_fitted_size_other_than_the_default_costs_two_shared_builds_cold_and_one_warm(monkeypatch, srv):
    board(monkeypatch, 8, 3)
    builds, real, lock = [], we.build, threading.Lock()

    def count(*a, **k):
        with lock:
            builds.append(1)
        time.sleep(.05)
        return real(*a, **k)
    monkeypatch.setattr(we, "build", count)
    for most in (2, 1):
        builds.clear()
        with ThreadPoolExecutor(max_workers=200) as ex:
            out = list(ex.map(lambda i: we.shared(srv, dict(PP), ALL)[0], range(700)))
        for t in threading.enumerate():
            if t.name == "ev-open":
                t.join(10)
        assert out == [200] * 700 and len(builds) <= most, len(builds)
        older(srv, 120)


def test_kept_answers_are_few_and_small(monkeypatch, srv):
    big = json.dumps([{"player": f"Player {i}", "line": i % 40 + .5, "p": round(.4 + i % 97 / 500, 4), "key": f"nba|prizepicks|s-{i * 7919:x}"}
                      for i in range(7000)]).encode()
    assert len(big) > 575_000                             # the live answer on 2026-12-24: 574 KB, 40 KB compressed
    for i in range(40):
        we._keep_last((("prizepicks", "flex", i), ("nba",), False), big)
    assert len(we._LAST) <= we.LAST_MAX and sum(len(v[1]) for v in we._LAST.values()) <= we.LAST_BYTES < 5_000_000
