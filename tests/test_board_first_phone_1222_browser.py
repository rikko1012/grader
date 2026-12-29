"""board-first-1222, the page's side (SCOUT_BOARD_FIRST, SCOUT_SPORTS_IDLE): the board's first page is drawn from a small real copy that
arrives with /me, and the full board then replaces it in place.

Here the copy (GET /api/upgrade/board-first) is a stand-in of the agreed shape, cut from the page's OWN order: today's page is opened on
the same lines and the same clock, its rows are read off the screen, and the copy holds those players' lines. So every comparison below is
"what the member sees with the copy" against "what the member sees today". Nothing in the copy is made up by the test but its frame.

The saved-board tests replay real boards saved read-only from the live site (SAVED); without that folder they skip."""
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

import board_first
import server
import whop_auth
from tests.test_speed_pages_1217_browser import big, click, pick  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")
PHONE = {"width": 402, "height": 874}
SAVED = Path(os.environ.get("BOARD_FIRST_SAVED") or "C:/Users/tikic/cs2_scout_ops/logs/board_instant_1222/plan_server/live")

# the page head as the server side sends it (CONTRACT 4.6): the switches, and one early ask per address
FLAGS = b"window.scoutFlags={first:%s,faces:false,idle:%s};window.scoutFast=true;"
ASKS = (b"if(s&&s!=='all'&&/^[a-z0-9]{2,12}$/.test(s))ask(",
        b"if(m&&!s&&location.pathname!=='/sports')s='all';if(window.scoutFlags.first&&s&&/^[a-z0-9]{2,12}$/.test(s))ask('board-first?sport='+s);"
        b"if(s&&s!=='all'&&/^[a-z0-9]{2,12}$/.test(s))ask(")

# rows off the screen are skipped by the browser (content-visibility) and WebKit gives no innerText for them: they are drawn while they are read
ROWS = """()=>{const s=document.head.appendChild(document.createElement('style'));s.textContent='#hub-rows>tr[data-record]{content-visibility:visible!important}';
 const out=[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(tr=>[tr.dataset.record,[...tr.cells].map(c=>c.innerText.replace(/\\s+/g,' ').trim()).join(' | ')]);s.remove();return out}"""
LOOK = """()=>{const t=s=>(document.querySelector(s)||{}).innerText||'',q=s=>{const e=document.querySelector(s);return e?e.getBoundingClientRect().height:0};
 return {count:t('#hub-count').replace(/\\s+/g,' '),pages:t('#hub-pagination').replace(/\\s+/g,' '),chips:t('#hub-chips'),health:t('#hub-health'),head:t('#hub-table thead'),
  note:t('#hub-sort-note'),games:[...document.querySelectorAll('#hub-rows>tr.h-game-row')].map(t=>t.innerText.replace(/\\s+/g,' ').trim()),sort:(document.querySelector('#hub-sort')||{}).value,league:document.querySelector('#hub-league').closest('label').hidden,
  quick:[...document.querySelectorAll('#hub-quick9 button')].map(b=>b.innerText.replace(/\\s+/g,' ').trim())}}"""
TAG = "()=>{const r=[...document.querySelectorAll('#hub-rows>tr[data-record]')];r.forEach((tr,i)=>{tr.__kept='k'+i;});window.__box=[scrollY,...r.map(x=>x.getBoundingClientRect().height)];return r.length}"
KEPT = "()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(tr=>tr.__kept||'')"
BOXES = "()=>[scrollY,...[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(x=>x.getBoundingClientRect().height)]"
STORES = "()=>[localStorage,sessionStorage].map(s=>[...new Set(Object.keys(s).map(k=>k.split(':')[0]))].sort())"        # without the member at the end
EARLY = "()=>document.querySelectorAll('#hub-rows>tr[data-record]').length"


@pytest.fixture(scope="module")
def play():
    with sync_api.sync_playwright() as pw:
        yield pw


def started(pw, name):
    try:
        return getattr(pw, name).launch()
    except sync_api.Error as e:
        pytest.skip(f"{name} missing: {e}")


@pytest.fixture(scope="module", params=["chromium", "webkit"])
def engine(request, play):
    b = started(play, request.param)
    yield b
    b.close()


@pytest.fixture
def chrome(play):
    b = started(play, "chromium")
    yield b
    b.close()


def head(first="true", idle="false"):
    h = _HEAD.replace(b"window.scoutFast=true;", FLAGS % (first.encode(), idle.encode()), 1)
    assert h.count(ASKS[0]) == 1
    return h.replace(*ASKS)


_HEAD = server.FAST_HEAD


