"""live3-1225, the open card while its next reading is still to come (up to thirty seconds): everything on it is of one moment. live5-1227: that
is the moment before, for card and row alike, until the reading is here; then both say the new one (the branch said the new numbers at once and
took away what was worked out for the old ones: a LoL card stood without its factors for up to half a minute)."""
import copy
import json
import re
import time
import urllib.parse
import urllib.request

import pytest

import whop_auth
import workspace_api
from tests.test_live3_1225_browser import CARD, OPEN, READY, SOON, documents
from tests.test_live_lines_1223_browser import CLOCK, DESK, HELD, PHONE, SHOWN, Page, board, engine, play, quick, sided, timed  # noqa: F401
from tests.test_speed_pages_1217_browser import big  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401

WAITS = "()=>{Math.random=()=>.9}"                                # its own moment is 27 seconds away
SEE = r"""()=>{const d=document.getElementById('hub-detail'),c=d.cloneNode(true);c.querySelectorAll('.v3p-lines,.h-odds,.h-line-shop,.h-best-lines').forEach(x=>x.remove());      /* every book's own line and chance: a read of its own */
 const q=s=>(d.querySelector(s)?.textContent||'').replace(/\s+/g,' ').trim(),w=document.createTreeWalker(c,4),words=[];while(w.nextNode())words.push(w.currentNode.data);const t=words.join(' ').replace(/\s+/g,' '),all=r=>[...t.matchAll(r)].map(m=>m[1]),L3=d.classList.contains('v3p-l3');
 return {head:q(L3?'.v3p-sel3 h4':'.sc-pick__side b'),chance:(q('.h-dec-chance').match(/[\d.]+%/)||[''])[0],add:(q('#hub-decision [data-hub=detail-add]').match(/(?:Over|Under) [\d.]+/)||[''])[0],
  proj:[...all(/Projection ([\d.]+)/g),...all(/([\d.]+) +projected/g),...all(/projects +([\d.]+)/g),...all(/Projected ([\d.]+),/g),...all(/([\d.]+) Proj\b/g)],behind:(t.match(/Projection vs line ([\d.]+ vs [\d.]+)/)||['',''])[1],
  gap:[...all(/Gap to line \D?([\d.]+)/g),...all(/projected · +([\d.]+) +(?:above|below)/g)],tag:/Grader/.test(L3?q('.h-side-toggle [aria-pressed=true]'):q('.sc-pick__side')),text:t}}"""


def key(r):
    return f"{r['sport']}|{r['offer']['platform']}|{r['offer']['offer_id']}"


