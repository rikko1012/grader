"""Evidence tab, line moves, every answer but the live question comes 3 s late: which text still names the old line, and for how long."""
import json
import time

import pytest

import live_lines as ll
from tests.n5_harness import *  # noqa: F401,F403
from tests.n5_harness import PHONE, TAB, Page, Sport, opened, engine, play, world  # noqa: F401

import os
LIVE = os.environ.get("N5_LIVE", "1")
V = "cs2|underdog|11111111-0000-4000-8000-000000000001"
W = r"""()=>{window.__s=[];let l='';const t0=performance.now();setInterval(()=>{const d=document.getElementById('hub-detail');if(!d)return;
 const h=(d.querySelector('.v3p-sel3 h4')||{}).innerText||'';const w=document.createTreeWalker(d,NodeFilter.SHOW_TEXT);const o=[];let n;
 while(n=w.nextNode()){const p=n.parentElement;if(/49\.5|38\.5/.test(n.data)&&p.getClientRects().length&&getComputedStyle(p).visibility!=='hidden'){let q=p,c=[];for(let i=0;i<3&&q&&q!==d;i++,q=q.parentElement)c.push(q.tagName.toLowerCase()+'.'+String(q.className.baseVal??q.className).split(' ')[0]);o.push(n.data.trim().slice(0,60)+' <'+c.join('<')+'>')}}
 const k=JSON.stringify([h,o]);if(k!==l){l=k;__s.push([Math.round(performance.now()-t0),h,o])}},50)}"""


@pytest.mark.parametrize("tab", ["evidence", "results"])
def test_slow(engine, world, tab, capfd):
    ll.EVERY_S = 5.0
    world.env.mp.setenv("SCOUT_LIVE_LINES", LIVE)
    sp = Sport(world, "cs2")
    sp.put("both")
    sp.settle("both", V)
    with Page(engine, world, PHONE, "cs2") as g:
        p = g.p
        g.rows("cs2")
        opened(p, V)
        p.wait_for_timeout(1500)
        p.evaluate(TAB, tab)
        p.wait_for_timeout(2500)
        p.evaluate("()=>{const f=window.fetch;window.fetch=async(...a)=>{const u=String(a[0]?.url||a[0]);const r=await f(...a);if(/api\\/upgrade/.test(u)&&!/upgrade\\/live/.test(u))await new Promise(z=>setTimeout(z,3000));return r}}")
        p.evaluate(W)
        sp.put("A")
        from tests.test_n5_stale_browser import HEAD
        head = p.evaluate(HEAD)
        t0 = time.time()
        while p.evaluate(HEAD) == head and time.time() - t0 < 70:
            p.wait_for_timeout(30)
        p.evaluate("()=>{const e=document.querySelector('#hub-detail .h-lh .h-legend');if(e)window.scrollBy(0,e.getBoundingClientRect().top-420)}")
        p.wait_for_timeout(250)
        p.screenshot(path=f"out/slow-{tab}-{LIVE}.png")
        p.wait_for_timeout(9000)
        with capfd.disabled():
            print("\nPLACE|" + json.dumps(["slow", tab, p.evaluate("()=>__s")], ensure_ascii=True), flush=True)
