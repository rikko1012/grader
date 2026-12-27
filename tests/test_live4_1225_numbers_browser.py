"""live4-1225: numbers that stand together are of one moment (independent check, Dec 25, 2026). The card's Lines block and Lines tab, a board
row's books cell, a leg already on the slip, a card whose document is newer than its row, and past games the server answers "busy".
Every 50 ms and every frame is looked at; the board is made every five seconds, as on the site."""
import json
import re

import pytest

from tests.live4_harness import DESK, PHONE, REC, S, Flow, engine, play, put, world  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401

SIZES = pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
SPORTS = pytest.mark.parametrize("sport", ["cs2", "nba", "nfl", "lol"])
A_MOMENT = 400                                                    # ms: the row and the card are painted one after the other
TAB = "t=>document.querySelector(`#hub-detail [data-v3p-tab=\"${t}\"]`).click()"
DOC = "()=>{const d=document.querySelector('#hub-detail .h-card-head').__v3Card.doc;return d?{kept:!!d.kept,same:!!d.same}:null}"


def sound(o, moment=A_MOMENT):
    bad = [x for x in o["found"] if x[1] > moment]
    assert not bad and not o["errs"], json.dumps([bad[:6], o["errs"][:2]])[:3000]


def says(f):
    """the card has the row's new line, or on the same line its new chance (as the server's own board says it: f.states)"""
    was, new = f.states[f.key]["0"], list(f.states[f.key].values())[-1]
    side = f.p.evaluate("()=>__see().card.side")
    q, w = (".v3p-sel3 h4", f" {new['line']:g}") if new["line"] != was["line"] else (".h-dec-chance", f"{new[side] * 100:.1f}%")
    f.p.wait_for_function("([q,w])=>document.querySelector('#hub-detail '+q).textContent.includes(w)", arg=[q, w], timeout=20000)


@SPORTS
@SIZES
@pytest.mark.parametrize("what", ["nums", "both"])
def test_the_lines_block_names_the_line_and_chance_of_the_headline(engine, world, size, sport, what):  # noqa: F811
    f = Flow(engine, world, size, sport).start()
    f.change(lambda: put(world, sport, S[sport][what]), wait=100)
    says(f)
    f.p.wait_for_timeout(300)
    block = f.p.evaluate("()=>document.querySelector('#hub-detail section.bl').innerText")
    if what == "both":
        assert not re.search(r"Same line everywhere|Best line for|Line is better|Best sportsbook price", block), block      # said about the old line
    sound(f.end(9000))


@SPORTS
def test_the_lines_tab_compares_nothing_with_the_line_that_was(engine, world, sport):  # noqa: F811
    was, to = S[sport]["A"], S[sport]["both"]
    f = Flow(engine, world, PHONE, sport)
    f.start()                                                   # the tab lists every app's own line: only the block, the marked rows and the best lines are read below
    f.p.evaluate(TAB, "lines")
    f.p.wait_for_timeout(700)
    f.change(lambda: put(world, sport, to), wait=0)
    says(f)
    look = """()=>[[...document.querySelectorAll('#hub-detail .h-odds-table tr.is-selected')].map(e=>e.innerText).join(' '),
        [...document.querySelectorAll('#hub-detail .h-best-lines tbody')].map(e=>e.innerText).join(' '),document.querySelector('#hub-detail section.bl .bl-row.is-on').innerText].map(t=>t.replace(/\\s+/g,' '))"""
    for _ in range(8):
        f.p.wait_for_timeout(500)
        own, best, block = f.p.evaluate(look)
        assert f"{to['line']:g}" in own and f"{to['line']:g}" in block and f"{was['line']:g}" not in own + block, (own, block)
        assert not re.search("Same at every book|No book lists", best), best
    assert not f.g.errs
    f.g.c.close()


@SIZES
def test_the_lines_block_stands_by_the_card_when_its_reading_fails(engine, world, size):  # noqa: F811
    f = Flow(engine, world, size, "cs2").start()
    f.p.route("**/api/upgrade/card-lines?*", lambda r: r.fulfill(status=503, content_type="application/json", body='{"error":"busy"}'))
    f.change(lambda: put(world, "cs2", S["cs2"]["both"]))
    sound(f.end(9000))


