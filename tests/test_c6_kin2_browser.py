import json, time, pytest
import live_lines as ll
from tests.live5_harness import *  # noqa
from tests.live5_harness import PHONE, SIDE, TAB, Page, Sport, engine, env, find, opened, play, st, world  # noqa
from tests.test_c6_strict_browser import TABS, DESK
from tests.test_expansion_main_board import expansion  # noqa
Q = "()=>{const e=document.querySelector('#hub-detail .h-lh');return e?e.innerText.replace(/\\s+/g,' ').slice(0,900):'none'}"
L = "()=>[...document.querySelectorAll('#hub-detail .bl-row')].map(e=>e.innerText.replace(/\\s+/g,' ')).join(' ## ').slice(0,300)"


def test_kin2(engine, expansion, world, monkeypatch, capfd):
    monkeypatch.setattr(ll, "EVERY_S", 1.5)
    sp = Sport(world, "cs2", expansion)
    sp.put("A"); sp.settle("A", None)
    got = []
    with Page(engine, world, DESK, "cs2") as g:
        key = find(g.rows("cs2"), "cs2"); opened(g.p, key); g.p.wait_for_timeout(2000)
        g.p.evaluate(TAB, "evidence"); g.p.wait_for_timeout(500)
        got.append(["A", g.p.evaluate(Q), g.p.evaluate(L)])
        n = len(g.reads)
        world.cs2("pp:7001", line=41.5, p_over=.5234, proj=41.3, grade="C+", units=0)
        for s in (4, 8, 15, 30):
            g.p.wait_for_timeout(s * 1000)
            got.append([s, g.p.evaluate(Q), g.p.evaluate(L)])
        got.append(["reads", [r[2][:60] for r in g.reads[n:]][-20:]])
    with Page(engine, world, DESK, "cs2", user="good-fresh") as g:
        g.rows("cs2"); opened(g.p, key); g.p.wait_for_timeout(2000)
        g.p.evaluate(TAB, "evidence"); g.p.wait_for_timeout(500)
        got.append(["fresh", g.p.evaluate(Q), g.p.evaluate(L)])
    with capfd.disabled():
        for x in got: print("\nKIN", json.dumps(x, ensure_ascii=True)[:1300], flush=True)
