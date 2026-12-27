"""live5-1227, in the browser: the parts of an open LoL card (its factor tables above all) stay until the next document is there; the prices of the other
books go on over a live step for every prop that did not move, and are not said beside a row of another moment. Every frame is looked at."""
import json
import re

import pytest

from tests.live4_harness import DESK, PHONE, S, Flow, engine, play, put, world  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401

TAB = "t=>document.querySelector(`#hub-detail [data-v3p-tab=\"${t}\"]`).click()"
# every part of the tab on screen, by its name, and how much it says; an empty part counts as none
PARTS = """()=>{window.__parts=[];const look=()=>{const o={};
  for(const e of document.querySelectorAll('#hub-detail section,#hub-detail table'))if(e.getClientRects().length&&e.innerText.trim().length>20)o[e.tagName+'.'+e.className.split(' ').filter(c=>!/^(is|bl-is)-/.test(c)).join('.')]=1;
  const t=Object.keys(o).sort().join(' '),says=(document.querySelector('#hub-detail .h-gi-def')?.innerText||'').replace(/\\s+/g,' ');
  const last=__parts.at(-1);if(!last||last[1]!==t||last[2]!==says)__parts.push([Math.round(performance.now()),t,says]);requestAnimationFrame(look)};look()}"""


class Slow:
    """the card's document takes this long"""
    def __init__(self, p, wait):
        self.p, self.wait, self.asked = p, wait, 0
        p.route("**/api/upgrade/line?*", self.answer)

    def answer(self, route):
        self.asked += 1
        self.p.wait_for_timeout(self.wait)
        route.continue_()


@pytest.mark.parametrize("tab", ["evidence", "game", "stats"])
@pytest.mark.parametrize("what", ["nums", "flip", "both"])
def test_an_lol_card_never_loses_a_part_after_a_regrade(engine, world, what, tab):  # noqa: F811
    f = Flow(engine, world, PHONE, "lol", rnd=.3).start()
    f.p.evaluate(TAB, tab)
    f.p.wait_for_timeout(600)
    f.p.evaluate(PARTS)
    slow = Slow(f.p, wait=4000)
    f.change(lambda: put(world, "lol", S["lol"][what]), wait=0)
    was, to = S["lol"]["A"], S["lol"][what]
    says = to["p"] if to["side"] == was["side"] else 1 - to["p"]        # the card stays on the side it was opened on
    f.p.wait_for_function("([a,b])=>{const t=document.getElementById('hub-detail').innerText;return !t.includes(a)&&t.includes(b)}",
                          arg=[f"{was['p'] * 100:.1f}%", f"{says * 100:.1f}%"], timeout=30000)
    f.p.wait_for_timeout(1500)
    parts = f.p.evaluate("()=>__parts")
    assert slow.asked and not f.g.errs
    first = set(parts[0][1].split(" "))
    assert len(first) >= (5 if tab == "evidence" else 2), parts[0]
    gone = [[t - parts[0][0], sorted(first - set(names.split(" ")))] for t, names, _ in parts if first - set(names.split(" "))]
    assert not gone, json.dumps(gone[:6])
    if tab == "evidence":
        tables = [x[2] for x in parts]
        assert all(tables) and f"{was['proj']:g} vs {was['line']:g}" in tables[0] and f"{to['proj']:g} vs {to['line']:g}" in tables[-1], (tables[0], tables[-1])
    f.g.c.close()


