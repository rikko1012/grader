"""kalshi-feed-1231: rows of Kalshi's live stream (price_only) take only the room the others leave, and change nothing about them."""
import json
import time

import pytest

import grade_every as g
import supplemental_quotes as sq
from tests.test_comparison_prices_1221 import T, board, isolated, quote, seed  # noqa: F401 - isolated is a fixture

HEAD = b',"comparison_rows":['


def kalshi(line, **more):
    return quote(**dict(dict(sport="wnba", book="kalshi", kind="ask", source_id=f"KX-{line}", line=line, over=.41, under=.62), **more))


def streamed(line, **more):
    return kalshi(line, price_only=True, **dict(dict(over=.52, under=.51), **more))


def attached(monkeypatch, quotes, snap, raw, clock=lambda: T):
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_other", lambda *a: [dict(q) for q in quotes])
    body = sq.attach("wnba", snap, raw, clock)
    c = sq.CACHE["wnba"]
    return body, c[7] or b"", c[8] or b"", c


@pytest.fixture
def slate(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: T)
    *_, r = seed("wnba")
    r.update(history={"l20": {"over": 14, "under": 6, "n": 20}, "avg": 8.}, market_chance={"p_over": .62, "p_under": .38, "sources": 3},
             scout={"side": "over", "grade": "A", "units": 1., "p_side": .64, "p_over": .64, "p_under": .36, "hold": None})
    raw, snap = board(r)
    return raw, snap


def same_start(with_, without):
    """Every byte of the rows that were there, first and in their order; then the added ones."""
    assert without.startswith(HEAD) and with_.startswith(without[:-1])
    rest = with_[len(without) - 1:]
    return json.loads(b"[" + rest.lstrip(b","))


@pytest.mark.parametrize("everything", ["1", "0"])
@pytest.mark.parametrize("n", [5, 29, 30, 31, 49, 50, 51, 90])
def test_the_rows_that_were_there_come_first_whatever_the_limits_leave(monkeypatch, slate, n, everything):
    monkeypatch.setenv("SCOUT_ALL_PROPS", everything)
    monkeypatch.setattr(sq, "CARD_ROWS", 50)
    monkeypatch.setattr(sq, "MAX_ROWS", 30)
    raw, snap = slate
    old = [kalshi(k + .5) for k in range(n)]
    # some at lines the others have, one under an id they have, one that ends within the minute
    new = [streamed(k + .5) for k in range(200, 280)] + [streamed(2.5, source_id="KX-again"), dict(streamed(300.5), source_id="KX-1.5"), streamed(301.5, expires=T + 50)]
    was = attached(monkeypatch, old, snap, raw)
    for quotes in (old + new, new + old, new[::-1] + old):
        now = attached(monkeypatch, quotes, snap, raw)
        most = 50 if everything == "1" else 30
        if everything == "0" and n > 30:
            assert was[0] == now[0] == raw                                      # the board of then, without either
            continue
        cards, shown = same_start(now[1], was[1]), same_start(now[2], was[2])
        assert len(cards) == max(0, min(80, most - n)) and len(shown) == max(0, min(len(cards), 30 - min(n, 30)))
        assert all(x["price_only"] for x in cards + shown) and not {2.5, 300.5, 301.5} & {x["offer"]["line"] for x in cards}
        assert now[3][4] == was[3][4] and now[3][6] == was[3][6] and now[0][:len(raw) - 1] == was[0][:len(raw) - 1]    # and the board is made again no sooner


def test_the_byte_limit_too_keeps_every_row_that_was_there(monkeypatch, slate):
    raw, snap = slate
    old, new = [kalshi(k + .5) for k in range(200)], [streamed(k + .5) for k in range(300, 900)]
    size = len(attached(monkeypatch, old, snap, raw)[1])
    for room in (size + 10, size + 5000):
        monkeypatch.setattr(sq, "MAX_BYTES", room - 2_000_000)
        was, now = (attached(monkeypatch, q, snap, raw) for q in (old, new + old))
        added = same_start(now[1], was[1])
        assert len(now[1]) <= room and bool(added) == (room > size + 1000)