class Nba:
    """One NBA board put in by hand, and its cards' documents as the server makes them: the record and all that is worked out from it."""
    def __init__(self, env, monkeypatch):  # noqa: F811
        ask = urllib.request.Request(env.url + "/api/upgrade/board?sport=nba", headers={"Cookie": f"{whop_auth.COOKIE}=good-live"})
        self.doc, self.real, self.fail, self.lines = json.loads(urllib.request.urlopen(ask).read()), {}, False, []
        real = workspace_api.get_board

        def get(h, srv, q, member, scratch, name):
            if q.get("sport") == "nba":
                return h.send_shared(("ws_board", "nba"), 200, json.dumps(self.doc, separators=(",", ":")).encode(), keep=60)
            return real(h, srv, q, member, scratch, name)
        monkeypatch.setattr(workspace_api, "get_board", get)
        monkeypatch.setitem(workspace_api.GET, "board", get)
        monkeypatch.setattr("board_first.on", lambda: False)
        monkeypatch.setattr("workspace_ready.on", lambda: False)
        r = next(r for r in self.doc["records"] if r["scout"]["side"] and r["offer"]["platform"] == "prizepicks")
        r["scout"].update(grade="B+", units=1, hold=None)
        self.key, self.was = key(r), copy.deepcopy(r)

    def row(self, doc=None):
        return next(r for r in (doc or self.doc)["records"] if key(r) == self.key)

    def put(self, p=None, side=None, projection=None, line=None, **scout):
        doc = copy.deepcopy(self.doc)
        r = self.row(doc)
        s = r["scout"]
        s.update({k: v for k, v in (("side", side), ("projection", projection)) if v is not None}, **scout)
        if p is not None:
            s.update(p_side=p, p_over=p if s["side"] == "over" else round(1 - p, 4), p_under=p if s["side"] == "under" else round(1 - p, 4))
        if line is not None:
            r["offer"].update(line=line, revision=f"moved-{line}")
        self.doc = doc

    def serve(self, route):
        self.lines.append(route.request.url)
        if self.fail:
            return route.fulfill(status=503, content_type="application/json", body='{"error":"busy"}')
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(route.request.url).query))
        if q.get("id") != self.was["offer"]["offer_id"]:
            return route.continue_()
        if not self.real:
            self.real = route.fetch().json()
        d, r = copy.deepcopy(self.real), self.row()
        s = r["scout"]
        d["record"] = r
        S = d.setdefault("sports_card", {})
        S["forecast"] = {**(S.get("forecast") or {}), "mean": s["projection"], "median": round(s["projection"] - .4, 1), "interval": [2, 40]}
        S["detail"] = {"bins": [], "ladder": [{"line": r["offer"]["line"], "p_over": s["p_over"], "p_under": s["p_under"], "p_push": 0, "stored": True}]}
        if d.get("grade_inputs"):
            d["grade_inputs"].update(projection=s["projection"], line=r["offer"]["line"], side=s["side"], chance=s["p_side"])
        route.fulfill(status=200, content_type="application/json", body=json.dumps(d))

    def open(self, p, tab=None):
        p.route("**/api/upgrade/line?*", self.serve)
        p.evaluate("""document.querySelector('#hub-sports [data-id="nba"]').click()""")
        p.wait_for_selector('#hub-rows>tr[data-record^="nba|"]', state="attached")
        p.wait_for_timeout(1200)
        p.evaluate(OPEN, self.key)
        p.wait_for_function(READY, timeout=20000)
        p.wait_for_timeout(2500)
        if tab:
            p.evaluate("t=>document.querySelector(`#hub-detail [data-v3p-tab=\"${t}\"]`).click()", tab)
            p.wait_for_timeout(500)
        self.lines.clear()


@pytest.fixture(autouse=True)
def member(monkeypatch):
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")                  # the card members have; tests/conftest.py sets the first one


@pytest.fixture
def nba(env, quick, monkeypatch):  # noqa: F811
    return Nba(env, monkeypatch)


KNOWS = "([s,v])=>scoutLiveHooks.held(s)!==v"
ROW = "k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`)?.innerText.replace(/\\s+/g,' ')||''"


def says(p, chance):
    p.wait_for_function(f"()=>({CARD})()==='{chance}'", timeout=15000)
    p.wait_for_timeout(250)
    return p.evaluate(SEE)


def news(g, n, sport="nba", **kw):
    """the board changes and this page has it"""
    v = g.p.evaluate("s=>scoutLiveHooks.held(s)", sport)
    n.put(**kw)
    g.p.wait_for_function(KNOWS, arg=[sport, v], timeout=12000)
    g.p.wait_for_timeout(400)


