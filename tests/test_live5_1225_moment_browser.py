"""One moment (Dec 25, 2026), in the browser: while the card's document is still that of the numbers before, no tab of the open card says one of
them; the Ask answer, the slip check and a swap offered on the slip go with their rows. Word for word against freshly opened pages."""
import json
import time

import pytest

import live_lines as ll
from tests.live5_harness import *  # noqa: F401,F403
from tests.live5_harness import CARD, PHONE, SIDE, TAB, Page, Sport, engine, env, find, fresh_words, opened, own_words, play, st, words, world  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401

VARGO, MATE = "cs2|underdog|11111111-0000-4000-8000-000000000001", "cs2|prizepicks|pp:7001"
TABS = "()=>[...new Set([...document.querySelectorAll('#hub-detail [data-v3p-tab]')].map(b=>b.dataset.v3pTab))]"
ROW = "k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`)?.innerText||''"


class Hold:
    """answers of one address wait until they are let go"""
    def __init__(self, p, url):
        self.on, self.got = False, []
        p.route(url, lambda r: self.got.append(r) if self.on else r.continue_())

    def go(self):
        self.on, got, self.got = False, self.got, []
        for r in got:
            try:
                r.continue_()
            except Exception:                                      # noqa: BLE001 - the page gave up on it
                pass


def walk(p, sides=("over", "under")):
    """every word of the open card, tab by tab, on both sides: {"side|tab": words}"""
    out, first = {}, p.evaluate("()=>document.querySelector('#hub-decision .h-side-toggle [aria-pressed=true]')?.dataset.id")
    for side in dict.fromkeys([first, *sides]) if first else [None]:
        if side:
            p.evaluate(SIDE, side)
        for t in p.evaluate(TABS):
            p.evaluate(TAB, t)
            p.wait_for_timeout(160)
            out[f"{side}|{t}"] = words(p.evaluate(CARD))
    if first:
        p.evaluate(SIDE, first)
    return out


def until(p, js, arg=None, s=25):
    p.wait_for_function(js, arg=arg, timeout=s * 1000)


def mounted(world, sport, expansion, monkeypatch):  # noqa: F811
    if sport == "dota":
        from tests.test_dota_grades_on_browser import _board
        expansion = _board(monkeypatch)
        world.again = lambda: __import__("server")._RESULTS.clear()
    monkeypatch.setattr(ll, "EVERY_S", 1.5)
    return Sport(world, sport, expansion)


CASES = [("cs2", "nums"), ("cs2", "flip"), ("cs2", "both"), ("cs2", "letter"), ("cs2", "units"), ("cs2", "proj"), ("nba", "nums"), ("nba", "both"), ("nfl", "flip"), ("nfl", "both"),
         ("lol", "nums"), ("lol", "flip"), ("lol", "both"), ("soccer", "nums"), ("soccer", "both"), ("tennis", "flip"), ("dota", "nums"), ("dota", "both")]


