"""live-1223 on the page (web/v3/live-lines.js, SCOUT_LIVE_LINES): a line an app moved shows on an open board seconds after the server has it,
in its place, with nothing downloaded again; a page nobody looks at asks nothing; whatever goes wrong, the board on screen stays."""
import copy
import json
import re
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

import live_lines as ll
import server
import whop_auth
import workspace_api
from tests.test_speed_pages_1217_browser import big, pick  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401
from tests.test_workspace_api import fresh

sync_api = pytest.importorskip("playwright.sync_api")
PHONE = {"width": 402, "height": 778}
DESK = {"width": 1440, "height": 900}
ROW = "#hub-rows>tr[data-record][data-sc]"
SHOWN = """()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(tr=>[tr.dataset.record,(tr.querySelector('.h-c-line').textContent.match(/[\\d.]+/)||[''])[0]])"""
TOP = """()=>{const c=document.getElementById('hub-center'),s=c&&c.scrollHeight>c.clientHeight+2&&getComputedStyle(c).overflowY!=='visible'?c:document.scrollingElement,t=s===c?c.getBoundingClientRect().top:0;
 const r=[...document.querySelectorAll('#hub-rows>tr[data-record]')].find(x=>x.getBoundingClientRect().bottom>t+1);return [r.dataset.record,Math.round(r.getBoundingClientRect().top),Math.round(s.scrollTop)]}"""
FRAMES = """()=>{if(!window.__fr){const f=()=>{window.__fr=requestAnimationFrame(f)};f()}}"""
DOWN = """()=>{const c=document.getElementById('hub-center'),s=c&&c.scrollHeight>c.clientHeight+2&&getComputedStyle(c).overflowY!=='visible'?c:document.scrollingElement;s.scrollTop=900}"""


@pytest.fixture(scope="module")
def play():
    with sync_api.sync_playwright() as pw:
        yield pw


@pytest.fixture(scope="module", params=["chromium", "webkit"])
def engine(request, play):
    try:
        b = getattr(play, request.param).launch()
    except sync_api.Error as e:
        pytest.skip(f"{request.param} missing: {e}")
    yield b
    b.close()


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_FAST_PAGES", "1")
    monkeypatch.setenv("SCOUT_LEAGUES_READY", "0")          # the board below is put in by hand; the kept boards: test_live_lines_1223.py
    monkeypatch.setattr(ll, "EVERY_S", 1)
    monkeypatch.setattr(ll, "PUMP_S", .3)
    ll.reset()
    yield
    ll.reset()


@pytest.fixture
def board(big, quick, monkeypatch):  # noqa: F811
    monkeypatch.setenv("UI_NEXT", "0")
    monkeypatch.setattr(server.Handler, "date_time_string", BaseHTTPRequestHandler.date_time_string)
    held = {"doc": json.loads(workspace_api.snapshot(server)["body"]), "gen": 50}
    base = dict(workspace_api.snapshot(server))

    def put(edit):
        held["doc"] = copy.deepcopy(held["doc"])
        edit(held["doc"]["records"])
        held["gen"] += 1
        snap = {**base, "body": json.dumps(held["doc"], separators=(",", ":")).encode(), "gen": held["gen"]}
        monkeypatch.setattr(workspace_api, "snapshot", lambda srv: snap)
    put(lambda recs: None)
    big.put = put
    big.minute = lambda: monkeypatch.setattr(server.Handler, "date_time_string", lambda s, at=None: BaseHTTPRequestHandler.date_time_string(s, (at or time.time()) + 61))
    return big


class Page:
    def __init__(self, browser, env, size=PHONE, block=None, at=None, init=None, **ctx):  # noqa: F811
        self.c = browser.new_context(viewport=size, **ctx)
        self.c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-live", "url": env.url}])
        self.c.add_init_script("""try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}
          window.__hide=v=>{Object.defineProperty(document,'hidden',{configurable:true,get:()=>v});document.dispatchEvent(new Event('visibilitychange'))};""")
        if init:
            self.c.add_init_script(init)
        self.c.route("https://**/*", lambda r: r.abort())
        self.p = self.c.new_page()
        if at:
            self.p.clock.set_fixed_time(at)
        self.errs, self.reads = [], []
        self.p.on("pageerror", lambda e: "ResizeObserver loop" in str(e) or self.errs.append(str(e)))     # a browser notice, no error
        self.p.on("response", lambda r: self.reads.append((r.status, r.url.split("/api/upgrade/", 1)[1])) if "/api/upgrade/" in r.url else None)
        if block:
            self.p.route("**/api/upgrade/live?*", block)
        self.p.goto(env.url + "/#/board?sport=cs2")
        self.p.wait_for_selector(ROW, state="attached", timeout=30000)
        self.p.wait_for_timeout(1500)

    def asked(self, word):
        return [r for r in self.reads if r[1].startswith(word)]

    def full(self):
        return [r for r in self.asked("board") if r[0] == 200 and not r[1].startswith("board-first")]

    def shows(self, rid, line, ms=9000):
        try:
            self.p.wait_for_function("([k,v])=>{const t=document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] .h-c-line`);return t&&(t.textContent.match(/[\\d.]+/)||[''])[0]===v}",
                                     arg=[rid, line], timeout=ms)
        except Exception as e:                                   # what the page asked and what the server had to tell
            raise AssertionError(f"{rid} never showed {line}: {self.reads[-14:]} {ll.STATS} {ll.stamps(['cs2'])}") from e

    def still(self):
        """Until the parts above the list have all arrived. Frames keep coming from here on, as on a phone in a hand: headless Safari draws
        none on a quiet page, leaves rows at their stand-in height (content-visibility) and moves the page itself at the next one."""
        self.p.evaluate(FRAMES)
        last, since, end = None, time.time(), time.time() + 20
        while time.time() - since < 2:
            now = self.p.evaluate(TOP)
            assert time.time() < end, now
            if now != last:
                last, since = now, time.time()
            self.p.wait_for_timeout(100)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.c.close()


