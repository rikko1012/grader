"""Slip (legs, totals, check), Ask answers, lines tab with every row, age texts: what stands together after a live change."""
import json
import re
import time

import pytest

import live_lines as ll
from tests.n5_harness import *  # noqa: F401,F403
from tests.n5_harness import DESK, PHONE, TAB, Page, Sport, opened, engine, play, world  # noqa: F401
from tests.test_n5_scan_browser import fails
from tests.test_expansion_main_board import expansion  # noqa: F401

SIZES = pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
V = "cs2|underdog|11111111-0000-4000-8000-000000000001"
LOG = """q=>{window.__pl=[];let l='';const f=()=>{const t=q.map(s=>[...document.querySelectorAll(s)].filter(e=>e.getClientRects().length).map(e=>e.innerText.replace(/\\s+/g,' ').trim()).join(' ## '));const k=JSON.stringify(t);if(k!==l){l=k;__pl.push([Math.round(performance.now()),t])}};f();setInterval(f,50);window.__t0=Math.round(performance.now())}"""


def out(capfd, *a):
    with capfd.disabled():
        print("\nPLACE|" + json.dumps(a, ensure_ascii=True), flush=True)


def said(p):
    log, t0 = p.evaluate("()=>[__pl,__t0]")
    return [[t - t0, x] for t, x in log]


def add(p, key):
    p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).querySelector('.h-add,[data-hub=add],[data-hub*=add]').click()", key)
    p.wait_for_timeout(1500)


@SIZES
@pytest.mark.parametrize("what", ["nums", "flip", "both", "units", "GONE"])
def test_slip_two_legs(engine, world, size, what, capfd):
    ll.EVERY_S = 2.0
    sp = Sport(world, "cs2")
    sp.put("A")
    sp.settle("A", V)
    with Page(engine, world, size, "cs2") as g:
        p = g.p
        rows = g.rows("cs2")
        other = [k for k, t in rows if "|underdog|" in k and k != V][:6]
        add(p, V)
        for k in other:
            if p.evaluate("()=>document.querySelectorAll('.u-leg').length") >= 2 and size is DESK:
                break
            try:
                add(p, k)
            except Exception as e:                                                    # noqa: BLE001
                out(capfd, "add", str(e)[:80])
            break
        if size is PHONE:
            p.evaluate("()=>document.querySelector('.sc-v3-tabs [data-v3-nav=slips],[data-hub=slip-open]')?.click()")
        p.wait_for_timeout(3500)
        q = ["#hub-slip-content, #hub-studio-body", ".sb-sum--slip", ".u-head2,.u-slip-metrics", f"#hub-rows>tr[data-record='{V}']"]
        p.evaluate(LOG, q)
        if what == "GONE":
            sp.gone()
        else:
            sp.put(what)
        p.wait_for_timeout(9000)
        p.evaluate("()=>{const b=[...document.querySelectorAll('[data-u=etype]')].find(e=>e.getAttribute('aria-pressed')==='false'&&e.getClientRects().length);b&&b.click()}")
        p.wait_for_timeout(3500)
        p.evaluate("()=>{const b=[...document.querySelectorAll('[data-u=check]')].find(e=>e.getClientRects().length);b&&b.click()}")
        p.wait_for_timeout(3000)
        out(capfd, "slip", engine.kind, size["width"], what, [[t, [x[:1100] for x in s]] for t, s in said(p)], g.errs, [r[2][:40] for r in g.reads][-14:])
        p.screenshot(path=f"out/slip2-{what}-{engine.kind}-{size['width']}.png")
        # the page is loaded again: the leg comes from what was saved
        p.reload()
        p.wait_for_timeout(5000)
        if size is PHONE:
            p.evaluate("()=>document.querySelector('.sc-v3-tabs [data-v3-nav=slips],[data-hub=slip-open]')?.click()")
        p.wait_for_timeout(3000)
        out(capfd, "slip-reload", engine.kind, size["width"], what, p.evaluate("()=>[...document.querySelectorAll('#hub-slip-content .u-leg, #hub-studio-body .u-leg')].filter(e=>e.getClientRects().length).map(e=>e.innerText.replace(/\\s+/g,' '))"))


@SIZES
@pytest.mark.parametrize("sport", ["cs2", "nba", "nfl", "lol"])
def test_ask_answer(engine, world, size, sport, capfd):
    """An answer of Ask on the card (Genie) names the line and chance of its moment: what stands beside it after a change?"""
    from tests.n5_harness import find
    ll.EVERY_S = 2.0
    sp = Sport(world, sport)
    sp.put("A")
    sp.settle("A", None)
    with Page(engine, world, size, sport) as g:
        p = g.p
        key = find(g.rows(sport), sport)
        opened(p, key)
        p.wait_for_timeout(1500)
        p.evaluate(TAB, "ask")
        p.wait_for_timeout(500)
        asks = p.evaluate("()=>[...document.querySelectorAll('#hub-detail [data-hub=genie-ask]')].map(b=>b.textContent)")
        for n in range(min(2, len(asks))):
            p.evaluate("n=>document.querySelectorAll('#hub-detail [data-hub=genie-ask]')[n].click()", n)
            p.wait_for_timeout(2500)
            p.evaluate(LOG, ["#hub-detail .v3p-sel3 h4", "#hub-detail .h-dec-chance", "#hub-detail .h-ans, #hub-detail [class*=h-ans], #hub-detail .h-genie, #hub-detail .h-ask-panel"])
            sp.put("nums" if n == 0 else "both")
            p.wait_for_timeout(8000)
            whole = p.evaluate("()=>{const t=document.getElementById('hub-detail').innerText.replace(/\\s+/g,' ');const i=t.lastIndexOf('Ask');return t.slice(-900)}")
            out(capfd, "ask", engine.kind, size["width"], sport, asks[n], [[t, [x[:700] for x in s]] for t, s in said(p)][:8], whole, g.errs)
            sp.put("A")
            p.wait_for_timeout(6000)