@pytest.mark.parametrize("sport,to", CASES, ids=[f"{a}-{b}" for a, b in CASES])
def test_no_tab_says_a_number_of_the_row_before(engine, expansion, world, sport, to, monkeypatch):  # noqa: F811
    sp, states, key = mounted(world, sport, expansion, monkeypatch), {}, None
    for n in (to, "A"):
        sp.put(n)
        sp.settle(n, key)
        states[n] = fresh_words(engine, world, PHONE, sport, key)
        key = states[n]["key"]
    own = own_words(states)
    assert own["A"] and own[to], own
    with Page(engine, world, PHONE, sport) as g:
        p = g.p
        g.rows(sport)
        hold = Hold(p, "**/api/upgrade/line?*")
        opened(p, key)
        p.wait_for_timeout(1500)
        before = walk(p)
        seen = {x for v in before.values() for x in v}
        assert own["A"] & seen, "the open card says nothing of the first state's own"
        p.evaluate("()=>{Math.random=()=>.12}")
        hold.on = True
        sp.put(to)
        mine, end = own[to] & set(states[to]["row"]), time.time() + 25
        while not mine & set(words(p.evaluate(ROW, key))):
            assert time.time() < end, "the row never said it"
            p.wait_for_timeout(100)
        late = walk(p)
        old = {at: sorted(set(ws) & own["A"]) for at, ws in late.items() if set(ws) & own["A"]}
        kept = {at: len(ws) for at, ws in late.items()}
        hold.go()
        want = {x for v in states[to]["by"].values() for x in v} & own[to]
        for _ in range(5):                                         # a reading the page gave up on is asked for again with the next look at the board
            p.wait_for_timeout(4000)
            after = walk(p)
            still = {at: sorted(set(ws) & own["A"]) for at, ws in after.items() if set(ws) & own["A"]}
            lost = {x: [at for at, ws in states[to]["by"].items() if x in ws] for x in sorted(want - {x for v in after.values() for x in v})}
            lost = {x: at for x, at in lost.items() if not all(a.endswith("|lines") for a in at)}      # "Best line per side" comes with the books' own reading, minutes apart
            if not lost:
                break
        assert not g.errs, g.errs
    print(json.dumps({"case": [sport, to], "old": old, "words": [sum(map(len, before.values())), sum(kept.values()), sum(map(len, after.values()))], "lost": lost}, ensure_ascii=True))
    assert not old, f"{sport} {to}: words of the row before, on the card: {json.dumps(old)[:1500]}"
    assert not still, f"after the document came: {still}"
    assert not lost, f"what a freshly opened card says and this one does not, after the document came: {lost}"
    assert sum(kept.values()) > .6 * sum(map(len, before.values())), "the card has gone empty"


@pytest.mark.parametrize("sport", ["cs2", "lol", "nba"])
def test_an_answer_goes_with_its_numbers_and_the_next_one_says_the_new(engine, expansion, world, sport, monkeypatch):  # noqa: F811
    sp = mounted(world, sport, expansion, monkeypatch)
    for n in ("nums", "A"):
        sp.put(n)
        sp.settle(n, None)
    ask = "()=>[...document.querySelectorAll('#hub-detail [data-hub=genie-ask]')].find(b=>/projection|chance|prove/i.test(b.innerText+b.dataset.id)).click()"
    out = "()=>(document.getElementById('hub-ask-out')||{innerText:''}).innerText.replace(/\\s+/g,' ')"
    a, b = (sp.said[n] for n in ("A", "nums"))                      # as the board says them
    says = lambda t, s: any(f"{s[k] * 100:.1f}%" in t for k in ("over", "under")) or f"{s['proj']:.1f}" in t                                                        # noqa: E731
    with Page(engine, world, PHONE, sport) as g:
        p = g.p
        key = find(g.rows(sport), sport)
        opened(p, key)
        p.wait_for_timeout(1000)
        p.evaluate(TAB, "ask")
        p.wait_for_selector("#hub-detail [data-hub=genie-ask]", state="attached")
        p.evaluate(ask)
        p.wait_for_timeout(1800)
        first = p.evaluate(out)
        assert says(first, a), first
        head = p.evaluate("()=>document.querySelector('#hub-detail .h-dec-chance').innerText")
        sp.put("nums")
        until(p, "h=>document.querySelector('#hub-detail .h-dec-chance').innerText!==h", head)
        now = p.evaluate(out)
        assert not says(now, a), now
        assert "changed" in now, now
        p.evaluate(ask)
        until(p, "()=>/\\d/.test((document.getElementById('hub-ask-out')||{innerText:''}).innerText)", s=15)
        p.wait_for_timeout(600)
        again = p.evaluate(out)
        assert says(again, b) and not says(again, a), again
        assert not g.errs, g.errs


