"""An answer of Ask on the open card, one regrade, 65 s at the site's own rhythm; live lines on and off."""
import json

import pytest

import live_lines as ll
from tests.n5_harness import *  # noqa: F401,F403
from tests.n5_harness import PHONE, TAB, Page, Sport, find, opened, engine, play, world  # noqa: F401
from tests.test_n5_places_browser import LOG, said


@pytest.mark.parametrize("live", ["1", "0"])
@pytest.mark.parametrize("sport", ["cs2", "lol"])
def test_asklong(engine, world, sport, live, capfd):
    ll.EVERY_S = 5.0
    world.env.mp.setenv("SCOUT_LIVE_LINES", live)
    sp = Sport(world, sport)
    sp.put("A")
    sp.settle("A", None)
    with Page(engine, world, PHONE, sport) as g:
        p = g.p
        key = find(g.rows(sport), sport)
        opened(p, key)
        p.wait_for_timeout(1500)
        p.evaluate(TAB, "ask")
        p.wait_for_timeout(500)
        p.evaluate("()=>document.querySelectorAll('#hub-detail [data-hub=genie-ask]')[0].click()")
        p.wait_for_timeout(2500)
        p.evaluate(LOG, ["#hub-detail .h-dec-chance", "#hub-detail [class*=h-ans]"])
        sp.put("nums")
        p.wait_for_timeout(65000)
        p.evaluate("()=>{const e=document.querySelector('#hub-detail [class*=h-ans]');e&&e.scrollIntoView({block:'center'})}")
        p.screenshot(path=f"out/ask-{sport}-{live}-{engine.kind}.png")
        with capfd.disabled():
            print("\nPLACE|" + json.dumps(["asklong", engine.kind, sport, "live=" + live, [[t, [x[:120] for x in s]] for t, s in said(p)]], ensure_ascii=True), flush=True)