@pytest.fixture
def members(big, monkeypatch):  # noqa: F811
    monkeypatch.setenv("UI_NEXT", "0")
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    monkeypatch.setenv("SCOUT_FAST_PAGES", "1")
    def real(on=True, idle=False):                      # the server's own head, once it is in: the same page with its switches
        for key, val in (("SCOUT_BOARD_FIRST", on), ("SCOUT_FACES_FIRST", False), ("SCOUT_SPORTS_IDLE", idle)):
            monkeypatch.setenv(key, "1" if val else "0")
        server._UPGRADE_MEMO.clear()
    big.first = real if hasattr(server, "page_flags") else lambda on=True, idle=False: (monkeypatch.setattr(server, "FAST_HEAD", head("true" if on else "false", "true" if idle else "false")), server._UPGRADE_MEMO.clear())
    big.first()
    big.reset()
    tally = lambda n, k: {"over": n - k, "under": k, "push": 0, "n": n}
    import workspace_api
    big.hits = {f"{r['offer']['platform']}|{r['offer']['offer_id']}": {"line": r["offer"]["line"], "l5": tally(5, 2), "l10": tally(10, 4), "l20": tally(20, 9), "h2h": None, "season": tally(40, 18)}
                for r in json.loads(workspace_api.snapshot(server)["body"])["records"]}
    return big


class Site:
    """One browser context whose API answers can be held, failed or replaced."""

    def __init__(self, browser, env, tag, at=None, boards=None, me=None, **ctx):  # noqa: F811
        self.env, self.at, self.boards, self.me = env, at or env.at, boards, me
        self.c = browser.new_context(viewport=ctx.pop("viewport", PHONE), **ctx)
        self.c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-bf{tag}", "url": env.url}])
        self.c.route("https://**/*", lambda r: r.abort())
        self.c.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}")
        self.pack, self.held, self.hold, self.asks, self.calls, self.fail, self.prefs, self.late = None, [], False, [], [], None, None, None
        self.c.route("**/api/upgrade/**", self.answer)
        self.p = self.c.new_page()
        self.errs, self.console = [], []
        self.p.on("pageerror", lambda e: self.errs.append(str(e)))
        self.p.on("console", lambda m: self.console.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)   # (fonts and logos of other sites are cut off here)
        self.p.clock.set_fixed_time(self.at)

    def send(self, r, body, status=200):
        r.fulfill(status=status, body=body if isinstance(body, (str, bytes)) else json.dumps(body), headers={
            "content-type": "application/json", "cache-control": "no-store", "date": time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(self.at))})

    def answer(self, r):
        path = r.request.url.split("/api/upgrade/", 1)[1]
        self.calls.append((r.request.method, path))
        if path.startswith("board-first"):
            self.asks.append(path)
            pack = self.pack(path.split("sport=")[1]) if callable(self.pack) else self.pack
            if pack is None:
                return self.send(r, {"error": "unknown"}, 404)
            if isinstance(pack, tuple):
                return self.send(r, pack[1], pack[0])
            if pack == "hang":
                return None
            return self.send(r, pack)
        if path == "board" or path.startswith("board?"):
            if self.hold:
                return self.held.append((r, path))
            return self.board(r, path)
        if path == "state" and self.late is not None and r.request.method == "GET":
            return self.late.append(r)
        if path == "state" and self.prefs and r.request.method == "GET":
            doc = r.fetch().json()
            doc["prefs"] = {**(doc.get("prefs") or {}), "researchHub": self.prefs}
            return self.send(r, doc)
        if path == "hits":
            return self.send(r, {"rows": self.env.hits, "complete": True})
        if self.me is not None:
            if path == "me":                            # the saved sports and switches, for the member who is signed in here
                mine = r.fetch().json()
                return self.send(r, {**self.me, "member": mine["member"], "name": mine.get("name")})
            if path in ("state", "bell", "mine", "alert-delivery") or path.startswith(("market-edge", "sport-lines", "book-lines", "research-games", "team-odds")):
                return self.send(r, {"error": "not saved"}, 503) if path != "state" else r.continue_()
        r.continue_()

    def board(self, r, path):
        if self.fail:
            return self.send(r, {"error": "no"}, self.fail)
        if self.boards is None:
            return r.continue_()
        sport = path.split("sport=")[1].split("&")[0] if "sport=" in path else "cs2"
        return self.send(r, self.boards[sport]) if sport in self.boards else self.send(r, {"sport": sport, "records": [], "feeds": {}, "platforms": {}})

    def settings(self):
        late, self.late = self.late, None
        for r in late:
            self.answer(r)
            self.calls.pop()                            # (already counted when it was asked)

    def release(self):
        self.hold = False
        held, self.held = self.held, []
        for r, path in held:
            self.board(r, path)

    def open(self, path="/", rows=True):
        self.p.goto(self.env.url + path)
        if rows:
            self.rows()
        return self.p

    def rows(self):
        self.p.wait_for_selector("#hub-rows tr[data-record][data-sc]", state="attached", timeout=30000)
        self.p.wait_for_function("!document.querySelector('#hub-rows tr[data-record]:not([data-sc])')", timeout=15000)
        self.p.wait_for_timeout(300)

    def quiet(self):
        """The board has settled: the same rows twice, 250 ms apart."""
        was = None
        for _ in range(40):
            now = self.p.evaluate(ROWS)
            if now == was:
                return now
            was = now
            self.p.wait_for_timeout(250)
        return was

    def live(self):
        for _ in range(80):
            if not self.p.evaluate("()=>{const b=window.GraderBell&&GraderBell();return !!b&&b.records.length>0}"):
                self.p.wait_for_timeout(100)
            else:
                break
        return self.quiet()

    def close(self):
        self.c.close()


