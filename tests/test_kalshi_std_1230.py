"""std-3 (Dec 30, 2026): a Kalshi contract at a number that is no other app's or sportsbook's standard shows its chance and no letter, and the
tab and the card say one letter for one contract. A letter only goes down or away; a chance, another app's row, the board and the slip pool
never move. Made-up names. Both shapes were found on the NBA board of that day."""
import json

import pytest

import card_books as cb
import grade_every as g
import standard_line as sl
from tests.test_grade_every_1223 import body, on, read  # noqa: F401
from tests.test_standard_line_1223 import at, defaults, own  # noqa: F401


def rung(n, line, asks, scout=None, **kw):
    """A contract as the Kalshi tab lists it: a price in dollars a side."""
    r = at(n, line, "kalshi_props", scout=scout, **kw)
    r["offer"].update(over={"offered": True, "payout": None, "price": asks[0]}, under={"offered": True, "payout": None, "price": asks[1]})
    return r


def carded(r):
    return dict(r, offer=cb._as_exchange(r["offer"], "kalshi"))


def show(others, rungs, first="tab"):
    """({number: scout on the tab}, {number: scout on the card}), whichever of the two is made first."""
    g.reset()
    g.board_body("nba", body(*others), wait=True)
    tab = lambda: {r["offer"]["line"]: r["scout"] for r in read(g.board_body("nba", body(*rungs), "kalshi_props", wait=True)).values()}
    card = lambda: {r["offer"]["line"]: r["scout"] for r in g.member_rows("nba", [carded(r) for r in rungs])}
    if first == "tab":
        t = tab()
        return t, card()
    c = card()
    return tab(), c


def letters(got):
    return {k: s["grade"] for k, s in got.items()}


HIGH = own(.59, "B", "under")                                                 # near even by our chance, far by the contract's price
APP = [at(1, 5.0, scout=own(.53, "Lean", units=.5))]                          # PrizePicks at a whole number
BOOK = [at(1, 2.5, kind="demon", under=None, scout=own(.43, None)), at(2, 1.5, "bovada", over=1.95, under=1.8, scout=own(.52, "Lean", "under", .5))]


@pytest.fixture(autouse=True)
def _switched_on(monkeypatch):
    """What this file describes is behind the owner's switches, which are off unless he sets them to 1."""
    monkeypatch.setenv("SCOUT_KALSHI_STD_1230", "1")


@pytest.fixture(params=("tab", "card"))
def first(request):
    return request.param


def test_the_two_letters_of_the_day_are_gone(first, monkeypatch):
    far = [rung(8, 9.5, (.33, .70), HIGH)]                                    # 4.5 was withdrawn: 9.5 is the ladder's only number left
    book = [rung(8, 3.5, (.36, .67), own(.86, "A", "under"))]                 # no PrizePicks or Underdog standard, a sportsbook at 1.5
    for others, ladder in ((APP, far), (BOOK, book)):
        line = ladder[0]["offer"]["line"]
        with monkeypatch.context() as m:
            m.setenv("SCOUT_KALSHI_STD_1230", "0")
            before = show(others, ladder, first)
        assert letters(before[0])[line] or letters(before[1])[line]           # one of the two showed a letter
        after = show(others, ladder, first)
        for was, now in zip(before, after):
            assert now[line]["grade"] is None and not now[line]["units"]
            assert now[line]["p_over"] == was[line]["p_over"] and now[line]["side"] == was[line]["side"]


def test_a_number_another_app_or_a_sportsbook_stands_at_keeps_its_letter(first):
    others = [at(1, 11.5, scout=own(.6, "B")), at(2, 12.5, "betrivers", over=1.95, under=1.85, scout=own(.6, "B", "under"))]
    ladder = [rung(7, 11.5, (.50, .53), own(.6, "B")), rung(8, 13.5, (.45, .58), own(.6, "B", "under"))]
    tab, card = show(others, ladder, first)
    assert letters(tab) == letters(card) and letters(tab)[11.5] and letters(tab)[13.5] is None
    tab, card = show(others, [rung(8, 12.5, (.49, .54), own(.6, "B", "under"))], first)      # the sportsbook's own main number
    assert letters(tab) == letters(card) and letters(tab)[12.5]