@pytest.mark.parametrize("how", ["27 seconds", "busy", "too slow"])
@pytest.mark.parametrize("sport,what", [("lol", "both"), ("lol", "nums"), ("nba", "both")])
def test_a_card_stays_whole_however_long_its_reading_takes(engine, world, sport, what, how):  # noqa: F811
    """an answer after 27 s (the page gives one up after 15), three refusals of the busy server, four of the gateway: old parts until the new ones are there"""
    f = Flow(engine, world, PHONE, sport, rnd=.05).start()
    f.p.evaluate(TAB, "evidence")
    f.p.wait_for_timeout(600)
    f.p.evaluate(PARTS)
    asked = []

    def answer(route):
        asked.append(1)
        if how == "busy" and len(asked) <= 3:
            return route.fulfill(status=503, content_type="application/json", body='{"error":"temporarily_busy"}')
        if how == "too slow" and len(asked) <= 4:
            return route.fulfill(status=504, content_type="application/json", body='{"error":"unavailable"}')
        if how == "27 seconds" and len(asked) == 1:
            f.p.wait_for_timeout(27000)
        route.continue_()
    f.p.route("**/api/upgrade/line?*", answer)
    f.change(lambda: put(world, sport, S[sport][what]), wait=0)
    to = S[sport][what]
    at, says = (".v3p-sel3 h4", f" {to['line']:g}") if what == "both" else (".h-dec-chance", f"{to['p'] * 100:.1f}%")
    f.p.wait_for_function("([s,t])=>document.querySelector('#hub-detail '+s).textContent.includes(t)", arg=[at, says], timeout=70000)
    f.p.wait_for_timeout(1200)
    parts = f.p.evaluate("()=>__parts")
    f.p.unroute_all(behavior="ignoreErrors")
    first = set(parts[0][1].split(" "))
    gone = [[t - parts[0][0], sorted(first - set(names.split(" ")))] for t, names, _ in parts if first - set(names.split(" "))]
    assert len(first) >= 5 and not gone, json.dumps(gone[:6])
    assert len(asked) >= {"27 seconds": 2, "busy": 4, "too slow": 5}[how] and not f.g.errs
    f.g.c.close()


def test_a_card_whose_reading_failed_is_whole_again_after_the_next_timed_look(engine, world):  # noqa: F811
    """a refusal that no waiting helps: main's card with its button. The next timed look reads it again, once, without a press"""
    f = Flow(engine, world, PHONE, "lol", rnd=.05).start()
    f.p.evaluate(TAB, "evidence")
    f.p.wait_for_timeout(600)
    f.p.evaluate(PARTS)
    asked = []

    def answer(route):
        asked.append(1)
        if len(asked) == 1:
            return route.fulfill(status=500, content_type="application/json", body='{"error":"unavailable"}')
        route.continue_()
    f.p.route("**/api/upgrade/line?*", answer)
    f.change(lambda: put(world, "lol", S["lol"]["both"]), wait=0)
    f.p.locator('#hub-detail [data-hub="detail-retry"]').wait_for(timeout=20000)
    assert len(asked) == 1
    f.p.wait_for_function("()=>!document.querySelector('#hub-detail [data-hub=\"detail-retry\"]')", timeout=80000)
    f.p.wait_for_timeout(1200)
    parts = f.p.evaluate("()=>__parts")
    f.p.unroute_all(behavior="ignoreErrors")
    assert set(parts[0][1].split(" ")) == set(parts[-1][1].split(" ")) and len(asked) == 2, (parts[0][1], parts[-1][1], len(asked))
    to = S["lol"]["both"]
    assert f"{to['proj']:g} vs {to['line']:g}" in parts[-1][2], parts[-1][2]
    f.g.c.close()