def of_one_moment(p, key, now, r, other, behind=True):
    """What the card says is what this row says: every place that names the projection, the gap, the line, and nothing of the other's numbers. The
    row on the board says the same line and chance."""
    s, line, old = r["scout"], r["offer"]["line"], other
    short = {k: v for k, v in now.items() if k != "text"}
    assert now["proj"] and {float(x) for x in now["proj"]} == {s["projection"]}, short
    assert now["gap"] and all(abs(float(x) - abs(s["projection"] - line)) < .06 for x in now["gap"]), short
    assert now["head"].split()[1] == now["add"].split()[1] == f"{line:g}", short
    assert behind is None or now["behind"] == (f"{s['projection']:.1f} vs {line:g}" if behind else ""), short      # "Behind the grade" stands on the first tab
    for gone in (f"{old['scout']['projection']:.1f}", f"{old['scout']['p_side'] * 100:.1f}%", f"median {old['scout']['projection'] - .4:.1f}"):
        at = re.search(r"(?<![\d.])" + re.escape(gone) + r"(?!\d)", now["text"])
        assert not at, (gone, now["text"][max(0, at.start() - 80):at.end() + 40])
    row = p.evaluate(ROW, key)
    assert not row or f"{s['p_side'] * 100:.1f}%" in row and re.search(rf"(?<![\d.]){line:g}(?![\d.])", row), row


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
@pytest.mark.parametrize("layout", ["3", "1"])
@pytest.mark.parametrize("what", ["numbers", "graded", "side"])
def test_a_waiting_card_says_one_thing(engine, env, nba, monkeypatch, size, layout, what):  # noqa: F811
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", layout)
    n = nba
    flip = "under" if n.was["scout"]["side"] == "over" else "over"
    with Page(engine, env, size) as g:
        p = g.p
        n.open(p)
        old = p.evaluate(SEE)
        assert old["tag"] and {float(x) for x in old["proj"]} == {n.was["scout"]["projection"]}, old
        p.evaluate("x=>{Math.random=()=>x}", .3 if what == "numbers" else .95)                 # its own moment is six to nine seconds away
        news(g, n, p=.6271, projection=29.7, **{"numbers": {}, "graded": {"grade": "A-", "units": 2, "read_rev": "r-new"}, "side": {"side": flip, "read_rev": "r-side"}}[what])
        mid, now = copy.deepcopy(n.row()), p.evaluate(SEE)
        assert not n.lines                                       # it waits
        of_one_moment(p, n.key, now, n.was, mid)
        assert now["tag"], now
        n.put(p=.6413, projection=30.2)                          # news while it waits: one reading for both
        now = says(p, "35.9%" if what == "side" else "64.1%")
        p.wait_for_timeout(400)
        of_one_moment(p, n.key, p.evaluate(SEE), n.row(), n.was)
        assert p.evaluate(SEE)["tag"] == (what != "side"), now   # the member's side is no longer Grader's
        assert len(n.lines) == 1 and not g.errs, n.lines


MEDIAN = "m=>document.getElementById('hub-detail').textContent.includes('median '+m)"


@pytest.mark.parametrize("what", ["graded", "line"])
def test_a_reading_that_fails_leaves_one_thing_said_and_is_asked_again(engine, env, nba, what):  # noqa: F811
    """On the tab that prints what the forecast says at every line: its median and its chances belong to one forecast. The card asks again for as
    long as it may wait and stays whole on what it said, our numbers or another line."""
    n = nba
    med = lambda: f"{n.row()['scout']['projection'] - .4:.1f}"  # noqa: E731
    with Page(engine, env, PHONE) as g:
        p = g.p
        n.open(p, "game")
        first = med()
        assert p.evaluate(MEDIAN, first)
        p.evaluate("()=>{Math.random=()=>.02}")
        n.fail = True
        news(g, n, p=.6271, projection=29.7, grade="A-", units=2, read_rev="r-new", **({"line": n.was["offer"]["line"] + 1} if what == "line" else {}))
        p.wait_for_timeout(2500 if what != "line" else 14000)
        assert n.lines                                           # asked, and refused
        now = p.evaluate(SEE)
        assert p.evaluate(MEDIAN, first)
        of_one_moment(p, n.key, now, n.was, n.row(), behind=False)
        assert "unavailable for this line" not in now["text"], now
        n.fail = False
        n.lines.clear()
        n.put(units=1.5)                                         # the next news brings it
        p.wait_for_function(MEDIAN, arg=med(), timeout=22000)
        of_one_moment(p, n.key, p.evaluate(SEE), n.row(), n.was, behind=False)
        assert n.lines and not g.errs


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
def test_a_moved_line_comes_with_its_document_within_seconds(engine, env, nba, size):  # noqa: F811
    n = nba
    with Page(engine, env, size) as g:
        p = g.p
        n.open(p)
        p.evaluate(WAITS)
        research, t = len(g.asked("player-research")), time.time()
        news(g, n, p=.6271, projection=29.7, line=n.was["offer"]["line"] + 1, read_rev="r-new")
        of_one_moment(p, n.key, p.evaluate(SEE), n.was, n.row())
        now = says(p, "62.7%")
        assert time.time() - t < 12 and len(n.lines) == 1
        of_one_moment(p, n.key, now, n.row(), n.was)
        end = time.time() + 9
        while len(g.asked("player-research")) == research and time.time() < end:
            p.wait_for_timeout(100)
        assert len(g.asked("player-research")) > research
        p.wait_for_timeout(700)
        of_one_moment(p, n.key, p.evaluate(SEE), n.row(), n.was)
        assert not g.errs