def edit(ids, **offer):
    def go(recs):
        for r in recs:
            if f"cs2|{r['offer']['platform']}|{r['offer']['offer_id']}" in ids:
                r["offer"].update(line=r["offer"]["line"] + 1, revision=r["offer"]["revision"] + "+", **offer)
    return go


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
def test_a_moved_line_shows_in_its_place_without_a_download(engine, board, size):
    with Page(engine, board, size) as g:
        p = g.p
        p.evaluate(DOWN)
        g.still()
        before, place = p.evaluate(SHOWN), p.evaluate(TOP)
        downloads = len(g.full())
        p.evaluate("()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].forEach(t=>{t.__same=1})")
        i = next(n for n, x in enumerate(before) if x[0] == place[0]) + 1
        rid, line = before[i]
        want = f"{float(line) + 1:g}"
        t0 = time.time()

        def news(recs):                                      # the line moves, its chance now sorts it elsewhere, and a line above it is gone
            edit({rid})(recs)
            for r in recs:
                if rid.endswith("|" + r["offer"]["offer_id"]):
                    r["scout"].update(p_over=.999, p_under=.001, side="over", grade="A", units=2)
        board.put(news)
        g.shows(rid, want)
        took = time.time() - t0
        lit = p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).classList.contains('sc-live')", rid)
        look = p.evaluate("""k=>{const t=document.querySelector(`#hub-rows>tr[data-record="${k}"]`);t.getAnimations({subtree:true}).forEach(a=>{a.pause();a.currentTime=100});
          const c=getComputedStyle(t),o=[c.outlineStyle,c.outlineWidth,c.outlineColor,getComputedStyle(t.querySelector('.h-c-line')).textShadow];t.getAnimations({subtree:true}).forEach(a=>a.play());return o}""", rid)
        assert p.evaluate("()=>[...document.styleSheets].flatMap(s=>{try{return [...s.cssRules]}catch(e){return []}}).filter(r=>r.name==='--sc-live').map(r=>r.inherits)") == [False]     # one card's parts are not styled again on every frame
        assert look[:2] == ["solid", "2px"] and look[2] not in ("transparent", "rgba(0, 0, 0, 0)") and look[3] != "none" and "rgba(0, 0, 0, 0)" not in look[3], look     # really seen, not only named
        p.wait_for_timeout(400)
        after = p.evaluate(SHOWN)
        assert [x[0] for x in after] == [x[0] for x in before] and [x for x in after if x[0] != rid] == [x for x in before if x[0] != rid]
        now = p.evaluate(TOP)
        assert now[0] == place[0] and abs(now[1] - place[1]) <= 1 and lit
        assert p.evaluate("()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].filter(t=>!t.__same).length") <= 1
        board.put(lambda recs: recs.__delitem__(slice(0, 0)) or recs.remove(next(r for r in recs if before[0][0].endswith("|" + r["offer"]["offer_id"]))))
        p.wait_for_function("k=>!document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`)", arg=before[0][0], timeout=9000)
        p.wait_for_timeout(300)
        now = p.evaluate(TOP)
        assert now[0] == place[0] and abs(now[1] - place[1]) <= 1, (place, now)
        assert took < 5 and len(g.full()) == downloads and g.asked("live?board=cs2") and not g.errs
        p.wait_for_function("()=>!document.querySelector('#hub-rows .sc-live')", timeout=5000)


def test_with_filters_on_only_what_fits_them_shows(engine, board):
    with Page(engine, board) as g:
        p = g.p
        p.evaluate(pick("hub-q", "player 1"))
        p.wait_for_timeout(700)
        before = p.evaluate(SHOWN)
        rid, line = before[1]
        board.put(edit({rid, "cs2|prizepicks|none"}))
        g.shows(rid, f"{float(line) + 1:g}")
        assert [x[0] for x in p.evaluate(SHOWN)] == [x[0] for x in before]
        assert p.evaluate("()=>document.getElementById('hub-q').value") == "player 1" and not g.errs


