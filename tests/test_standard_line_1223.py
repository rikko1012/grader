"""std-1 (owner, Dec 23 2026: "make sure we are grading off standard line for all sports not demons, goblins or alt lines"): the letter and
the stake belong to a prop's standard line; every other line of the prop keeps its own chance and names that grade. In every sport a letter
counts what its side pays."""
import json

import pytest

import grade_every as g
import slip_quality as sq
import standard_line as sl
from tests.test_grade_every_1223 import NOW, body, on, read, row  # noqa: F401 (`on` is the module's own fixture)

ALL = ("cs2", "lol", "dota", "valorant", "cod", "nba", "wnba", "nfl", "cbb", "cfb", "mlb", "nhl", "soccer", "tennis")
LETTERS = ("A+", "A", "A-", "B+", "B", "B-", "C")


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    for k in ("SCOUT_STD_LINE", "SCOUT_LETTER_PAYS", "SCOUT_NEWSPORT_HONEST", "SCOUT_NEWSPORT_PAID", "SCOUT_CFB_HALF"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_CBB_WIDTH", "0")               # college basketball's own chances: tests/test_grade_every_ap3_1223.py


def own(p, grade, side="over", units=1.0, **kw):
    po = p if side == "over" else 1 - p
    return {"side": side, "grade": grade, "units": units, "p_side": p, "p_over": po, "p_under": 1 - po, "p_push": 0.0, "projection": 12.0,
            "hold": None, "stake_reason": "Grade", **kw}


def at(n, line, app="prizepicks", kind="standard", scout=None, over=1.0, under=1.0, sport="nba", ask=None, **kw):
    r = row(n, line=line, app=app, sport=sport, scout=scout, over=over, under=under, **kw)
    r["market"] = dict(r["market"], line_type=kind)
    if ask:
        r["offer"].update({s: {"offered": True, "payout": None, "price": None, "ask": a} for s, a in zip(("over", "under"), ask)})
    return r


def board(*rows, sport="nba"):
    g.reset()
    return read(g.board_body(sport, body(*rows, sport=sport)))


def lines(*rows):
    return sl.Lines([sl.entry(r) for r in rows])


# ------------------------------------------------------------------------------------------------------ which line is the standard one
def test_goblins_demons_and_alternates_are_side_lines_and_prizepicks_names_its_own():
    rows = [at(1, 6.5), at(2, 4.5, kind="goblin"), at(3, 8.5, kind="demon"), at(4, 7.5, kind="alternate")]
    got = lines(*rows)
    assert got.at == ("prizepicks", 6.5) and [got.side(sl.entry(r)) for r in rows] == [False, True, True, True]


def test_of_several_underdog_numbers_the_one_nearest_even_is_standard():
    rows = [at(1, 19.5, "underdog", over=1.05, under=.91), at(2, 18.5, "underdog"), at(3, 22.5, "underdog", over=1.8, under=.6)]
    got = lines(*rows)
    assert got.at == ("underdog", 18.5) and [got.side(sl.entry(r)) for r in rows] == [True, False, True]
    one = lines(at(1, .5, "underdog", over=1.4, under=.62))   # its only number, whatever it pays
    assert one.at == ("underdog", .5) and not one.side(sl.entry(at(1, .5, "underdog", over=1.4, under=.62)))


def test_an_exchange_ladder_that_calls_every_rung_standard():
    """Live, Dec 23: Kingston Flemings, assists: 5.5, 6.5 and 7.5 at Polymarket, all "standard"; PrizePicks 6.5."""
    rungs = [at(n, x, "polymarket", ask=a) for n, x, a in ((1, 5.5, (.62, .42)), (2, 6.5, (.47, .57)), (3, 7.5, (.36, .68)))]
    got = lines(at(9, 6.5), *rungs)
    assert [got.side(sl.entry(r)) for r in rungs] == [True, False, True]
    alone = lines(*rungs)                                    # no app line: the rung nearest even
    assert alone.at == ("polymarket", 6.5) and [alone.side(sl.entry(r)) for r in rungs] == [True, False, True]


def test_a_books_own_main_line_near_even_is_standard_and_a_far_price_is_not():
    pp = at(1, 12.5)
    near, far = at(2, 13.5, "betrivers", ask=(.48, .56)), at(3, 2.5, "betrivers", ask=(.70, .34), player="p2")
    assert not lines(pp, near).side(sl.entry(near))
    assert lines(at(1, 3.5, player="p2"), far).side(sl.entry(far))
    assert not lines(far).side(sl.entry(far))                # the only line of its prop


def test_a_books_alternate_at_the_standard_number_is_that_line():
    pp, same, off = at(1, 2.5), at(2, 2.5, "bovada", "alternate", ask=(.5, .55)), at(3, 3.5, "bovada", "alternate", ask=(.5, .55))
    got = lines(pp, same, off)
    assert not got.side(sl.entry(same)) and got.side(sl.entry(off))


def test_one_side_only_beside_a_standard_line_and_alone():
    pp, more = at(1, 3), at(2, 2.5, "underdog", "over only", under=None)
    assert lines(pp, more).side(sl.entry(more))
    assert not lines(at(1, 2.5), more).side(sl.entry(more))  # the same number
    assert not lines(more).side(sl.entry(more))              # the prop exists that way only
    two = [at(1, 1.5, "draftkings", "over only", under=None, over=None), at(2, 2.5, "draftkings", "over only", under=None, over=None)]
    for r, price in zip(two, (1.25, 1.9)):
        r["offer"]["over"] = {"offered": True, "payout": None, "price": price}
        r["scout"] = own(1 / price, None)
    got = lines(*two)
    assert got.at == ("draftkings", 2.5) and got.side(sl.entry(two[0]))


def test_a_comparison_lists_alternate_is_only_a_placeholder():
    r = dict(at(2, 6.5, "novig", "alternate", ask=(.5, .53)), comparison_only=True)
    far = dict(at(3, 9.5, "novig", "alternate", ask=(.2, .83)), comparison_only=True)
    got = lines(at(1, 6.5), r, far)
    assert not sl.named(r) and not got.side(sl.entry(r)) and got.side(sl.entry(far))


def test_rows_without_a_number_or_a_price_break_nothing():
    odd = at(1, 6.5)
    odd["offer"]["line"] = None
    assert sl.entry(odd) is None and lines(odd).at is None and not lines(odd).side(None)
    bare = at(2, 6.5, "kalshi")
    bare["offer"].update(over={"offered": True}, under={"offered": True})
    assert sl.gap(bare) is None and lines(bare).at == ("kalshi", 6.5)


def test_a_later_list_joins_and_changes_nothing_already_known():
    got = lines(at(1, 6.5), at(2, 6.5, "underdog"))
    before = got.main
    got.more([sl.entry(at(3, 7.5, "novig", ask=(.3, .73))), sl.entry(at(4, 6.5, "novig", ask=(.5, .53))), sl.entry(at(5, 9.5))])
    assert got.main == dict(before, novig=(6.5,)) and got.main is not before and got.at == ("prizepicks", 6.5)


# ------------------------------------------------------------------------------------------------------------ what the board shows
@pytest.mark.parametrize("sport", ALL)
def test_no_sport_grades_a_goblin_a_demon_or_an_alternate(sport):
    """The model's own letters and the ones made here alike, also where the side line comes before its standard line in the answer."""
    rows = [at(1, 4.5, kind="goblin", scout=own(.81, "A+", units=3.0), sport=sport), at(2, 8.5, kind="demon", scout=own(.7, "A", "under"), sport=sport),
            at(3, 7.5, "polymarket", scout=own(.685, "A", "under"), ask=(.34, .68), sport=sport), at(4, 5.5, "bovada", "alternate", ask=(.6, .45), sport=sport),
            at(5, 6.5, scout=own(.6, "B"), sport=sport), at(6, 9.5, "underdog", over=2.4, under=.5, sport=sport), at(7, 6.5, "underdog", sport=sport)]
    out = board(*rows, sport=sport)
    grade = out["o5"]["scout"]["grade"]
    assert grade == "B" and out["o5"]["scout"]["units"] > 0
    for k in ("o1", "o2", "o3", "o4", "o6"):
        s = out[k]["scout"]
        assert s["grade"] is None and s["units"] is None and "units_model" not in s and s["stake_reason"] is None, k
        assert s["std"] == {"line": 6.5, "grade": "B"} and s["hold"]["short"] == "Graded at 6.5 \u00b7 B" and s["side"] in ("over", "under") and s["p_side"] > 0
    assert out["o1"]["scout"]["p_side"] == .81 and out["o7"]["scout"].get("std") is None and out["o7"]["scout"]["grade"]


def test_a_prop_that_exists_as_a_goblin_only_never_gets_a_letter(monkeypatch):
    def rows():
        return (at(1, 4.5, kind="goblin", scout=own(.81, "A+", units=3.0), sport="soccer"),
                at(2, 9.5, kind="demon", sport="soccer", player="p2",
                   history={"l20":{"over":4, "under":16, "n":20}, "avg":6.}))
    missing = board(at(2, 9.5, kind="demon", sport="soccer", player="p2"), sport="soccer")["o2"]["scout"]
    assert missing["grade"] is None and missing["p_side"] is None and missing["units"] == 0
    for r in board(*rows(), sport="soccer").values():         # one-1 (Dec 24): no letter and no stake at all
        assert r["scout"]["grade"] is None and r["scout"]["units"] is None and r["scout"]["std"] == {"line": None, "grade": None} and r["scout"]["p_side"]
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "0")
    out = board(*rows(), sport="soccer")
    a, b = out["o1"]["scout"], out["o2"]["scout"]
    assert (a["grade"], a["units"], a.get("std")) == ("Lean", .5, None) and b["grade"] in ("Lean", "D") and 0 < b["units"] <= .5


