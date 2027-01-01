"""Dec 30, 2026. Every state one Kalshi contract can be in, against every place that shows its price: the Kalshi tab, the board's own row,
the same board after "nothing changed" (304), a card made now and a card made before. Made-up players and tickers, no request."""
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

import book_providers as bp
import card_books as cb
import grade_every as ge
import workspace_books as wb
import workspace_live_prices as wlp
import workspace_sports as ws
from tests.test_kalshi_display_1221 import NOW, rung, source  # noqa: F401 - source is the fixture
from tests.workspace_other_fixture import iso

P, AT = "kalshi_props", NOW.timestamp()
EVENT = "KXNBAPTS-26DEC21NYKBOS"
T23 = EVENT + "-NYKKANDERS7-23"


def prices(over, under):
    """One order book as Kalshi states it: an ask and the other side's bid make a dollar."""
    return {"yes_ask_dollars": over, "no_ask_dollars": under, "yes_bid_dollars": f"{1 - float(under):.4f}", "no_bid_dollars": f"{1 - float(over):.4f}"}


def m(n=21, over="0.40", under="0.62", closes=22 * 3600, **kw):
    return dict({"ticker": f"{EVENT}-NYKKANDERS7-{n}", "event_ticker": EVENT, "title": f"Karl Anders: {n}+ points", "yes_sub_title": f"Karl Anders: {n}+",
                 "floor_strike": n - .5, "strike_type": "greater", "market_type": "binary", "status": "active", "result": "",
                 **prices(over, under), "yes_ask_size_fp": "10.00", "yes_bid_size_fp": "20.00",
                 "open_time": iso(NOW - timedelta(hours=1)), "close_time": iso(NOW + timedelta(seconds=closes)),
                 "occurrence_datetime": iso(NOW + timedelta(hours=24))}, **kw)


def page(*markets, cursor=""):
    return {"markets": list(markets), "cursor": cursor}


def read(at, answer):
    """The poller reads the points series at that moment; every other series was just read."""
    feed, st = bp.providers()[P]["feed"], bp.state(P)
    held = st.setdefault("series", {})
    for smap in feed["series"].values():
        for t in smap:
            held.setdefault(t, {"offers": [], "skipped": {}, "at": 0})["at"] = AT + at
    held["KXNBAPTS"]["at"] = 0
    st.update(next_at=0, backoff_until=0, series_limited_at={})
    asked = []

    def fetch(url, **kw):
        asked.append(url)
        if isinstance(answer, Exception):
            raise answer
        return 200, json.dumps(answer).encode(), None
    bp.poll_kalshi_props(None, fetch=fetch, clock=lambda: AT + at)
    assert len(asked) == 1 and "KXNBAPTS&" in asked[0] + "&"


@pytest.fixture(autouse=True)
def _switched_on(monkeypatch):
    """What this file describes is behind the owner's switches, which are off unless he sets them to 1."""
    monkeypatch.setenv("SCOUT_KALSHI_STD_1230", "1")
    monkeypatch.setenv("SCOUT_KALSHI_NEWEST_1230", "1")