def test_an_open_card_stays_open_and_takes_the_new_line(engine, env, quick, monkeypatch):  # noqa: F811
    with Page(engine, env) as g:
        p = g.p
        rid = p.evaluate("()=>document.querySelector('#hub-rows>tr[data-record] .h-player').dataset.id")
        p.evaluate("()=>document.querySelector('#hub-rows>tr[data-record] .h-player').click()")
        p.wait_for_function("()=>!document.getElementById('hub-card').hidden&&!document.querySelector('#hub-detail .h-detail-loading')&&document.getElementById('hub-detail').textContent.length>200", timeout=20000)
        p.wait_for_timeout(800)
        book, oid = rid.split("|")[1:]
        r = next(x for x in env.rows if x["book"] == book and str(x.get("id", "")).endswith(oid.split(":")[-1]))
        old = r["line"]
        r["line"] = old + 1
        fresh()
        t0 = time.time()
        while time.time() - t0 < 15 and f"{old + 1:g}" not in p.evaluate("()=>document.getElementById('hub-detail').innerText"):
            fresh()
            p.wait_for_timeout(400)
        print("card:", old, p.evaluate(SHOWN)[:4], g.reads[-30:], ll.STATS, ll.stamps(["cs2"]))         # shown when it fails
        assert f"{old + 1:g}" in p.evaluate("()=>document.getElementById('hub-detail').innerText")
        assert not p.evaluate("()=>document.getElementById('hub-card').hidden") and not g.errs


def test_a_hidden_page_asks_nothing_and_catches_up_at_once(engine, board):
    with Page(engine, board) as g:
        p = g.p
        p.evaluate("()=>__hide(true)")
        p.wait_for_timeout(1500)
        n = len(g.asked("live"))
        rid, line = p.evaluate(SHOWN)[0]
        board.put(edit({rid}))
        p.wait_for_timeout(4000)
        assert len(g.asked("live")) == n
        p.evaluate("()=>__hide(false)")
        g.shows(rid, f"{float(line) + 1:g}", 6000)
        assert len(g.asked("live")) > n and not g.errs


def test_refresh_says_when_each_app_was_read(engine, board):
    with Page(engine, board) as g:
        p = g.p
        took = p.evaluate("""async()=>{const t=performance.now();document.querySelector('#u-hub [data-hub=refresh]').click();
          while(![...document.querySelectorAll('.u-toast')].some(x=>/read .*(just now|ago)/.test(x.textContent))&&performance.now()-t<4000)await new Promise(r=>setTimeout(r,10));
          return [performance.now()-t,[...document.querySelectorAll('.u-toast')].map(x=>x.textContent).join('')]}""")
        assert took[0] < 1500, took                          # a shared CI machine; measured on its own: see the report
        assert "PrizePicks" in took[1] and "Underdog" in took[1] and not g.errs


@pytest.mark.parametrize("how", ["an app without a name", "the sentence fails"])
def test_refresh_reads_the_board_whatever_becomes_of_the_sentence(engine, board, how):
    """With the other apps switched off the page has no list of them: an app it could not name stopped the button (nothing was read)."""
    def answer(route):
        if "on=" not in route.request.url:
            return route.continue_()
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(
            {"v": 1, "every": 60, "b": {"cs2": {"v": "0" * 24, "read": {"nobody_knows": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}}}}))
    with Page(engine, board, block=answer) as g:
        p = g.p
        p.wait_for_timeout(2500)
        if how == "the sentence fails":
            p.evaluate("()=>{ScoutLive.tell=()=>Promise.reject(new Error('x'))}")
        reads = lambda: len([r for r in g.reads if r[1].startswith(("board?", "live?board=cs2")) or r[1] == "board"])
        n = reads()
        p.evaluate("()=>document.querySelector('#u-hub [data-hub=refresh]').click()")
        t0 = time.time()
        while reads() == n and time.time() - t0 < 5:
            p.wait_for_timeout(50)
        assert reads() > n, g.reads[-8:]
        if how != "the sentence fails":
            assert "nobody_knows" in p.evaluate("()=>[...document.querySelectorAll('.u-toast')].map(x=>x.textContent).join('')")
        assert not g.errs


