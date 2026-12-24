"""one-1 (owner order Dec 25, 2026): one player, stat, period and line has one chance on every app. Seen Dec 24: Karl-Anthony Towns Over 3.5
assists at 52.1%, 53.2%, 53.7% and 55.7% on one card, with "Highest grade B" beside a C and a stake on a line marked Alternate."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import card_books
import grade_every as g
from tests.test_grade_every_1223 import NOW, body, hist, on, read, row  # noqa: F401
from tests.test_standard_line_1223 import at, board, defaults, own  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


def towns():
    return [at(1, 3.5, "bovada", "alternate", own(.521, "Lean", units=.5), over=1.95, under=1.85),
            at(2, 3.5, "fanduel", scout=own(.532, "Lean", units=.5), over=1.80, under=1.98),
            at(3, 3.5, "underdog", scout=own(.537, "C", units=.5), over=.9, under=1.0),
            at(4, 3.5, "betrivers", scout=own(.557, "B", units=.5), over=2.0, under=1.74),
            at(5, 3.5, "prizepicks", scout=own(.537, "C", units=.5))]


def sc(got):
    return {k: r["scout"] for k, r in got.items()}


def test_one_line_has_one_chance_and_a_letter_only_falls_with_the_payout():
    got = sc(board(*towns()))
    assert {s["p_over"] for s in got.values()} == {.537}
    assert {k: s["grade"] for k, s in got.items()} == {"o1": "C", "o2": "Lean", "o3": "Lean", "o4": "C", "o5": "C"}      # 1.80 and 0.9x pay less
    assert got["o2"]["stake_reason"].startswith("This side pays less") and all(s["units"] == .5 for s in got.values())


def test_off_every_app_keeps_its_own_number(monkeypatch):
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "0")
    got = board(*towns())
    assert len({r["scout"]["p_over"] for r in got.values()}) == 4 and got["o1"]["market"]["line_type"] == "alternate"
    assert g.for_slips("nba", towns())[3]["scout"]["p_over"] == .557


@pytest.mark.parametrize("order", [(0, 1, 2, 3, 4), (4, 3, 2, 1, 0), (2, 0, 4, 1, 3)])
def test_the_order_of_the_rows_changes_nothing(order):
    rows = towns()
    rows[4]["scout"].update(own(.541, "C", units=.5))         # PrizePicks' own row leads, then Underdog's
    assert {r["scout"]["p_over"] for r in board(*(rows[i] for i in order)).values()} == {.541}


def test_other_lines_players_and_periods_keep_their_own():
    got = sc(board(*towns(), at(6, 4.5, "prizepicks", scout=own(.51, "Lean")), at(7, 3.5, "bovada", scout=own(.6, "A"), over=1.9, under=1.9, player="p2"),
                   at(8, 3.5, "bovada", scout=own(.58, "B"), over=1.9, under=1.9, period="first_half")))
    assert [got[k]["p_over"] for k in ("o6", "o7", "o8")] == [.51, .6, .58]


def test_the_card_the_receipt_the_slip_and_the_price_list_say_the_boards_number():
    rows = towns()
    b = g.board_body("nba", body(*rows, sport="nba"))
    card = json.loads(g.card_body("nba", "betrivers", "o4", json.dumps({"record": rows[3], "forecast": {"grade": "B", "p_side": .557}, "books": [
        {"platform": "bovada", "row_id": "o1", "grade": "Lean", "p_side": .521}]}).encode()))
    assert (card["record"]["scout"]["p_side"], card["record"]["scout"]["grade"]) == (.537, "C")
    assert card["forecast"] == {"grade": "C", "p_side": .537} and card["books"][0]["p_side"] == .537
    slips = {r["offer"]["offer_id"]: r["scout"] for r in g.for_slips("nba", rows)}
    shown = {k: r["scout"] for k, r in read(b).items()}
    assert {k: (s["p_side"], s["grade"]) for k, s in slips.items()} == {k: (s["p_side"], s["grade"]) for k, s in shown.items()}
    p = g.receipt("nba", {"on_side": True, "scout_side": "over", "grade": "B", "units": .5, "displayed_p": .557}, rows[3])
    assert (p["displayed_p"], p["grade"]) == (.537, "C")
    x = card_books.line_of(g.member_row("nba", rows[0]), "decimal", open_id="nba|bovada|o1")
    assert (x["p_over"], x["grade"], x["line_type"], x["main"]) == (.537, "C", "standard", True)
    assert rows[0]["scout"]["p_over"] == .521                 # the model's own rows are never written into


def test_slips_made_before_any_board_agree_among_themselves():
    g.reset()
    assert {r["scout"]["p_over"] for r in g.for_slips("nba", towns())} == {.537}
    rows = [at(1, 3.5, scout=own(.6, "A"))]
    assert g.for_slips("nba", rows)[0] is rows[0]


def test_an_app_that_does_not_offer_that_side_says_what_is_left():
    got = sc(board(at(1, 3.5, scout=own(.62, "A", "under")), at(2, 3.5, "underdog", scout=own(.51, "Lean"), under=None)))
    assert got["o2"]["p_under"] == pytest.approx(.62) and got["o2"]["side"] == "over" and got["o2"]["grade"] == "D"


def test_a_line_graded_from_prices_never_beats_the_published_letter_of_that_line():
    held = {"p_over": .70, "p_under": .30, "hold": {"short": "No clear side"}}
    got = sc(board(at(1, 3.5, scout=own(.61, "Lean", units=.5)), at(2, 3.5, "novig", scout=held, ask=(.5, .52))))
    assert got["o2"]["p_over"] == pytest.approx(.61) and got["o2"]["grade"] == "Lean"


def test_two_lines_nobody_published_share_their_chance_too():
    """Live, hockey: Underdog's one-sided line read from past games, HotStreak's two sides of the same number from a projection."""
    ud = row(1, sport="nhl", stat="goals", line=.5, under=None, over=2.6, history=hist(3, 17, .2))
    hs = at(2, .5, "hotstreak", "alternate", sport="nhl", over=1.9, under=1.9)
    hs.update(market=dict(hs["market"], stat="goals", stat_label="goals"), comparison_only=True, history=hist(3, 17, .2))
    a = g.board_body("nhl", body(ud, sport="nhl"))
    tail = json.loads(g.tail_body("nhl", a, a[:-1] + b',"comparison_rows":' + json.dumps([hs]).encode() + b"}"))
    first, second = read(a)["o1"]["scout"], tail["comparison_rows"][0]["scout"]
    assert first["p_over"] == second["p_over"] < .5 and second["side"] == "under" and second["grade"] == "Lean"
    assert "one-sided line" in second["validation"]["detail"]


# ------------------------------------------------------------------------------------------------- goblins, demons and alternates
@pytest.mark.parametrize("sport", ("cs2", "nba", "nfl", "lol"))
@pytest.mark.parametrize("kind", ("goblin", "demon", "alternate"))
def test_no_letter_and_no_stake_where_no_app_lists_a_standard_line(sport, kind):
    """Live, Dec 24: 20 CS2 demons without a standard line carried D or Lean and a stake."""
    for s in (own(.62, "A"), {"p_over": .4, "p_under": .6, "hold": {"short": "No clear side"}}):
        got = board(at(1, 30.5, kind=kind, scout=s, sport=sport, under=None), sport=sport)["o1"]["scout"]
        assert got["grade"] is None and got["units"] is None and got["std"] == {"line": None, "grade": None} and got["p_over"]
        assert "standard line" in got["hold"]["reason"]


def test_a_book_that_names_every_line_alternate(monkeypatch):
    """Bovada calls all its lines alternate: the one at the standard number reads as standard, the others show their chance only."""
    got = board(at(1, 3.5, scout=own(.56, "B")), at(2, 3.5, "bovada", "alternate", own(.55, "C"), over=1.9, under=1.9),
                at(3, 5.5, "bovada", "alternate", own(.7, "A", "under"), over=3.4, under=1.3))
    assert (got["o2"]["market"]["line_type"], got["o2"]["scout"]["grade"]) == ("standard", "B")
    assert (got["o3"]["market"]["line_type"], got["o3"]["scout"]["grade"], got["o3"]["scout"]["units"]) == ("alternate", None, None)


# ----------------------------------------------------------------------------------------------------------- what the card prints
LINES = r"""
const B=require(process.argv[1]),now=Date.parse('2026-12-24T09:53:00Z');
const L=(book,line,grade,side)=>({book,book_label:book,kind:'sportsbook',line,line_type:'standard',price_kind:'decimal',over:{offered:true,price:1.9},
 under:{offered:true,price:1.9},p_over:.537,p_under:.463,grade,side,seen_at:'2026-12-24T09:50:00Z',main:true,id:'nba|'+book+'|1'});