def test_an_answer_made_a_step_ahead_of_the_row_waits_for_it(engine, world, monkeypatch):  # noqa: F811
    """the server regrades, the page has not heard of it yet, the member asks: the new numbers never stand on the old card"""
    sp = mounted(world, "cs2", None, monkeypatch)
    sp.put("A")
    sp.settle("A", None)
    with Page(engine, world, PHONE, "cs2") as g:
        p = g.p
        g.rows("cs2")
        opened(p, VARGO)
        p.wait_for_timeout(1000)
        p.evaluate(TAB, "ask")
        p.wait_for_selector("#hub-detail [data-hub=genie-ask]", state="attached")
        p.evaluate("()=>{const f=window.fetch;let go;const gate=new Promise(z=>{go=z});window.__go=go;window.fetch=async(...a)=>{const r=await f(...a);if(/upgrade\\/(live|board)/.test(String(a[0]?.url||a[0])))await gate;return r}}")
        p.wait_for_timeout(2500)                                   # one already on its way
        p.evaluate("""()=>{window.__m=[];setInterval(()=>{const c=document.querySelector('#hub-detail .h-dec-chance')?.innerText||'',a=document.getElementById('hub-ask-out')?.innerText||'';
          __m.push([/61\\.2%/.test(c),/64\\.7%/.test(c),/61\\.2%|41\\.3/.test(a),/64\\.7%|43\\.7/.test(a)])},30)}""")
        sp.put("nums")
        sp.settle("nums", VARGO)
        p.evaluate("()=>[...document.querySelectorAll('#hub-detail [data-hub=genie-ask]')].find(b=>/projection/i.test(b.innerText+b.dataset.id)).click()")
        p.wait_for_timeout(2500)
        assert "43.7" not in p.evaluate("()=>document.getElementById('hub-ask-out').innerText")
        p.evaluate("()=>__go()")
        until(p, "()=>/64\\.7%/.test(document.querySelector('#hub-detail .h-dec-chance').innerText)")
        until(p, "()=>/43\\.7|64\\.7|changed/.test(document.getElementById('hub-ask-out').innerText)", s=12)
        p.wait_for_timeout(500)
        mixed = [m for m in p.evaluate("()=>__m") if m[0] and m[3] or m[1] and m[2]]
        assert not mixed, len(mixed)
        assert not g.errs, g.errs


def test_line_history_names_the_line_on_the_card(engine, world, monkeypatch):  # noqa: F811
    """Evidence: chart legend and table, the moment the row's line moves; and another app's line, with the card's own row unchanged"""
    sp = mounted(world, "cs2", None, monkeypatch)
    sp.put("A")
    sp.settle("A", None)
    LH = "()=>[...document.querySelectorAll('#hub-detail .h-lh')].map(e=>e.innerText.replace(/\\s+/g,' ')).join(' ')"
    with Page(engine, world, PHONE, "cs2") as g:
        p = g.p
        g.rows("cs2")
        opened(p, VARGO)
        p.wait_for_timeout(1200)
        p.evaluate(TAB, "evidence")
        p.wait_for_selector("#hub-detail .h-lh .h-legend", state="attached")
        assert "Underdog 38.5" in p.evaluate(LH), p.evaluate(LH)
        hold = Hold(p, "**/api/upgrade/line?*")
        hold.on = True
        world.cs2("pp:7001", line=40.5, p_over=.5512, proj=41.3, grade="C", units=0)
        until(p, "()=>/PrizePicks 40\\.5/.test([...document.querySelectorAll('#hub-detail .h-lh')].map(e=>e.innerText.replace(/\\s+/g,' ')).join(' '))")
        assert "Underdog 38.5" in p.evaluate(LH)
        sp.put("both")
        until(p, "()=>/49\\.5/.test(document.querySelector('#hub-detail .v3p-sel3 h4').innerText)")
        now = p.evaluate(LH)
        assert "Underdog 49.5" in now and "Underdog 38.5" not in now, now
        hold.go()
        assert not g.errs, g.errs


@pytest.fixture
def slip_on(world, monkeypatch):  # noqa: F811
    for k in ("SCOUT_WB_SLIP_CHECK", "SCOUT_WB_GENIE_SLIP", "SCOUT_GENIE"):
        monkeypatch.setenv(k, "1")
    return world