@pytest.mark.parametrize("kind", ["503", "garbage", "wrong rows", "hang"])
def test_a_bad_answer_keeps_the_board_and_the_ordinary_read_goes_on(engine, board, kind):
    def bad(route):
        if "board=" not in route.request.url:
            return route.continue_()
        if kind == "hang":
            return None
        if kind == "503":
            return route.fulfill(status=503, body='{"error":"busy"}')
        if kind == "garbage":
            return route.fulfill(status=200, body="<html>")
        since = route.request.url.split("since=")[1]
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(
            {"v": 1, "to": "f" * 24, "steps": [{"from": since, "to": "f" * 24, "lists": {"records": {"n": 3, "m": 2, "gone": [[0, 1]]}}}]}))
    with Page(engine, board, block=bad) as g:
        p = g.p
        before = p.evaluate(SHOWN)
        rid, line = before[0]
        board.put(edit({rid}))
        p.wait_for_timeout(3500)
        assert p.evaluate(SHOWN) == before
        n = len(g.full())
        p.evaluate("()=>document.querySelector('#u-hub [data-hub=refresh]').click()")
        g.shows(rid, f"{float(line) + 1:g}", 15000)
        assert len(g.full()) == n + 1 and not g.errs


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
def test_only_the_rows_that_changed_are_made_and_they_are_the_whole_paints_rows(engine, board, size):
    """A moved line anywhere made the page paint everything (half a second and more on a phone, every 15 s). Now: that player's row, and it is
    the row a whole paint gives."""
    # a row as a list of its names, attributes (in any order) and texts; how old a price is may pass a minute on the way
    look = """()=>{const of=n=>n.nodeType===3?n.data.replace(/\\b\\d+ ?m(in)?( ago)?|\\bnow\\b|just now/gi,'~'):[n.nodeName,n.getAttributeNames().sort().map(a=>a+'='+n.getAttribute(a).replace(/\\b\\d+ ?m(in)?( ago)?|\\bnow\\b|just now/gi,'~')),[...n.childNodes].map(of)];
      return Object.fromEntries([...document.querySelectorAll('#hub-rows>tr[data-record]')].map(t=>[t.dataset.record,JSON.stringify(of(t))]))}"""
    with Page(engine, board, size) as g:
        p = g.p
        p.evaluate("()=>{const q=document.getElementById('hub-sort');q.value='chance';q.dispatchEvent(new Event('change',{bubbles:true}))}")
        p.wait_for_timeout(500)
        rows = p.evaluate(SHOWN)
        away = json.loads(workspace_api.snapshot(server)["body"])["records"]
        shown = {r for r, _ in rows}
        other = [f"cs2|{r['offer']['platform']}|{r['offer']['offer_id']}" for r in away]
        other = [k for k in other if k not in shown][-3:]
        p.wait_for_timeout(2500)
        p.evaluate("""()=>{document.querySelectorAll('#hub-rows>tr').forEach(t=>{t.__was=1});const q=document.getElementById('hub-q');window.__whole=[];
          Object.defineProperty(q,'value',{configurable:true,get:()=>'',set:()=>{__whole.push(new Error().stack)}})}""")
        rid, line = rows[2]
        dropped = rows[5][0]

        def both(recs):
            edit({rid, *other})(recs)
            recs[:] = [r for r in recs if f"cs2|{r['offer']['platform']}|{r['offer']['offer_id']}" != dropped]
        board.put(both)
        g.shows(rid, f"{float(line) + 1:g}")
        p.wait_for_timeout(2600)                                 # the mark on the moved line has gone
        assert p.evaluate("()=>__whole") == []
        assert p.evaluate("()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].filter(t=>!t.__was).length") in ((0, 1) if size is PHONE else tuple(range(1, 8)))
        if size is PHONE:                                        # the card's own nodes, with the new line in them
            assert p.evaluate("k=>{const t=[...document.querySelectorAll('#hub-rows>tr')].find(t=>t.dataset.record===k);return t.__was===1&&t.matches('.pg-card')}", rid)
        assert not p.evaluate("k=>[...document.querySelectorAll('#hub-rows>tr')].some(t=>t.dataset.record===k)", dropped)
        light = p.evaluate(look)
        p.evaluate("()=>{delete document.getElementById('hub-q').value;document.getElementById('hub-rows').__parts=[];const b=document.getElementById('hub-watch');b.click();b.click()}")
        p.wait_for_timeout(2500)
        assert not p.evaluate("()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].some(t=>t.__was)")      # every row made anew
        whole = p.evaluate(look)
        assert rid in whole and len(set(light) & set(whole)) >= 30
        assert {k: light[k] for k in light if k in whole} == {k: whole[k] for k in light if k in whole} and not g.errs


@pytest.mark.parametrize("kind", ["late", "lost", "busy"])
def test_one_lost_answer_costs_seconds_not_the_two_minutes_to_the_next_read(engine, board, kind):
    hit = []

    def once(route):
        if "board=" not in route.request.url or hit:
            return route.continue_()
        hit.append(1)
        if kind == "late":
            return None                                          # never answered: the page gives up on it after four seconds
        return route.abort() if kind == "lost" else route.fulfill(status=503, body='{"error":"busy"}')
    with Page(engine, board, block=once) as g:
        rid, line = g.p.evaluate(SHOWN)[0]
        n = len(g.full())
        board.put(edit({rid}))
        g.shows(rid, f"{float(line) + 1:g}", 45000)
        assert hit and len(g.full()) == n and not g.errs


def test_a_board_this_member_does_not_get_stops_only_its_own_asking(engine, board):
    def gone(route):
        return route.fulfill(status=404, body='{"error":"not found"}') if "board=" in route.request.url else route.continue_()
    with Page(engine, board, block=gone) as g:
        p = g.p
        rid, line = p.evaluate(SHOWN)[0]
        board.put(edit({rid}))
        p.wait_for_function("()=>scoutLiveHooks.wait('cs2')", timeout=9000)
        n = len(g.asked("live?on"))
        p.wait_for_timeout(3000)
        assert len(g.asked("live?on")) > n and len(g.asked("live?board")) == 1
        p.evaluate("()=>document.querySelector('#u-hub [data-hub=refresh]').click()")
        g.shows(rid, f"{float(line) + 1:g}", 15000)
        assert p.evaluate("()=>[scoutLiveHooks.wait('nba'),!!scoutLiveHooks.held('cs2')]") == [False, True]      # the others go on
        assert not g.errs


