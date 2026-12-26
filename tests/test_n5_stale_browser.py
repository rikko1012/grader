"""Every sentence with a number on the open card right after a change of its row, against the same card once its document has been read again:
what was said in between and is said otherwise afterwards was of another moment."""
import json
import os
import re
import time

import pytest

import live_lines as ll
from tests.n5_harness import *  # noqa: F401,F403
from tests.n5_harness import PHONE, TAB, Page, Sport, find, opened, engine, play, world  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401

LINES = """()=>{const d=document.getElementById('hub-detail');d.querySelectorAll('details').forEach(x=>x.open=true);
 return d.innerText.split('\\n').map(x=>x.replace(/\\s+/g,' ').trim()).filter(x=>/\\d/.test(x)&&!/ ago|Starts in| in \\d+h|^\\d+[hm] /.test(x))}"""
HEAD = "()=>{const q=s=>(document.querySelector('#hub-detail '+s)||{}).innerText||'';return (q('.v3p-sel3 h4')+q('.h-dec-chance')+q('#hub-decision')).replace(/\\s+/g,' ')+((document.getElementById('hub-detail').innerText.match(/Projected [\\d.]+, line [\\d.]+/)||[''])[0])}"


@pytest.mark.parametrize("sport", ["cs2", "nba", "nfl", "lol", "soccer", "tennis", "dota"])
def test_stale(engine, world, expansion, sport, capfd, monkeypatch):  # noqa: F811
    ll.EVERY_S = 1.0
    if sport == "dota":
        from tests.test_dota_grades_on_browser import _board
        expansion = _board(monkeypatch)
        world.again = lambda: __import__("server")._RESULTS.clear()
    sp = Sport(world, sport, expansion)
    sp.put("A")
    sp.settle("A", None)
    only = [x for x in os.environ.get("N5_ONLY", "").split(",") if x]
    with Page(engine, world, PHONE, sport) as g:
        p = g.p
        key = find(g.rows(sport), sport)
        opened(p, key)
        p.wait_for_timeout(1500)
        p.evaluate("()=>{Math.random=()=>.2}")
        tabs = p.evaluate("()=>[...new Set([...document.querySelectorAll('#hub-detail [data-v3p-tab]')].map(b=>b.dataset.v3pTab))]")
        found = {}
        for tab in tabs:
            if only and tab not in only:
                continue
            p.evaluate(TAB, tab)
            p.wait_for_timeout(2500)
            for what in ("flip", "both", "nums", "A"):
                head, n = p.evaluate(HEAD), len(g.reads)
                t0 = time.time()
                sp.put(what)
                while p.evaluate(HEAD) == head and time.time() - t0 < 12:
                    p.wait_for_timeout(50)
                if time.time() - t0 >= 12:
                    found.setdefault(tab, []).append([what, "the card did not change in 12 s"])
                    continue
                p.wait_for_timeout(350)
                first, at = p.evaluate(LINES), time.time()
                while time.time() - at < 14 and not any(r[2].startswith("line?") for r in g.reads[n:]):
                    p.wait_for_timeout(100)
                read = round(time.time() - at, 1)
                p.wait_for_timeout(4500)
                last = p.evaluate(LINES)
                a, b = [x for x in first if x not in last], [x for x in last if x not in first]
                if a:
                    found.setdefault(tab, []).append([what, read, [x[:160] for x in a][:14], [x[:160] for x in b][:14]])
        with capfd.disabled():
            print("\nPLACE|" + json.dumps(["stale", engine.kind, sport, tabs, found, g.errs], ensure_ascii=True), flush=True)
