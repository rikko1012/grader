"""props-books-1222 (owner 2026-12-22: every player prop, sportsbooks count as books, "line is better at" on every card): the books' own
markets (all-props) and the card's Lines block (book lines) as one thing. Real saved answers of 22 December 2026; no request is made."""
import json
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import book_tabs
import card_books as cb
import supplemental_books as web
import supplemental_quotes as sq
import workspace_api
import workspace_books as wb
from tests.test_all_props_1222 import NOW, Srv, attached, board, quiet, quote, serve  # noqa: F401
from tests.test_card_books_1222 import iso, ln as line
from tests.test_workspace_all_sports import env, get, past, recs  # noqa: F401

ROOT = Path(cb.__file__).parent
SPORTSBOOKS = {"fanduel", "betrivers", "unibet_au", "bovada"}


def ln(*a, **k):
    k.setdefault("end", NOW + 900)
    # The shared helper otherwise timestamps observations with its own,
    # later fixture clock. A future price must never pass the live check.
    return dict(line(*a, **k), seen_at=iso(NOW - 60))


@pytest.fixture(autouse=True)
def clean(quiet, monkeypatch):  # noqa: F811
    monkeypatch.delenv("SCOUT_BOOKS_ON_CARDS", raising=False)
    held = (cb._IDX, cb._EXTRA, cb._BOARD, cb._TAIL, wb._LINES)
    for d in held:
        d.clear()
    yield
    for d in held:
        d.clear()


@pytest.fixture
def nhl(monkeypatch):
    b, snap, body = serve(monkeypatch)
    monkeypatch.setattr(workspace_api, "_held_body", lambda sport, body_, s: body_)
    return b, snap, body


def index():
    cb._IDX.clear()
    return cb.index(Srv(), "nhl")


# ------------------------------------------------------------------------------------------------ one count everywhere
def test_row_tab_and_card_print_the_same_books_and_the_same_best_line(nhl):
    idx = index()
    tabs = {pid: wb.build(Srv(), "nhl", pid, now=NOW)[1]["records"] for pid in ("fanduel", "betrivers", "bovada")}
    assert all(tabs.values())
    counts = {(wb._prop_key(r)): r["extra"]["books"] for rows in tabs.values() for r in rows if "books" in r["extra"]}
    checked = 0
    for pk, n in counts.items():
        doc = cb.card(Srv(), "nhl", pk)
        body = json.loads(doc[1]) if isinstance(doc[1], (bytes, bytearray)) else doc[1]
        assert doc[0] == 200 and n == len({x["book"] for x in body["lines"]}) == len({x["book"] for x in idx[pk] if x["main"]})
        for side, best in (("over", min), ("under", max)):
            say = body[side]["say"]
            if say and say["kind"] == "better":
                open_ = [x["line"] for x in body["lines"] if (x.get(side) or {}).get("offered")]
                assert say["line"] == best(open_)
        checked += 1
    assert checked > 5


def test_a_card_opened_long_after_the_last_board_read_still_has_the_sportsbooks(nhl):
    sq.CACHE.clear()                                                       # no board route ran at all
    assert {x["book"] for xs in index().values() for x in xs} & SPORTSBOOKS


def test_inputs_that_change_during_a_build_keep_the_last_rows_for_a_minute_only(nhl, monkeypatch):
    first = book_tabs.open_count(Srv(), "nhl", "fanduel", NOW)
    assert first
    monkeypatch.setattr(cb, "attached", lambda *a: False)
    assert book_tabs.open_count(Srv(), "nhl", "fanduel", NOW + cb.STALE_S - 1) == first
    assert book_tabs.open_count(Srv(), "nhl", "fanduel", NOW + cb.STALE_S + 1) is None       # unknown: never "0 lines"
    assert wb.build(Srv(), "nhl", "fanduel", now=NOW + cb.STALE_S + 1)[1]["feed"]["state"] == "failing"


def test_the_filter_count_is_the_tabs_own_count_and_builds_no_tab(nhl, monkeypatch):
    n = {pid: len(wb.build(Srv(), "nhl", pid, now=NOW)[1]["records"]) for pid in ("fanduel", "betrivers", "bovada")}
    monkeypatch.setattr(book_tabs, "build", lambda *a, **k: pytest.fail("a whole tab was built for a number"))
    for pid, want in n.items():
        assert wb.open_lines(Srv(), "nhl", pid, NOW) == want > 0


def test_an_ended_price_is_on_no_tab_no_count_and_no_card(nhl):
    late = NOW + 3600
    assert wb.open_lines(Srv(), "nhl", "fanduel", late) in (0, None)
    assert not [r for r in wb.build(Srv(), "nhl", "fanduel", now=late)[1]["records"]]
    for xs in index().values():
        for x in cb.rank(xs, "over", late)[0]:
            assert x["_end"] > late