def test_the_live_part_that_arrives_after_the_board_still_asks(engine, board):
    """The board was read before live-lines.js had run (one page in three on a slow machine): the page kept no version of it and never asked."""
    c = engine.new_context(viewport=PHONE)
    try:
        c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-live", "url": board.url}])
        c.route("https://**/*", lambda r: r.abort())
        p, reads = c.new_page(), []
        p.on("response", lambda r: reads.append(r.url.split("/api/upgrade/", 1)[1]) if "/api/upgrade/" in r.url else None)
        p.add_init_script("""try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}
          let steps,wait=true;window.__early=()=>{wait=false};Object.defineProperty(window,'ScoutLiveSteps',{configurable:true,get:()=>wait?undefined:steps,set:v=>{steps=v}});""")
        p.goto(board.url + "/#/board?sport=cs2")
        p.wait_for_selector(ROW, state="attached", timeout=30000)
        end = time.time() + 20
        while not any(r.split("?")[0] == "board" for r in reads) and time.time() < end:
            p.wait_for_timeout(100)
        p.wait_for_timeout(1500)
        p.evaluate("()=>__early()")                              # only now is it there
        rid, line = p.evaluate(SHOWN)[0]
        n = sum(r.split("?")[0] == "board" for r in reads)
        board.put(edit({rid}))
        end = time.time() + 20
        while dict(p.evaluate(SHOWN)).get(rid) != f"{float(line) + 1:g}" and time.time() < end:
            p.wait_for_timeout(200)
        assert dict(p.evaluate(SHOWN))[rid] == f"{float(line) + 1:g}", reads[-20:]
        assert any(r.startswith("live?board") for r in reads) and sum(r.split("?")[0] == "board" for r in reads) == n
    finally:
        c.close()


def test_both_files_name_the_same_lists():
    web = Path(server.__file__).parent / "web"
    a = re.search(r"LISTS = (\[[^]]*\])", (web / "v3" / "live-lines.js").read_text(encoding="utf-8")).group(1)
    b = re.search(r"LIVE_LISTS = (\[[^]]*\])", (web / "upgrade.js").read_text(encoding="utf-8")).group(1)
    assert json.loads(a.replace("'", '"')) == json.loads(b)


def test_switched_off_while_a_page_is_open_it_stops_asking(engine, board, monkeypatch):
    with Page(engine, board) as g:
        p = g.p
        end = time.time() + 15                               # the first question comes 1.5 s after the script: later than the rows on a slow machine
        while not g.asked("live?on") and time.time() < end:
            p.wait_for_timeout(200)
        assert g.asked("live?on")
        monkeypatch.setenv("SCOUT_LIVE_LINES", "0")
        p.wait_for_timeout(3000)
        n = len(g.asked("live"))
        rid, line = p.evaluate(SHOWN)[0]
        board.put(edit({rid}))
        p.evaluate("()=>document.querySelector('#u-hub [data-hub=refresh]').click()")
        g.shows(rid, f"{float(line) + 1:g}", 15000)
        p.wait_for_timeout(2500)
        assert len(g.asked("live")) == n and not g.errs


def test_a_list_that_glides_is_never_pulled_back(engine, board):
    """After a flick the list moves on without a finger. A line that moves meanwhile is drawn; the list is not put back to where it was."""
    with Page(engine, board) as g:
        p = g.p
        p.evaluate(DOWN)
        g.still()
        ids = [r for r, _ in p.evaluate(SHOWN)]
        p.evaluate("""()=>{const c=document.getElementById('hub-center'),s=c&&c.scrollHeight>c.clientHeight+2&&getComputedStyle(c).overflowY!=='visible'?c:document.scrollingElement;
          window.__back=[];window.__drawn=0;new MutationObserver(()=>{__drawn++}).observe(document.getElementById('hub-rows'),{childList:true,subtree:true,characterData:true});let last=s.scrollTop,at=last;const t0=performance.now();
          const f=()=>{const now=s.scrollTop;if(now<last-1)__back.push([Math.round(performance.now()-t0),last,now]);at=now+4;s.scrollTop=at;last=s.scrollTop;if(performance.now()-t0<9000)requestAnimationFrame(f)};requestAnimationFrame(f)}""")
        board.put(edit(set(ids[::3])))
        p.wait_for_timeout(9500)
        assert p.evaluate("()=>__drawn") >= 1, "nothing was drawn during the glide"
        assert max([a - b for _, a, b in p.evaluate("()=>__back")] + [0]) <= 8, p.evaluate("()=>__back")
        assert not g.errs