def today(browser, env, tag="old", path="/", pages=3, sport="cs2", **kw):  # noqa: F811
    """Today's page on the same lines: what it shows, and the players in its order (the stand-in copy is cut from it)."""
    env.first(False)
    s = Site(browser, env, tag, **kw)
    try:
        p = s.open(path)
        s.live()
        out = {"rows": s.quiet(), "look": p.evaluate(LOOK)}
        books = {b: n for b, n in p.evaluate("()=>[...document.querySelectorAll('#hub-platform [data-id]')].map(b=>[b.dataset.id,(b.innerText.match(/(\\d[\\d,\\s]*)$/)||[])[1]])") if n}
        out["books"] = {k: whole(v) for k, v in books.items() if k != "all"}
        order, more = [], {}
        for i in range(pages):
            for rec, n in p.evaluate("()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(tr=>[tr.dataset.record,(((tr.querySelector('.h-prop-toggle')||{}).textContent||'').match(/\\d+/)||[0])[0]])"):
                if rec not in more:
                    order.append(rec)
                    more[rec] = int(n)
            nxt = p.locator('#hub-pagination [data-id="1"]')
            if i == pages - 1 or not nxt.count() or nxt.is_disabled():
                break
            p.evaluate(click('#hub-pagination [data-id="1"]'))
            p.wait_for_timeout(250)
            s.quiet()
        out.update(order=order, more=more)
        out["hits"] = p.evaluate("()=>fetch('/api/upgrade/hits').then(r=>r.json()).then(d=>d.rows).catch(()=>({}))") if sport == "cs2" else {}
        out["board"] = json.loads(s.boards[sport]) if s.boards else p.evaluate("()=>fetch('/api/upgrade/board').then(r=>r.json())")
        out["stores"] = p.evaluate(STORES)
        assert not s.errs, s.errs
        return out
    finally:
        s.close()
        env.first(True)


def whole(text):                                         # "5,038", or "5 038" in Lithuanian
    return int(re.sub(r"\D", "", text))


def number(label, quick):
    for t in quick:
        m = re.match(re.escape(label) + r"\s*(\d[\d,\s]*)$", t)
        if m:
            return whole(m[1])
    return None


def pack_of(old, env, sport="cs2", players=48, until=None, at=None):  # noqa: F811
    """The agreed copy (CONTRACT 4.3) of what today's page shows: every line of the first `players` players, and today's own totals."""
    doc, at = old["board"], at or env.at
    rid = lambda r: "|".join([r["sport"], r["offer"]["platform"], str(r["offer"]["offer_id"])])
    who = lambda r: "|".join([r["sport"], str(r["event"]["id"]), str(r["player"]["key"])])
    by = {rid(r): r for r in doc["records"]}
    lead = old["order"][:players]
    want = {who(by[k]) for k in lead}
    maps = sport in ("cs2", "lol", "dota")          # every line of the prop on the first row; esports: the same stat in its other maps too
    prop = lambda r: (who(r), r["market"]["stat"]) + (() if maps else (r["market"]["period"],))
    props = {prop(by[k]) for k in lead}
    recs = [r for r in doc["records"] if prop(r) in props]
    total, lines = (whole(x) for x in old["look"]["count"].split("·"))
    counts = {"players": total, "lines": lines, "books": old["books"]}
    quick = old["look"]["quick"]
    for key, label in (("grade_a", "A grades"), ("moved", "Line moved")):
        if number(label, quick) is not None:
            counts[key] = number(label, quick)
    gone = lambda r: datetime.fromisoformat((r["event"].get("lock_utc") or r["event"]["start_utc"]).replace("Z", "+00:00")).timestamp() <= at
    leagues = {(sport, r["event"].get("competition")) for r in doc["records"] if sport in ("soccer", "tennis") and not gone(r)} - {(sport, None), (sport, "")}
    if leagues:
        counts["leagues"] = len(leagues)
    hits = {k: v for k, v in (old.get("hits") or {}).items() if f"{sport}|{k}" in {rid(r) for r in recs}}
    recs = [r for r in recs if not gone(r)]
    _, ev, be = board_first.rules()                 # "In match #5 of 12" is counted over the whole board: the server's own numbers for it
    read = {rid(r): board_first._read(r, 0, 0, ev, be, (old.get("hits") or {}) if sport == "cs2" else {}) for r in doc["records"]}
    # Mirror board_first.make's two populations in the saved first page.
    # All open quotes contribute to rank, only visible rows to quick filters.
    pool = [x for x in read.values() if board_first._open(x, doc.get("feeds") or {}, at)]
    starts = {}
    for x in pool:
        if not x.alternate:
            starts[x.start] = starts.get(x.start, 0) + 1
    counts["starts"] = sorted(starts.items())
    place = board_first._places(pool, [read[rid(r)] for r in recs])
    return {**{k: v for k, v in doc.items() if k not in ("records", "exchange_rows", "novig_rows", "comparison_rows")}, "sport": sport, "records": recs,
            "first": {"v": 1, "until": until or at + 80, "sort": "start" if old["look"]["sort"] == "start" else "edge", "players": len(want), "all": total <= len(want),
                      "more": {who(by[k]): old["more"][k] for k in lead if old["more"][k]}, "counts": counts, "place": place, **({"hits": hits} if hits else {})}}


