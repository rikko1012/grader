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

ROWS = """()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(tr=>[tr.dataset.record,
  [...tr.cells].map(c=>c.innerText.replace(/\\s+/g,' ').trim()).join(' | ')])"""
LOOK = """()=>{const t=s=>(document.querySelector(s)||{}).innerText||'',q=s=>{const e=document.querySelector(s);return e?e.getBoundingClientRect().height:0};
 return {count:t('#hub-count').replace(/\\s+/g,' '),pages:t('#hub-pagination').replace(/\\s+/g,' '),chips:t('#hub-chips'),health:t('#hub-health'),head:t('#hub-table thead'),
  note:t('#hub-sort-note'),sort:(document.querySelector('#hub-sort')||{}).value,league:document.querySelector('#hub-league').closest('label').hidden,
  quick:[...document.querySelectorAll('#hub-quick9 button')].map(b=>b.innerText.replace(/\\s+/g,' ').trim())}}"""
TAG = "()=>{const r=[...document.querySelectorAll('#hub-rows>tr[data-record]')];r.forEach((tr,i)=>{tr.__kept='k'+i;});window.__box=[scrollY,...r.map(x=>x.getBoundingClientRect().height)];return r.length}"
KEPT = "()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(tr=>tr.__kept||'')"
BOXES = "()=>[scrollY,...[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(x=>x.getBoundingClientRect().height)]"
STORES = "()=>[Object.keys(localStorage).sort(),Object.keys(sessionStorage).sort()]"
CLOSED = "SUBTLE"


@pytest.fixture(scope="module", params=["chromium", "webkit"])
def engine(request):
    with sync_api.sync_playwright() as pw:
        try:
            b = getattr(pw, request.param).launch()
        except sync_api.Error as e:
            pytest.skip(f"{request.param} missing: {e}")
        b.engine = request.param
        yield b
        b.close()


@pytest.fixture(scope="module")
def chrome():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except sync_api.Error as e:
            pytest.skip(f"chromium missing: {e}")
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
    if b"board-first" in _HEAD:
        pytest.skip("the server side is in: run its own end-to-end tests")
    big.first = lambda on=True, idle=False: (monkeypatch.setattr(server, "FAST_HEAD", head("true" if on else "false", "true" if idle else "false")), server._UPGRADE_MEMO.clear())
    big.first()
    big.reset()
    return big


class Site:
    """One browser context whose API answers can be held, failed or replaced."""

    def __init__(self, browser, env, tag, at=None, boards=None, me=None, **ctx):  # noqa: F811
        self.env, self.at, self.boards, self.me = env, at or env.at, boards, me
        self.c = browser.new_context(viewport=ctx.pop("viewport", PHONE), **ctx)
        self.c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-bf{tag}", "url": env.url}])
        self.c.route("https://**/*", lambda r: r.abort())
        self.c.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}")
        self.pack, self.held, self.hold, self.asks, self.calls, self.fail = None, [], False, [], [], None
        self.c.route("**/api/upgrade/**", self.answer)
        self.p = self.c.new_page()
        self.errs, self.console = [], []
        self.p.on("pageerror", lambda e: self.errs.append(str(e)))
        self.p.on("console", lambda m: self.console.append(m.text) if m.type == "error" else None)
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
        if self.me is not None:
            if path == "me":
                return self.send(r, self.me)
            if path in ("state", "bell", "mine", "hits", "alert-delivery") or path.startswith(("market-edge", "sport-lines", "book-lines", "research-games", "team-odds")):
                return self.send(r, {"error": "not saved"}, 503) if path != "state" else r.continue_()
        r.continue_()

    def board(self, r, path):
        if self.fail:
            return self.send(r, {"error": "no"}, self.fail)
        if self.boards is None:
            return r.continue_()
        sport = path.split("sport=")[1].split("&")[0] if "sport=" in path else "cs2"
        return self.send(r, self.boards[sport]) if sport in self.boards else self.send(r, {"sport": sport, "records": [], "feeds": {}, "platforms": {}})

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
        out = {"rows": s.quiet(), "look": p.evaluate(LOOK), "stores": p.evaluate(STORES)}
        books = {b: n for b, n in p.evaluate("()=>[...document.querySelectorAll('#hub-platform [data-id]')].map(b=>[b.dataset.id,(b.innerText.match(/([\\d,]+)\\s*$/)||[])[1]])") if n}
        out["books"] = {k: int(v.replace(",", "")) for k, v in books.items() if k != "all"}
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
        out["board"] = json.loads(s.boards[sport]) if s.boards else p.evaluate("()=>fetch('/api/upgrade/board').then(r=>r.json())")
        assert not s.errs, s.errs
        return out
    finally:
        s.close()
        env.first(True)


def number(label, quick):
    for t in quick:
        m = re.match(re.escape(label) + r"\s*([\d,]+)$", t)
        if m:
            return int(m[1].replace(",", ""))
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
    m = re.search(r"([\d,]+) players? · ([\d,]+) lines?", old["look"]["count"])
    total, lines = (int(x.replace(",", "")) for x in m.groups())
    counts = {"players": total, "lines": lines, "books": old["books"]}
    quick = old["look"]["quick"]
    for key, label in (("grade_a", "A grades"), ("moved", "Line moved")):
        if number(label, quick) is not None:
            counts[key] = number(label, quick)
    gone = lambda r: datetime.fromisoformat((r["event"].get("lock_utc") or r["event"]["start_utc"]).replace("Z", "+00:00")).timestamp() <= at
    starts = {}
    for r in doc["records"]:
        if not gone(r):
            starts[r["event"]["start_utc"]] = starts.get(r["event"]["start_utc"], 0) + 1
    counts["starts"] = sorted(starts.items())
    leagues = {(sport, r["event"].get("competition")) for r in doc["records"] if sport in ("soccer", "tennis") and not gone(r)} - {(sport, None), (sport, "")}
    if leagues:
        counts["leagues"] = len(leagues)
    return {**{k: v for k, v in doc.items() if k not in ("records", "exchange_rows", "novig_rows", "comparison_rows")}, "sport": sport, "records": [r for r in recs if not gone(r)],
            "first": {"v": 1, "until": until or at + 80, "sort": "start" if old["look"]["sort"] == "start" else "edge", "players": len(want), "all": total <= len(want),
                      "more": {who(by[k]): old["more"][k] for k in lead if old["more"][k]}, "counts": counts}}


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
        assert p.evaluate(STORES) == old["stores"]
        assert not s.errs and not s.console, (s.errs, s.console)
        assert s.asks == ["board-first?sport=cs2"]
    finally:
        s.close()