def test_beside_a_whole_number_the_contracts_next_to_it_count(first):
    for line, kept in ((4.5, True), (5.5, True), (6.5, False), (3.5, False)):
        tab, card = show(APP, [rung(8, line, (.51, .52), own(.6, "B"))], first)
        assert letters(tab) == letters(card) and bool(letters(tab)[line]) is kept, line
    tab, card = show(APP, [rung(8, 4.5, (.33, .70), own(.6, "B"))], first)     # its own price is far from even
    assert letters(tab) == letters(card) == {4.5: None}
    lines = sl.Lines([sl.entry(at(1, 5.0)), sl.entry(at(2, 5.5, "underdog"))])
    assert lines.halves() == {5.5}                                            # Underdog names the half number: 4.5 is not it


EVEN = [(.50, .50), (.49, .54), (.42, .63), (.63, .42), (.60, .45), (.50, .55), (.60, .60), (.70, .50), (.50, .70), (.71, .49), (.4801, .7199)]
FAR = [(.39, .61), (.32, .71), (.4199, .6301), (.6301, .4199), (.30, .75), (.73, .47), (.35, .85),       # up to 1.20 together, far from even
       (.60, .6001), (.50, .7001), (.60, .61), (.32, .89), (.33, .91), (.70, .60), (.85, .36), (.65, .65),     # more than 1.20: no price at all
       (.50, None), (None, .53), (.50, 0), (0, .53), (0, 0), (.50, 1), (1, .53), (None, None), (.50, "x"), (.50, float("nan"))]


def test_beside_a_whole_number_only_a_usable_even_price_pair_keeps_the_letter(first, monkeypatch):
    """Dec 30: .32 / .89 beside PrizePicks' 5 fell back to our own 56% and kept a B on tab and card."""
    chances = [own(.56, "B"), own(.60, "B", "under"), own(.52, "Lean", units=.5)]
    for asks in EVEN + FAR:
        for scout in chances:
            for line in (4.5, 5.5):
                r = rung(8, line, asks, scout)
                for k, v in zip(("over", "under"), asks):
                    r["offer"][k]["offered"] = v is not None
                with monkeypatch.context() as old:
                    old.setenv("SCOUT_KALSHI_STD_1230", "0")
                    before = show(APP, [r], first)
                tab, card = show(APP, [r], first)
                assert letters(tab) == letters(card), (asks, line)
                if asks in FAR:
                    assert letters(tab)[line] is None, (asks, line)
                else:
                    assert letters(tab)[line], (asks, line)
                for was, now in zip(before, (tab, card)):
                    assert (now[line]["p_over"], now[line]["side"]) == (was[line]["p_over"], was[line]["side"])
                    assert was[line]["grade"] or not now[line]["grade"]


def test_the_shared_rule_for_every_other_app_keeps_its_fallback():
    wide = at(1, 4.5, "polymarket", ask=(.32, .89), scout=own(.56, "B"))
    assert round(sl.gap(wide), 4) == .06 and sl.entry(wide)[4] == sl.gap(wide)
    assert not sl.Lines([sl.entry(at(2, 5.0))]).side(sl.entry(wide))


def test_a_prop_nobody_else_has_keeps_one_letter_on_tab_and_card(first, monkeypatch):
    other = [at(1, 20.5, player="p9", scout=own(.6, "B"))]
    ladder = [rung(7, 9.5, (.72, .31), own(.62, "B")), rung(8, 14.5, (.50, .53), own(.55, "Lean")), rung(9, 19.5, (.30, .73), own(.6, "B", "under"))]
    monkeypatch.setenv("SCOUT_KALSHI_STD_1230", "0")
    was = letters(show(other, ladder, first)[0])
    monkeypatch.setenv("SCOUT_KALSHI_STD_1230", "1")
    tab, card = show(other, ladder, first)
    assert letters(tab) == letters(card)
    assert any(was.values()) and all(v in (None, was[k]) for k, v in letters(tab).items())


def test_a_ladder_only_kalshi_has_where_tab_and_card_picked_two_rungs(first):
    """Live, Dec 31: the tab stood at 3.5 by our own chance, the card at 1.5 by the prices, and each kept its letter."""
    other = [at(1, 20.5, player="p9", scout=own(.6, "B"))]
    for asks in (((.50, .53), (.72, .31)), ((.72, .31), (.50, .53)), ((.40, .63), (.30, .73))):
        ladder = [rung(7, 1.5, asks[0], own(.70, "A")), rung(8, 3.5, asks[1], own(.51, "Lean", "under", .5))]
        tab, card = show(other, ladder, first)
        assert letters(tab) == letters(card), asks