def test_the_slip_check_and_its_answer_go_with_the_rows(engine, slip_on, monkeypatch):
    world = slip_on                                                # noqa: F811
    sp = mounted(world, "cs2", None, monkeypatch)
    sp.put("A")
    sp.settle("A", None)
    read = "()=>{const e=document.getElementById('dx-slip-studio')||{};return (e.hidden?'':e.textContent||'').replace(/\\s+/g,' ')}"
    with Page(engine, world, PHONE, "cs2") as g:
        p = g.p
        rows = g.rows("cs2")
        other = next(k for k, t in rows if "vargo" not in t and "Add" in t)
        for i, k in enumerate((VARGO, other)):
            p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] [data-hub=add]`).click()", k)
            p.wait_for_function(f"window.GraderDistinct.legs().length==={i + 1}")
        until(p, "()=>/61\\.2%/.test(document.getElementById('dx-slip-studio')?.textContent||'')")
        assert "Grader's side on" in p.evaluate(read)
        p.evaluate("()=>{const b=document.querySelector('#dx-slip-studio [data-dx=genie]');b&&b.click()}")
        p.wait_for_timeout(1500)
        p.evaluate("()=>{Math.random=()=>.4;window.__s=[[0,'']];setInterval(()=>{const r=(ScoutV3.boardRecs()['" + VARGO.split("|", 1)[1] + "']||ScoutV3.boardRecs()['" + VARGO + "'])?.scout.p_over;const d=document.getElementById('dx-slip-studio');__s.push([r,d.textContent])},20)}")
        sp.put("nums")
        until(p, "()=>__s.at(-1)[0]>.64")
        p.wait_for_timeout(400)
        now = p.evaluate(read)
        assert "61.2%" not in now and "Grader's side on" not in now and "vargo" in now, now
        until(p, "()=>/64\\.7%/.test(document.getElementById('dx-slip-studio').textContent)", s=30)
        assert "Grader's side on" in p.evaluate(read)
        mixed = p.evaluate("()=>__s.filter(([r,t])=>r>.64&&/61\\.2%/.test(t)||r<.64&&/64\\.7%/.test(t)).length")
        assert mixed <= 1, mixed                                   # one look between two paints of the same step
        assert not g.errs, g.errs


def test_a_swap_offered_on_the_slip_goes_with_its_row(engine, world, monkeypatch):  # noqa: F811
    """the slip's own advice names another row's line and chance"""
    sp = mounted(world, "cs2", None, monkeypatch)
    for n in ("nums", "A"):
        sp.put(n)
        sp.settle(n, None)
    text = "()=>(document.querySelector('#hub-slip-content .u-leg-advice')||{textContent:''}).textContent"
    asked = []

    def advice(r):
        legs = json.loads(r.request.post_data)["legs"]
        now = world.record("cs2", VARGO)
        asked.append(now["scout"]["p_over"])
        rep = {"sport": "cs2", "book": "underdog", "row_id": VARGO.split("|")[2], "side": "over", "line": now["offer"]["line"], "p": now["scout"]["p_over"], "player": "vargo", "stat_label": "Kills", "period_label": "Maps 1-2"}
        r.fulfill(status=200, content_type="application/json", body=json.dumps({"legs": [{"id": x["id"], "in_pool": True, "replacement": rep} for x in legs]}))
    with Page(engine, world, PHONE, "cs2") as g:
        p = g.p
        p.route("**/api/upgrade/slip-advice*", advice)
        other = next(k for k, t in g.rows("cs2") if "vargo" not in t and "Add" in t)
        p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] [data-hub=add]`).click()", other)
        until(p, f"()=>/61\\.2%/.test(({text})())")
        p.evaluate("t=>{Math.random=()=>.1;const f=eval(t);window.__s=[];setInterval(()=>{const r=ScoutV3.boardRecs();const x=r['" + VARGO + "'];__s.push([x?.scout.p_over,f()])},20)}", text)
        sp.put("nums")
        until(p, "()=>__s.length&&__s.at(-1)[0]>.64")
        p.wait_for_timeout(300)
        assert "61.2%" not in p.evaluate(text)
        until(p, f"()=>/64\\.7%/.test(({text})())")
        mixed = p.evaluate("()=>__s.filter(([r,t])=>r>.64&&/61\\.2%/.test(t)||r<.64&&/64\\.7%/.test(t)).length")
        assert mixed <= 1, mixed
        assert not g.errs, g.errs
