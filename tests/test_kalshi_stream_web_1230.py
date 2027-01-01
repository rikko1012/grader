"""Kalshi's live stream (read by the sports service) on the web service: display only. The public lists are read exactly as without it, a
streamed price is on the board's view only rows and the cards, and the graded tab keeps the list's prices. Made-up players, no request."""
import json
from datetime import timedelta

import pytest

import book_providers as bp
import card_books as cb
import grade_every as ge
import workspace_sports as ws
from tests.test_kalshi_display_1221 import NOW, rung, source  # noqa: F401 - fixture
from tests.test_kalshi_states_1230 import A, AT, B, DEFECTS, P, again, everywhere, m, page, places, read, SPORTS  # noqa: F401 - again and places are fixtures


@pytest.fixture(autouse=True, params=["", "1"], ids=["as shipped", "letter switches on"])
def switches(request, monkeypatch):
    """The owner's two letter switches: off as shipped, and on. Off, a card shows the Kalshi tab's own line, with its letter, before the
    board's, and the public lists stay out of the rows without a letter: both as before the switches existed."""
    for k in ("SCOUT_KALSHI_STD_1230", "SCOUT_KALSHI_NEWEST_1230"):
        monkeypatch.setenv(k, request.param)
    monkeypatch.setattr(ws, "_KALSHI_FEED", {"key": True})                    # a board answer said that the sports service has the key
    return request.param == "1"


def streamed(at, *markets, state="live", grades=False, closed=None):
    return {"state": state, "grades": grades, "closed": closed or {}, "markets": [dict({"league": "nba", "series": "KXNBAPTS", "seen": AT + at}, **x) for x in markets]}


def hear(monkeypatch, at, answer):
    """One turn of the poller in which the stream is due and no list is."""
    def live():
        if isinstance(answer, Exception):
            raise answer
        return answer

    def fetch(*a, **k):
        raise AssertionError("a request to Kalshi")
    monkeypatch.setattr(bp, "KALSHI_LIVE", live)
    st = bp.state(P)
    st.update(stream_next=0, next_at=AT + 1e7)
    bp.poll_kalshi_props(None, fetch=fetch, clock=lambda: AT + at)
    st["next_at"] = 0
    monkeypatch.setattr(bp, "KALSHI_LIVE", None)


@pytest.mark.parametrize("doc", [{"state": "off", "markets": []}, {"state": "stopped", "markets": []}, None, RuntimeError("down"),
                                 streamed(1, m(over="0.44", under="0.58")), streamed(1), streamed(1, state="connecting")])
def test_the_public_lists_are_read_exactly_as_without_the_stream(monkeypatch, doc):
    monkeypatch.setenv("SCOUT_BOOK_KALSHI_PROPS", "1")
    monkeypatch.setenv("SCOUT_DFS_KALSHI_PROPS", "1")

    def run(live):
        asked, looks, clock = [], [0], [AT]
        monkeypatch.setattr(bp, "_STATE", {})

        def one():
            looks[0] += 1
            if isinstance(doc, Exception):
                raise doc
            return doc

        def fetch(url, **k):
            asked.append((url, clock[0]))
            return 200, json.dumps(page(m()) if "KXNBAPTS" in url else page()).encode(), None
        monkeypatch.setattr(bp, "KALSHI_LIVE", one if live else None)
        for _ in range(130):
            clock[0] += 5
            bp.poll_kalshi_props(None, fetch=fetch, clock=lambda: clock[0])
        return asked, bp.offers(P, "nba", clock[0]), looks[0]
    with_, without = run(True), run(False)
    assert with_[0] == without[0] and len(with_[0]) > 18 and with_[1] == without[1] and len(with_[1]) == 1
    up = isinstance(doc, dict) and doc["state"] in ("live", "connecting")
    # a look a minute, or one in ten minutes without a stream; None is kalshi_live() without a key: no request, so no timer
    assert with_[2] == (130 if doc is None else 11 if up else 2) and without[2] == 0


def test_a_streamed_price_is_on_the_view_only_rows_and_cards_and_never_on_the_graded_tab(places, monkeypatch, switches):
    read(1, page(m()))
    before = places.tab(AT + 305)
    hear(monkeypatch, 300, streamed(299, m(over="0.44", under="0.58")))
    assert places.look(305) == {"tab": A, "row": B, "304": B, "card": B if switches else A}
    after = places.tab(AT + 305)
    assert before["records"] and after["records"] == before["records"]
    hear(monkeypatch, 360, streamed(359, m(over="0.44", under="0.58"), grades=True))      # the owner's own switch on the sports service
    assert places.look(370)["tab"] == B