def test_the_lines_block_follows_line_after_line(engine, world):  # noqa: F811
    f = Flow(engine, world, PHONE, "nba").start()
    for what in ("line", "both", "nums"):
        f.change(lambda what=what: put(world, "nba", S["nba"][what]), wait=6500)
    sound(f.end(3000))


@SPORTS
@SIZES
def test_the_books_cell_of_a_moved_row_names_no_line_its_app_left(engine, world, size, sport):  # noqa: F811
    was, to = S[sport]["A"], S[sport]["both"]
    f = Flow(engine, world, size, sport, open_=False)
    f.start().change(lambda: put(world, sport, to), wait=100)
    q = f"#hub-rows>tr[data-record='{f.key}']"
    f.p.wait_for_function("([q,l])=>document.querySelector(q).innerText.includes(l)", arg=[q, f"{to['line']:g}"], timeout=20000)
    f.p.wait_for_timeout(200)
    cell, said = f.p.evaluate("""q=>{const c=document.querySelector(q+' .h-c-compare');return [c.innerText.replace(/\\s+/g,' '),
        [...c.querySelectorAll('[aria-label],[title]')].map(e=>(e.getAttribute('aria-label')||'')+' '+(e.title||'')).join(' ')]}""", q)
    app = {"underdog": "Underdog|UD", "prizepicks": "PrizePicks|PP"}[f.key.split("|")[1]]
    old = rf"(?:(?:{app}) {was['line']:g}\b|{was['line']:g} (?:{app})\b)"
    assert not re.search(old, said) and not re.search(old, cell) and "Better" not in cell, (size, cell, said)
    sound(f.end(6000))


def test_the_books_cell_gets_its_best_line_back(engine, world):  # noqa: F811
    """what is left out for a while comes back with the next answer about every book; an answer that names a line an app's row beats says nothing"""
    f = Flow(engine, world, DESK, "cs2", open_=False)
    own, pp = ["Underdog", 28.5, "underdog", "1.92", "1.88"], ["PrizePicks", 38.5, "prizepicks", "", ""]
    ud, best = {"book": "underdog", "label": "Underdog", "short": "UD", "line": 28.5, "price": "1.92"}, {"book": "prizepicks", "label": "PrizePicks", "short": "PP", "line": 38.5, "price": None}
    answers = [{"over": best, "under": best}, {"over": ud, "under": best}]

    def edge(route):
        d = route.fetch().json()
        k = next(k for k in d["props"] if "|vargo|kills|maps12" in k)
        d["props"][k] = {"bk": [own, pp], "ls": [own[:3], pp[:3]], "n": 2, **answers.pop(0)}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(d))
    f.p.route("**/api/upgrade/market-edge?*", edge)
    q = f"#hub-rows>tr[data-record='{f.key}'] .h-c-compare"
    cell = lambda: f.p.evaluate("q=>document.querySelector(q).innerText.replace(/\\s+/g,' ')", q)      # noqa: E731
    assert "O 38.5 UD" in cell(), cell()
    f.start()
    for n, want in enumerate(("none", "O 28.5 UD U 38.5 PP")):
        f.p.evaluate("()=>{const r=Date.now;Date.now=()=>r()+61000}")
        f.change(lambda n=n: put(world, "cs2", {**S["cs2"]["line"], "proj": 42.5 + n}), wait=0)
        for _ in range(60):
            if len(answers) == 1 - n:
                break
            f.p.wait_for_timeout(250)
        f.p.wait_for_timeout(1200)
        assert len(answers) == 1 - n and (want in cell() if n else "O 38.5" not in cell()), (n, cell())
    f.g.c.close()