def test_a_page_asleep_asks_nothing_for_its_card_and_goes_on_when_it_wakes(engine, world):  # noqa: F811
    f = Flow(engine, world, PHONE, "lol", rnd=.05).start()
    f.p.evaluate(TAB, "evidence")
    f.p.wait_for_timeout(600)
    f.p.evaluate(PARTS)
    asked = []

    def busy(route):
        asked.append(1)
        route.fulfill(status=503, content_type="application/json", body='{"error":"temporarily_busy"}')
    f.p.route("**/api/upgrade/line?*", busy)
    f.change(lambda: put(world, "lol", S["lol"]["both"]), wait=0)
    for _ in range(300):
        if asked:
            break
        f.p.wait_for_timeout(50)
    f.p.evaluate("()=>__hide(true)")
    n = len(asked)
    f.p.wait_for_timeout(9000)
    assert n and len(asked) == n
    f.p.unroute("**/api/upgrade/line?*")
    f.p.evaluate("()=>__hide(false)")
    f.p.wait_for_function("()=>document.querySelector('#hub-detail .v3p-sel3 h4').textContent.includes(' 9.5')", timeout=20000)
    f.p.wait_for_timeout(1000)
    parts = f.p.evaluate("()=>__parts")
    first = set(parts[0][1].split(" "))
    assert len(first) >= 5 and not [names for _, names, _ in parts if first - set(names.split(" "))] and not f.g.errs
    f.g.c.close()


@pytest.mark.parametrize("what", ["nums", "both"])
def test_a_reading_the_busy_server_refuses_at_first_costs_the_lol_card_nothing(engine, world, what):  # noqa: F811
    f = Flow(engine, world, PHONE, "lol", rnd=.05).start()
    f.p.evaluate(TAB, "evidence")
    f.p.wait_for_timeout(600)
    f.p.evaluate(PARTS)
    asked = []

    def busy(route):
        asked.append(1)
        if len(asked) == 1:
            return route.fulfill(status=502, content_type="application/json", body='{"error":"unavailable"}')
        route.continue_()
    f.p.route("**/api/upgrade/line?*", busy)
    f.change(lambda: put(world, "lol", S["lol"][what]), wait=0)
    to = S["lol"][what]
    f.p.wait_for_function("t=>(document.querySelector('#hub-detail .h-gi-def')?.innerText||'').replace(/\\s+/g,' ').includes(t)", arg=f"{to['proj']:g} vs {to['line']:g}", timeout=40000)
    assert len(asked) >= 2
    assert all(x[2] for x in f.p.evaluate("()=>__parts")), "a moment without the factor table"
    f.g.c.close()


def edges(f, fav, best=None):
    """the books' answer says +7.1 for these rows (and this best line for the followed one)"""
    def edge(route):
        d = route.fetch().json()
        for k in fav:
            d["rows"][k.split("|", 1)[1]] = {"fav": {"side": "over", "p": .612, "edge": .0712, "be": .5408, "books": ["FanDuel", "DraftKings"], "entry": "PrizePicks"}}
        asked.append(d["as_of"])
        route.fulfill(status=200, content_type="application/json", body=json.dumps(d))
    asked = []
    f.p.route("**/api/upgrade/market-edge?*", edge)
    return asked


ROW = "k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).innerText.replace(/\\s+/g,' ')"


def test_a_step_takes_the_books_prices_only_from_the_prop_that_moved(engine, world):  # noqa: F811
    f = Flow(engine, world, DESK, "nba", open_=False)
    other = next(k for k, t in f.g.rows("nba") if "Karl Anders" not in t and k.startswith("nba|") and k.split("|")[1] in ("prizepicks", "underdog"))
    edges(f, [f.key, other])
    f.start()
    f.p.evaluate("()=>{const r=Date.now;Date.now=()=>r()+61000}")
    f.change(lambda: put(world, "nba", {**S["nba"]["A"], "proj": S["nba"]["A"]["proj"] + 2}), wait=0)      # the next step asks for the books' prices again
    for _ in range(120):
        if all("7.1" in f.p.evaluate(ROW, k) for k in (f.key, other)):
            break
        f.p.wait_for_timeout(250)
    assert all("7.1" in f.p.evaluate(ROW, k) for k in (f.key, other)), [f.p.evaluate(ROW, k) for k in (f.key, other)]
    f.p.unroute("**/api/upgrade/market-edge?*")
    f.p.route("**/api/upgrade/market-edge?*", lambda r: r.fulfill(status=503, content_type="application/json", body='{"error":"market_edge_unavailable"}'))
    f.p.evaluate("k=>{window.__o=[];const s=()=>{const t=document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`)?.innerText||'';__o.push(t.includes('7.1'));requestAnimationFrame(s)};s()}", other)
    f.change(lambda: put(world, "nba", S["nba"]["both"]), wait=0)
    f.p.wait_for_function("([k,l])=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] .h-c-line, #hub-rows>tr[data-record=\"${k}\"]`).innerText.includes(l)", arg=[f.key, "17.5"], timeout=20000)
    f.p.wait_for_timeout(1200)
    assert "7.1" not in f.p.evaluate(ROW, f.key), f.p.evaluate(ROW, f.key)      # read for the line that was
    seen = f.p.evaluate("()=>__o")
    assert len(seen) > 20 and all(seen), "the prop that did not move lost its prices"
    assert not f.g.errs
    f.g.c.close()


