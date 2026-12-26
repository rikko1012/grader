import json
import time

import live_lines as ll
from tests.n5_harness import *  # noqa: F401,F403
from tests.n5_harness import PHONE, TAB, Page, Sport, find, opened, engine, play, world  # noqa: F401
from tests.test_n5_stale_browser import HEAD


def test_pic(engine, world, capfd):
    ll.EVERY_S = 5.0
    sp = Sport(world, "lol")
    sp.put("A")
    sp.settle("A", None)
    with Page(engine, world, PHONE, "lol") as g:
        p = g.p
        key = find(g.rows("lol"), "lol")
        opened(p, key)
        p.wait_for_timeout(1500)
        p.evaluate(TAB, "game")
        p.wait_for_timeout(1500)
        head = p.evaluate(HEAD)
        sp.put("flip")
        t0 = time.time()
        while p.evaluate(HEAD) == head and time.time() - t0 < 25:
            p.wait_for_timeout(30)
        t1 = time.time()
        p.evaluate("()=>{const e=[...document.querySelectorAll('#hub-detail dt,#hub-detail td,#hub-detail th,#hub-detail span')].filter(x=>/80% range/.test(x.textContent)&&x.getClientRects().length).pop();for(let q=e;q;q=q.parentElement)if(q.scrollHeight>q.clientHeight+5&&/auto|scroll/.test(getComputedStyle(q).overflowY)){q.scrollTop+=e.getBoundingClientRect().top-560;break}window.scrollBy(0,e.getBoundingClientRect().top-560)}")
        p.wait_for_timeout(300)
        p.screenshot(path=f"out/lol-median-{engine.kind}.png")
        R = "()=>(document.getElementById('hub-detail').innerText.replace(/\\s+/g,' ').match(/Projection \\(expected total\\).{0,60}/)||[''])[0]"
        was = p.evaluate(R)
        while p.evaluate(R) == was and time.time() - t1 < 45:
            p.wait_for_timeout(50)
        with capfd.disabled():
            print("\nPLACE|" + json.dumps(["lolpic", was, round(time.time() - t1, 1), p.evaluate(R)], ensure_ascii=True), flush=True)
