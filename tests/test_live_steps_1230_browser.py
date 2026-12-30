"""live-1230 on an open page (SCOUT_LIVE_LINES=1), through the real server and the real page: a line that moved is on the page with the first step
after the server's board has it, and whatever comes in whatever order, the row, the top of the card and its Add button always say one moment."""
import json
import os
import random
import re
import threading
import time

import pytest

import live_lines as ll
import server
import whop_auth
from tests.test_live_steps_1230 import address, moved, ns, raw, site  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401  (the page's own fixture: every part a member's page loads)
from tests.test_workspace_api import fresh

sync_api = pytest.importorskip("playwright.sync_api")
PHONE = dict(viewport={"width": 402, "height": 778}, is_mobile=True, has_touch=True)
DESK = dict(viewport={"width": 1440, "height": 900})
VIEWS = [("webkit", "phone"), ("chromium", "phone"), ("chromium", "desk")]
SAY = []                                                                  # what was measured, for whoever runs this
ASK = ll.ask                                                              # the site fixture replaces it


@pytest.fixture(scope="module")
def play():
    with sync_api.sync_playwright() as pw:
        yield pw


@pytest.fixture
def live(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ll, "ask", ASK)
    monkeypatch.setattr(ll, "FOLLOW_S", 1.0)
    monkeypatch.setattr("board_first.on", lambda: False)
    for k in server.DEFAULT_ON:                                           # as on the site; without the parts that read other companies' servers
        monkeypatch.setenv(k, "1")
    for k in list(os.environ):
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):
            monkeypatch.delenv(k, raising=False)
    for k, v in {"SCOUT_MY_SPORTS_ASK": "0", "SCOUT_CLASSIC_BOARD": "0", "SCOUT_FAST_PAGES": "1", "UI_NEXT": "0", "SCOUT_CARD_LAYOUT": "3", "SPORTS_UI": "1", "SCOUT_WORKSPACE_V2": "1"}.items():
        monkeypatch.setenv(k, v)
    import league_ready
    import workspace_api
    over = threading.Event()

    def worker():                                                         # server.main()'s own thread for the leagues' kept boards
        while not over.wait(.5):
            league_ready.warm_once(server, workspace_api._ready_board, workspace_api._league_snapshot)
    t = threading.Thread(target=worker, daemon=True)
    t.start()
    yield site
    over.set()
    t.join(20)


def opened(play, site, engine, view, sport, init=""):  # noqa: F811
    try:
        b = getattr(play, engine).launch()
    except sync_api.Error as e:
        pytest.skip(f"{engine} missing: {e}")
    c = b.new_context(**(PHONE if view == "phone" else DESK))
    url = f"http://127.0.0.1:{address(site)}"
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-live", "url": url}])
    c.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}" + init)
    c.route("https://**/*", lambda r: r.abort())
    p = c.new_page()
    p.errs = []
    p.on("pageerror", lambda e: "ResizeObserver" in str(e) or p.errs.append(str(e)[:300]))
    p.goto(f"{url}/#/board?sport={sport}")
    p.wait_for_selector(f'#hub-rows>tr[data-record^="{sport}|"]', state="attached", timeout=60000)
    p.wait_for_timeout(1500)
    return b, p


ROW = "k=>{const t=document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`);return t&&t.innerText.replace(/\\s+/g,' ')}"


