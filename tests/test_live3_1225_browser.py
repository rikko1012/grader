"""live3-1225: live lines together with the next website release. What listens to the board also hears a change that is written in place, no
waiting row is forgotten, hundreds of open cards do not read their documents in the same second, and a Genie request has an order of its own.
live5-1227: until its document is here an open card and its row keep the numbers they had, and change together (the branch changed the card at once
and took the parts of the old document away)."""
import json
import re

import pytest

from tests.test_launch_board_browser import FLAGS
from tests.test_live_lines_1223_browser import (CHANCE, CLOCK, HELD, PHONE, DESK, SHOWN, Page, board, edit, engine, numbers, play, quick,  # noqa: F401
                                                sided)
from tests.test_speed_pages_1217_browser import big  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401

SOON = """const st=window.setTimeout;window.__waits=[];window.setTimeout=(f,ms,...a)=>{if(ms===55000)return st(f,2500,...a);return st(f,ms,...a)};"""
CARD = "()=>{const m=(document.querySelector('#hub-detail .h-dec-chance')||{textContent:''}).textContent.match(/[\\d.]+%/);return m&&m[0]}"
OPEN = "k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] .h-player`).click()"
READY = f"()=>!document.getElementById('hub-card').hidden&&!!({CARD})()"


def documents(p, key):
    """The card's documents with the row the server has now; -> [seconds on the page's clock] of each read of this line."""
    import server
    import workspace_api

    def line(route):
        r = next(r for r in json.loads(workspace_api.snapshot(server)["body"])["records"] if key.endswith("|" + r["offer"]["offer_id"]))
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"record": r, "history": r.get("history")}))
    p.route("**/api/upgrade/line?*", line)
    p.evaluate("""()=>{window.__read=[];const f=window.fetch;window.fetch=function(u){if(typeof u==='string'&&/\\/(line|player-research)\\?/.test(String(u)))__read.push([/player-research/.test(String(u))?'research':'line',performance.now()]);return f.apply(this,arguments)}}""")


PAIRS = """()=>{window.__pairs=[];const of=(q,x)=>((x||document).querySelector(q)?.textContent.match(/[\\d.]+%/)||[''])[0];const f=()=>{const d=document.getElementById('hub-detail'),
  t=d&&document.querySelector(`#hub-rows>tr[data-record="${d.dataset.id}"]`);if(t&&!document.getElementById('hub-card').hidden){const x=of('.h-dec-chance',d)+' '+of('.h-c-scout',t);if(__pairs.at(-1)?.[0]!==x)__pairs.push([x,performance.now()])}requestAnimationFrame(f)};f()}"""


def news(g, chance):
    """our own numbers move, and the page has them"""
    v = g.p.evaluate(HELD)
    g.w_board.put(numbers(chance))
    g.p.wait_for_function("v=>scoutLiveHooks.held('cs2')!==v", arg=v, timeout=9000)


def opened(g, board):
    p, g.w_board = g.p, board
    a = sided(g)[1]
    documents(p, a)
    p.evaluate(OPEN, a)
    p.wait_for_function(READY, timeout=20000)
    p.wait_for_timeout(1500)
    was = p.evaluate(CARD)
    assert p.evaluate(CHANCE, a) == was
    p.evaluate(PAIRS)
    p.evaluate("()=>{__read.length=0}")
    return a, was


def test_an_open_card_reads_its_new_numbers_at_a_moment_of_its_own_and_its_row_goes_with_it(engine, board):
    with Page(engine, board, PHONE) as g:
        p = g.p
        a, was = opened(g, board)
        p.evaluate("()=>{Math.random=()=>.16}")
        news(g, {a: .613})
        t0 = p.evaluate("()=>performance.now()")
        p.wait_for_timeout(600)
        assert p.evaluate(CARD) == p.evaluate(CHANCE, a) == was and not p.evaluate("()=>__read.length")
        news(g, {a: .587})                                       # news while it waits: the wait does not start again
        p.wait_for_function(f"()=>({CARD})()==='58.7%'", timeout=9000)
        p.wait_for_timeout(1500)
        read, pairs = p.evaluate("()=>[__read,__pairs]")
        assert [k for k, _ in read] == ["line"], read            # one read for both changes; his past games and research are the same as before
        assert 2500 < read[0][1] - t0 < 6500, (read, t0)         # .16 of thirty seconds after the first of them
        assert [x for x, _ in pairs] == [f"{was} {was}", "58.7% 58.7%"], pairs      # in no frame two moments
        assert not p.evaluate("()=>document.getElementById('hub-card').hidden") and not g.errs