def test_a_side_lines_price_does_not_steer_the_grade_where_the_standard_line_has_one():
    rung = at(3, 7.5, "polymarket", ask=(.36, .68), market_chance={"p_over": .35, "p_under": .65, "sources": 3})
    undated = board(at(1, 6.5), rung)["o1"]["scout"]
    assert undated.get("p_side") is None and undated.get("units") == 0
    rung["offer"].update(seen_at=NOW-5, expires_at=NOW+120)
    ud = at(2, 5.5, "underdog", over=.9, under=1.1)
    a = board(at(1, 6.5), ud, rung)["o1"]["scout"]
    b = board(at(1, 6.5), ud)["o1"]["scout"]
    assert a["p_side"] == b["p_side"] and a["side"] == b["side"]
    alone = board(at(1, 6.5), rung)["o1"]["scout"]            # the only price there is still counts
    assert alone["ap"] == "books"


def test_the_card_the_line_list_and_the_apps_tab_read_as_the_board():
    pp, rung = at(1, 6.5, scout=own(.6, "B")), at(2, 7.5, "polymarket", scout=own(.685, "A", "under"), ask=(.34, .68))
    out = board(pp, rung)["o2"]["scout"]
    assert g.member_row("nba", rung)["scout"] == out
    line = {"platform": "polymarket", "row_id": "o2", "scout_side": "under", "p_side": .685, "grade": "A"}
    doc = json.loads(g.card_body("nba", "polymarket", "o2", json.dumps({"record": rung, "forecast": {"grade": "A", "p_side": .685}, "books": [line]}).encode()))
    assert doc["record"]["scout"] == out and doc["forecast"]["grade"] is None and doc["books"][0]["grade"] is None
    tab = [at(n, x, "novig", "alternate", ask=a) for n, x, a in ((11, 6.5, (.5, .53)), (12, 9.5, (.2, .83)))]
    got = read(g.board_body("nba", body(*tab), "novig"))
    assert got["o11"]["scout"]["grade"] and got["o12"]["scout"]["std"] == {"line": 6.5, "grade": "B"}