def test_the_first_page_is_todays_page_and_the_full_board_replaces_it_in_place(engine, members):
    """Rules 1, 2, 7 and 11 on the test board."""
    old = today(engine, members)
    assert len(old["rows"]) == 40
    s = Site(engine, members, "new")
    try:
        s.pack, s.hold = pack_of(old, members), True
        p = s.open()
        early = s.quiet()
        assert s.held and p.evaluate("GraderBell().records.length") == 0, "the full board has not answered yet"
        assert early == old["rows"]
        look = p.evaluate(LOOK)
        assert look == old["look"]
        assert p.evaluate(TAG) == 40
        p.evaluate("window.scrollTo(0,600)")
        p.wait_for_timeout(200)
        box = p.evaluate(BOXES)
        s.release()
        assert s.live() == old["rows"]
        assert p.evaluate(KEPT) == [f"k{i}" for i in range(40)], "every row kept its own nodes"
        assert p.evaluate(BOXES) == box
        assert p.evaluate(LOOK) == old["look"]
        assert not [k for a, b in zip(p.evaluate(STORES), old["stores"]) for k in set(a) - set(b)], "no new storage key"
        assert not s.errs and not s.console, (s.errs, s.console)
        assert s.asks == ["board-first?sport=cs2"]
    finally:
        s.close()


def early_page(browser, env, tag, old, path="/", rows=40, change=None, **kw):  # noqa: F811
    """The page with the copy on screen and the full board still held back."""
    s = Site(browser, env, tag, **kw)
    s.pack, s.hold = pack_of(old, env), True
    if change:
        change(s.pack)
    p = s.open(path)
    s.quiet()
    assert p.evaluate(EARLY) == rows and s.held and p.evaluate("GraderBell().records.length") == 0
    return s, p


BAD = {
    "past its time": lambda d, env: d["first"].update(until=env.at - 1),
    "a game in it has started": lambda d, env: d["records"][0]["event"].update(start_utc=datetime.fromtimestamp(env.at - 60, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), lock_utc=None),
    "another version": lambda d, env: d["first"].update(v=2),
    "a record the board would refuse": lambda d, env: d["records"][3].pop("state"),
    "another sport's record": lambda d, env: d["records"][3].update(sport="lol"),
    "no totals": lambda d, env: d["first"].pop("counts"),
    "too few players": lambda d, env: d.update(records=d["records"][:20]),
    "another order": lambda d, env: d["first"].update(sort="start" if d["first"]["sort"] == "edge" else "edge"),
}


def test_a_copy_that_may_not_be_drawn_leaves_todays_board(chrome, members):
    """Rules 4 and 9: each unusable copy draws no row; the board then loads as today, without a page error."""
    old = today(chrome, members)
    whole = pack_of(old, members)
    answers = {k: json.loads(json.dumps(whole)) for k in BAD}
    for k, f in BAD.items():
        f(answers[k], members)
    answers.update({"no copy yet": {"sport": "cs2", "first": None}, "not found": None, "server error": (500, "{}"), "not JSON": (200, "<html>"), "a list": (200, "[]"), "never answers": "hang"})
    for why, pack in answers.items():
        s = Site(chrome, members, "bad")
        try:
            s.pack, s.hold = pack, True
            p = s.open(rows=False)
            p.wait_for_function("window.GraderBell&&document.querySelector('#hub-count')", timeout=20000)
            p.wait_for_timeout(900)
            assert s.held and p.evaluate(EARLY) == 0, why
            s.release()
            assert s.live() == old["rows"], why
            assert p.evaluate(LOOK) == old["look"], why
            assert not s.errs and not s.console, (why, s.errs, s.console)
            assert s.asks == ["board-first?sport=cs2"], why
        finally:
            s.close()