def test_the_board_at_rest_is_the_same_page_with_the_switch_off(engine, board, monkeypatch):
    look = """()=>({rows:[...document.querySelectorAll('#hub-rows>tr')].map(t=>t.outerHTML),box:[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(r=>{const b=r.getBoundingClientRect();return [b.x,b.width,b.height]})})"""
    at = time.time() + 2
    monkeypatch.setattr(server.Handler, "date_time_string", lambda self, t=None: BaseHTTPRequestHandler.date_time_string(self, at))
    with Page(engine, board, at=at) as g:
        on = g.p.evaluate(look)
        assert g.asked("live")
    monkeypatch.setenv("SCOUT_LIVE_LINES", "0")
    with Page(engine, board, at=at) as g:
        off = g.p.evaluate(look)
        g.p.wait_for_timeout(2500)
        assert not g.asked("live") and not g.errs
    assert on["box"] == off["box"] and len(on["rows"]) == len(off["rows"])
    for a, b in zip(on["rows"], off["rows"]):
        i = next((n for n, (x, y) in enumerate(zip(a, b)) if x != y), None)
        assert a == b, (a[max(0, i - 60):i + 80], b[max(0, i - 60):i + 80])


# ---- live2-1224: the timed refresh of a board that live steps keep up to date, and changes that are only another number

# from here on: the stack of every whole paint of the board (it writes the search field), and the next timed read is due now
WHOLE = """()=>{const q=document.getElementById('hub-q'),d=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');window.__whole=[];
  Object.defineProperty(q,'value',{configurable:true,get(){return d.get.call(q)},set(v){const s=new Error().stack;if(/paintBoard/.test(s))__whole.push(s);d.set.call(q,v)}})}"""
MINUTE = """()=>{const d=Date.now;Date.now=()=>d.call(Date)+61000;__poll.forEach(f=>f())}"""                       # what the page's own half-minute clock does a minute from now
CLOCK = """const si=window.setInterval;window.__poll=[];window.setInterval=(f,ms,...a)=>{if(ms===30000)__poll.push(f);return si(f,ms,...a)};"""
AROUND = """()=>({count:document.getElementById('hub-count').textContent,quick:document.getElementById('hub-quick9')?.textContent,tabs:[...document.querySelectorAll('#hub-sports button[data-id]')].map(b=>b.textContent),
  menu:document.getElementById('hub-stat').innerHTML,books:[...document.querySelectorAll('#hub-platform button:not([hidden])')].map(b=>b.textContent),pages:document.getElementById('hub-pagination').textContent,notes:document.getElementById('hub-sources').textContent+document.getElementById('hub-health').textContent,
  rows:[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(t=>[t.dataset.record,t.textContent])})"""
ANEW = "()=>{document.getElementById('hub-rows').__parts=[];const b=document.getElementById('hub-watch');b.click();b.click()}"       # two whole paints, every row made anew
CHANCE = """k=>(document.querySelector(`#hub-rows>tr[data-record="${k}"] .h-c-scout`).textContent.match(/[\\d.]+%/)||[''])[0]"""
HELD = "()=>scoutLiveHooks.held('cs2')"


def numbers(chance):
    """{record: chance}: our own model says another number; line, price, side, letter and stake stay."""
    def go(recs):
        for r in recs:
            p = chance.get(f"cs2|{r['offer']['platform']}|{r['offer']['offer_id']}")
            if p is not None:
                s = r["scout"]
                new = {"p_side": p, "p_over": p if s["side"] == "over" else round(1 - p, 4), "p_under": p if s["side"] == "under" else round(1 - p, 4)}
                s.update({k: v for k, v in new.items() if s.get(k) is not None})          # a number that was not there stays away
                if s.get("projection") is not None:
                    s["projection"] = round(s["projection"] + .4, 1)
    return go


def sided(g):
    """The rows on screen with a side and a printed chance."""
    recs = {f"cs2|{r['offer']['platform']}|{r['offer']['offer_id']}": r for r in json.loads(workspace_api.snapshot(server)["body"])["records"]}
    return [k for k, _ in g.p.evaluate(SHOWN) if recs[k]["scout"]["side"] and g.p.evaluate(CHANCE, k)]


