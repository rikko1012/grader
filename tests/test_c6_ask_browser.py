"""Independent checker 6 (throwaway): Ask on the open card, every suggested question and two typed ones, in every sport: how long does an answer with
numbers stand beside a row that says others; slow and failing answers; an answer that names other rows."""
import json, re, time
import pytest
import live_lines as ll
from tests.live5_harness import *  # noqa
from tests.live5_harness import PHONE, TAB, Page, Sport, engine, env, find, opened, play, st, world  # noqa
from tests.test_expansion_main_board import expansion  # noqa

DESK = {"width": 1440, "height": 900}
OUT = "()=>(document.getElementById('hub-ask-out')||{innerText:''}).innerText.replace(/\\s+/g,' ').trim()"
LOG = r"""k=>{window.__a=[];let l='';const n=s=>s==null?null:[s.offer.line,s.scout.side,s.scout.p_over,s.scout.projection,s.scout.grade,s.scout.units];
 setInterval(()=>{const r=ScoutV3.boardRecs()[k],c=(document.querySelector('#hub-detail .h-dec-chance')||{}).innerText||'',a=(document.getElementById('hub-ask-out')||{innerText:''}).innerText.replace(/\s+/g,' ').trim();
 const v=[n(r),c.replace(/\s+/g,' '),a],j=JSON.stringify(v);if(j!==l){l=j;__a.push([Math.round(performance.now()),...v])}},40)}"""


def kept(log, end):
    """[ms, answer]: how long an answer given under one state of the row stood on under another"""
    out, ans, at, row = [], None, 0, None
    for i, (t, r, c, a) in enumerate(log):
        if re.search(r"\d", a) and "Checking" not in a:
            if a != ans:
                ans, row = a, json.dumps(r)
                since = None
            elif json.dumps(r) != row:
                nxt = next((x[0] for x in log[i + 1:] if x[3] != a), end)
                out.append([nxt - t, a[:200], json.loads(row), r])
                row = json.dumps(r)
        else:
            ans = None
    return out


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
@pytest.mark.parametrize("sport", ["cs2", "nba", "nfl", "lol", "soccer", "tennis", "dota"])
def test_ask(engine, expansion, world, size, sport, monkeypatch, capfd):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    monkeypatch.setenv("SCOUT_GENIE_DAILY", "9000")
    import workspace_genie
    monkeypatch.setattr(workspace_genie, "PER_MIN", 10000)
    if sport == "dota":
        from tests.test_dota_grades_on_browser import _board
        expansion = _board(monkeypatch)
        world.again = lambda: __import__("server")._RESULTS.clear()
    monkeypatch.setattr(ll, "EVERY_S", 1.5)
    sp = Sport(world, sport, expansion)
    for n in ("nums", "both", "A"):
        sp.put(n)
        sp.settle(n, None if n == "nums" else key)
        key = next(f"{sport}|{r['offer']['platform']}|{r['offer']['offer_id']}" for r in sp.all() if sp.w and __import__("tests.live5_harness", fromlist=["WHO"]).WHO[sport][0] in r["player"]["name"] and r["offer"]["platform"] == __import__("tests.live5_harness", fromlist=["WHO"]).WHO[sport][1] and r["market"]["line_type"] == "standard")
    res = []
    with Page(engine, world, size, sport, user=f"good-ask{size['width']}{engine.kind}{sport}") as g:
        p = g.p
        g.rows(sport)
        opened(p, key)
        p.wait_for_timeout(1500)
        p.evaluate(TAB, "ask")
        p.wait_for_selector("#hub-detail #hub-ask", state="attached", timeout=15000)
        qs = p.evaluate("()=>[...document.querySelectorAll('#hub-detail [data-hub=genie-ask]')].map(b=>b.dataset.id)")
        typed = ["what is the projection and the range", "which app has the best line for this player", "what are the best picks on the board"]
        p.evaluate(LOG, key)
        p.evaluate("()=>{Math.random=()=>.12}")
        delay = {"s": 0, "st": 0}

        def gate(r):
            if delay["st"]:
                return r.fulfill(status=delay["st"], content_type="application/json", body='{"error":"busy"}')
            if delay["s"]:
                resp = r.fetch()
                time.sleep(delay["s"])
                return r.fulfill(response=resp)
            r.continue_()
        p.route("**/api/upgrade/genie*", gate)

        def ask(q):
            if q in qs:
                p.evaluate("q=>[...document.querySelectorAll('#hub-detail [data-hub=genie-ask]')].find(b=>b.dataset.id===q).click()", q)
            else:
                p.evaluate("q=>{const i=document.getElementById('hub-ask-q');i.value=q;i.dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('#hub-ask [type=submit]').click()}", q)
        state = "A"
        for i, (q, how) in enumerate([*[(q, "plain") for q in qs + typed], (qs[0], "slow"), (qs[0], "503"), (qs[0], "race")]):
            to = {"A": "nums", "nums": "both", "both": "A"}[state]
            p.evaluate("()=>{__a.length=0}")
            if how == "503":
                delay["st"] = 503
            if how == "slow":
                delay["s"] = 5
            ask(q)
            if how == "plain":
                try:
                    p.wait_for_function("()=>{const t=(document.getElementById('hub-ask-out')||{innerText:''}).innerText;return t&&!/Checking/.test(t)}", timeout=9000)
                except Exception:
                    pass
                p.wait_for_timeout(300)
            a0 = p.evaluate(OUT)
            sp.put(to)
            if how == "race":                                  # asked again and again while the row changes
                for _ in range(5):
                    p.wait_for_timeout(350)
                    ask(qs[_ % len(qs)])
            t = time.time()
            while time.time() - t < 12 and p.evaluate("k=>{const r=ScoutV3.boardRecs()[k];return r?[r.offer.line,r.scout.projection].join():''}", key) != f"{sp.said[to]['line']:g},{sp.said[to]['proj']:g}":
                p.wait_for_timeout(60)
            p.wait_for_timeout(2500 if how == "plain" else 7500)
            delay.update(s=0, st=0)
            a1 = p.evaluate(OUT)
            log, end = p.evaluate("()=>[__a,Math.round(performance.now())]")
            k = [x for x in kept(log, end) if x[0] > 60]
            ask(q)
            p.wait_for_timeout(2600)
            a2 = p.evaluate(OUT)
            with capfd.disabled():
                print('\nC6|' + json.dumps(['ASKQ', engine.kind, size['width'], sport, q[:40], how, to, a0[:260], a1[:110], k, a2[:260]], ensure_ascii=True), flush=True)
            state = to
    with capfd.disabled():
        print("\nC6|" + json.dumps(["ASK", engine.kind, size["width"], sport, qs, {k: [v["line"], v["side"], v["over"], v["proj"], v["grade"]] for k, v in sp.said.items()}, res, g.errs], ensure_ascii=True), flush=True)