def test_at_full_size_letters_chances_and_stakes_are_the_same(monkeypatch, slate):
    """9,000 rows of the others and 1,200 streamed ones: more than the 7,000 of the cards and the 4,096 of the board; then room for some."""
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    raw, snap = slate
    for n, left in ((9000, 0), (4000, 96)):
        old = [dict(kalshi(k + .5), over=round(.2 + .6 * (k % 97) / 97, 2), under=round(.85 - .6 * (k % 97) / 97, 2)) for k in range(n)]
        new = [streamed(k + .5) for k in range(20000, 21200)]
        was, now = attached(monkeypatch, old, snap, raw), attached(monkeypatch, new + old, snap, raw)
        cards = len(same_start(now[1], was[1]))                                 # 9,000: the byte limit counts first; what it leaves free is filled
        assert (cards == 1200 if n == 4000 else cards < 400) and len(now[1]) <= sq.MAX_BYTES + 2_000_000 and len(same_start(now[2], was[2])) == left

        def members(body):
            g.reset()
            head = g.board_body("wnba", raw, wait=True)
            doc = json.loads(g.board_body("wnba", body, "+", wait=True, cut=len(raw) - 1))
            return head, [json.dumps(r, sort_keys=True) for r in doc["comparison_rows"] if not r.get("price_only")]
        one, two = members(was[0]), members(now[0])
        assert one == two and len(one[1]) == min(n, sq.MAX_ROWS)
        shown = [json.loads(r)["scout"] for r in one[1]]
        assert json.loads(one[0])["records"][0]["scout"]["grade"] and sum(x.get("p_side") is not None for x in shown) > 0 and any(x.get("grade") for x in shown)


def test_no_streamed_price_ends_the_others_answer_sooner(monkeypatch, slate):
    raw, snap = slate
    old = [kalshi(k + .5, expires=T + 250 + k) for k in range(5)]
    was = attached(monkeypatch, old, snap, raw)
    now = attached(monkeypatch, old + [streamed(50.5, expires=T + 200), streamed(51.5, expires=T + 251)], snap, raw)
    assert now[3][6] == was[3][6] == T + 250 and [x["offer"]["line"] for x in same_start(now[1], was[1])] == [51.5]
    alone = attached(monkeypatch, [streamed(50.5, expires=T + 200)], snap, raw)
    assert alone[3][6] == T + 200                                               # nothing else there: its own end counts


def test_a_streamed_price_that_ends_or_breaks_takes_nothing_with_it(monkeypatch, slate):
    raw, snap = slate
    old = [kalshi(k + .5, expires=T + (70 if k == 2 else 600)) for k in range(5)]
    new = [streamed(k + .5, expires=T + 71) for k in range(50, 55)]
    was = attached(monkeypatch, old, snap, raw)
    slow = iter([T] + [T + 65] * 9)                                             # the build took 65 seconds
    now = attached(monkeypatch, old + new, snap, raw, lambda: next(slow))
    slow = iter([T] + [T + 65] * 9)
    late = attached(monkeypatch, old, snap, raw, lambda: next(slow))
    assert now[:3] == late[:3] and now[3][6] == late[3][6] and len(json.loads(now[0])["comparison_rows"]) == 4
    monkeypatch.setattr(sq, "_added", lambda *a: [{"offer": 5}])                # rows nobody can read
    assert attached(monkeypatch, old + new, snap, raw)[0] == was[0]
    monkeypatch.setenv("SCOUT_PRICE_ROWS_KEEP", "0")
    assert attached(monkeypatch, old + new, snap, raw)[2] == attached(monkeypatch, old, snap, raw)[2]


def test_streamed_prices_alone_reach_the_board(monkeypatch, slate):
    raw, snap = slate
    assert [x["price_only"] for x in json.loads(attached(monkeypatch, [streamed(6.5)], snap, raw)[0])["comparison_rows"]] == [True]