def timed(g):
    n = len(g.asked("live?board=cs2"))
    g.p.evaluate(MINUTE)
    end = time.time() + 10
    while len(g.asked("live?board=cs2")) == n and time.time() < end:
        g.p.wait_for_timeout(50)
    assert len(g.asked("live?board=cs2")) > n, g.reads[-10:]
    g.p.wait_for_timeout(2500)


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
def test_the_timed_refresh_does_not_paint_a_board_that_steps_brought_up_to_date(engine, board, size):
    """Every two minutes the whole board was painted again (half a second and more on a phone) though live steps had brought it to the server's
    version. Now the ages, the counts and what ended change where they stand, and they read as after a whole paint."""
    with Page(engine, board, size, init=CLOCK) as g:
        p = g.p
        g.still()
        rows = p.evaluate(SHOWN)
        shown = {k for k, _ in rows}
        was = p.evaluate(AROUND)
        p.evaluate(WHOLE)

        def news(recs):                                      # a line moves on screen, and lines of players on another page leave: the counts are new
            edit({rows[1][0]})(recs)
            away = [r for r in recs if f"cs2|{r['offer']['platform']}|{r['offer']['offer_id']}" not in shown][-6:]
            recs[:] = [r for r in recs if not any(r is x for x in away)]
        board.put(news)
        g.shows(rows[1][0], f"{float(rows[1][1]) + 1:g}")
        p.wait_for_timeout(2600)
        p.evaluate("()=>{document.querySelectorAll('#hub-rows>tr').forEach(t=>{t.__was=1});__whole.length=0}")
        downloads = len(g.full())
        board.minute()                                       # the server's clock too: every price is a minute older
        timed(g)
        assert p.evaluate("()=>__whole") == [] and len(g.full()) == downloads
        assert p.evaluate("()=>[...document.querySelectorAll('#hub-rows>tr')].filter(t=>t.__was).length") >= 25      # a longer age may leave a card no room for one of its prices: that card is drawn anew
        quiet = p.evaluate(AROUND)
        assert quiet["count"] != was["count"] and sum(v != dict(was["rows"]).get(k) for k, v in quiet["rows"]) > 5, (was["count"], quiet["count"])       # new counts, older prices
        p.evaluate(ANEW)
        p.wait_for_timeout(1500)
        assert len(p.evaluate("()=>__whole")) >= 2
        whole = p.evaluate(AROUND)
        assert {k: quiet[k] for k in quiet if k != "rows"} == {k: whole[k] for k in whole if k != "rows"}
        a, b = dict(quiet["rows"]), dict(whole["rows"])
        age = lambda x: [int(n) for n in re.findall(r"(\d+)(?=m\b|m[^\w]| min ago)", x)]
        both = [k for k in a if k in b]
        assert len(both) >= 30
        for k in both:                                           # the clock went on between the two: a minute at most
            assert re.sub(r"\bnow\b|\d+(?=m\b| min ago)", "#", a[k]).replace("#m", "#") == re.sub(r"\bnow\b|\d+(?=m\b| min ago)", "#", b[k]).replace("#m", "#"), (a[k], b[k])
            assert len(age(a[k])) != len(age(b[k])) or all(0 <= y - x <= 1 for x, y in zip(age(a[k]), age(b[k]))), (a[k], b[k])
        assert not g.errs


def test_the_timed_refresh_still_puts_the_board_in_order_and_drops_what_began(engine, board):
    with Page(engine, board, init=CLOCK) as g:
        p = g.p
        p.evaluate("()=>{const q=document.getElementById('hub-sort');q.value='chance';q.dispatchEvent(new Event('change',{bubbles:true}))}")
        p.wait_for_timeout(600)
        ids = sided(g)
        up, gone = ids[-1], ids[3]

        def news(recs):
            numbers({up: .991})(recs)
            for r in recs:
                if gone.endswith("|" + r["offer"]["offer_id"]):
                    r["event"].update(start_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 40)))
                    if r["event"].get("lock_utc"):
                        r["event"]["lock_utc"] = r["event"]["start_utc"]
        v = p.evaluate(HELD)
        board.put(news)
        p.wait_for_function("v=>scoutLiveHooks.held('cs2')!==v", arg=v, timeout=9000)
        p.wait_for_timeout(1500)
        assert p.evaluate(SHOWN)[0][0] != up                     # nothing moves under the reader in between
        board.minute()                                           # the page goes by the server's clock
        timed(g)
        now = [k for k, _ in p.evaluate(SHOWN)]
        assert now[0] == up and gone not in now and not g.errs


def test_a_price_that_ends_leaves_at_once_without_a_whole_paint(engine, board):
    with Page(engine, board) as g:
        p = g.p
        g.still()
        rid, line = p.evaluate(SHOWN)[1]
        end = time.time() + 8
        board.put(edit({rid}, expires_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(end))))
        g.shows(rid, f"{float(line) + 1:g}")
        p.wait_for_timeout(1200)
        rest = [x for x in p.evaluate(SHOWN) if x[0] != rid]
        p.evaluate(WHOLE)
        p.evaluate("()=>document.querySelectorAll('#hub-rows>tr').forEach(t=>{t.__was=1})")
        assert time.time() < int(end) - .5
        p.wait_for_function("k=>!document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`)", arg=rid, timeout=12000)
        assert int(end) - 1 <= time.time() < int(end) + 3, time.time() - end
        p.wait_for_timeout(900)
        assert p.evaluate("()=>__whole") == [] and p.evaluate(SHOWN)[:len(rest)] == rest and not g.errs
        assert p.evaluate("()=>[...document.querySelectorAll('#hub-rows>tr')].filter(t=>t.__was).length") >= len(rest) - 2


def test_a_refresh_that_failed_is_said_and_taken_back(engine, board):
    with Page(engine, board, init=CLOCK) as g:
        p = g.p
        p.route("**/api/upgrade/board*", lambda r: r.abort())
        p.route("**/api/upgrade/live?board*", lambda r: r.abort())
        rows = p.evaluate(SHOWN)
        assert not p.evaluate("()=>document.getElementById('hub-sources').textContent.trim()")
        p.evaluate(MINUTE)
        p.wait_for_function("()=>document.getElementById('hub-sources').textContent.trim()", timeout=15000)
        assert len(p.evaluate(SHOWN)) >= 20                      # the last lines stay (those read over five minutes ago do not)
        p.unroute("**/api/upgrade/board*")
        p.unroute("**/api/upgrade/live?board*")
        board.put(edit({rows[0][0]}))
        g.shows(rows[0][0], f"{float(rows[0][1]) + 1:g}", 45000)
        p.wait_for_function("()=>!document.getElementById('hub-sources').textContent.trim()", timeout=5000)
        assert not g.errs