@pytest.mark.parametrize("what", ["hold", "side", "stake", "began"])
def test_what_a_member_must_know_is_not_held_back(engine, env, nba, what):  # noqa: F811
    """the card's own moment is 27 seconds away: a hold, a side the app took down, a stake that is gone or a match that begins is said at once"""
    n = nba
    side = n.was["scout"]["side"]
    with Page(engine, env, PHONE) as g:
        p = g.p
        n.open(p)
        p.evaluate(WAITS)
        doc = copy.deepcopy(n.doc)
        r = n.row(doc)
        s = r["scout"]
        s.update(p_side=.6271, projection=29.7, **{"p_" + side: .6271})
        if what == "hold":
            s.update(hold={"label": "Held", "reason": "A lineup question is open.", "short": "lineup"}, units=0, grade=None, no_stake="Held")
        elif what == "stake":
            s.update(units=0, no_stake="This side is not worth a stake.")
        elif what == "side":
            r["offer"][side] = {**r["offer"][side], "offered": False}
        else:
            r["event"].update(status="live", start_utc="2026-01-01T00:00:00Z", lock_utc="2026-01-01T00:00:00Z")
        v = p.evaluate("()=>scoutLiveHooks.held('nba')")
        n.doc = doc
        p.wait_for_function(KNOWS, arg=["nba", v], timeout=12000)
        p.wait_for_timeout(500)
        if what == "began":
            assert not p.evaluate("()=>!!document.querySelector('#hub-decision [data-hub=detail-add]:not([disabled])')?.offsetParent")
        else:
            now = p.evaluate(SEE)
            assert what != "hold" or "62.7%" in now["text"] or "Held" in now["text"] or "lineup" in now["text"], now["text"][:900]
            assert what != "stake" or not re.search(r"Stake 1U", now["text"]), now["text"][:900]
            assert what != "side" or not now["add"], now["add"]
        assert not g.errs


@pytest.mark.parametrize("what", ["ends", "taken down"])
def test_an_old_price_goes_in_time_also_while_its_card_waits(engine, env, nba, what):  # noqa: F811
    """the open card's line moved and the server cannot give its next document: card and row keep the line they said, but not past that price's own
    end, and not when the prop is taken down"""
    n = nba
    old, new = n.was["offer"]["line"], n.was["offer"]["line"] + 2
    stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))      # noqa: E731
    end = time.time() + (30 if what == "ends" else 900)
    n.row()["offer"]["expires_at"] = stamp(end)
    row = f"()=>({ROW})({json.dumps(n.key)})"
    with Page(engine, env, DESK) as g:
        p = g.p
        n.open(p)
        p.evaluate("()=>{Math.random=()=>.1}")
        assert f"{old:g}" in p.evaluate(SEE)["head"] and f"{old:g}" in p.evaluate(row)
        v = p.evaluate("()=>scoutLiveHooks.held('nba')")
        n.fail = True
        n.put(line=new, p=.6271, projection=29.7)
        n.row()["offer"]["expires_at"] = stamp(end + 3600)
        p.wait_for_function(KNOWS, arg=["nba", v], timeout=12000)
        p.wait_for_timeout(3000)
        assert time.time() < int(end) - 1, "too slow a machine for this test"
        assert n.lines and f"{old:g}" in p.evaluate(SEE)["head"] and f"{old:g}" in p.evaluate(row) and "62.7%" not in p.evaluate(row)
        if what == "ends":
            p.wait_for_function(f"v=>({row})().includes(v)&&(document.querySelector('#hub-detail .v3p-sel3 h4')?.textContent||'').includes(v)", arg=f"{new:g}", timeout=32000)
            assert int(end) - 1 <= time.time() < int(end) + 3, time.time() - end
        else:
            doc = copy.deepcopy(n.doc)
            doc["records"].remove(n.row(doc))
            n.doc = doc
            p.wait_for_function(f"()=>!({row})()", timeout=12000)
            p.wait_for_function("v=>!(document.querySelector('#hub-detail .v3p-sel3 h4')?.textContent||'').includes(v)", arg=f"{old:g}", timeout=3000)
        assert not g.errs


