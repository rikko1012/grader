"""Independent checker 6 (throwaway). Every text of the open card - visible words, words under a closed <details>, title and aria-label, both sides,
every tab - while the page's other readings are late or fail, against a page opened now with live lines off. What only the live page says is printed."""
import json, os, re, time
import pytest
import live_lines as ll
from tests.live5_harness import *  # noqa
from tests.live5_harness import PHONE, SIDE, TAB, Page, Sport, engine, env, find, opened, play, st, world  # noqa
from tests.test_expansion_main_board import expansion  # noqa

DESK = {"width": 1440, "height": 900}
AGE = re.compile(r"· \d+[mhs]\b|\b(just now|\d+ ?(s|sec|m|min|h|d) ago|in \d+[hm][^·]*|checked [^·]*|starts in [^·]*|\d+:\d\d(:\d\d)? ?(am|pm|utc)?|\d+[smh] old|(seen|read|saved) \d+ ?\w+)", re.I)
TABS = "()=>[...new Set([...document.querySelectorAll('#hub-detail [data-v3p-tab]')].map(b=>b.dataset.v3pTab))]"
ALL = r"""()=>{const d=document.getElementById('hub-detail');if(!d)return [];d.querySelectorAll('details').forEach(x=>{x.open=true});
 const o=[];for(const x of d.innerText.replace(/\t/g,'\n').split('\n'))o.push(x);
 for(const e of d.querySelectorAll('[title],[aria-label],input,option')){if(!e.getClientRects().length&&e.tagName!=='OPTION')continue;for(const a of ['title','aria-label','aria-valuetext']){const v=e.getAttribute(a);if(v)o.push('@'+a+' '+v)}if(e.tagName==='INPUT'&&e.value)o.push('@value '+e.value);if(e.tagName==='OPTION')o.push('@option '+e.textContent)}
 for(const t of d.querySelectorAll('svg text,svg title'))o.push('@svg '+t.textContent);return o}"""


def clean(ls):
    out = []
    for x in ls:
        x = AGE.sub("", re.sub(r"\s+", " ", x)).strip(" ·,")
        if x and re.search(r"\d|\bOver\b|\bUnder\b|Lean|over|under|^[A-F][+-]?$", x):
            out.append(x)
    return out


def walk(p, ms=170):
    out, first = {}, p.evaluate("()=>document.querySelector('#hub-decision .h-side-toggle [aria-pressed=true]')?.dataset.id")
    for side in dict.fromkeys([first, "over", "under"]) if first else [None]:
        if side:
            p.evaluate(SIDE, side)
        for t in p.evaluate(TABS):
            p.evaluate(TAB, t)
            p.wait_for_timeout(ms)
            out[f"{side}|{t}"] = clean(p.evaluate(ALL))
    if first:
        p.evaluate(SIDE, first)
    return out


def fresh(engine, w, size, sport, key=None):
    w.env.mp.setenv("SCOUT_LIVE_LINES", "0")
    try:
        with Page(engine, w, size, sport, user="good-fresh") as g:
            key = key or find(g.rows(sport), sport)
            opened(g.p, key)
            g.p.wait_for_selector("#hub-detail [data-v3p-tab]", state="attached", timeout=30000)
            g.p.wait_for_timeout(2000)
            a, b = walk(g.p, 250), walk(g.p, 250)
            row = clean(g.p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).innerText.replace(/\\t/g,'\\n').split('\\n')", key))
            return {"key": key, "row": row, "by": {k: sorted({*a.get(k, []), *b.get(k, [])}) for k in {*a, *b}}, "errs": g.errs}
    finally:
        w.env.mp.setenv("SCOUT_LIVE_LINES", "1")