def test_the_price_lists_follow_the_board():
    pp = at(1, 6.5, scout=own(.6, "B"))
    base = g.board_body("nba", body(pp))
    more = [dict(at(n, x, "novig", "alternate", ask=a, scout=None), comparison_only=True) for n, x, a in ((11, 9.5, (.2, .83)), (12, 6.5, (.5, .53)))]
    doc = json.loads(base)
    full = json.dumps(dict(doc, novig_rows=more), separators=(",", ":")).encode()
    out = {r["offer"]["offer_id"]: r["scout"] for r in json.loads(g.tail_body("nba", base, full, wait=True))["novig_rows"]}
    assert out["o11"]["std"]["line"] == 6.5 and out["o11"]["grade"] is None and out["o12"]["grade"] and not out["o12"].get("std")


# ------------------------------------------------------------------------------------------------------------- what the side pays
@pytest.mark.parametrize("sport", ALL)
def test_a_letter_counts_what_its_side_pays_in_every_sport(sport):
    """Live, Dec 23: 'Under 0.5 goals' at 0.62x was an A+ with 3 units; 246 of 275 NBA letters on Underdog sat on sides paying about 0.84x."""
    out = board(at(1, .5, "underdog", scout=own(.752, "A+", "under", 3.0), over=1.5, under=.62, sport=sport),
                at(2, .5, scout=own(.752, "A+", "under", 3.0), sport=sport, player="p2"),
                at(3, .5, "underdog", scout=own(.752, "A+", "under", 3.0), sport=sport, player="p3"), sport=sport)
    low, pp, ud = (out[k]["scout"] for k in ("o1", "o2", "o3"))
    assert (low["grade"], low["units"], low["units_model"], low["pays_less"], low["p_side"]) == ("Lean", .5, 3.0, True, .752)
    assert "pays less than a standard pick" in low["stake_reason"]
    for s in (pp, ud):
        assert s["grade"] == "A+" and "pays_less" not in s and s["units"] == (.5 if sport == "cfb" else 3.0)