def test_a_new_number_asks_nothing_until_the_cards_own_moment(engine, env, nba):  # noqa: F811
    """A card that is open for more than two minutes: its deeper research is old enough to be read again whenever the card has a new document."""
    n = nba
    with Page(engine, env, DESK, init="{const real=Date.now;window.__later=0;Date.now=()=>real()+window.__later}") as g:
        p = g.p
        n.open(p)
        p.evaluate(WAITS)
        p.evaluate("()=>{__later=130000}")
        p.wait_for_timeout(1500)
        seen = len(g.reads)
        news(g, n, p=.6271, projection=29.7, read_rev="r-new")
        p.wait_for_timeout(1500)
        own = [u for _, u in g.reads[seen:] if u.startswith(("player-research", "line?"))]
        assert not own and not g.errs, own


def test_what_the_member_set_on_the_card_stays_when_a_number_moves(engine, env, nba):  # noqa: F811
    """While the card waits, and when its new reading is there. The past games are the same ones, so their research is not read a second time,
    however long the card is open: a regrade of every open card is one read a card."""
    n = nba
    with Page(engine, env, DESK, init="{const real=Date.now;window.__later=0;Date.now=()=>real()+window.__later}") as g:
        p = g.p
        n.open(p)
        test = "#hub-detail [data-split-line]"
        p.wait_for_selector(test, state="attached", timeout=9000)
        p.evaluate("()=>{Math.random=()=>.2;__later=130000}")                          # its moment comes in six seconds
        p.evaluate("()=>document.querySelector('#hub-detail [data-split-action=raise]').click()")
        p.wait_for_timeout(400)
        mine = p.evaluate(f"()=>document.querySelector('{test}').value")
        assert float(mine) != n.was["offer"]["line"]
        seen = len(g.reads)
        news(g, n, p=.6271, projection=29.7)
        assert p.evaluate(f"()=>document.querySelector('{test}').value") == mine and not n.lines
        says(p, "62.7%")
        p.wait_for_timeout(1500)
        of_one_moment(p, n.key, p.evaluate(SEE), n.row(), n.was, behind=None)
        assert n.lines and p.evaluate(f"()=>document.querySelector('{test}').value") == mine
        assert not [u for _, u in g.reads[seen:] if u.startswith("player-research")]
        # half an hour later it is old: read once more, at a moment of its own, and what the member set stays also then
        p.evaluate("()=>{Math.random=()=>.01;__later=1800000}")
        n.put(p=.6413, projection=30.2)
        says(p, "64.1%")
        end = time.time() + 12
        again = lambda: [u for _, u in g.reads[seen:] if u.startswith("player-research")]  # noqa: E731
        while not again() and time.time() < end:
            p.wait_for_timeout(100)
        p.wait_for_timeout(1000)
        assert len(again()) == 1 and p.evaluate(f"()=>document.querySelector('{test}').value") == mine and not g.errs, again()


def test_cs2_says_one_thing_too(engine, board):  # noqa: F811
    with Page(engine, board, PHONE) as g:
        p = g.p
        a = sided(g)[1]
        documents(p, a)
        p.evaluate(OPEN, a)
        p.wait_for_function(READY, timeout=20000)
        p.wait_for_timeout(1500)
        was, v = p.evaluate(SEE), p.evaluate(HELD)
        p.evaluate("()=>{Math.random=()=>.15}")

        def go(recs):
            r = next(r for r in recs if key(r) == a)
            s = r["scout"]
            s.update(p_side=.6271, projection=round(s["projection"] + 3, 1), read_rev="r-new", **{"p_" + s["side"]: .6271})
        board.put(go)
        say = lambda x, k: {float(v) for v in x[k]}  # noqa: E731
        p.wait_for_function("v=>scoutLiveHooks.held('cs2')!==v", arg=v, timeout=9000)
        p.wait_for_timeout(500)
        wait = p.evaluate(SEE)
        assert wait["chance"] == was["chance"] and say(wait, "proj") == say(was, "proj") and say(wait, "gap") == say(was, "gap")
        now = says(p, "62.7%")
        assert len(say(was, "proj")) == 1 and say(now, "proj") == {round(say(was, "proj").pop() + 3, 1)}, (was["proj"], now["proj"])
        assert say(now, "gap") and not say(now, "gap") & say(was, "gap") and not g.errs, (was["gap"], now["gap"])


