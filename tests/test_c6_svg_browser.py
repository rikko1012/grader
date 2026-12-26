import json, time, pytest
import live_lines as ll
from tests.live5_harness import *  # noqa
from tests.live5_harness import PHONE, SIDE, TAB, Page, Sport, engine, env, find, opened, play, st, world  # noqa
from tests.test_c6_strict_browser import TABS, DESK
from tests.test_expansion_main_board import expansion  # noqa
Q = """()=>{const d=document.getElementById('hub-detail');return [...d.querySelectorAll('svg')].filter(s=>/Team0/.test(s.textContent)).map(s=>{let e=s,o=[];while(e&&e!==d){o.push(e.tagName+'.'+(e.getAttribute('class')||'').slice(0,30));e=e.parentElement}return [s.getClientRects().length,o.slice(0,5).join('<'),s.textContent.slice(0,80)]})}"""


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
def test_svg(engine, expansion, world, size, monkeypatch, capfd):
    monkeypatch.setattr(ll, "EVERY_S", 1.5)
    sp = Sport(world, "cs2", expansion)

    def look(p):
        o = {}
        for t in p.evaluate(TABS):
            p.evaluate(TAB, t); p.wait_for_timeout(400)
            v = p.evaluate(Q)
            if v: o[t] = v[:2]
        return o
    got = {}
    sp.put("both"); sp.settle("both", None)
    for n in (1, 2):
        with Page(engine, world, size, "cs2", user="good-fresh") as g:
            key = find(g.rows("cs2"), "cs2"); opened(g.p, key); g.p.wait_for_timeout(2500)
            got[f"fresh{n}"] = look(g.p); g.p.wait_for_timeout(3000); got[f"fresh{n}b"] = look(g.p)
    sp.put("A"); sp.settle("A", key)
    with Page(engine, world, size, "cs2") as g:
        g.rows("cs2"); opened(g.p, key); g.p.wait_for_timeout(2500)
        got["A"] = look(g.p); g.p.evaluate("()=>{Math.random=()=>.12}")
        sp.put("both"); g.p.wait_for_timeout(12000)
        got["live"] = look(g.p); g.p.wait_for_timeout(5000); got["live2"] = look(g.p)
    with capfd.disabled():
        print("\nC6|" + json.dumps(["SVG", got]), flush=True)