# ------------------------------------------------------------------------------------------------ props only sportsbooks list
def test_props_only_sportsbooks_list_reach_the_all_board_without_growing_it(nhl):
    b, snap, body = nhl
    st, doc = book_tabs.more_props(Srv(), "nhl", NOW)
    on_board = {wb._prop_key(r) for r in b["records"]}
    keys = [wb._prop_key(r) for r in doc["records"]]
    assert st == 200 and keys and len(keys) == len(set(keys)) and not set(keys) & on_board          # one row a prop, none twice
    for r in doc["records"]:
        assert r["offer"]["platform"] in SPORTSBOOKS and r["extra"]["more"] is True and r["extra"]["books"] >= 1
        assert not any(r["scout"][k] for k in ("side", "p_side", "p_over", "p_under", "projection", "grade", "units"))
        assert NOW < wb._ts(r["offer"]["expires_at"])
    assert len(sq.attach("nhl", snap, body, lambda: NOW)) <= len(body) * 1.03 + 200


@pytest.mark.parametrize("name", ["SCOUT_ALL_PROPS", "SCOUT_BOOKS_ON_CARDS"])
def test_either_switch_off_takes_the_extra_props_away(monkeypatch, name):
    assert {"nhl", "soccer", "nba", "nfl"} <= set(book_tabs.more_sports()) and "more_props" in cb.features()
    monkeypatch.setenv(name, "0")
    assert book_tabs.more_sports() == [] and "more_props" not in cb.features()


# ------------------------------------------------------------------------------------------------ which line is better
@pytest.mark.parametrize("low,high", [(6.5, 7.5), (6.5, 7.0), (0.5, 1.5), (22.0, 22.5)])
def test_better_line_for_both_sides_half_points_included(low, high):
    xs = [ln("fanduel", low, 1.9, 1.9), ln("bovada", high, 1.9, 1.9)]
    over, under = cb.rank(xs, "over", NOW)[2], cb.rank(xs, "under", NOW)[2]
    assert (over["kind"], over["line"], over["book"]) == ("better", low, "fanduel")
    assert (under["kind"], under["line"], under["book"]) == ("better", high, "bovada")


def test_equal_lines_are_the_same_line_never_better():
    xs = [ln("fanduel", 7.5, 1.9, 1.95), ln("prizepicks", 7.5, kind="app", pk="multiplier")]
    assert cb.rank(xs, "over", NOW)[2]["kind"] == cb.rank(xs, "under", NOW)[2]["kind"] == "same"


# ------------------------------------------------------------------------------------------------ joining the two sides
def test_a_line_one_book_lists_in_two_markets_is_kept_once():
    _, recs = board()
    rows, _ = attached([quote(source_id="ladder", over=2.5), quote(source_id="two sides", over=2.45, under=1.5)], recs)
    assert len(rows) == 1 and rows[0]["offer"]["under"]["offered"] is True
    far, _ = attached([quote(source_id="a", over=2.5), quote(source_id="b", over=1.2)], recs)
    assert far == []                                                       # two prices that far apart are not one line


def test_a_scorer_line_never_joins_a_rush_plus_receiving_prop(monkeypatch):
    rec = {"sport": "nfl", "event": {"id": "e"}, "player": {"key": "p"}, "market": {"stat": "rush_rec_td", "stat_label": "Rush + Rec TDs", "period": "full_game"}}
    pk = cb._key(rec)
    monkeypatch.setattr(cb, "_listing_records", lambda *a: [])
    monkeypatch.setattr(cb, "_board_lines", lambda *a: [(pk, ln("prizepicks", 0.5, kind="app", pk="multiplier"))])
    monkeypatch.setattr(cb, "_board", lambda *a: [])
    monkeypatch.setattr(cb, "_snapshot_rows", lambda *a: [])
    monkeypatch.setattr(cb, "_extra_lines", lambda *a: [])
    monkeypatch.setattr(cb, "_comparison_lines", lambda *a: [(pk, ln("fanduel", 0.5, 2.1, False))])
    assert {x["book"] for x in cb.collect(None, "nfl", [rec], {}, NOW)[pk]} == {"prizepicks"}
    rec["market"]["stat_label"] = "Anytime TD"
    assert {x["book"] for x in cb.collect(None, "nfl", [rec], {}, NOW)[pk]} == {"prizepicks", "fanduel"}


def test_a_one_sided_ladders_main_line_is_the_one_the_other_books_use():
    ladder = [ln("betrivers", x, p, False) for x, p in ((0.5, 2.4), (1.5, 9.0), (2.5, 46.0))]
    xs = cb._mains([ln("fanduel", 0.5, 2.5, 1.6), ln("underdog", 0.5, kind="app", pk="multiplier"), *ladder])
    assert [x["line"] for x in xs if x["book"] == "betrivers" and x["main"]] == [0.5]
    assert cb.rank(xs, "over", NOW)[2]["line"] == 0.5                       # and 2.5 at +4500 is nobody's better Under or Over
    assert cb.rank(xs, "under", NOW)[2]["line"] == 0.5


