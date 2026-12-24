"""lp-1 (grade_every): football's longest plays are read as yards at their typical game, and a card names the book prices a chance holds."""
import json

import pytest

import grade_every as g
import workspace_sports as ws
from tests.test_grade_every_1223 import body, hist, on, read, row  # noqa: F401 (on: the module's autouse fixture)
from tests.test_n4_split_push_hub_1203 import X_LEAN, _ws_doc

LONG = ("longest_reception", "longest_rush", "longest_completion")


def one(r, sport):
    return read(g.board_body(sport, body(r)))["o1"]["scout"]


@pytest.mark.parametrize("sport", ["nfl", "cfb"])
@pytest.mark.parametrize("stat", LONG)
def test_a_longest_play_is_read_as_one_long_play(sport, stat):
    for line in (4.5, 9.5, 17.5, 24.5, 37.5):
        assert g.spread(sport, stat, line) == g._interp(g._YARDS, line) >= 1.4 * g._interp(g._COUNT, line)
        even = line / g.LONGEST[stat]                        # the average whose typical game is this line: no side
        assert g._over(even, line, sport, stat, "") == pytest.approx(.5) and g.typical(even, line, sport, stat, "") == pytest.approx(line)
        assert g._over(line, line, sport, stat, "") < .5     # an average on the line is an Under
        for p in (.3, .45, .5, .58, .7):
            c = g._centre(p, line, sport, stat, "")
            mid = c * g.LONGEST[stat]
            assert mid == pytest.approx(line, abs=1e-4) if p == .5 else (mid > line) == (p > .5)
            if p <= .5:                                      # above the line the spread is read at the average, as for every stat
                assert g._over(c, line, sport, stat, "") == pytest.approx(p, abs=.002)


def test_an_average_just_over_the_line_is_no_over_with_a_letter(monkeypatch):
    r = lambda: row(1, sport="nfl", stat="longest_reception", line=19.5, history=hist(9, 11, 21.0))
    s = one(r(), "nfl")
    assert s["side"] == "under" and s["projection"] < 19.5 and s["grade"] == "Lean"
    monkeypatch.setenv("SCOUT_LONGEST", "0")
    g.reset()
    assert one(r(), "nfl")["side"] == "over"


def test_the_switch_gives_the_old_numbers_back(monkeypatch):
    monkeypatch.setenv("SCOUT_LONGEST", "0")
    for stat in LONG:
        assert g.spread("nfl", stat, 19.5) == g._interp(g._COUNT, 19.5)
        assert g.typical(21., 19.5, "nfl", stat, "") == 21. and g._counts(5.5, "nfl", stat, "")
        assert g._centre(.5, 19.5, "nfl", stat, "") == pytest.approx(19.5)


@pytest.mark.parametrize("sport,stat,label,line", [("nfl", "rec_yds", "Receiving Yards", 44.5), ("nfl", "receptions", "Receptions", 4.5), ("nba", "points", "Points", 24.5),
                                                   ("nfl", "pp_combo_longest fg made yds (combo)", "Longest FG Made Yds (Combo)", 49.5), ("cfb", "rush_yds", "Rushing Yards", 60.5)])
def test_every_other_stat_reads_as_before(monkeypatch, sport, stat, label, line):
    f = lambda: (g.spread(sport, stat, line, label), g._over(line * 1.1, line, sport, stat, label), g._centre(.56, line, sport, stat, label), g.typical(line, line, sport, stat, label))
    now = f()
    monkeypatch.setenv("SCOUT_LONGEST", "0")
    assert f() == now


def published(books, detail, **kw):
    v = {"kind": "k", "label": "l", "detail": detail}
    if books is not None:
        v["books"] = books
    return row(1, line=24.5, market={"p_over": .5, "p_under": .5, "sources": 3},
               scout=dict({"side": "under", "grade": "Lean", "units": 0.0, "p_side": .525, "p_over": .475, "p_under": .525, "projection": 20.2, "hold": None, "validation": v}, **kw))


@pytest.mark.parametrize("books,start", [(3, "Our model and 3 book prices on this prop, weighed together."), (1, "Our model and 1 book price on this prop, weighed together."),
                                         (None, "Our model's chance at this line."), (0, "Our model's chance at this line.")])
@pytest.mark.parametrize("detail,end", [("Grader grade. Stakes remain 0.", ""), ("No stake: the market prices this side at least as highly.", " The books price this side at least as high."),
                                        ("Decided results only (pushes return). No stake.", " It counts decided results only: a push gives the pick back.")])