SPORTS = os.environ.get("C6_SPORTS", "cs2,lol").split(",")
MODES = os.environ.get("C6_MODES", "line,all,503").split(",")


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
@pytest.mark.parametrize("sport", SPORTS)
def test_kin(engine, expansion, world, size, sport, mode, monkeypatch, capfd):
    if sport == "dota":
        from tests.test_dota_grades_on_browser import _board
        expansion = _board(monkeypatch)
        world.again = lambda: __import__("server")._RESULTS.clear()
    monkeypatch.setattr(ll, "EVERY_S", 1.5)
    sp, states, key = Sport(world, sport, expansion), {}, None
    tos = [x for x in ("nums", "flip", "both", "line", "letter", "units", "proj") if x in sp.S]
    tos = ["kin"]
    if os.environ.get("C6_TO"):
        tos = [x for x in tos if x in os.environ["C6_TO"].split(",")]
    put0 = sp.put

    def put(what):
        put0("A")
        if sport == "cs2":
            world.cs2("pp:7001", line=38.5, p_over=.6123, proj=41.3, grade="B", units=.5) if what == "A" else world.cs2("pp:7001", line=41.5, p_over=.5234, proj=41.3, grade="C+", units=0)
        else:
            for r in world.env.lol.rows:
                if r["player"] == "Kratos" and r["platform"] == "prizepicks":
                    world.lol_row("Kratos", "prizepicks", p_over=.6 if what == "A" else .44, proj=7.4, line=6.5 if what == "A" else 8.5, letter="B" if what == "A" else "C+")
                    break
    sp.put = put

    def say(*a):
        with capfd.disabled():
            print("\nC6|" + json.dumps(a, ensure_ascii=True), flush=True)
    for n in [*tos, "A"]:
        sp.put(n)
        time.sleep(2.5); world.again(); time.sleep(1)
        states[n] = fresh(engine, world, size, sport, key)
        key = states[n]["key"]
    for to in tos:
        sp.put("A")
        time.sleep(2.5); world.again(); time.sleep(1)
        with Page(engine, world, size, sport) as g:
            p, st8 = g.p, {"on": False, "got": []}
            g.rows(sport)

            def gate(r):
                u = r.request.url.split("/api/upgrade/", 1)[1]
                if not st8["on"] or u.startswith(("live", "board", "me")) or mode == "line" and not u.startswith("line?"):
                    return r.continue_()
                st8["got"].append(u.split("&")[0][:50])
                if mode == "503":
                    return r.fulfill(status=503, content_type="application/json", body='{"error":"busy"}')
                st8.setdefault("held", []).append(r)
            p.route("**/api/upgrade/**", gate)
            opened(p, key)
            p.wait_for_selector("#hub-detail [data-v3p-tab]", state="attached", timeout=30000)
            p.wait_for_timeout(1500)
            before = walk(p)
            p.evaluate("()=>{Math.random=()=>.12}")
            st8["on"] = True
            was = p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).innerText", key)
            sp.put(to)
            p.wait_for_timeout(6000)
            late = walk(p)
            row = clean(p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).innerText.replace(/\\t/g,'\\n').split('\\n')", key))
            ref = {x for v in states[to]["by"].values() for x in v} | set(states[to]["row"])
            olds = {x for v in states["A"]["by"].values() for x in v} | {x for v in before.values() for x in v}
            odd = {}
            for at, ws in late.items():
                for x in ws:
                    if x not in ref:
                        odd.setdefault(x, ["OLD" if x in olds else "NEW", []])[1].append(at)
            p.screenshot(path=f"out/c6-{engine.kind}-{size['width']}-{sport}-{to}-{mode}.png") if os.path.isdir("out") else None
            say("LATE", engine.kind, size["width"], sport, to, mode, {k: [v[0], v[1][:4]] for k, v in odd.items()}, "row-odd", [x for x in row if x not in states[to]["row"]],
                "words", sum(map(len, before.values())), sum(map(len, late.values())), "tabs", list(late), "gate", sorted(set(st8["got"])), g.errs)
            st8["on"] = False
            for r in st8.get("held", []):
                try:
                    r.continue_()
                except Exception:
                    pass
            end = time.time() + 40
            while True:
                p.wait_for_timeout(5000)
                aft = walk(p, 220)
                aw = {x for v in aft.values() for x in v}
                miss = sorted({x for v in states[to]["by"].values() for x in v} - aw)
                extra = {x: ("OLD" if x in olds else "NEW") for x in sorted(aw - ref)}
                if not miss and not extra or time.time() > end:
                    break
            say("AFTER", engine.kind, size["width"], sport, to, mode, "extra", extra, "missing", miss[:25], g.errs)