def test_the_second_kalshi_feed_is_one_kalshi_and_a_far_contract_is_never_better(monkeypatch):
    def row(oid, at, over, under):
        side = lambda p: {"offered": True, "price": p, "payout": None}         # noqa: E731
        return {"sport": "nba", "event": {"id": "e", "lock_utc": wb._iso(NOW + 9000)}, "player": {"key": "p", "name": "P"},
                "market": {"stat": "points", "period": "full_game", "line_type": "standard"}, "scout": {},
                "offer": {"platform": "kalshi_props", "platform_label": "Kalshi", "offer_id": oid, "line": at, "over": side(over),
                          "under": side(under), "seen_at": wb._iso(NOW - 60)}}
    rows = [row("a", 19.5, .52, .51), row("b", 29.5, .05, .97)]
    body = json.dumps({"feed": {"state": "ok"}, "records": rows}).encode()
    monkeypatch.setattr(cb.bp, "enabled_ids", lambda: ["kalshi_props"])
    monkeypatch.setattr(wb, "board", lambda srv, sport, pid: (200, body))
    pk = cb._key(rows[0])
    fd, old = ln("fanduel", 20.5, 1.9, 1.9), ln("kalshi", 19.5, .5, .52, kind="exchange", pk="ask")

    def lines(comparison):
        cb._EXTRA.clear()
        for name, got in (("_listing_records", []), ("_board_lines", [(pk, fd)]), ("_board", []), ("_snapshot_rows", []), ("_comparison_lines", comparison)):
            monkeypatch.setattr(cb, name, lambda *a, got=got: got)
        return cb.collect(None, "nba", [], {}, NOW)[pk]
    xs = lines([(pk, old)])
    assert {x["book"] for x in xs} == {"fanduel", "kalshi"} and len(xs) == 3           # 19.5 once, not once a feed
    k = next(x for x in xs if x["book"] == "kalshi" and x["main"])
    assert (k["line"], k["kind"], k["price_kind"], k["over"]["price"], k["id"]) == (19.5, "exchange", "ask", .52, "nba|kalshi_props|a")
    assert cb.rank(xs, "over", NOW)[2]["line"] == 19.5 and cb.rank(xs, "under", NOW)[2]["line"] == 20.5
    rows[:] = rows[1:]                                                      # only the far contract is left
    body = json.dumps({"feed": {"state": "ok"}, "records": rows}).encode()
    assert cb.rank(lines([]), "under", NOW)[2] is None                      # Under 29.5 at 97 cents is nobody's better line: nothing is said


NODE = r"""
const B=require(process.argv[1]);const odds=d=>d>=2?'+'+Math.round((d-1)*100):'\u2212'+Math.round(100/(d-1));
const say=p=>B.say({over:{say:{kind:'price',line:.5,book:'fanduel',label:'FanDuel',books:['fanduel'],price:p}}},'over',{book:'x',line:.5},odds,()=>'');
process.stdout.write(JSON.stringify([say({book:'fanduel',label:'FanDuel',price:2.6,price_kind:'decimal'}),say(null)]));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node missing")
def test_when_only_prices_compare_the_card_says_price_not_line():
    got = json.loads(subprocess.run(["node", "-e", NODE, str(ROOT / "web/v3/book-lines.js")], capture_output=True, check=True, encoding="utf-8").stdout)
    assert got[0].startswith("Best sportsbook price for the Over 0.5: ") and "+160" in got[0] and "better" not in got[0] and got[1] == ""


# ------------------------------------------------------------------------------------------------ the route
def test_the_extra_props_route_and_its_refusals(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(book_tabs, "more_props", lambda srv, sport, now=None: (200, {"sport": sport, "records": []}))
    assert get(env, "more-props?sport=nba")[:2] == (200, {"sport": "nba", "records": []})
    assert "nba" in get(env, "me")[1]["features"]["more_props"]
    assert get(env, "more-props?sport=cs2")[0] == 404 and get(env, "more-props?sport=nope")[0] == 404
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "0")
    assert get(env, "more-props?sport=nba")[0] == 404


def test_700_boards_at_once_cost_one_build(monkeypatch):
    import server
    n, lock = [0], threading.Lock()

    def slow(srv, sport, now=None):
        with lock:
            n[0] += 1
        time.sleep(0.05)
        return 200, {"sport": sport, "records": [{"x": 1}] * 200}
    monkeypatch.setattr(book_tabs, "more_props", slow)
    monkeypatch.setattr(workspace_api, "_sport_q", lambda h, srv, q: "nhl")
    server._RESULTS.clear()

    class H:
        def send(self, st, body=None):
            return st

        def send_shared(self, key, st, body, **k):
            return st
    with ThreadPoolExecutor(64) as pool:
        out = list(pool.map(lambda _: workspace_api.get_more_props(H(), server, {}, None, None, "more-props"), range(700)))
    server._RESULTS.clear()
    assert set(out) == {200} and n[0] <= 2