def test_the_card_names_the_prices_only_where_the_chance_holds_them(books, start, detail, end):
    r = published(books, detail)
    s = one(r, "nba")
    assert s["validation"]["detail"] == start + end
    plain = one(published(None, detail), "nba")
    assert {k: v for k, v in s.items() if k != "validation"} == {k: v for k, v in plain.items() if k != "validation"}      # words only


def test_another_app_at_that_line_says_the_same():
    a, b = published(3, "Grader grade. Stakes remain 0."), row(2, app="prizepicks", line=24.5)
    out = read(g.board_body("nba", body(a, b)))
    assert out["o2"]["scout"]["validation"]["detail"].startswith("Our model and 3 book prices on this prop, weighed together.")
    assert out["o2"]["scout"]["p_side"] == out["o1"]["scout"]["p_side"]


@pytest.mark.parametrize("ca,books", [({"mode": "M"}, 3), ({"mode": "S"}, None), ({"mode": "L"}, None), ({"mode": "M", "calfb": "identity"}, None), (None, None)])
def test_only_a_chance_made_with_prices_is_marked(monkeypatch, ca, books):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    doc, m, q = _ws_doc(dict(X_LEAN))
    plain = ws.record_of("nba", doc, m, dict(q), {})[0]
    rec = ws.record_of("nba", doc, m, dict(q, ca=dict(ca, po=.60, pu=.40, pp=0.0, f="f1", v="x")) if ca else dict(q), {})[0]
    assert rec["scout"]["validation"].pop("books", None) == books and "books" not in plain["scout"]["validation"]
    assert rec["scout"]["p_side"] == plain["scout"]["p_side"] and json.dumps(rec["market_chance"]) == json.dumps(plain["market_chance"])


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2), (2, 1, 0), (2, 0, 1)])
def test_the_count_belongs_to_the_chance_beside_it(order):
    """Each app's row leaves its own price out: at one line one chance holds 2 prices and another 3. A row without a chance of its own shows one
    of them with that chance's count, never the largest count seen."""
    def app(n, name, over, books):
        r = published(books, "Grader grade. Stakes remain 0.", p_side=1 - over, p_over=over, p_under=1 - over)
        r["offer"].update(platform=name, platform_label=name.title(), offer_id=f"o{n}")
        return r
    held = {.48: 2, .46: 3}
    rows = [app(1, "novig", .48, 2), app(2, "prizepicks", .46, 3), row(3, app="underdog", line=24.5)]
    s = read(g.board_body("nba", body(*(rows[i] for i in order))))["o3"]["scout"]
    n = held[round(s["p_over"], 2)]
    assert s["validation"]["detail"].startswith(f"Our model and {n} book prices on this prop, weighed together."), (s["p_over"], s["validation"]["detail"])


def test_the_words_have_their_own_switch(monkeypatch):
    rows = lambda: body(published(3, "Grader grade. Stakes remain 0."), row(2, app="prizepicks", line=24.5))
    now = read(g.board_body("nba", rows()))
    monkeypatch.setenv("SCOUT_PRICES_SAID", "0")
    g.reset()
    old = read(g.board_body("nba", rows()))
    for k in ("o1", "o2"):
        assert old[k]["scout"]["validation"]["detail"].startswith("Our model's chance at this line.")
        assert {a: b for a, b in old[k]["scout"].items() if a != "validation"} == {a: b for a, b in now[k]["scout"].items() if a != "validation"}
    f = lambda: g._basis("model+books", {"books": 2, "book": True}, row(1), "over", .55, None)
    assert f() == "Our model and 2 book prices at this line, averaged."
    monkeypatch.delenv("SCOUT_PRICES_SAID")
    assert f() == "Our model and 2 book prices on this prop, weighed together."


@pytest.mark.parametrize("sport", ["cfb", "nfl"])
@pytest.mark.parametrize("stat", LONG)
def test_a_one_sided_longest_play_keeps_its_projection(monkeypatch, sport, stat):
    """Its chance comes from what the line pays: read back with the wide table the projection fell far under the player's usual game."""
    r = lambda: row(1, sport=sport, stat=stat, line=36.5, under=None, history=hist(10, 10, 49.9))
    now = one(r(), sport)
    monkeypatch.setenv("SCOUT_LONGEST", "0")
    g.reset()
    old = one(r(), sport)
    assert now["ap"] == "share" and now["p_over"] < .5 and now == old and 30 < now["projection"] < 36.5