def test_a_card_that_waits_for_its_document_is_whole_and_can_be_used(engine, board):
    """The wait is up to thirty seconds: nothing on the card may look busy or be blocked, all of it is of one moment, and Add works: it takes
    the row's present numbers, and card and row say them before it does."""
    look = """()=>{const c=document.getElementById('hub-card'),b=[...c.querySelectorAll('[data-hub*="detail-add"]')];
        return {busy:[...c.querySelectorAll('[aria-busy="true"]')].map(x=>x.className||x.id),add:b.map(x=>[x.textContent.trim(),x.disabled||x.inert||!!x.closest('[inert]')]),
                text:c.innerText,said:(%s)()}}""" % CARD
    with Page(engine, board, PHONE) as g:
        p = g.p
        a, was = opened(g, board)
        before = p.evaluate(look)
        p.evaluate("()=>{Math.random=()=>.9}")
        news(g, {a: .613})
        p.wait_for_timeout(1500)
        now = p.evaluate(look)
        assert not p.evaluate("()=>__read.length")                                    # it still waits
        assert before["busy"] == now["busy"] == [] and before["add"] and now["add"] == before["add"], (before["add"], now["busy"], now["add"])
        assert now["said"] == was and "61.3%" not in now["text"], now["text"]
        slips = p.evaluate("()=>JSON.stringify(localStorage)")
        p.evaluate("()=>[...document.querySelectorAll('#hub-card [data-hub*=\"detail-add\"]')].find(x=>x.offsetParent).click()")
        p.wait_for_timeout(800)
        after = p.evaluate("()=>JSON.stringify(localStorage)")
        assert after != slips or p.evaluate(look)["add"] != now["add"]
        assert p.evaluate(CARD) == p.evaluate(CHANCE, a) == "61.3%"
        assert not p.evaluate("()=>__read.length") and not g.errs


def test_a_card_that_is_closed_while_it_waits_reads_nothing(engine, board):
    with Page(engine, board, PHONE) as g:
        p = g.p
        a, was = opened(g, board)
        p.evaluate("()=>{Math.random=()=>.107}")
        news(g, {a: .613})
        p.wait_for_timeout(300)
        p.keyboard.press("Escape")
        p.wait_for_function("()=>document.getElementById('hub-card').hidden", timeout=5000)
        p.evaluate("()=>{window.__from=performance.now()}")
        p.wait_for_function("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] .h-c-scout`).textContent.includes('61.3%')", arg=a, timeout=3000)      # its row waits for no card now
        p.wait_for_timeout(5000)
        assert not p.evaluate("()=>__read.filter(x=>x[0]==='line'&&x[1]>__from)").__len__() and not g.errs


def test_a_waiting_row_that_cannot_be_drawn_yet_is_drawn_later(engine, board):
    """An open card brings its waiting row up to date. When that row could not be drawn at this moment it was forgotten: the row kept the old
    chance until the next whole paint."""
    with Page(engine, board, PHONE, init=SOON.replace("2500", "7000")) as g:
        p = g.p
        a = sided(g)[1]
        documents(p, a)
        was, v = p.evaluate(CHANCE, a), p.evaluate(HELD)
        same = {}

        def news(recs):                                          # the chance alone: a new projection would also bring its match in
            same.update({id(r): r["scout"].get("projection") for r in recs})
            numbers({a: .613})(recs)
            for r in recs:
                if r["scout"].get("projection") is not None:
                    r["scout"]["projection"] = same[id(r)]
        board.put(news)
        p.wait_for_function("v=>scoutLiveHooks.held('cs2')!==v", arg=v, timeout=9000)
        p.wait_for_timeout(700)
        assert p.evaluate(CHANCE, a) == was != "61.3%"            # it waits
        p.evaluate("()=>{const b=document.getElementById('hub-rows');b.__is=b.__sport;b.__sport='elsewhere'}")      # the rows are not the board's own just now
        p.evaluate(OPEN, a)
        p.wait_for_function(f"()=>({CARD})()==='61.3%'", timeout=9000)
        p.evaluate("()=>{const b=document.getElementById('hub-rows');b.__sport=b.__is}")
        p.wait_for_function("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] .h-c-scout`).textContent.includes('61.3%')", arg=a, timeout=12000)
        assert not g.errs


