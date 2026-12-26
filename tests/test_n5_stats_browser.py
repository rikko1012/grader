"""The card's Stats tab after one regrade, at the site's own rhythm: projection of the row beside median and 80% range of the document."""
import json
import re

import pytest

import live_lines as ll
from tests.n5_harness import *  # noqa: F401,F403
from tests.n5_harness import DESK, PHONE, TAB, Page, Sport, find, opened, engine, play, world  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401

READ = """()=>{const d=document.getElementById('hub-detail'),t=d.innerText.replace(/\\s+/g,' '),g=r=>(t.match(r)||[''])[0];
 const h=d.querySelector('.h-dec-chance,#hub-decision');return [(h?h.innerText.replace(/\\s+/g,' '):'').slice(0,70),g(/Projected [\\d.]+, line [\\d.]+/),
 g(/Projection \\(expected total\\) [\\d.]+/),g(/Median · 80% range [^A-Z]{0,18}/),g(/(?:raised|lowered) [\\d.]+%/),g(/80% range [\\d.]+[–-][\\d.]+(?: · median [\\d.]+)?/),g(/Projected (?!at)[\\d.]+ (?=80)/)]}"""


@pytest.mark.parametrize("live", ["1", "0"])
@pytest.mark.parametrize("what", ["flip", "both"])
@pytest.mark.parametrize("sport", ["lol", "nba", "cs2", "soccer", "tennis"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
def test_stats_tab(engine, world, expansion, size, sport, what, live, capfd):  # noqa: F811
    ll.EVERY_S = 5.0
    world.env.mp.setenv("SCOUT_LIVE_LINES", live)
    sp = Sport(world, sport, expansion)
    sp.put("A")
    sp.settle("A", None)
    with Page(engine, world, size, sport) as g:
        p = g.p
        key = find(g.rows(sport), sport)
        opened(p, key)
        p.wait_for_timeout(1500)
        p.evaluate(TAB, "game")
        p.wait_for_timeout(1500)
        p.evaluate("r=>{const f=eval(r);window.__s=[];let l='';const t0=performance.now();setInterval(()=>{const v=f(),k=JSON.stringify(v);if(k!==l){l=k;__s.push([Math.round(performance.now()-t0),v])}},50)}", READ)
        sp.put(what)
        p.wait_for_timeout(48000)
        with capfd.disabled():
            print("\nPLACE|" + json.dumps(["stats", engine.kind, size["width"], sport, what, "live=" + live, p.evaluate("()=>__s"), g.errs], ensure_ascii=True), flush=True)
        p.screenshot(path=f"out/stats-{sport}-{what}-{live}-{engine.kind}-{size['width']}.png")