const doc=l=>{const o=l.map((_,i)=>i),s={kind:'same',line:3.5,book:l[0].book,label:l[0].book,books:l.map(x=>x.book)};return {lines:l,other:[],over:{order:o,say:s},under:{order:o,say:s}}};
const ctx=()=>({side:'over',now,odds:d=>String(d),logo:()=>'',id:'nba|prizepicks|1',here:{line:3.5,book:'prizepicks'}});
console.log(JSON.stringify([[L('prizepicks',3.5,'C','over'),L('fanduel',3.5,'Lean','over'),L('novig',4.5,'B','under')],
 [L('prizepicks',3.5,'C','over'),L('fanduel',3.5,'C','over')],[L('prizepicks',3.5,'C','over'),Object.assign(L('fanduel',3.5,'B','over'),{p_over:.557})],[L('prizepicks',3.5,'C','over'),L('fanduel',4.5,'B','under')]].map(l=>B.html(doc(l),ctx()))));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_lines_block_names_each_letter_and_says_why_they_differ():
    differ, same, apart, lines = json.loads(subprocess.run(["node", "-e", LINES, str(ROOT / "web/v3/book-lines.js")], capture_output=True, check=True, encoding="utf-8").stdout)
    assert differ.count("bl-gr") == 3 and "C</small>" in differ and "Lean</small>" in differ and "B Under</small>" in differ
    assert "Over 3.5 has one chance at every app." in differ and "the letter is lower" in differ
    assert "bl-gr" not in same and "bl-why" not in same                          # the head says the one letter already
    assert apart.count("bl-gr") == 2 and "one chance" not in apart               # SCOUT_ONE_CHANCE=0: two chances, so it is not said
    assert lines.count("bl-gr") == 2 and "bl-why" not in lines                   # two lines, two letters: nothing to explain about payouts