@pytest.mark.parametrize("answer", [None, {"state": "off", "markets": []}, {"state": "stopped", "markets": []}, {"state": "key refused", "grades": True, "markets": []},
                                    {"markets": []}, RuntimeError("down"), "switch", "gone"])
def test_the_permission_to_enter_the_graded_tab_ends_with_the_running_stream(places, monkeypatch, answer):
    allowed = lambda at: hear(monkeypatch, at, streamed(at - 1, m(over="0.44", under="0.58"), grades=True))
    read(1, page(m()))
    allowed(100)
    assert places.look(105)["tab"] == B
    if answer == "switch":                                                    # the web's own switch
        with monkeypatch.context() as c:
            c.setenv("SPORTS_KALSHI_FEED", "0")
            hear(monkeypatch, 160, streamed(159, m(over="0.44", under="0.58"), grades=True))
    elif answer == "gone":
        bp.state(P)["next_at"] = AT + 1e7                                     # nothing to ask at all (KALSHI_LIVE is None here)
        bp.poll_kalshi_props(None, fetch=lambda *a, **k: pytest.fail("a request"), clock=lambda: AT + 160)
        bp.state(P)["next_at"] = 0
    else:
        hear(monkeypatch, 160, answer)
    assert bp.state(P)["stream_grades"] is False and places.look(165)["tab"] == A
    hear(monkeypatch, 220, streamed(219, m(over="0.44", under="0.58")))       # it runs again, and does not say so: no
    assert bp.state(P)["stream_grades"] is False and places.look(225)["tab"] == A
    allowed(280)
    assert places.look(285)["tab"] == B


def test_a_neighbour_of_a_streamed_contract_keeps_its_own_price(places, monkeypatch, switches):
    places.source.doc["markets"][0].update(kn=[rung(21), rung(23)], kr=2)
    read(1, page(m(), m(23, over="0.30", under="0.72")))
    hear(monkeypatch, 60, streamed(59, m(over="0.44", under="0.58")))
    places.source.clock.now = NOW + timedelta(seconds=65)
    rows = {r["offer"]["line"]: r["offer"]["over"] for r in ws._exchange_rows("nba", places.source.doc, None, places.source.clock.now)}
    assert {k: v["price"] if v.get("ask") is None else v["ask"] for k, v in rows.items()} == {20.5: .44, 22.5: .30 if switches else SPORTS[0]}


def told(places, monkeypatch, at, answer=None):
    """Every line of the card at that moment, and the whole graded tab."""
    if answer is not None:
        hear(monkeypatch, at - 1, answer)
    places.source.clock.now = NOW + timedelta(seconds=at)
    return [x for lines in places.index(AT + at).values() for x in lines], places.tab(AT + at)


@pytest.mark.parametrize("std", ["1", "0"])
@pytest.mark.parametrize("listed", [(21, 23), (23,)])
@pytest.mark.parametrize("at", [65, 895, 910, 1190])
def test_the_lines_with_a_letter_are_the_same_with_and_without_the_stream(again, monkeypatch, at, listed, std, switches):
    """A contract the board does not list itself has the tab's line on the card, with its letter: the stream neither moves nor closes it. One
    the board lists has the board's line, without a letter: that one takes the stream's price, or goes and leaves no letter behind."""
    monkeypatch.setenv("SCOUT_KALSHI_STD_1230", std)
    T = m()["ticker"]
    answers = (streamed(at - 2, m(over="0.80", under="0.23"), m(23)), streamed(at - 2, closed={T: AT + at - 2}), streamed(at - 2, m(status="closed")),
               streamed(at - 2, m(23, over="0.52", under="0.50"), closed={T: AT + at - 2}))
    for answer in answers:
        places = again()
        places.source.doc["markets"][0].update(kn=[rung(n) for n in listed], kr=len(listed))
        ws._SNAP["nba"] = ws._empty()
        ws._build(None, "nba")
        read(1, page(m()))
        before, tab = told(places, monkeypatch, at)
        after, tab_after = told(places, monkeypatch, at, answer)
        assert tab_after["records"] == tab["records"] and tab["records"], answer
        mine = lambda lines: [x for x in lines if x["id"] or x["book"] != "kalshi"]
        assert mine(after) == mine(before), (at, answer)
        assert any(x["book"] == "kalshi" and x["id"] for x in before) == (at < 901 and (21 not in listed or not switches))
        assert not any(x.get("grade") or x.get("side") for x in after if x["book"] == "kalshi" and not x["id"])
        numbers = [x["line"] for x in after if x["book"] == "kalshi"]
        assert len(numbers) == len(set(numbers)) and sum(x["main"] for x in after if x["book"] == "kalshi") <= 1
        now = AT + at
        assert all(cb._still_listed(x, now) for x in mine(after))