def test_a_longer_payout_never_raises_a_letter_and_a_books_short_price_lowers_it():
    long = board(at(1, 6.5, "underdog", scout=own(.58, "B"), over=1.3, under=.7))["o1"]["scout"]
    short = board(at(1, 6.5, "polymarket", scout=own(.61, "A", "under"), ask=(.45, .6)))["o1"]["scout"]
    assert long["grade"] == "B" and "pays_less" not in long and (short["grade"], short["pays_less"]) == ("C", True) and short["units"] < 1.0


# ----------------------------------------------------------------------------------------------------------- slips and tracked picks
def test_auto_build_reads_the_boards_letters():
    recs = [at(1, 6.5, scout=own(.6, "B")), at(2, 7.5, "underdog", scout=own(.6, "A"), over=.84, under=1.1),
            at(3, 8.5, kind="demon", scout=own(.62, "A")), at(4, 6.5, "underdog", scout=own(.6, "B"), player="p2")]
    keep = json.dumps(recs)
    out = g.for_slips("nba", recs)
    assert out[0] is recs[0] and out[3] is recs[3] and json.dumps(recs) == keep
    assert (out[1]["scout"]["grade"], out[1]["scout"]["paid_from"], out[1]["scout"].get("hold")) == ("Lean", "A", None)
    assert out[2]["scout"]["grade"] is None and out[2]["scout"]["hold"]["code"] == "std_line"


def test_a_pick_that_only_pays_less_waits_in_the_reserve_and_a_side_line_nowhere():
    from datetime import datetime, timezone
    now = datetime.fromtimestamp(NOW, timezone.utc)
    legs, why, spare = [], {}, []
    recs = [at(1, 6.5, "underdog", scout=own(.6, "A"), over=.84, under=1.1), at(2, 8.5, kind="demon", scout=own(.66, "A"), player="p3"),
            at(3, 6.5, scout=own(.6, "B"), player="p3"), at(4, 8.5, kind="demon", scout=own(.66, "A"), player="p2")]
    for r in recs:
        r["player"].update(team="BOS", team_abbr="BOS")
    legs, why = sq.pool(g.for_slips("nba", recs), now=now, research_ok=True, reserve=spare)
    assert [l["row_id"] for l in legs] == ["o3"] and [(l["row_id"], l["reserve"], l["grade"]) for l in spare] == [("o1", "grade", "Lean")]
    assert why == {"grade": 1, "held": 2}                    # the demon beside its standard line, and one that is all its prop has: neither has a letter


def test_a_tracked_pick_keeps_what_the_member_saw():
    pay = {"on_side": True, "scout_side": "under", "grade": "A", "units": 1.0, "displayed_p": .685, "stake_reason": "x"}
    pp, rung = at(1, 6.5, scout=own(.6, "B")), at(2, 7.5, "underdog", kind="alternate", scout=own(.685, "A", "under"), over=1.5, under=.6)
    board(pp, rung)
    got = g.receipt("nba", pay, rung)
    assert (got["grade"], got["units"], got["displayed_p"]) == (None, 0.0, .685) and "standard line, 6.5" in got["stake_reason"]
    assert g.receipt("nba", dict(pay, scout_side="over", grade="B"), pp)["grade"] == "B"


# ------------------------------------------------------------------------------------------------------------------- the ways back
def test_switched_off_every_row_is_the_one_of_before(monkeypatch):
    rows = [at(1, 4.5, kind="goblin", scout=own(.61, "A")), at(2, 6.5, scout=own(.6, "B")),
            at(3, 7.5, "underdog", scout=own(.685, "A", "under"), over=1.4, under=.7)]
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "0")
    monkeypatch.setenv("SCOUT_STD_LINE", "0")
    monkeypatch.setenv("SCOUT_LETTER_PAYS", "0")
    g.reset()
    b = body(*rows)
    assert g.board_body("nba", b) is b or read(g.board_body("nba", b)) == read(b)
    assert g.for_slips("nba", rows) is rows
    monkeypatch.setenv("SCOUT_STD_LINE", "1")
    out = board(*rows)
    assert out["o1"]["scout"]["std"]["line"] == 6.5 and out["o3"]["scout"]["grade"] == "A"          # only the line rule
    monkeypatch.setenv("SCOUT_STD_LINE", "0")
    monkeypatch.setenv("SCOUT_LETTER_PAYS", "1")
    out = board(*rows)
    assert out["o1"]["scout"]["grade"] == "A" and out["o3"]["scout"]["grade"] == "Lean"             # only the payout rule