def test_the_books_edge_of_the_line_that_was_goes_with_it(engine, world):  # noqa: F811
    """"Books +7.1" is of the line the app had when the books were read; quiet it stays, and it goes when the line moves"""
    f = Flow(engine, world, DESK, "nba", open_=False)
    app, oid = f.key.split("|")[1:]

    def edge(route):
        d = route.fetch().json()
        d["rows"][f"{app}|{oid}"] = {"fav": {"side": "over", "p": .612, "edge": .0712, "be": .5408, "books": ["FanDuel", "DraftKings"], "entry": "PrizePicks"}}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(d))
    f.p.route("**/api/upgrade/market-edge?*", edge)
    row = lambda: f.p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).innerText.replace(/\\s+/g,' ')", f.key)      # noqa: E731
    f.start()
    f.p.evaluate("()=>{const r=Date.now;Date.now=()=>r()+61000}")
    f.change(lambda: put(world, "nba", {**S["nba"]["A"], "proj": S["nba"]["A"]["proj"] + 2}), wait=0)
    for _ in range(80):
        if "7.1" in row():
            break
        f.p.wait_for_timeout(250)
    f.p.wait_for_timeout(1500)
    assert "7.1" in row(), row()
    f.change(lambda: put(world, "nba", S["nba"]["both"]), wait=0)
    f.p.wait_for_function("([k,l])=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).innerText.includes(l)", arg=[f.key, f"{list(f.states[f.key].values())[-1]['line']:g}"], timeout=20000)
    f.p.wait_for_timeout(150)
    assert "7.1" not in row(), row()
    f.g.c.close()


LEG = """()=>[...document.querySelectorAll('#hub-slip-content .u-leg, #hub-studio-body .u-leg')].filter(e=>e.getClientRects().length).map(e=>e.innerText.replace(/\\s+/g,' ')).join(' ## ')"""


@SIZES
@pytest.mark.parametrize("sport", ["lol", "nfl"])
@pytest.mark.parametrize("what", ["nums", "flip"])
def test_a_leg_on_the_slip_never_mixes_two_moments(engine, world, size, sport, what):  # noqa: F811
    """a pick keeps what it was added with; once its line or its forecast is another one it asks to be checked again (the slip's own rule) and says no
    number but the server's own answer to that check, which is the new one. A phone's Slips page is a page of its own, no board is read there: it stays whole"""
    f = Flow(engine, world, size, sport, open_=False)
    p = f.p
    p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).querySelector('.h-add,[data-hub=add],[data-hub*=add]').click()", f.key)
    p.wait_for_timeout(2500)
    if size is PHONE:
        p.evaluate("()=>document.querySelector('.sc-v3-tabs [data-v3-nav=slips],[data-hub=slip-open]').click()")
        p.wait_for_timeout(1500)
    chance = {"lol": "56.3%", "nfl": "50.9%"}[sport]
    whole = lambda t: set(re.findall(r"\d+\.\d%", t)) == {chance} and "Lean Over" in t and "Stake 0.5U" in t and "Recheck" not in t      # noqa: E731
    check = re.compile(r"Grader's read changed: now (Lean )?Over (?!%s)\d+\.\d%%(, [\d.]+U)?\." % re.escape(chance))      # as the server writes it
    asks = lambda t: "Recheck this pick" in t and not re.search(r"\d%|Lean|Stake", check.sub("", t))      # noqa: E731
    was = p.evaluate(LEG)
    assert whole(was), was
    p.evaluate("q=>{window.__legs=[];const f=new Function('return ('+q+')()');setInterval(()=>{const t=f();if(__legs.at(-1)!==t)__legs.push(t)},50)}", LEG)
    put(world, sport, S[sport][what])
    if size is PHONE:
        p.wait_for_timeout(9000)
    else:
        p.wait_for_function("()=>/Recheck this pick/.test(__legs.at(-1)||'')", timeout=20000)      # within seconds, without a press
    p.wait_for_timeout(1500)
    seen = p.evaluate("()=>__legs")
    assert all(whole(t) or asks(t) for t in seen) and len(seen) <= 3, seen
    # the slip is drawn again (another entry type): one leg, one moment still
    p.evaluate("()=>{const b=[...document.querySelectorAll('[data-u=etype]')].find(e=>e.getAttribute('aria-pressed')==='false'&&e.getClientRects().length);b&&b.click()}")
    p.wait_for_timeout(1500)
    now = p.evaluate(LEG)
    assert whole(now) or asks(now), now
    assert not f.g.errs
    f.g.c.close()


