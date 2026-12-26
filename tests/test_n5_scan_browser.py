import json
import os
import re
import time

import pytest

import live_lines as ll
from tests.n5_harness import *  # noqa: F401,F403
from tests.n5_harness import DESK, PHONE, SIDE, TAB, Sport, fresh_words, own_words, scenario, words
from tests.test_expansion_main_board import expansion  # noqa: F401

ONLY = [x for x in os.environ.get("N5_ONLY", "").split(",") if x]


def late(s):
    def f(p):
        p.route("**/api/upgrade/line?*", lambda r: (time.sleep(s), r.continue_())[1])
    return f


def fails(what, status=503):
    def f(p):
        p.route(f"**/api/upgrade/{what}?*", lambda r: r.abort() if status == 0 else r.fulfill(status=status, content_type="application/json", body='{"error":"busy"}'))
    return f


def hide(v):
    return lambda p: p.evaluate("v=>__hide(v)", v)


def restart(p):
    ll.reset()


def cases(tabs):
    c = [dict(name="nums", steps=[(0, "nums")]), dict(name="both", steps=[(0, "both")]), dict(name="flip", steps=[(0, "flip")]),
         dict(name="nums-both-fast", steps=[(0, "nums"), (900, "both")]), dict(name="nums-then-both-while-waiting", rnd=.5, steps=[(0, "nums"), (4000, "both")], wait=20000),
         dict(name="both-A-nums", steps=[(0, "both"), (2600, "A"), (2600, "nums")], wait=10000), dict(name="flip-both-A", steps=[(0, "flip"), (3500, "both"), (3500, "A")], wait=10000),
         dict(name="other-side-both", pre=lambda p: p.evaluate("()=>{const b=document.querySelector('#hub-decision .h-side-toggle [aria-pressed=false]');b&&b.click()}"), steps=[(0, "both")]),
         dict(name="other-side-flip-nums", pre=lambda p: p.evaluate("()=>{const b=document.querySelector('#hub-decision .h-side-toggle [aria-pressed=false]');b&&b.click()}"), steps=[(0, "flip"), (4500, "nums")]),
         dict(name="reading-503", route=fails("line"), steps=[(0, "both"), (6500, "nums")]), dict(name="reading-500", route=fails("line", 500), steps=[(0, "nums"), (6500, "both")]),
         dict(name="reading-offline", route=fails("line", 0), steps=[(0, "both")]), dict(name="reading-late", route=late(3), steps=[(0, "both"), (4200, "nums")], wait=14000),
         dict(name="research-503", route=fails("player-research"), steps=[(0, "both")]), dict(name="lines-503", route=fails("card-lines"), steps=[(0, "both"), (5000, "nums")]),
         dict(name="hidden", steps=[(0, hide(True)), (300, "both"), (2500, "nums"), (2500, hide(False))]),
         dict(name="restart", steps=[(0, restart), (0, "both"), (5000, "nums")], wait=9000)]
    c += [dict(name="gone-back", steps=[(0, "GONE"), (4500, "BACK both")], wait=8000), dict(name="gone-back-hidden", steps=[(0, hide(True)), (200, "GONE"), (2500, "BACK nums"), (2500, hide(False))], wait=8000),
          dict(name="gone-back-same", steps=[(0, "GONE"), (4500, "BACK A")], wait=8000)]
    import random
    for seed in range(int(os.environ.get("N5_FUZZ", "3"))):
        r, steps, was = random.Random(seed), [], "A"
        for _ in range(9):
            was = r.choice([x for x in ("A", "nums", "flip", "both") if x != was])
            steps.append((r.choice((150, 700, 1500, 2600, 4200, 6000)), was))
            if r.random() < .5:
                steps.append((r.choice((50, 400, 1500)), r.choice([(lambda p, t=t: p.evaluate(TAB, t)) for t in tabs] + [lambda p: p.evaluate("()=>{const b=document.querySelector('#hub-decision .h-side-toggle [aria-pressed=false]');b&&b.click()}")] * 4)))
        c.append(dict(name=f"fuzz-{seed}", steps=steps, rnd=(.12, .35, .6)[seed % 3], wait=22000, route=[None, late(1.5), None][seed % 3]))
    c += [dict(name=f"tab-{t}", tab=t, steps=[(0, "nums"), (5500, "both")], wait=8000) for t in tabs]
    return c


@pytest.mark.parametrize("which", ["cases", "tabs", "fuzz"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
@pytest.mark.parametrize("sport", ["cs2", "nba", "nfl", "lol", "soccer", "tennis", "dota"])
def test_words(engine, expansion, world, size, sport, which, capfd, monkeypatch):  # noqa: F811
    ll.EVERY_S = 2.0                                       # (the fixture's monkeypatch puts it back)
    if sport == "dota":
        from tests.test_dota_grades_on_browser import _board
        expansion = _board(monkeypatch)
        world.again = lambda: __import__("server")._RESULTS.clear()          # (the stubbed snapshot must stay)
    sp = Sport(world, sport, expansion)
    states, key, t0 = {}, None, time.time()
    for n in ("A", "nums", "flip", "both"):
        sp.put(n)
        sp.settle(n, key)
        states[n] = fresh_words(engine, world, size, sport, key)
        key = states[n]["key"]
    own = own_words(states)

    def say(*a):
        with capfd.disabled():
            print("\nN5|" + json.dumps(a, ensure_ascii=True), flush=True)
    say("SAID", sport, sp.said)
    say("STATES", engine.kind, size["width"], sport, {n: [len(v), sorted(v)[:45]] for n, v in own.items()}, states["A"]["tabs"], [v["errs"] for v in states.values()], round(time.time() - t0))
    part = os.environ.get("N5_PART", which)
    todo = cases(list(dict.fromkeys(states["A"]["tabs"])))
    todo = [x for x in todo if x["name"].startswith("tab-")] if part == "tabs" else [x for x in todo if x["name"].startswith("fuzz")] if part == "fuzz" else [x for x in todo if not x["name"].startswith(("tab-", "fuzz"))] if part == "cases" else todo
    if sport == "dota":                                                  # (a stubbed snapshot: its rows stay)
        todo = [x for x in todo if "gone" not in x["name"]]
    for sc in todo:
        if ONLY and sc["name"] not in ONLY:
            continue
        o = scenario(engine, world, sp, size, own, sc, key)
        last = o.pop("last")
        if sc["name"] == "gone-back":
            log = json.load(open(f"out/{o['case']}.json", encoding="utf-8"))
            o["gone_said"] = [[round(t - log["t0"]), re.sub(r"\s+", " ", x["card"]["text"])[:260] if x["card"] else None, (x["rows"][key] or "")[:60]] for t, x in log["log"]][:8]
        end = [x for _, x in sc["steps"] if isinstance(x, str)][-1].split()[-1]
        lw = set(words(last["card"]["text"])) if last["card"] else set()
        side, tab = (last["card"] or {}).get("side"), (last["card"] or {}).get("tab")
        ref = states[end]["by"].get(f"{side}|{tab}")
        o["end"] = {"page_only": sorted(lw - set(states[end]["card"]))[:12], "fresh_only": sorted(set(ref) - lw)[:12] if ref else [side, tab], "row_only": sorted(set(words(last["rows"].get(key))) - set(states[end]["row"]))[:8], "row_missing": sorted(set(states[end]["row"]) - set(words(last["rows"].get(key))))[:8]}
        o["found"] = [[a, b, c, json.dumps(d)[:420]] for a, b, c, d in o["found"]][:14]
        say("CASE", o)