LEAVES = """()=>{const d=document.getElementById('hub-detail');d.__appClosing=true;window.__drawn=[];
  new MutationObserver(l=>{for(const m of l)__drawn.push(m.type+' '+(m.target.id||m.target.className||m.target.parentNode?.className||m.target.nodeName))}).observe(d,{childList:true,subtree:true,characterData:true,attributes:true});}"""
SAYS = "k=>[...document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).innerText.matchAll(/\\d+\\.\\d%/g)].map(m=>m[0])"


@pytest.mark.parametrize("stays", [False, True], ids=["closes", "stays"])
@pytest.mark.parametrize("sport,what", [("cs2", "nums"), ("cs2", "line"), ("lol", "nums")])
def test_a_step_while_the_card_slides_away_leaves_it_alone(engine, world, sport, what, stays):  # noqa: F811
    """the iPhone app slides a card away for .3 s before the page closes it and marks it for that time (#hub-detail.__appClosing, app-feel.js): a step in
    that moment draws nothing on it, reads nothing for it and leaves the mark; its row says the new numbers once the card is gone. Here the mark stays on
    for seconds, so that a step falls into it for certain."""
    f = Flow(engine, world, PHONE, sport, rnd=.05).start()
    was, to = S[sport]["A"], S[sport][what]
    old, new = f"{was['p'] * 100:.1f}%", f"{to['p'] * 100:.1f}%"
    f.p.wait_for_timeout(800)
    f.p.evaluate(LEAVES)
    n = len(f.g.reads)
    f.change(lambda: put(world, sport, to), wait=0)
    f.p.wait_for_function("([k,v])=>{const r=ScoutV3.boardRecs()[k];return !!r&&Math.abs(Math.max(r.scout.p_over,r.scout.p_under)-v)<.0005}", arg=[f.key, to["p"]], timeout=20000)      # the page has it
    f.p.wait_for_timeout(3000)
    drawn, mark = f.p.evaluate("()=>[__drawn,document.getElementById('hub-detail').__appClosing]")
    assert mark is True and not [x for x in drawn if "ago" not in x], drawn[:8]
    assert not [r[2] for r in f.g.reads[n:] if r[2].startswith("line?")]
    assert old in f.p.evaluate(SAYS, f.key) and new not in f.p.evaluate(SAYS, f.key), f.p.evaluate(SAYS, f.key)      # card and row, still one moment
    f.p.evaluate("()=>{delete document.getElementById('hub-detail').__appClosing}")
    if not stays:
        f.p.evaluate("()=>document.querySelector('#hub-detail [data-hub=card-close]').click()")
        f.p.wait_for_function("()=>document.getElementById('hub-card').hidden")
    else:                                                       # it came to rest where it was: the next steps lead it on
        f.p.wait_for_function("t=>document.querySelector('#hub-detail .h-dec-chance').textContent.includes(t)", arg=new, timeout=40000)
    f.p.wait_for_function("([k,t])=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).innerText.includes(t)", arg=[f.key, new], timeout=8000)
    assert old not in f.p.evaluate(SAYS, f.key) and not f.g.errs
    f.g.c.close()
