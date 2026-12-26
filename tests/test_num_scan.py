"""Every live change on an open card and its row, sampled every 50 ms and every frame. A finding is printed, never hidden behind a pass."""
import json
import os
import re

import pytest

from tests.num_harness import *  # noqa: F401,F403
from tests.num_harness import AGE, DESK, PHONE, REC, Page, judge, lines, only  # noqa: F401

NAMES = {"cs2": ("vargo", "underdog"), "nba": ("Karl Anders", "prizepicks"), "nfl": ("Sam Field", "underdog"), "lol": ("Kratos", "underdog")}


def st(line, side, p, letter, units, proj, **kw):
    return dict(line=line, side=side, p=p, letter=letter, units=units, proj=proj, **kw)


def put(w, sport, s):
    """This state, into the feeds the server reads."""
    over = s["p"] if s["side"] == "over" else round(1 - s["p"], 4)
    if sport == "cs2":
        w.both("11111111-0000-4000-8000-000000000001", p_over=over, proj=s["proj"], line=s["line"], grade=s["letter"], units=s["units"])
    elif sport in ("nba", "nfl"):
        w.sport(sport, "pp:1" if sport == "nba" else "ud:n1", p_over=over, proj=s["proj"], line=s["line"])
    else:
        w.lol_row("Kratos", "underdog", p_over=over, proj=s["proj"], line=s["line"], letter=s["letter"])


L = {"over": "Lean Over", "under": "Lean Under"}
S = {"cs2": {"A": st(38.5, "over", .6123, "B", .5, 41.3), "nums": st(38.5, "over", .6471, "B+", 1, 43.7), "flip": st(38.5, "under", .6171, "B", .5, 36.2),
             "line": st(28.5, "over", .6971, "A-", 1.5, 41.9), "both": st(49.5, "under", .6671, "A-", 1.5, 40.6), "letter": st(38.5, "over", .6123, "A", 2, 41.3),
             "units": st(38.5, "over", .6123, "B", 1.0, 41.3), "proj": st(38.5, "over", .6123, "B", .5, 44.4)},
     "nba": {"A": st(20.5, "under", .5588, None, 0, 19.6), "nums": st(20.5, "under", .5829, None, 0, 18.3), "flip": st(20.5, "over", .5829, None, 0, 22.7),
             "line": st(16.5, "under", .5329, None, 0, 15.9), "both": st(17.5, "over", .6129, None, 0, 19.8), "proj": st(20.5, "under", .5588, None, 0, 18.8)},
     "lol": {"A": st(7.5, "over", .5631, "B-", 0, 8.4), "nums": st(7.5, "over", .5974, "B", 0, 8.9), "flip": st(7.5, "under", .5974, "B", 0, 6.7), "both": st(9.5, "under", .6271, "B+", 0, 8.1)},
     "nfl": {"A": st(264.5, "over", .5614, None, 0, 274.9), "nums": st(264.5, "over", .5871, None, 0, 281.3), "flip": st(264.5, "under", .5871, None, 0, 251.7),
             "line": st(259.5, "over", .5771, None, 0, 276.6), "both": st(279.5, "under", .5671, None, 0, 268.8)}}


def show(p, tab):
    p.evaluate("t=>document.querySelector(`#hub-detail [data-v3p-tab=\"${t}\"]`)?.click()", tab)
    p.wait_for_timeout(900)


def key_of(rows, name, book):
    return next(k for k, t in rows if name in t and f"|{book}|" in k)


def fresh_page(engine, w, size, sport, key, side=None, tab=None):
    """The same server state on a page with live lines off."""
    w.env.mp.setenv("SCOUT_LIVE_LINES", "0")
    try:
        with Page(engine, w, size, sport, user="good-other") as g:
            g.rows(sport)
            assert g.p.evaluate("()=>typeof ScoutLive") == "undefined"
            g.p.evaluate("k=>{window.__key=k}", key)
            g.open(key)
            if side:
                g.p.evaluate("s=>{const b=document.querySelector(`#hub-decision .h-side-toggle [data-id=${s}]`);if(b.getAttribute('aria-pressed')!=='true')b.click()}", side)
                g.p.wait_for_timeout(600)
            if tab:
                show(g.p, tab)
            g.p.wait_for_timeout(1500)
            g.p.evaluate(REC)
            return g.p.evaluate("()=>__see()")
    finally:
        w.env.mp.setenv("SCOUT_LIVE_LINES", "1")