def test_many_moved_lines_are_read_over_a_longer_time(engine, board):  # noqa: F811
    """One moved line: its card reads within two seconds. Eighty in one step: their cards within eight (and never more than a minute)."""
    with Page(engine, board, PHONE) as g:
        p = g.p
        a = sided(g)[1]
        documents(p, a)
        p.evaluate(OPEN, a)
        p.wait_for_function(READY, timeout=20000)
        p.wait_for_timeout(1500)
        for many, least, most in ((False, 1000, 3200), (True, 5500, 9500)):
            p.evaluate("()=>{Math.random=()=>.9;__read.length=0;window.__from=performance.now()}")

            def news(recs):
                for r in recs[:80] if many else []:
                    r["offer"].update(line=r["offer"]["line"] + 1, revision=r["offer"]["revision"] + "+")
                r = next(r for r in recs if key(r) == a)
                r["offer"].update(line=r["offer"]["line"] + 1, revision=r["offer"]["revision"] + "*")
            v = p.evaluate(HELD)
            board.put(news)
            p.wait_for_function("v=>scoutLiveHooks.held('cs2')!==v", arg=v, timeout=9000)
            at = p.evaluate("()=>performance.now()")
            p.wait_for_timeout(least - 300)
            assert not p.evaluate("()=>__read.filter(x=>x[0]==='line').length"), many
            p.wait_for_function("()=>__read.some(x=>x[0]==='line')", timeout=most)
            assert p.evaluate("()=>__read.find(x=>x[0]==='line')[1]") - at < most
            p.wait_for_timeout(1500)
        assert not g.errs


def test_a_moved_cs2_line_gets_its_past_results_without_waiting_for_the_timed_read(engine, board):  # noqa: F811
    with Page(engine, board, DESK, init=CLOCK) as g:
        p = g.p
        a = sided(g)[0]
        hits = {}

        def answer(route):
            recs = json.loads(workspace_api.snapshot(__import__("server"))["body"])["records"]
            t = {"n": 10, "over": 6, "under": 4, "push": 0}
            hits["n"] = hits.get("n", 0) + 1
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"complete": True, "rows": {
                f"{r['offer']['platform']}|{r['offer']['offer_id']}": {"line": r["offer"]["line"], "revision": r["offer"]["revision"], "event": r["event"]["id"],
                    "player": r["player"]["key"], "stat": r["market"]["stat"], "period": r["market"]["period"], "l5": {**t, "n": 5, "over": 3, "under": 2}, "l10": t, "l20": {**t, "n": 20, "over": 12, "under": 8}} for r in recs}}))
        p.route("**/api/upgrade/hits", answer)
        p.evaluate("()=>{const r=Date.now;Date.now=()=>r()+61000;Math.random=()=>.1}")
        timed(g)
        p.wait_for_function("k=>/60%|\\b6 ?\\/ ?10\\b/.test(document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).textContent)", arg=a, timeout=9000)
        p.evaluate("()=>{const r=Date.now;Date.now=()=>r()+31000}")
        had, line = hits["n"], dict(p.evaluate(SHOWN))[a]
        board.put(lambda recs: [r["offer"].update(line=r["offer"]["line"] + 1, revision=r["offer"]["revision"] + "+") for r in recs if key(r) == a])
        g.shows(a, f"{float(line) + 1:g}")
        p.wait_for_function("k=>/60%|\\b6 ?\\/ ?10\\b/.test(document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).textContent)", arg=a, timeout=9000)
        assert hits["n"] == had + 1 and not g.errs


def test_a_search_that_finds_nothing_counts_what_it_hides_now(engine, board):  # noqa: F811
    with Page(engine, board, DESK) as g:
        p = g.p
        p.locator("#hub-q").fill("zzqx")
        told = "()=>+((document.getElementById('hub-empty').textContent.match(/([\\d,]+) lines hidden/)||['','0'])[1].replace(',',''))"
        p.wait_for_function(f"()=>({told})()>0", timeout=9000)
        p.wait_for_timeout(500)
        was, v = p.evaluate(told), p.evaluate(HELD)

        def news(recs):
            r = copy.deepcopy(recs[0])
            r["offer"].update(offer_id="one-more", revision="one-more")
            recs.append(r)
        board.put(news)
        p.wait_for_function("v=>scoutLiveHooks.held('cs2')!==v", arg=v, timeout=9000)
        p.wait_for_function(f"n=>({told})()===n", arg=was + 1, timeout=4000)
        assert not g.errs