def test_what_the_stream_closed_is_gone_everywhere_until_a_newer_sound_reading(again, monkeypatch, switches):
    T = m()["ticker"]
    for answer in (streamed(59, closed={T: AT + 59}), streamed(59, m(status="closed")), streamed(59, m(closes=62))):
        places = again()
        read(1, page(m()))
        hear(monkeypatch, 60, answer)
        assert places.look(70)["row"] is None, answer
        hear(monkeypatch, 130, RuntimeError("down"))                          # not reachable says nothing
        got = places.look(135)
        assert (got["row"], got["304"], got["card"]) == (None, None, None if switches else A), answer
        read(302, page(m(over="0.44", under="0.58")))
        assert places.look(365) == (everywhere(B) if switches else {"tab": B, "row": None, "304": None, "card": B}), answer


def test_a_withdrawal_by_the_list_ends_with_a_newer_sound_streamed_reading_only(places, monkeypatch, switches):
    read(1, page())
    hear(monkeypatch, 60, streamed(0, m()))                                   # heard before the list was read
    got = places.look(65)
    assert got == everywhere(None) if switches else got["tab"] is None        # off: the list ends only what the tab shows
    hear(monkeypatch, 120, streamed(119, m()))
    # off, the unchanged board had the sports service's price at 65: a moved price renews it after five minutes, not at once
    assert places.look(130) == {"tab": None, "row": A, "304": A if switches else SPORTS, "card": A}
    assert places.look(372) == {"tab": None, "row": A, "304": A, "card": A}


def test_every_defect_in_a_streamed_contract_hides_it_on_the_rows_without_a_letter(again, monkeypatch, switches):
    wrong = []
    for change in DEFECTS:
        if "ticker" in change:                                                # it names no contract we hold
            continue
        places = again()
        read(1, page(m()))
        hear(monkeypatch, 60, streamed(59, m(**change)))
        if (got := places.look(65)) != dict(everywhere(None), tab=A, card=None if switches else A):         # the graded tab is the list's alone, to its next read
            wrong.append((change, got))
    assert not wrong, (len(wrong), wrong[:4])


def test_an_empty_live_answer_ends_what_was_streamed_and_a_starting_or_failed_one_does_not(again, monkeypatch):
    for answer, want in ((streamed(119), None), (streamed(119, m(over="0.44", under="0.58"), state="connecting"), B), ({"state": "off", "markets": []}, B),
                         (RuntimeError("down"), B), (None, B)):
        places = again()
        read(1, page(m()))
        hear(monkeypatch, 60, streamed(59, m(over="0.44", under="0.58")))
        hear(monkeypatch, 120, answer)
        assert places.look(130)["row"] == want, answer
    assert bp.kalshi_reading("nba", AT + 1258)[0] and not bp.kalshi_reading("nba", AT + 1260)[0]        # then its own age ends it: 1,200 s


def test_a_time_of_the_future_or_none_is_no_price_and_the_switch_stops_the_look(places, monkeypatch, switches):
    read(1, page(m()))
    hear(monkeypatch, 300, streamed(0, dict(m(over="0.44", under="0.58"), seen=AT + 330), dict(m(23), seen="x"), dict(m(25), seen=True)))
    assert places.look(305) == (everywhere(A) if switches else {"tab": A, "row": SPORTS, "304": SPORTS, "card": A}) and bp.state(P)["stream"] == {}
    monkeypatch.setenv("SPORTS_KALSHI_FEED", "0")
    hear(monkeypatch, 700, streamed(699, m(over="0.44", under="0.58")))
    assert bp.state(P)["stream"] == {}


def test_a_price_only_row_is_returned_as_it_came_by_every_grading_path():
    row = {"price_only": True, "sport": "nhl", "key": "k", "scout": {"units": 0.}, "offer": {"line": 2.5, "over": {"offered": True, "price": .4}}}
    copy = json.loads(json.dumps(row))
    assert ge.view(row) is row and ge.member_row("nhl", row) is row and ge.member_rows("nhl", [row]) == [copy] and row == copy