def test_a_copy_on_screen_goes_when_its_time_is_over(chrome, members):
    """Rule 4, on screen: at `until` the early rows leave and the board loads as today."""
    old = today(chrome, members)
    s, p = early_page(chrome, members, "until", old, change=lambda d: d["first"].update(until=members.at + 6))
    try:
        s.at = members.at = members.at + 7
        p.clock.set_fixed_time(s.at)
        p.wait_for_function("document.querySelectorAll('#hub-rows>tr[data-record]').length===0", timeout=12000)
        assert p.evaluate("!window.scoutFirstPics")
        assert "Loading" in p.locator("#hub-count").inner_text()
        s.release()
        assert len(s.live()) == 40 and not s.errs
    finally:
        s.close()


WRITES = "state", "track"


def writes(s):
    return [c for c in s.calls if c[0] != "GET" and c[1].split("?")[0] in WRITES]


SLIP = """id=>{const b=[...document.querySelectorAll('#hub-rows [data-hub="add"]')].find(b=>b.dataset.id===id);
 return [(document.querySelector('#hub-slip-count')||{}).textContent,b?b.innerText.trim()+'|'+(b.getAttribute('aria-label')||''):'']}"""
SAID = "()=>{window.__said=[];new MutationObserver(l=>l.forEach(m=>{const t=(m.target.textContent||'').trim();if(t)window.__said.push(t);})).observe(document.body,{childList:true,subtree:true,characterData:true});}"
FRESH = "This offer needs a fresh source check. Refresh the board."


@pytest.mark.parametrize("moved", [False, True], ids=["same line", "line moved"])
def test_add_on_an_early_row_waits_for_the_live_line(chrome, members, moved):
    """Rules 5 and 11: nothing is written before the full board is in; then the live line is added once, as today, or refused when it moved."""
    old = today(chrome, members)
    add = '#hub-rows [data-hub="add"]:not([disabled])'
    members.first(False)
    s = Site(chrome, members, "add0")
    try:
        p = s.open()
        s.live()
        rec = p.evaluate("s=>[...document.querySelectorAll(s)].map(b=>b.dataset.id)", add)[-1]
        before = p.evaluate(SLIP, rec)
        p.evaluate("([s,id])=>[...document.querySelectorAll(s)].find(b=>b.dataset.id===id).click()", [add, rec])
        p.wait_for_timeout(1500)
        want = p.evaluate(SLIP, rec)
        assert want != before and want[0] == "1"
    finally:
        s.close()
        members.first(True)

    def change(d):
        if moved:
            for r in d["records"]:
                r["offer"].update(revision="older-" + str(r["offer"]["revision"]))
    s, p = early_page(chrome, members, "add" + str(moved), old, change=change)
    try:
        p.evaluate(SAID)
        n = len(writes(s))
        for _ in range(3):
            p.evaluate("([s,id])=>[...document.querySelectorAll(s)].find(b=>b.dataset.id===id).click()", [add, rec])
        p.wait_for_timeout(700)
        assert len(writes(s)) == n and p.evaluate(SLIP, rec) == before, "written before the live answer"
        assert not p.evaluate("t=>window.__said.some(x=>x.includes(t))", "Added ")
        s.release()
        s.live()
        p.wait_for_timeout(1500)
        said = p.evaluate("t=>window.__said.some(x=>x.includes(t))", FRESH)
        assert (p.evaluate(SLIP, rec), said) == ((before, True) if moved else (want, False))
        assert bool(writes(s)[n:]) == (not moved)
        assert not s.errs, s.errs
    finally:
        s.close()


PRESSES = {"more props": click("#hub-rows .h-prop-toggle"), "sort": pick("hub-sort", "player"), "search": pick("hub-q", "player 1"), "side": pick("hub-side", "over"),
           "page 2": click('#hub-pagination [data-id="1"]'), "book": click('#hub-platform [data-id="underdog"]'), "watch": click("#hub-rows .h-star"), "A grades": click("#hub-quick9 button")}


def test_a_press_that_needs_the_whole_board_runs_once_on_it(chrome, members):
    """P5: more props, a sort, a search, a filter, a page, an app and the star wait for the full board, then do what they do today."""
    old = today(chrome, members)
    for name, js in PRESSES.items():
        got = []
        for on in (False, True):
            members.first(on)
            if on:
                s, p = early_page(chrome, members, "press1" + re.sub(r"\W", "", name), old)
                before = p.evaluate(ROWS)
                p.evaluate(js)
                p.wait_for_timeout(400)
                assert p.evaluate(ROWS) == before, name
                s.release()
                s.live()
            else:
                s = Site(chrome, members, "press0" + re.sub(r"\W", "", name))
                p = s.open()
                s.live()
                p.evaluate(js)
            try:
                p.wait_for_timeout(900)
                got.append((s.quiet(), p.evaluate(LOOK), p.evaluate("()=>[...document.querySelectorAll('#hub-rows .h-star')].map(b=>b.getAttribute('aria-pressed'))")))
                assert not s.errs, (name, s.errs)
            finally:
                s.close()
        assert got[0] == got[1], name