@pytest.fixture
def places(source, monkeypatch):  # noqa: F811
    for k in ("SCOUT_BOOK_KALSHI_PROPS", "SCOUT_DFS_KALSHI_PROPS"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setattr(bp, "_STATE", {})
    monkeypatch.setattr(wlp, "active", lambda *a: {})
    monkeypatch.setattr(ge, "member_rows", lambda sport, recs: recs)
    monkeypatch.setattr(ws, "_CONTRACTS", {}, raising=False)
    source.doc["markets"][0].update(kn=[rung(21)], kr=1)                    # the sports service read it two minutes ago: .46 / .57
    board = json.loads(ws._build(None, "nba")[1])
    monkeypatch.setattr(wb, "records", lambda *a: (board["records"], ws._SNAP["nba"]))
    monkeypatch.setattr(wb, "reader", lambda *a: None)
    monkeypatch.setattr(bp, "enabled_ids", lambda: [P])
    key = cb._key(board["records"][0])

    def both(rows):
        out = [tuple((r["offer"][s].get("price") if r["offer"][s].get("ask") is None else r["offer"][s]["ask"]) if r["offer"][s]["offered"] else None
                     for s in ("over", "under")) for r in rows if r["offer"]["line"] == 20.5]
        return out[0] if out else None

    def tab(now):
        st, doc = wb.build(None, "nba", P, now)
        assert st == 200
        return doc

    def alive(doc, now):
        return both([r for r in doc["records"] if now < (wb._lock_epoch(r) or 0)])

    def index(now):
        monkeypatch.setattr(wb, "board", lambda srv, sport, pid: (200, json.dumps(tab(now), default=str).encode()))
        monkeypatch.setattr(cb, "_EXTRA", {})
        return cb.collect(None, "nba", board["records"], ws._SNAP["nba"], now)

    def card(lines, now):
        got = [tuple(x[s]["price"] if x[s] else None for s in ("over", "under")) for x in lines.get(key) or ()
               if x["book"] == "kalshi" and x["line"] == 20.5 and now < x["_end"] and cb._still_listed(x, now)]
        assert len(got) < 2
        return got[0] if got else None

    def look(at):
        source.clock.now = NOW + timedelta(seconds=at)
        now = AT + at
        doc = json.loads(ws._build(None, "nba")[1])
        assert doc["records"] == board["records"]
        return {"tab": alive(tab(now), now), "row": both(ws._exchange_rows("nba", source.doc, None, source.clock.now)),
                "304": both(doc.get("exchange_rows", [])), "card": card(index(now), now)}

    return SimpleNamespace(look=look, tab=tab, alive=alive, index=index, card=card, source=source)


A, B, SPORTS = (.40, .62), (.44, .58), (.46, .57)
DOWN = bp.FetchError("HTTP 500", 500)
OPEN = 1, page(m())
STATES = {
    "open": ([OPEN], 305, A),
    "price moved": ([OPEN, (302, page(m(over="0.44", under="0.58")))], 365, B),
    "over side gone": ([OPEN, (302, page(m(over="1.0000", yes_ask_size_fp="0.00")))], 365, (None, .62)),
    "under side gone": ([OPEN, (302, page(m(under="1.0000", yes_bid_size_fp="0.00")))], 365, (.40, None)),
    "both sides gone": ([OPEN, (302, page(m(over="1.0000", under="1.0000")))], 365, None),
    "a price with nothing for sale": ([OPEN, (302, page(m(yes_ask_size_fp="0.00")))], 365, None),
    "no readable title": ([OPEN, (302, page(m(title="Karl Anders: at least 21")))], 365, None),
    "withdrawn": ([OPEN, (302, page())], 365, None),
    "withdrawn, another one stays": ([OPEN, (302, page(m(23)))], 365, None),
    "closed": ([OPEN, (302, page(m(status="closed")))], 365, None),
    "settled": ([OPEN, (302, page(m(result="yes")))], 365, None),
    "crossed": ([OPEN, (302, page(m(over="0.40", under="0.40")))], 365, None),
    "contradictory": ([OPEN, (302, page(m(floor_strike=19.5)))], 365, None),
    "no title at all": ([OPEN, (302, page(m(title="")))], 365, None),
    "past its close time, not read since": ([(1, page(m(closes=310)))], 311, None),
    "past its close time within the first minute": ([(1, page(m(closes=40)))], 41, None),
    "just before its close time": ([(1, page(m(closes=310)))], 309, A),
    "past its close time, then open again": ([(1, page(m(closes=70))), (302, page(m()))], 365, A),
    "past its close time, then a failed read": ([(1, page(m(closes=70))), (302, DOWN)], 365, None),
    "short page with a cursor, without it": ([OPEN, (302, page(m(23), cursor="next"))], 365, {"tab": None, "row": A, "304": A, "card": A}),
    "page with a cursor says it closed": ([OPEN, (302, page(m(status="closed"), cursor="next"))], 365, None),
    "withdrawn, then a page without it": ([OPEN, (302, page()), (603, page(m(23), cursor="next"))], 665, None),
    "withdrawn, then a failed read": ([OPEN, (302, page()), (603, DOWN)], 665, None),
    "withdrawn, back on a page with a cursor": ([OPEN, (302, page()), (603, page(m(over="0.44", under="0.58"), cursor="next"))], 665, B),
    "withdrawn, back on a complete list": ([OPEN, (302, page()), (603, page(m(over="0.44", under="0.58")))], 665, B),
    "failed read": ([OPEN, (302, DOWN)], 365, A),
    "too old everywhere": ([OPEN], 1202, None),
}


@pytest.mark.parametrize("name", STATES)
def test_one_contract_in_every_state_on_every_surface(places, name):
    readings, at, want = STATES[name]
    places.look(0)
    for t, answer in readings:
        read(t, answer)
        if t + 61 < at:
            places.look(t + 61)
    # the graded tab shows the last answer alone, as before: a page without the contract has no row for it
    assert places.look(at) == (want if isinstance(want, dict) else dict.fromkeys(("tab", "row", "304", "card"), want))


# everything that can be wrong with a contract, one change each: missing where it may not be, unreadable (each field the check uses), and
# readable but wrong; and everything that may be missing or change on a sound one
GARBAGE = {"title": ("", 20, "Karl Anders"), "yes_sub_title": ("", 20, "Karl Anders"), "floor_strike": ("", "x", True), "strike_type": ("", 1), "cap_strike": ("", "x"),
           "market_type": ("", 1), "status": ("", 1), "result": (0, False, "?"), "event_ticker": ("", 7), "ticker": ("", 7),
           **{k: ("", "x", True, "nan", "-0.10", "1.50") for k in ("yes_ask_dollars", "no_ask_dollars", "yes_bid_dollars", "no_bid_dollars")},
           **{k: ("", "many", True, "nan", "-1.00") for k in ("yes_ask_size_fp", "yes_bid_size_fp", "no_ask_size_fp", "no_bid_size_fp")},
           **{k: ("", "soon", 1798000000, "2026-12-22T00:00:00") for k in ("open_time", "close_time", "occurrence_datetime", "expected_expiration_time")}}
DEFECTS = [{k: v} for k, values in GARBAGE.items() for v in values] + [{k: None} for k in ("title", "floor_strike", "status", "event_ticker", "occurrence_datetime")] + [
    dict(title="Karl Anders: at least 21"), dict(title="Kyle Doe: 21+ points"), dict(title="Karl Anders: 22+ points"), dict(yes_sub_title="Kyle Doe: 21+"),
    dict(yes_sub_title="Karl Anders: at least 21"), dict(title="Kyle Doe: 21+ points", yes_sub_title="Kyle Doe: 21+"), dict(floor_strike=50.5), dict(strike_type="less"),
    dict(cap_strike=25), dict(market_type="scalar"), dict(status="closed"), dict(result="yes"), dict(close_time=iso(NOW - timedelta(seconds=5))),
    dict(open_time=iso(NOW + timedelta(hours=1))), dict(yes_ask_dollars="0.40", no_ask_dollars="0.40"), dict(yes_ask_dollars=None, no_ask_dollars=None),
    prices("1.0000", "1.0000"), prices("0.40", "0.40"), prices("0.40", "0.60"), dict(yes_bid_dollars="0.70"), dict(no_bid_dollars="0.78"), dict(no_bid_dollars="0.6001"),
    dict(yes_bid_dollars="0.0000"), dict(yes_ask_dollars="1.0000"), dict(no_ask_dollars="0"), dict(no_bid_dollars=None, yes_ask_dollars="0.38"),
    dict(no_ask_size_fp="0"), dict(no_bid_size_fp="0.00"), dict(yes_ask_size_fp="0.00"), dict(yes_bid_size_fp="0"),
    dict(event_ticker="KXNBAPTS-26DEC22NYKBOS"), dict(occurrence_datetime=iso(NOW - timedelta(hours=1))), dict(occurrence_datetime=iso(NOW + timedelta(hours=48)))]
MAY_MISS = ("yes_sub_title", "strike_type", "cap_strike", "market_type", "result", "open_time", "close_time", "yes_bid_dollars", "no_bid_dollars",
            "yes_ask_size_fp", "yes_bid_size_fp", "no_ask_size_fp", "no_bid_size_fp", "expected_expiration_time")
SOUND = [({}, A), (prices("0.44", "0.58"), B), (dict(prices("1.0000", "0.62"), yes_ask_size_fp="0.00"), (None, .62)),
         (dict(prices("0.40", "1.0000"), yes_bid_size_fp="0.00"), (.40, None)), (dict(yes_ask_dollars=None), (None, .62)),
         (dict(yes_ask_dollars="0", no_bid_dollars="0"), (None, .62)), (dict(yes_bid_dollars=None, no_bid_dollars=None), A), (prices("0.4005", "0.6005"), (.4005, .6005)),
         (dict(no_ask_size_fp="20.00", no_bid_size_fp="10.00"), A), (dict.fromkeys(MAY_MISS), A),
         (dict(occurrence_datetime=None, expected_expiration_time=iso(NOW + timedelta(hours=24))), A), *(({k: None}, A) for k in MAY_MISS)]
# a change over another one can undo it: only pairs that touch different fields are two defects at once
# entries of an answer that are no readable contract, of every kind: whatever they are, they say nothing about the others
BROKEN = [None, 5, "x", True, [], {}, [m(23)], {"ticker": T23}, *({"ticker": x} for x in ([], {}, None, 7, 1e400)), m(23, ticker=[]), m(23, ticker={}), m(23, ticker=""),
          *(m(23, **{k: x}) for k in ("title", "yes_sub_title", "floor_strike", "status", "result", "event_ticker", "market_type", "strike_type", "cap_strike", "close_time",
                                      "occurrence_datetime", "yes_ask_dollars", "no_bid_dollars", "yes_bid_size_fp") for x in ([], {"a": 1}, 10 ** 400))]
PAIRS = [dict(a, **b) for i, a in enumerate(DEFECTS) for b in DEFECTS[i:] if (a is b or not set(a) & set(b))
         and dict(a, **b) != dict(yes_bid_dollars="0.0000", no_ask_dollars="0")]          # those two agree: nobody sells the Under


@pytest.fixture
def again(places):
    """Start over with an empty reader and the first board, without a new fixture for each of the thousand cases."""
    first, listings = dict(ws._SNAP), dict(ws._MOVES)

    def back():
        ws._SNAP.clear()
        ws._SNAP.update({k: dict(v) for k, v in first.items()})
        ws._MOVES.clear()
        ws._MOVES.update(listings)
        bp._STATE.clear()
        places.source.clock.now = NOW
        return places
    return back


def everywhere(price):
    return dict.fromkeys(("tab", "row", "304", "card"), price)


def test_every_pair_of_defects_shows_no_price_anywhere_before_and_after_a_withdrawal(again):
    assert len(PAIRS) > 2000
    wrong = []
    for i, change in enumerate(PAIRS):
        for gone in (False, True):
            for cursor in ("", "next") if gone else ("",):
                places = again()
                read(1, page() if gone else page(m()))
                near = [BROKEN[i % len(BROKEN)]] if i % 2 else []             # every other pair beside an entry that is no contract
                read(302, page(*near, m(**change), *near, cursor=cursor))
                got = places.look(365)
                if got != everywhere(None):
                    wrong.append((change, gone, cursor, got))
    assert not wrong, (len(wrong), wrong[:5])


def test_a_sound_contract_shows_the_same_price_everywhere_before_and_after_a_withdrawal(again):
    for change, want in SOUND:
        for first in (page(m()), page(), page(m(status="closed")), page(m(title=""), cursor="next")):
            for cursor in ("", "next"):
                places = again()
                read(1, first)
                read(302, page(m(**change), cursor=cursor))
                assert places.look(365) == everywhere(want), (change, first, cursor)


def test_an_entry_that_is_no_contract_changes_nothing_for_the_others(again):
    wrong = []
    for bad in BROKEN:
        for change, want in [(c, None) for c in DEFECTS] + SOUND:             # beside every defect and every sound contract
            places = again()
            read(1, page(m()))
            read(302, page(bad, m(**change), bad))
            if (got := places.look(365)) != everywhere(want):
                wrong.append((str(bad)[:80], change, got))
        for answer, want in ((page(bad), None), (page(bad, m(22)), None), (page(bad, m(status="closed"), cursor="next"), None), (page(m(), bad, cursor="next"), A)):
            for first in (page(m()), page(bad, m()), page()):                 # beside a withdrawal, and beside an opening
                places = again()
                read(1, first)
                read(302, answer)
                if (got := places.look(365)) != everywhere(want):
                    wrong.append((str(bad)[:80], str(answer)[:80], got))
    assert not wrong, (len(wrong), wrong[:4])


def test_only_a_missing_or_empty_cursor_ends_the_list(again):
    for cursor in ("next", 0, False, [], {}, 7):                              # an unreadable one says nothing about the rest of the list
        places = again()
        read(1, page(m()))
        read(302, page(m(23), cursor=cursor))
        assert places.look(305)["row"] == A, cursor
    for answer in (page(m(23)), page(m(23), cursor=None), {"markets": [m(23)]}):
        places = again()
        read(1, page(m()))
        read(302, answer)
        assert places.look(365) == everywhere(None)


def test_a_broken_entry_of_the_sports_service_costs_only_itself(places):
    read(1, page(m()))
    good = places.source.doc["markets"][0]["kn"]
    for bad in (None, 5, [], {}, "x", dict(rung(23), r=[]), dict(rung(23), l=[]), dict(rung(23), k=None), dict(rung(23), t=7), dict(rung(23), x="y")):
        places.source.doc["markets"][0].update(kn=[bad, *good], kr=2)
        assert [r["offer"]["line"] for r in ws._exchange_rows("nba", places.source.doc, None, NOW + timedelta(seconds=65))] == [20.5], bad


def test_a_contract_listed_twice(again):
    # copies that state the same terms and prices count once, though one leaves a field out or gives the start in the other field
    same = [{}] + [{k: None} for k in MAY_MISS if k != "close_time"] + [c for c, _ in SOUND if set(c) in ({"occurrence_datetime", "expected_expiration_time"}, {"yes_bid_dollars", "no_bid_dollars"},
                                                                                                            {"no_ask_size_fp", "no_bid_size_fp"})]
    for change in [{}] + [d for d in DEFECTS if "ticker" not in d] + [c for c, _ in SOUND[1:]]:
        for copies in ([m(), m(**change)], [m(**change), m()], [m(), m(23), m(**change), m()]):
            for gone in (False, True):
                places = again()
                read(1, page() if gone else page(m()))
                read(302, page(*copies))
                want = A if change in same else None
                assert places.look(365) == everywhere(want), (change, gone)
    places = again()                                                         # on two pages, one after the other: the newer answer counts
    read(1, page(m(), cursor="next"))
    read(302, page(m(over="0.44", under="0.58"), cursor="next"))
    assert places.look(365) == everywhere(B)
    places = again()                                                         # one player and line under two tickers: nobody can tell which
    read(1, page(m(), dict(m(over="0.44"), ticker=f"{EVENT}-NYKKANDERS8-21")))
    assert places.look(305) == everywhere(None)


def test_another_readers_newer_price_does_not_end_a_withdrawal_while_our_list_is_current(places):
    read(1, page())
    places.source.doc["markets"][0].update(kn=[rung(21, t=iso(NOW + timedelta(seconds=60)))])
    row = lambda at: ws._exchange_rows("nba", places.source.doc, None, NOW + timedelta(seconds=at))
    assert row(61) == [] and row(900) == []
    places.source.doc["markets"][0].update(kn=[rung(21, t=iso(NOW + timedelta(seconds=1190)))])
    assert row(1200) == [] and len(row(1202)) == 1                          # our own list is old itself by now: it says nothing any more


def test_half_a_day_of_short_pages_and_then_of_failed_reads_holds_only_rows_of_the_last_twenty_minutes(places):
    limit = bp.providers()[P]["feed"]["stale_after_s"]
    held = lambda: bp.state(P)["series"]["KXNBAPTS"]
    for i in range(144):
        read(1 + i * 301, page(m(21 + i, closes=86400), cursor="next"))
        rows = held()["offers"] + held()["kept"]
        assert len(rows) == min(i + 1, 4) and all(AT + 1 + i * 301 - o["observed_at"] <= limit for o in rows)
        assert len(held()["seen"]) <= 12
    last = 1 + 143 * 301
    for i in range(1, 6):
        read(last + i * 301, DOWN)
        assert all(AT + last + i * 301 - o["observed_at"] <= limit for o in held()["kept"])
    assert held()["kept"] == [] and bp.kalshi_reading("nba", AT + last + 1505)[0] == {}


def test_what_only_the_sports_service_read_stays_its_own_price_until_a_reading_of_ours_says_otherwise(places):
    assert places.look(0) == {"tab": None, "row": SPORTS, "304": SPORTS, "card": SPORTS}
    read(1, page(m(23), cursor="next"))                                     # our page does not list it: that says nothing
    assert places.look(65) == {"tab": None, "row": SPORTS, "304": SPORTS, "card": SPORTS}
    read(302, page(m(23)))
    assert set(places.look(365).values()) == {None}


def test_a_page_with_a_cursor_keeps_the_other_contracts_for_view_only_and_to_their_own_age(places):
    read(1, page(m(), m(23)))
    for at in (302, 603):
        read(at, page(m(23), cursor="next"))
        ages = {o["line"]: o["observed_at"] - AT for o in bp.kalshi_reading("nba", AT + 1200)[0].values()}
        assert ages == {20.5: 1, 22.5: at} and [o["line"] for o in bp.offers(P, "nba", AT + 1200)] == [22.5]
    assert len(bp.kalshi_reading("nba", AT + 1202)[0]) == 1


@pytest.mark.parametrize("name", ["withdrawn", "closed", "past its close time, not read since"])
def test_a_card_and_a_tab_made_before_let_go_of_it(places, name):
    readings, at, _ = STATES[name]
    read(*readings[0])
    places.look(2)
    index, tab = places.index(AT + 2), places.tab(AT + 2)
    assert places.card(index, AT + 2) == places.alive(tab, AT + 2) == A
    for t, answer in readings[1:]:
        read(t, answer)
    assert places.card(index, AT + at) is None
    if name.startswith("past"):
        assert places.alive(tab, AT + at) is None                           # its own end is on the row, for the page that holds it


def test_an_unchanged_board_shows_a_moved_price_within_five_minutes_and_a_close_time_at_once(places):
    places.look(0)
    read(1, page(m(closes=200)))
    assert places.look(65)["304"] == SPORTS                                 # still for sale, a price at most five minutes behind the newest
    gen = ws._SNAP["nba"]["gen"]
    assert places.look(199)["304"] == SPORTS and places.look(201)["304"] is None and ws._SNAP["nba"]["gen"] == gen + 1
    places.look(230)
    assert ws._SNAP["nba"]["gen"] == gen + 1


def test_the_answer_has_a_new_version_when_a_side_or_the_contract_goes(places):
    read(*OPEN)
    places.look(62)
    gen, seen = ws._SNAP["nba"]["gen"], []
    for t, answer in ((302, page(m(over="1.0000"))), (603, page(m(over="1.0000"))), (904, page())):
        read(t, answer)
        places.look(t + 61)
        seen.append(ws._SNAP["nba"]["gen"] - gen)
    assert seen[0] == 1 and seen[2] > seen[1]


def test_the_cards_other_prices_leave_out_a_contract_that_is_gone(places):
    places.look(0)
    snap = ws._SNAP["nba"]
    rec = json.loads(next(iter(snap["index"].values()))["rec"])
    books = [{"platform": "kalshi", "line": 20.5, "seen_at": iso(NOW - timedelta(seconds=120))}, {"platform": "kalshi", "line": 30.5, "seen_at": None},
             {"platform": "fanduel", "line": 20.5, "seen_at": None}]
    assert ws._exchange_listed("nba", snap, rec, books) == books
    read(1, page())
    places.source.clock.now = NOW + timedelta(seconds=2)
    assert ws._exchange_listed("nba", snap, rec, books) == books[1:]
    read(302, page(m()))
    assert ws._exchange_listed("nba", snap, rec, books) == books            # for sale again


def test_with_the_switch_off_the_card_and_the_row_are_the_sports_services_alone(places, monkeypatch):
    monkeypatch.setenv("SCOUT_KALSHI_NEWEST_1230", "0")
    read(1, page(m(23)))
    now = places.look(65)
    assert (now["tab"], now["row"], now["304"]) == (None, SPORTS, SPORTS) and ws.exchange_tickers("nba", ws._SNAP["nba"]) == {}