def test_only_another_chance_waits_for_the_next_moved_line(engine, board):
    """Four of five changes are only another chance or projection, and each cost as much as a moved line: they go in together with the next one."""
    with Page(engine, board) as g:
        p = g.p
        ids = sided(g)
        a, b, c = ids[0], ids[2], ids[4]
        was = {k: p.evaluate(CHANCE, k) for k in (a, b)}
        p.evaluate("()=>{window.__n=0;new MutationObserver(m=>{__n+=m.length}).observe(document.getElementById('hub-rows'),{childList:true,subtree:true,characterData:true})}")
        v = p.evaluate(HELD)
        board.put(numbers({a: .613, b: .587}))
        p.wait_for_function("v=>scoutLiveHooks.held('cs2')!==v", arg=v, timeout=9000)
        p.wait_for_timeout(1500)
        assert {k: p.evaluate(CHANCE, k) for k in (a, b)} == was and p.evaluate("()=>__n") == 0
        line = dict(p.evaluate(SHOWN))[c]
        t0 = time.time()
        board.put(edit({c}))
        g.shows(c, f"{float(line) + 1:g}")
        assert time.time() - t0 < 5                              # a moved line is as fast as before
        assert [p.evaluate(CHANCE, k) for k in (a, b)] == ["61.3%", "58.7%"] and not g.errs


def test_a_chance_that_waits_is_there_within_a_minute(engine, board):
    clock = "const st=window.setTimeout;window.setTimeout=(f,ms,...a)=>{if(ms===55000)window.__late=(window.__late||0)+1;return st(f,ms===55000?2500:ms,...a)};"
    with Page(engine, board, init=clock) as g:
        a = sided(g)[1]
        g.p.evaluate(WHOLE)
        board.put(numbers({a: .613}))
        g.p.wait_for_function("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] .h-c-scout`).textContent.includes('61.3%')", arg=a, timeout=12000)
        assert g.p.evaluate("()=>[__late,__whole.length]") == [1, 0] and not g.errs


@pytest.mark.parametrize("size,research", [(PHONE, True), (DESK, True), (PHONE, False)], ids=["phone", "desk", "phone-no-research"])
def test_an_open_card_and_its_row_say_the_same_chance_at_every_moment(engine, board, size, research):
    with Page(engine, board, size) as g:
        p = g.p
        a = sided(g)[1]

        def line(route):                                         # the card's research, always with the row the server has now
            if not research:
                return route.fulfill(status=404, body="{}")
            r = next(r for r in json.loads(workspace_api.snapshot(server)["body"])["records"] if a.endswith("|" + r["offer"]["offer_id"]))
            return route.fulfill(status=200, content_type="application/json", body=json.dumps({"record": r, "history": r.get("history")}))
        p.route("**/api/upgrade/line?*", line)
        p.evaluate("""()=>{window.__odd=[];window.__seen=new Set();const of=(q,x)=>((x||document).querySelector(q)?.textContent.match(/[\\d.]+%/)||[''])[0];
          const f=()=>{const c=document.getElementById('hub-card'),d=document.getElementById('hub-detail'),t=c&&!c.hidden&&d&&document.querySelector(`#hub-rows>tr[data-record="${d.dataset.id}"]`);
            if(t){const x=of('.h-dec-chance',d),y=of('.h-c-scout',t);if(x){__seen.add(x);if(x!==y)__odd.push([x,y])}}requestAnimationFrame(f)};requestAnimationFrame(f)}""")
        v = p.evaluate(HELD)
        board.put(numbers({a: .613}))                            # known, not drawn yet
        p.wait_for_function("v=>scoutLiveHooks.held('cs2')!==v", arg=v, timeout=9000)
        p.wait_for_timeout(700)
        p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] .h-player`).click()", a)
        p.wait_for_function("()=>__seen.has('61.3%')", timeout=9000)
        p.wait_for_timeout(800)
        p.evaluate("()=>{Math.random=()=>.1}")                   # live5-1227: card and row change together, with the card's next document (its own moment, here 3 s)
        for x in (.587, .602):                                   # the open card's own line gets another chance
            board.put(numbers({a: x}))
            p.wait_for_function("x=>__seen.has(x)", arg=f"{x * 100:.1f}%", timeout=9000)
            p.wait_for_timeout(500)
        assert p.evaluate("()=>[__odd,[...__seen]]") == [[], ["61.3%", "58.7%", "60.2%"]]
        assert not p.evaluate("()=>document.getElementById('hub-card').hidden") and not g.errs
        assert [s for s, _ in g.asked("line")][-1:] == [200 if research else 404]