CARD = """()=>{const c=document.querySelector('#hub-card');return c&&!c.hidden?c.innerText.replace(/\\s+/g,' ').trim():''}"""


def test_a_card_opens_from_an_early_row_and_ends_as_todays_card(chrome, members):
    """P5 / P7: a card does not wait for the board, and once the board is in it reads as the card opened from the full board."""
    old = today(chrome, members)
    tap = "id=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].find(t=>t.dataset.record===id).querySelector('.h-player').click()"
    rec = old["rows"][2][0]
    got = []
    for on in (False, True):
        members.first(on)
        if on:
            s, p = early_page(chrome, members, "card1", old)
        else:
            s = Site(chrome, members, "card0")
            p = s.open()
            s.live()
        try:
            p.evaluate(tap, rec)
            p.wait_for_function("()=>{const c=document.querySelector('#hub-card');return c&&!c.hidden&&c.innerText.length>80}", timeout=8000)
            if on:
                p.wait_for_timeout(500)
                assert p.evaluate("GraderBell().records.length") == 0, "opened while the full board was still away"
                s.release()
                s.live()
            text = None
            for _ in range(30):
                p.wait_for_timeout(300)
                now = p.evaluate(CARD)
                if now == text:
                    break
                text = now
            got.append(text)
            assert not s.errs, s.errs
        finally:
            s.close()
            members.first(True)
    assert got[0] == got[1]


def test_no_early_row_outlives_the_members_access(chrome, members):
    """Rule 6: a sign-out answer, a 401 or 403 on the board, another member's answer, and Back never leave an early row or picture list."""
    old = today(chrome, members)
    pics = lambda d: d["first"].update(pics={"p": {"1": ["/img/x"]}, "n": {}, "tn": {}})
    gone = "()=>[document.querySelectorAll('#hub-rows>tr[data-record]').length,!!window.scoutFirstPics]"
    s, p = early_page(chrome, members, "out", old, change=pics)
    try:
        assert p.evaluate(gone) == [40, True]
        assert p.evaluate("()=>{document.dispatchEvent(new CustomEvent('scout:session-ended',{detail:{}}));return [document.querySelectorAll('#hub-rows>tr[data-record]').length,!!window.scoutFirstPics]}") == [0, False], "in the same turn"
    finally:
        s.close()
    for status in (401, 403):
        s, p = early_page(chrome, members, "out", old, change=pics)
        try:
            s.fail = status
            s.release()
            p.wait_for_function("document.querySelectorAll('#hub-rows>tr[data-record]').length===0", timeout=8000)
            assert p.evaluate(gone) == [0, False], status
        finally:
            s.close()
    s, p = early_page(chrome, members, "out", old, change=pics)
    try:
        assert p.evaluate("()=>{window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));return [document.querySelectorAll('#hub-rows>tr[data-record]').length,!!window.scoutFirstPics]}") == [0, False]
    finally:
        s.close()


SETUPS = {
    "saved sort": "localStorage.setItem('%s',JSON.stringify({key:'player',dir:'asc'}))",
    "kept search": "sessionStorage.setItem('scout-board-state:%s',JSON.stringify({q:'player 1',book:'all',side:'all',minGrade:'all'}))",
    "kept side": "sessionStorage.setItem('scout-board-state:%s',JSON.stringify({q:'',book:'all',side:'over',minGrade:'all'}))",
}


def test_a_board_the_member_set_up_is_todays_board(chrome, members):
    """Rule 8: a saved sort or a kept filter never shows the default page first."""
    probe = Site(chrome, members, "set")
    try:
        p = probe.open()
        member = p.evaluate("()=>fetch('/api/upgrade/me').then(r=>r.json()).then(d=>d.member)")
        p.evaluate(pick("hub-sort", "player"))
        p.wait_for_timeout(300)
        key = p.evaluate("()=>Object.keys(localStorage).find(k=>k.startsWith('scout-board-sort:'))")
    finally:
        probe.close()
    plain = today(chrome, members)
    for name, js in SETUPS.items():
        js = "try{" + js % (key if name == "saved sort" else member) + "}catch(e){}"
        got = []
        for on in (False, True):
            members.first(on)
            s = Site(chrome, members, "set")
            try:
                s.c.add_init_script(js)
                s.pack, s.hold = pack_of(plain, members), on
                p = s.open(rows=False)
                if on:
                    p.wait_for_function("window.GraderBell", timeout=20000)
                    p.wait_for_timeout(700)
                    assert s.held and p.evaluate(EARLY) == 0, name
                    s.release()
                s.rows()
                s.live()
                got.append((s.quiet(), p.evaluate(LOOK)))
            finally:
                s.close()
        assert got[0] == got[1] and got[0][0] != plain["rows"], name