def test_auto_build_hears_a_count_that_changes_in_its_place(engine, board):
    """No sport box of its own count yet: Auto-build leaves out a sport whose tab counts nothing. The tab's count is text and a class that
    change where they stand."""
    with Page(engine, board, DESK) as g:
        p = g.p
        p.evaluate("()=>{location.hash='#/slips?tab=build'}")
        p.wait_for_selector("#hub-generation-sports .sb-sport-bar", state="attached", timeout=20000)
        p.wait_for_timeout(1500)
        box = "[...document.querySelectorAll('#hub-generation-sports>label')].find(l=>l.querySelector('input').value==='cs2')"
        hidden, tab = f"()=>{box}.classList.contains('sb-sport-empty')", "document.querySelector('#hub-sports [data-id=cs2] span')"
        p.evaluate(f"()=>{{{box}.querySelector('.h-gen-n')?.remove();{tab}.className='h-n-wait';{tab}.textContent='0'}}")
        p.wait_for_timeout(400)
        assert not p.evaluate(hidden)                            # not counted yet
        p.evaluate(f"()=>{{{tab}.className=''}}")
        p.wait_for_function(hidden, timeout=3000)
        p.evaluate(f"()=>{{{tab}.firstChild.data='12'}}")
        p.wait_for_function(f"()=>!({hidden})()", timeout=3000)
        assert not g.errs


def test_a_genie_request_does_not_keep_the_last_lists_order(engine, board, monkeypatch):
    """After a live step the rows keep their places. A request is a list of its own, also when its filters and order are those already set."""
    for flag in FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_GENIE", "1")
    with Page(engine, board, DESK, init=CLOCK) as g:
        p = g.p
        p.route("**/api/upgrade/genie-ask", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(
            {"command": {"sports": ["cs2"], "chance_first": True}, "found": [], "unknown": [], "many": [], "missing": [], "idle": [], "known": True})))
        p.evaluate("()=>{const q=document.getElementById('hub-sort');q.value='chance';q.dispatchEvent(new Event('change',{bubbles:true}))}")
        p.wait_for_timeout(700)
        up = sided(g)[-1]
        v = p.evaluate(HELD)
        board.put(numbers({up: .991}))
        p.wait_for_function("v=>scoutLiveHooks.held('cs2')!==v", arg=v, timeout=9000)
        p.wait_for_timeout(700)
        assert p.evaluate(SHOWN)[0][0] != up                     # nothing moves under the reader
        p.locator("#hub-q").fill("cs2 highest chance")
        p.locator("#hub-q").press("Enter")
        p.wait_for_selector(".h-gq-undo", timeout=9000)
        p.wait_for_function("k=>document.querySelector('#hub-rows>tr[data-record]').dataset.record===k", arg=up, timeout=5000)
        assert not g.errs


def test_switched_off_a_page_keeps_no_copies_and_asks_nothing(engine, board, monkeypatch):
    monkeypatch.setenv("SCOUT_LIVE_LINES", "0")
    with Page(engine, board, PHONE, init="{const now=performance.now.bind(performance);performance.now=()=>now()+61000}") as g:      # a page a minute old
        p = g.p
        rid, line = p.evaluate(SHOWN)[0]
        board.put(edit({rid}))
        p.evaluate("()=>document.querySelector('#u-hub [data-hub=refresh]').click()")
        g.shows(rid, f"{float(line) + 1:g}", 15000)
        assert p.evaluate(HELD) is None and p.evaluate("()=>[typeof ScoutLive,typeof ScoutLiveSteps]") == ["undefined", "undefined"]
        assert not g.asked("live") and not g.errs


def test_every_watcher_of_the_sport_tabs_and_counts_hears_a_change_in_place():
    """The tabs, counts and rows are written in place (live-1223): a watcher that only hears new nodes is deaf to that."""
    from pathlib import Path
    web = Path(__file__).resolve().parent.parent / "web"
    live = (web / "v3" / "app-live.js").read_text(encoding="utf-8")
    slips = (web / "v3" / "slips.js").read_text(encoding="utf-8")
    assert re.search(r"new MutationObserver\(aged\)\.observe\(row, \{childList: true, subtree: true, attributes: true, attributeFilter: \['aria-pressed'\]\}\)", live)
    assert re.search(r"\.observe\(strip, \{childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: \['aria-busy', 'class'\]\}\)", slips)