@SIZES
@pytest.mark.parametrize("fault", ["none", "live", "lines"])
def test_ages(engine, world, size, fault, capfd):
    """The page's clock runs on 4 minutes while questions fail or the page is hidden: no age may read younger without a new reading."""
    ll.EVERY_S = 2.0
    sp = Sport(world, "cs2")
    sp.put("A")
    sp.settle("A", V)
    with Page(engine, world, size, "cs2", init="{const n=Date.now;window.__skip=0;Date.now=()=>n()+window.__skip}") as g:
        p = g.p
        g.rows("cs2")
        opened(p, V)
        p.wait_for_timeout(2000)
        AGES = "()=>[...document.querySelectorAll('#hub-detail .bl-nm small,#hub-detail .h-dec-book,#hub-detail [class*=seen],#hub-detail time,#hub-rows>tr[data-record*=\"11111111\"],#hub-refresh-note,[data-hub=refresh],#hub-health')].filter(e=>e.getClientRects().length).map(e=>[e.className||e.id,(e.innerText.match(/(just now|now|\\d+ ?(?:s|m|min|h)\\b(?: ago)?)/ig)||[]).join(',')])"
        got = [["start", p.evaluate(AGES)]]
        if fault == "live":
            fails("live")(p)
            fails("board")(p)
        if fault == "lines":
            fails("card-lines")(p)
        p.evaluate("()=>__hide(true)")
        p.evaluate("()=>{window.__skip=240000}")
        p.wait_for_timeout(500)
        p.evaluate("()=>__hide(false)")
        for n in (1, 4, 9):
            p.wait_for_timeout(n * 1000)
            got.append([n, p.evaluate(AGES)])
        sp.put("nums")
        for n in (3, 5):
            p.wait_for_timeout(n * 1000)
            got.append(["nums" + str(n), p.evaluate(AGES)])
        r = world.record("cs2", V)
        out(capfd, "ages", engine.kind, size["width"], fault, got, r["offer"].get("seen_at"), time.strftime("%H:%M:%S", time.gmtime()), g.errs)


@SIZES
@pytest.mark.parametrize("live", ["1", "0"])
@pytest.mark.parametrize("fault", ["none", "live", "hidden", "nums"])
def test_true_ages(engine, world, size, live, fault, capfd, monkeypatch):
    """150 s of real time: the age written on the row and the card against the true age of the line's last reading."""
    import datetime
    from tests.test_n5_scan_browser import hide
    monkeypatch.setenv("SCOUT_LIVE_LINES", live)
    ll.EVERY_S = 2.0
    sp = Sport(world, "cs2")
    sp.put("A")
    sp.settle("A", V)
    with Page(engine, world, size, "cs2") as g:
        p = g.p
        g.rows("cs2")
        opened(p, V)
        p.wait_for_timeout(2000)
        if fault == "live":
            for q in ("live", "board"):
                fails(q)(p)
        READ = """()=>{const o={},T=e=>e?e.innerText.replace(/\\s+/g,' '):'';const tr=document.querySelector('#hub-rows>tr.is-expanded')||document.querySelector('#hub-rows>tr[data-record*="11111111-0000-4000-8000-000000000001"]');
          o.row=(T(tr).match(/(\\d+) ?(?:min ago|m\\b)|just now|now/i)||[''])[0];o.card=(T(document.getElementById('hub-detail')).match(/checked (?:just now|\\d+ (?:min|h) ago)/)||[''])[0];
          o.lines=[...document.querySelectorAll('#hub-detail .bl-nm small,#hub-detail .bl small')].map(T).filter(x=>/ago|now/i.test(x)).slice(0,3);return o}"""
        got, t0 = [], time.time()
        if fault == "hidden":
            hide(True)(p)
        while time.time() - t0 < 150:
            if fault == "hidden" and time.time() - t0 > 130:
                hide(False)(p)
                fault = "hidden, shown again"
            r = world.record("cs2", V)
            true = (time.time() - datetime.datetime.fromisoformat(r["offer"]["seen_at"]).timestamp()) / 60
            got.append([round(time.time() - t0), round(true, 2), p.evaluate(READ)])
            if fault == "nums":
                sp.put("nums" if len(got) % 4 < 2 else "A")
            p.wait_for_timeout(7000)
        out(capfd, "true ages", engine.kind, size["width"], "live=" + live, fault, got, g.errs)