DREW = """window.__drew=0;new MutationObserver(l=>{for(const m of l)for(const n of m.addedNodes)if(n.nodeType===1&&(n.matches('#hub-rows>tr[data-record]')||n.querySelector('#hub-rows>tr[data-record]')))window.__drew++;})
 .observe(document,{childList:true,subtree:true});"""
MINE = {"hidden app": {"apps": {"hide": ["prizepicks"], "order": []}}, "own order": {"apps": {"hide": [], "order": ["underdog", "prizepicks"]}}, "account sort": {"sort": {"key": "player", "dir": "asc"}}}


@pytest.mark.parametrize("late", [False, True], ids=["settings on time", "settings two seconds late"])
def test_settings_kept_in_the_account_never_show_the_default_page_first(chrome, members, late):
    """Rule 8: with an app hidden, an own order or a sort kept in the account no early row is ever put on the page, however late the settings are."""
    plain = today(chrome, members)
    for name, prefs in MINE.items():
        got = []
        for on in (False, True):
            members.first(on)
            s = Site(chrome, members, "apps" + re.sub(r"\W", "", name))
            try:
                s.c.add_init_script(DREW)
                s.prefs, s.late = prefs, [] if on and late else None
                s.pack, s.hold = pack_of(plain, members), on
                p = s.open(rows=False)
                if on:
                    p.wait_for_function("window.GraderBell", timeout=20000)
                    p.wait_for_timeout(2000 if late else 1500)
                    if late:
                        assert s.late and p.evaluate("window.__drew") == 0, name
                        s.settings()
                        p.wait_for_timeout(700)
                    assert s.held and p.evaluate("window.__drew") == 0, name
                    s.release()
                s.rows()
                s.live()
                p.wait_for_timeout(500)
                got.append((s.quiet(), p.evaluate(LOOK)))
                assert not s.errs, s.errs
            finally:
                s.close()
        assert got[0] == got[1], name


def test_late_settings_do_not_hold_the_full_board(chrome, members):
    """P2: with the member's settings still away the full board is drawn when it lands; with none kept, the early page follows them."""
    old = today(chrome, members)
    for board_first in (True, False):
        s = Site(chrome, members, "late" + str(board_first))
        try:
            s.late, s.pack, s.hold = [], pack_of(old, members), not board_first
            p = s.open(rows=board_first)
            if board_first:
                assert s.late and s.live() == old["rows"]
                s.settings()
            else:
                p.wait_for_function("window.GraderBell", timeout=20000)
                p.wait_for_timeout(600)
                assert p.evaluate(EARLY) == 0
                s.settings()
                s.rows()
                assert s.held and s.quiet() == old["rows"]
                s.release()
            assert s.live() == old["rows"] and not s.errs, s.errs
            assert sum(c == ("GET", "state") for c in s.calls) <= 3, "no added read (two at an open, a third when the first is slow: as before)"
        finally:
            s.close()


PICKS = """()=>{const s=document.head.appendChild(document.createElement('style'));s.textContent='#hub-rows>tr[data-record]{content-visibility:visible!important}';      /* as ROWS */
 const out=[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(tr=>[tr.dataset.record,...['proj','scout'].map(c=>tr.querySelector('.h-c-'+c)).filter(Boolean).map(c=>     /* the phone card prints the projection in the scout cell */
  c.innerText.replace(/\\s+/g,' ').replace(/ ?Stake [\\d.]+U/,'').trim())]);s.remove();return out}"""