def run(engine, w, size, sport, whats, tab=None, wait=6000, gap=1500, rnd=.12, pre=None, cold=False):
    name, book = NAMES[sport]
    put(w, sport, S[sport]["A"])
    out = {"case": f"{engine.kind} {size['width']} {sport} {'+'.join(whats)} {tab or ''}"}
    with Page(engine, w, size, sport) as g:
        p = g.p
        key = key_of(g.rows(sport), name, book)
        p.evaluate("k=>{window.__key=k}", key)
        g.open(key)
        if tab:
            show(p, tab)
        if pre:
            pre(p)
        side = p.evaluate("()=>document.querySelector('#hub-decision .h-side-toggle [aria-pressed=true]').dataset.id")
        p.evaluate(REC)
        a = p.evaluate("()=>__see()")
        states = {"A": w.told(sport, key, 0)}
        bad = judge([[0, a]], states, 1, key)
        assert not bad, (bad, states, a)                       # the instrument reads the first state right
        p.evaluate("r=>{Math.random=()=>r}", rnd)
        g.reads.clear()
        t0 = p.evaluate("()=>__at")
        for what in whats:
            put(w, sport, S[sport][what])
            states[what] = w.told(sport, key, list(states.values())[-1])
            p.wait_for_timeout(gap)
        p.wait_for_timeout(wait)
        end = p.evaluate("()=>__see()")
        log, ticks, at = p.evaluate("()=>[__log,__ticks,__at]")
        out.update(errs=g.errs, ticks=ticks, ms=at - t0, reads=[r[2].split("?")[0] for r in g.reads if not r[2].startswith("live?on")])
        os.makedirs("out", exist_ok=True)
        p.screenshot(path=f"out/{sport}-{'+'.join(whats)}-{tab}-{engine.kind}-{size['width']}.png")
    out["states"] = states
    out["found"] = judge(log, states, at, key)
    seen = [t for t, s in log if s["row"] and not __import__("tests.num_harness", fromlist=["of_row"]).of_row(s["row"], states[whats[-1]])]
    out["arrived_ms"] = seen[0] - t0 if seen else None
    b = fresh_page(engine, w, size, sport, key, side, tab)
    e, f = (end["card"] or {}).get("rest"), (b["card"] or {}).get("rest")
    out["end"] = {"page_only": only(lines(e), lines(f)), "fresh_only": only(lines(f), lines(e))}
    out["row_end"] = {"page_only": only(lines(end["row"]), lines(b["row"])), "fresh_only": only(lines(b["row"]), lines(end["row"]))}
    # words that only the first or only the last state has, together on one sample (tallies, averages, evidence: whatever they are)
    ta, tb = lines(a["card"]["rest"]), lines(f)
    oa, ob = set(ta) - set(tb), set(tb) - set(ta)
    out["both"] = []
    for i, (t, s) in enumerate(log):
        if s["card"]:
            here = set(lines(s["card"]["rest"]))
            if here & oa and here & ob:
                out["both"].append([t - t0, (log[i + 1][0] if i + 1 < len(log) else at) - t, sorted(here & oa)[:6], sorted(here & ob)[:6]])
    out["both"] = out["both"][:6]
    out["log"] = log
    return out


def report(o, capfd):
    q = {k: v for k, v in o.items() if k != "log"}
    with capfd.disabled():
        print("\nNUM|" + json.dumps(q, ensure_ascii=True), flush=True)
    os.makedirs("out", exist_ok=True)
    with open("out/" + re.sub(r"[^\w+-]", "_", o["case"]) + ".json", "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False)


CASES = [(s, (w,)) for s in S for w in S[s] if w != "A"] + [("cs2", ("nums", "both")), ("cs2", ("line", "flip")), ("nba", ("nums", "both")), ("nfl", ("line", "flip")), ("lol", ("nums", "flip"))]


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
@pytest.mark.parametrize("sport,whats", CASES, ids=[f"{s}-{'+'.join(w)}" for s, w in CASES])
def test_scan(engine, world, size, sport, whats, capfd):
    report(run(engine, world, size, sport, whats), capfd)