@pytest.mark.parametrize("sport", ["cs2", "nba", "valorant"])
@pytest.mark.parametrize("engine,view", [VIEWS[0], VIEWS[2]])
def test_a_moved_line_is_on_the_open_page_with_the_next_step(play, live, tmp_path, engine, view, sport):
    b, p = opened(play, live, engine, view, sport)
    asks = []
    p.on("response", lambda r: asks.append((time.time(), r.status)) if "/api/upgrade/live?board=" in r.url else None)
    board = lambda: {r["offer"]["offer_id"]: r for r in json.loads(raw(live, "board?sport=" + sport)[1])["records"]}      # noqa: E731
    was = board()
    t0 = time.time()
    while sport not in ll._B and time.time() - t0 < 40:                   # the page's first question: its board is followed from here on
        p.wait_for_timeout(200)
    assert sport in ll._B, (ll.state(), p.evaluate("()=>{const h=window.scoutLiveHooks;return h&&[h.on,h.H.sport,h.H.section,h.sports(),Object.entries(h.R.boards).filter(([,b])=>b.at).map(([s,b])=>[s,b.etag,b.error,b.early,b.refreshFailed])]}"))
    held = ll._B[sport].v
    moved(live, sport, tmp_path)
    t0 = time.time()
    while ll._B[sport].v == held and time.time() - t0 < 40:
        p.wait_for_timeout(100)
        now = board()
    t1, now = time.time(), board()
    other = {f"{sport}|{r['offer']['platform']}|{i}": f"{r['offer']['line']:g}" for i, r in now.items() if i in was and r["offer"]["line"] != was[i]["offer"]["line"]}
    key, new = next(((k, x) for k, x in other.items() if p.evaluate(ROW, k)), (None, None))
    assert key, (sorted(other), p.evaluate("()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(t=>t.dataset.record)"))
    shows = lambda: re.search(rf"(?<![\d.]){re.escape(new)}(?![\d.%])", p.evaluate(ROW, key) or "")      # noqa: E731
    while not shows() and time.time() - t1 < 60:
        p.wait_for_timeout(100)
    took, asked = time.time() - t1, [s for t, s in asks if t > t1 + .05]
    SAY.append(f"{sport} {engine} {view}: server had it after {t1 - t0:.1f} s, page {took:.1f} s later, with question {len(asked)}")
    assert shows(), (p.evaluate(ROW, key), new, asks[-5:], ll.state())
    assert len(asked) <= 1 and took < 23, (took, asked)
    assert p.errs == []
    b.close()


# ------------------------------------------------------------------------------------- any order of moments, taps, slow and refused answers

UD, PP = "11111111-0000-4000-8000-000000000001", "pp:7001"
KEY = "cs2|underdog|" + UD
INIT = r"""
(()=>{const st=window.setTimeout;window.setTimeout=(f,ms,...a)=>st(f,ms>15000&&ms<=20000?600+Math.random()*300:ms,...a);      /* the steps' own pause */
window.__net={line:[0,0],live:[0,0],board:[0,0]};const f0=window.fetch,kind=u=>(/\/api\/upgrade\/(line|live|board)\?/.exec(u)||[])[1];
window.fetch=async function(u){const c=__net[kind(String(u&&u.url||u))];if(!c)return f0.apply(this,arguments);
 if(c[1]>performance.now())return new Response('{"error":"temporarily_busy"}',{status:503,headers:{'Content-Type':'application/json'}});
 const r=await f0.apply(this,arguments);if(c[0])await new Promise(g=>st(g,Math.random()*c[0]));return r}})();
window.__hide=v=>{Object.defineProperty(document,'hidden',{configurable:true,get:()=>v});document.dispatchEvent(new Event('visibilitychange'))};"""
SEE = r"""k=>{const vis=e=>e&&e.getClientRects().length>0,T=e=>vis(e)?e.innerText.replace(/\s+/g,' ').trim():null;
window.__see=()=>{const c=document.getElementById('hub-card'),d=document.getElementById('hub-detail'),r=document.querySelector(`#hub-rows>tr[data-record="${k}"]`);
 return {row:T(r),card:c&&!c.hidden&&d&&d.dataset.id===k?{head:T(d.querySelector('.v3p-sel3 h4')),top:T(document.getElementById('hub-decision')),add:T(d.querySelector('#hub-decision [data-hub=detail-add]')),
  side:d.querySelector('.h-side-toggle [aria-pressed=true]')?.dataset.id||null}:null}};
window.__log=[];let last='';const look=()=>{const s=__see(),j=JSON.stringify(s);if(j!==last){last=j;__log.push([Date.now(),s])}window.__ticks=(window.__ticks||0)+1};
const raf=()=>{look();requestAnimationFrame(raf)};requestAnimationFrame(raf);setInterval(look,60);look()}"""
SAME = r"""async()=>{const b=scoutLiveHooks.R.boards.cs2,r=await fetch('/api/upgrade/board?sport=cs2',{cache:'no-store'}),v=x=>(/[0-9a-f]{24}/.exec(x||'')||[])[0];
 if(v(r.headers.get('ETag'))!==v(b.etag))return null;const s=o=>JSON.stringify(o,(k,x)=>x&&typeof x==='object'&&!Array.isArray(x)?Object.fromEntries(Object.entries(x).sort()):x);
 const d=await r.json();const bad=d.records.filter(x=>!([...b.recs.values()].some(y=>y.offer.offer_id===x.offer.offer_id&&s([y.offer,y.scout,y.market,y.event])===s([x.offer,x.scout,x.market,x.event]))));
 return [d.records.length,b.recs.size,bad.length]}"""