@SPORTS
def test_a_quiet_card_stands_on_its_whole_document(engine, world, sport):  # noqa: F811
    """the numbers of a row and of its document are the same when nothing moves: no card is cut short, none is read twice"""
    f = Flow(engine, world, PHONE, sport)
    n = [r[2] for r in f.g.reads if r[2].startswith("line?")]
    assert f.p.evaluate(DOC) == {"kept": False, "same": False}
    f.p.wait_for_timeout(8000)
    assert f.p.evaluate(DOC) == {"kept": False, "same": False}
    assert [r[2] for r in f.g.reads if r[2].startswith("line?")] == n
    f.g.c.close()


@SPORTS
@pytest.mark.parametrize("tab", ["results", "evidence"])
def test_a_document_newer_than_its_row_waits_for_the_row(engine, world, sport, tab):  # noqa: F811
    """the numbers move, and just before the card reads its document only the projection moves again"""
    f = Flow(engine, world, PHONE, sport)
    f.p.evaluate(TAB, tab)
    f.p.wait_for_timeout(700)
    f.start()
    nums = S[sport]["nums"]
    f.change(lambda: put(world, sport, nums), wait=0)
    says(f)
    f.change(lambda: put(world, sport, {**nums, "proj": nums["proj"] + 4.2}), wait=0)
    f.p.wait_for_timeout(16000)
    assert f.p.evaluate(DOC) == {"kept": False, "same": True} or f.p.evaluate(DOC)["kept"] is False
    o = f.end(1000)
    sound(o)
    assert sum(r.startswith("line?") for r in o["reads"]) <= 3, o["reads"]
    before, now = [x["proj"] for x in f.states[f.key].values()][-2:]            # as the server's board says it
    assert f"{now:.1f}" != f"{before:.1f}" and f"{now:.1f}" in o["last"]["card"]["rest"], (before, now, o["last"]["card"]["rest"][:900])


@SIZES
def test_a_card_opened_between_two_steps_says_its_rows_numbers(engine, world, size):  # noqa: F811
    f = Flow(engine, world, size, "cs2", open_=False)
    f.p.evaluate(REC)
    f.track(f.key)
    f.t0 = f.p.evaluate("()=>__at")
    f.change(lambda: put(world, "cs2", {**S["cs2"]["A"], "proj": 47.9}), wait=0)
    f.p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] .h-player`).click()", f.key)
    f.p.wait_for_timeout(1000)
    f.p.evaluate("()=>document.querySelector('#hub-detail [data-v3p-tab=evidence]')?.click()")
    o = f.end(11000)
    sound(o)
    assert "47.9" in o["last"]["card"]["rest"]


@pytest.mark.parametrize("times", [1, 3])
def test_past_games_answered_busy_come_without_a_press(engine, world, times):  # noqa: F811
    f = Flow(engine, world, PHONE, "cs2", open_=False)
    asked = []

    def research(route):
        asked.append(route.request.url)
        if len(asked) <= times:
            return route.fulfill(status=503, content_type="application/json", body='{"error":"busy"}')
        route.continue_()
    f.p.route("**/api/upgrade/player-research?*", research)
    f.p.evaluate("()=>{Math.random=()=>.12}")
    f.g.open(f.key)
    for _ in range(120):
        assert "Extra context unavailable" not in f.p.evaluate("()=>document.getElementById('hub-detail').innerText")
        if len(asked) > times:
            break
        f.p.wait_for_timeout(250)
    f.p.wait_for_timeout(1500)
    assert len(asked) == times + 1
    assert "Extra context unavailable" not in f.p.evaluate("()=>document.getElementById('hub-detail').innerText") and not f.g.errs
    f.g.c.close()


def test_a_busy_server_is_not_asked_for_ever(engine, world):  # noqa: F811
    f = Flow(engine, world, PHONE, "cs2", open_=False)
    asked = []

    def research(route):
        asked.append(1)
        route.fulfill(status=503, content_type="application/json", body='{"error":"busy"}')
    f.p.route("**/api/upgrade/player-research?*", research)
    f.p.evaluate("()=>{Math.random=()=>0}")
    f.g.open(f.key)
    f.p.wait_for_function("()=>/Extra context unavailable/.test(document.getElementById('hub-detail').innerText)", timeout=45000)
    n = len(asked)
    f.p.wait_for_timeout(6000)
    assert len(asked) == n <= 5
    f.g.c.close()