def test_a_prop_the_board_lists_without_a_number_of_its_own(first):
    """Live, Dec 31: PrizePicks had only a goblin, so a card went by the row's own letter and the tab worked one out from the ladder."""
    goblin = [at(1, 3.5, kind="goblin", under=None, scout=own(.49, None))]
    for a, b in ((own(.571, "Lean", units=.5), own(.509, None, "under", None)), (own(.571, None, units=None), own(.60, "B", "under"))):
        tab, card = show(goblin, [rung(7, 1.5, (.88, .14), a), rung(8, 3.5, (.59, .45), b), rung(9, 5.5, (.31, .74), own(.55, None, "under", None))], first)
        assert letters(tab) == letters(card)


def test_a_letter_only_goes_down_or_away_and_no_stake_or_chance_moves(first, monkeypatch):
    rank = lambda s: g.RANK.index(s) if s else 99
    for others in (APP, BOOK, [at(1, 9.5, scout=own(.6, "B"))], [at(1, 9.5, "underdog", scout=own(.6, "B")), at(2, 10.5, "fanduel", over=1.9, under=1.9)], []):
        others = others or [at(1, 20.5, player="p9")]
        for asks in ((.33, .70), (.50, .53), (.70, .33)):
            for scout in (own(.62, "B"), own(.70, "A", "under"), own(.52, "Lean", units=.5), own(.48, None)):
                ladder = [rung(5 + i, n, asks, scout) for i, n in enumerate((4.5, 9.5, 10.5))]
                with monkeypatch.context() as m:
                    m.setenv("SCOUT_KALSHI_STD_1230", "0")
                    before = show(others, ladder, first)
                after = show(others, ladder, first)
                assert letters(after[0]) == letters(after[1]), (others, asks, scout, after)
                for was, now in zip(before, after):
                    for k in was:
                        assert rank(now[k]["grade"]) >= rank(was[k]["grade"])
                        assert (now[k]["p_over"], now[k]["side"]) == (was[k]["p_over"], was[k]["side"])
                        assert (now[k]["units"] or 0) <= (was[k]["units"] or 0)


def test_other_apps_the_board_and_the_slip_pool_are_untouched(monkeypatch):
    others = BOOK + [at(5, 3.5, "polymarket", ask=(.36, .67), scout=own(.86, "A", "under")), at(6, 3.5, "kalshi", ask=(.36, .67), scout=own(.86, "A", "under"))]
    ladder = [rung(8, 3.5, (.36, .67), own(.86, "A", "under"))]

    def all_of():
        g.reset()
        a = g.board_body("nba", body(*others), wait=True)
        g.board_body("nba", body(*ladder), "kalshi_props", wait=True)
        return a, g.member_rows("nba", others), json.dumps(g.for_slips("nba", others + ladder), sort_keys=True)
    new = all_of()
    monkeypatch.setenv("SCOUT_KALSHI_STD_1230", "0")
    assert new == all_of()


def test_the_card_line_keeps_its_chance_without_the_letter():
    rows = [carded(rung(8, 9.5, (.46, .57), own(.70, "A", "under")))]
    g.reset()
    g.board_body("nba", body(*APP), wait=True)
    x = cb.line_of(g.member_rows("nba", rows)[0], "ask", extra=True, open_id="x")
    assert "grade" not in x and "side" not in x and x["p_over"] is not None and x["over"]["price"] == .46


def test_an_odd_contract_breaks_nothing():
    odd = rung(8, 9.5, (.33, .70), HIGH)
    for change in (dict(line=None), dict(over=None), dict(under=[]), dict(over={"offered": True, "price": "x"})):
        r = dict(odd, offer=dict(odd["offer"], **change))
        g.reset()
        g.board_body("nba", body(*APP), wait=True)
        assert len(g.member_rows("nba", [r, carded(odd)])) == 2 and len(read(g.board_body("nba", body(r), "kalshi_props", wait=True))) == 1