def pc(x):
    return f"{x * 100:.1f}%"


class Moments:
    """Every state of the prop has a chance and a projection of its own, so any number on the page names the moments it can come from."""

    def __init__(self, fx, rng):
        self.fx, self.rng, self.list = fx, rng, []
        self.ps = [x / 1000 for x in range(511, 699) if x % 10 and (1000 - x) % 10]
        self.projs = [x / 10 for x in range(203, 599) if x % 10 and x not in (285, 385, 495)]
        rng.shuffle(self.ps)
        rng.shuffle(self.projs)
        self.gone = None
        self.new(38.5)

    def new(self, line):
        s = dict(line=line, side=self.rng.choice(("over", "under")), p=self.ps.pop(), proj=self.projs.pop())
        s["grade"], s["units"] = self.rng.choice((("A", 2.0), ("B+", 1.0), ("B", .5), ("C", 0.0), (None, 0.0)))
        return self.push(s)

    def push(self, s):
        rows = self.fx.rows
        self.list.append(dict(s or {}, t=time.time() * 1000, on=s is not None))
        if s is None:
            i = next(i for i, r in enumerate(rows) if r["id"] == UD)
            self.gone = rows.pop(i)
        else:
            if self.gone:
                rows.insert(0, self.gone)
                self.gone = None
            over = s["p"] if s["side"] == "over" else round(1 - s["p"], 4)
            for i, r in enumerate(rows):
                if r["id"] in (UD, PP):                                   # one line has one reading at every app
                    rows[i] = dict(r, side="More" if s["side"] == "over" else "Less", p=s["p"], model_outcomes={"over": over, "under": round(1 - over, 4), "push": 0.0}, line=s["line"],
                                   graded_line=s["line"], proj=s["proj"], model_grade=s["grade"], grade=s["grade"], units=s["units"])
        fresh()

    def next(self):
        k = self.rng.random()
        if self.gone or k < .45:
            return self.new(self.list[-1].get("line", 38.5))
        if k < .9:
            return self.new(self.rng.choice((28.5, 38.5, 49.5)))
        return self.push(None)

    def of(self, text, chance=True):
        """[(words, the moments they can belong to)]"""
        out = []
        text = re.sub(r"[▲▼] ?[\d.]+ from [\d.]+", "", text or "")
        for m in re.finditer(r"(?<![\d.])(\d\d\.\d)%", text):
            hit = {i for i, s in enumerate(self.list) if s["on"] and m[0] in (pc(s["p"]), pc(1 - s["p"]))}
            if hit:
                out.append((m[0], hit))
        for m in re.finditer(r"\b(Over|Under) (\d\d\.\d)\b(?!%)", text):
            out.append((m[0], {i for i, s in enumerate(self.list) if s["on"] and s["line"] == float(m[2])}))
        return out


def judge(log, ms, end):
    """[[for ms, what]]: every stretch in which row, card top and Add are of no one moment, or in which the page went back to an older one."""
    found, low = [], 0
    for i, (t, s) in enumerate(log):
        e = log[i + 1][0] if i + 1 < len(log) else end
        said = ms.of(s["row"])
        if s["card"]:
            said += ms.of(s["card"]["head"]) + ms.of(s["card"]["top"]) + ms.of(s["card"]["add"])
        can = set(range(len(ms.list)))
        for _, x in said:
            can &= x
        if not can:
            found.append([e - t, "two moments", [(w, sorted(x)[-4:]) for w, x in said]])
        elif max(can) < low:
            found.append([e - t, f"went back from {low} to {max(can)}", s["row"] and s["row"][:120]])
        elif len(can) == 1:
            low = max(low, *can)
    return found