def test_a_failed_full_read_changes_no_grade(chrome, members):
    """Rule 10: the early rows stay as they are, an add says why it cannot, and the next good answer takes over."""
    old = today(chrome, members)
    def fresh(d):                                       # a price over five minutes old leaves a board whose refresh failed, as it always did
        for r in d["records"]:
            r["offer"]["seen_at"] = datetime.fromtimestamp(members.at - 20, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    s, p = early_page(chrome, members, "fail", old, change=fresh)
    try:
        want = p.evaluate(PICKS)
        s.fail = 503
        s.release()
        p.wait_for_timeout(1500)
        rows = p.evaluate(PICKS)
        # the stake line leaves while a refresh has failed, as on any board already read (v3 board.js); grade, chance and projection stay
        assert rows == want and len(rows) == 40
        n = len(writes(s))
        p.evaluate("()=>document.querySelector('#hub-rows [data-hub=add]').click()")
        p.wait_for_timeout(1200)
        assert len(writes(s)) == n
        s.fail = None
        p.evaluate(click("#u-hub .h-refresh"))
        assert s.live() == old["rows"] and not s.errs
    finally:
        s.close()


def test_the_other_sports_are_asked_once_when_idle(chrome, members):
    """P8: one request two seconds after the board has settled; none when its switch is off or on data saver."""
    old = today(chrome, members)
    for idle, saver, want in ((True, False, 1), (False, False, 0), (True, True, 0)):
        members.first(True, idle)
        s = Site(chrome, members, "idle")
        try:
            if saver:
                s.c.add_init_script("Object.defineProperty(navigator,'connection',{value:{saveData:true,effectiveType:'4g'}})")
            pack = pack_of(old, members)
            s.pack = lambda q: {"sport": "all", "first": {"v": 1, "until": members.at + 80}, "packs": {}} if q == "all" else pack
            p = s.open()
            s.live()
            p.wait_for_timeout(3500)
            assert s.asks.count("board-first?sport=all") == want, (idle, saver, s.asks)
            p.evaluate("document.dispatchEvent(new Event('pointerdown',{bubbles:true}))")
            p.wait_for_timeout(2600)
            assert s.asks.count("board-first?sport=all") == want, "not again within five minutes"
        finally:
            s.close()


def test_switched_off_is_the_page_before(chrome, members):
    """SCOUT_BOARD_FIRST=0: no early request, nothing kept, and nothing drawn before the full board."""
    today(chrome, members)
    members.first(False)
    s = Site(chrome, members, "off")
    try:
        s.hold = True
        p = s.open(rows=False)
        p.wait_for_function("window.GraderBell", timeout=20000)
        p.wait_for_timeout(700)
        assert not s.asks and p.evaluate(EARLY) == 0
        s.release()
        assert len(s.live()) == 40 and not s.errs and not s.console
    finally:
        s.close()


SPORTS = "nba nfl nhl cfb cbb soccer cs2 dota valorant lol tennis".split()


@pytest.mark.parametrize("locale", ["en-US", "lt-LT"])
def test_saved_boards_draw_the_same_first_page(engine, members, locale):
    """Rules 1, 2 and 8 on boards saved from the live site: every sport, then All, whose copy is all of theirs together."""
    if not (SAVED / "me.json").exists():
        pytest.skip("the saved boards are not on this machine")
    boards = {s: (SAVED / f"board_{s}.json").read_text(encoding="utf8") for s in SPORTS}
    me = json.loads((SAVED / "me.json").read_text(encoding="utf8"))
    seen = [datetime.fromisoformat(r["offer"]["seen_at"].replace("Z", "+00:00")).timestamp() for b in boards.values() for r in json.loads(b)["records"]]
    at, packs, kw = max(seen) + 8, {}, {"me": me, "locale": locale}
    members.at = at                                     # every answer carries the server's Date
    tally = lambda n, k: {"over": n - k, "under": k, "push": 0, "n": n}
    members.hits = {f"{r['offer']['platform']}|{r['offer']['offer_id']}": {"line": r["offer"]["line"], "l5": tally(5, 2), "l10": tally(10, 4), "l20": tally(20, 9), "h2h": None, "season": None}
                    for r in json.loads(boards["cs2"])["records"]}
    for sport in SPORTS + ["all"]:
        path = "/" if sport == "cs2" else "/#/board" if sport == "all" else f"/#/board?sport={sport}"
        have = json.loads(boards[sport])["records"] if sport != "all" else True
        if not have:                                    # a sport with no lines: an empty copy says so
            packs[sport] = {**json.loads(boards[sport]), "first": {"v": 1, "until": at + 80, "sort": "start", "players": 0, "all": True, "counts": {"players": 0, "lines": 0, "moved": 0, "starts": []}}}
            continue
        old = today(engine, members, tag="sv", path=path, sport="nba" if sport == "all" else sport, pages=1 if sport == "all" else 3, at=at, boards=boards, **kw)
        if sport != "all":
            packs[sport] = pack_of(old, members, sport, players=96, at=at)
        s = Site(engine, members, "sv", at=at, boards=boards, **kw)
        try:
            s.hold = True
            s.pack = {"sport": "all", "first": {"v": 1, "until": at + 80}, "packs": packs} if sport == "all" else packs[sport]
            p = s.open(path)
            assert s.quiet() == old["rows"], sport
            assert p.evaluate(LOOK) == old["look"], sport
            n = p.evaluate(TAG)
            box = p.evaluate(BOXES)
            s.release()
            assert s.live() == old["rows"], sport
            p.wait_for_timeout(1200)
            assert s.quiet() == old["rows"], sport
            assert p.evaluate(KEPT) == [f"k{i}" for i in range(n)], sport
            assert p.evaluate(BOXES) == box and p.evaluate(LOOK) == old["look"], sport
            assert not s.errs, (sport, s.errs)
        finally:
            s.close()