@pytest.mark.parametrize("how", os.environ.get("LIVE_HOW", "steps").split(","))
@pytest.mark.parametrize("seed", [int(x) for x in os.environ.get("LIVE_SEEDS", "1,2").split(",")])
@pytest.mark.parametrize("engine,view", VIEWS)
def test_row_card_top_and_add_are_always_of_one_moment(play, live, monkeypatch, engine, view, seed, how):
    """how="whole": the switch is off and the page is refreshed by its own button at the same pace, for comparison."""
    if how == "whole":
        monkeypatch.delenv("SCOUT_LIVE_LINES")
    monkeypatch.setattr(ll, "FOLLOW_S", .3)
    monkeypatch.setattr(ll.time, "sleep", lambda s, real=time.sleep: real(min(s, .3)))
    rng = random.Random(seed)
    ms = Moments(live, rng)
    b, p = opened(play, live, engine, view, "cs2", INIT)
    p.wait_for_selector(f'#hub-rows>tr[data-record="{KEY}"]', state="attached", timeout=30000)
    p.evaluate(SEE, KEY)
    press = lambda q: p.evaluate("q=>document.querySelector(q)?.click()", q)      # noqa: E731
    do = {"open": lambda: press(f'#hub-rows>tr[data-record="{KEY}"] .h-player'), "close": lambda: press("#hub-detail [data-hub=card-close]"),
          "side": lambda: press("#hub-decision .h-side-toggle [aria-pressed=false]"), "hide": lambda: p.evaluate("()=>__hide(true)"), "show": lambda: p.evaluate("()=>__hide(false)"),
          "slow": lambda: p.evaluate("()=>{__net.line=[4000,0];__net.live=[1500,0];__net.board=[2500,0]}"), "refuse": lambda: p.evaluate("()=>{__net.line=[0,performance.now()+4000]}"),
          "busy": lambda: p.evaluate("()=>{__net.live=[0,performance.now()+3000]}"), "well": lambda: p.evaluate("()=>{__net.line=[0,0];__net.live=[0,0];__net.board=[0,0]}"),
          "history": lambda: press('#hub-detail [data-v3p-tab="history"]'), "results": lambda: press('#hub-detail [data-v3p-tab="results"]')}
    do["open"]()
    p.wait_for_timeout(2000)
    same, end, moves = [], time.time() + float(os.environ.get("LIVE_S", "45")), 0
    while time.time() < end:
        if rng.random() < .6:
            ms.next()
            moves += 1
        else:
            do[rng.choice(("open", "open", "open", "close", "side", "hide", "show", "show", "slow", "refuse", "busy", "well", "well", "history", "results"))]()
        if how == "whole":
            p.evaluate("()=>scoutLiveHooks.load(true,['cs2'],false,true)")
        p.wait_for_timeout(rng.choice((60, 400, 1000, 1800, 2600)))
        if how == "steps" and rng.random() < .2:
            got = p.evaluate(SAME)
            if got:
                same.append(got)
    if ms.gone:
        ms.new(38.5)
    for x in ("well", "show", "open"):
        do[x]()
    p.wait_for_timeout(7000)
    if how == "whole":
        p.evaluate("()=>scoutLiveHooks.load(true,['cs2'],false,true)")
        p.wait_for_timeout(3000)
    log, now, last, ticks = p.evaluate("()=>[__log,Date.now(),__see(),__ticks]")
    found = judge(log, ms, now)
    SAY.append(f"{how} {engine} {view} {seed}: {moves} moves, {ticks} looks, {len(log)} pictures, found {len(found)}, same rows {len(same)}, steps {ll.STATS['delta']}, full {ll.STATS['full']}")
    assert not found, [f for f in sorted(found, key=lambda f: -f[0])][:4]
    want = pc(ms.list[-1]["p"])
    assert want in (last["row"] or "") and (not last["card"] or want in last["card"]["top"] or pc(1 - ms.list[-1]["p"]) in last["card"]["top"]), ("the page ends on the last moment", last, ms.list[-1])
    assert p.errs == []
    if how == "steps":
        assert all(a == b and bad == 0 for a, b, bad in same), same        # the rows made out of steps are the rows of a whole download
        assert ll.STATS["delta"] > 5 and ll.STATS["errors"] == ll.STATS["odd"] == 0, ll.STATS
    b.close()
