"""live3-1225, the open card while its next reading is still to come (up to thirty seconds): everything on it is of one moment. The chance, the
projection, the gap, the side, the letter and the line are the row's own, and what was worked out for the old numbers is not said."""
import copy
import json
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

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


def says(p, chance):
    p.wait_for_function(f"()=>({CARD})()==='{chance}'", timeout=15000)
    p.wait_for_timeout(250)
    return p.evaluate(SEE)


def of_one_moment(n, now, behind=True):
    """What the card says is what the row says: every place that names the projection, the gap, the line, and nothing of the numbers before."""
    r, old = n.row(), n.was
    s, line = r["scout"], r["offer"]["line"]
    short = {k: v for k, v in now.items() if k != "text"}
    assert now["proj"] and {float(x) for x in now["proj"]} == {s["projection"]}, short
    assert now["gap"] and all(abs(float(x) - abs(s["projection"] - line)) < .06 for x in now["gap"]), short
    assert now["head"].split()[1] == now["add"].split()[1] == f"{line:g}", short
    assert behind is None or now["behind"] == (f"{s['projection']:.1f} vs {line:g}" if behind else ""), short      # "Behind the grade" stands on the first tab
    for gone in (f"{old['scout']['projection']:.1f}", f"{old['scout']['p_side'] * 100:.1f}%", f"median {old['scout']['projection'] - .4:.1f}"):
        at = re.search(r"(?<![\d.])" + re.escape(gone), now["text"])
        assert not at, (gone, now["text"][max(0, at.start() - 80):at.end() + 40])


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
        p.evaluate(WAITS)
        n.put(p=.6271, projection=29.7, **{"numbers": {}, "graded": {"grade": "A-", "units": 2, "read_rev": "r-new"}, "side": {"side": flip, "read_rev": "r-side"}}[what])
        now = says(p, "37.3%" if what == "side" else "62.7%")
        assert not n.lines                                       # it waits
        of_one_moment(n, now)
        assert now["tag"] == (what != "side"), now               # the member's side is no longer Grader's
        n.put(p=.6413, projection=30.2)                          # news while it waits is said the same way
        of_one_moment(n, says(p, "35.9%" if what == "side" else "64.1%"))
        assert not n.lines and not g.errs


MEDIAN = "m=>document.getElementById('hub-detail').textContent.includes('median '+m)"


@pytest.mark.parametrize("what", ["graded", "line"])
def test_a_reading_that_fails_leaves_one_thing_said_and_is_asked_again(engine, env, nba, what):  # noqa: F811
    """On the tab that prints what the forecast says at every line: its median and its chances belong to one forecast."""
    n = nba
    med = lambda: f"{n.row()['scout']['projection'] - .4:.1f}"  # noqa: E731
    with Page(engine, env, PHONE) as g:
        p = g.p
        n.open(p, "game")
        assert p.evaluate(MEDIAN, med())
        p.evaluate("()=>{Math.random=()=>.02}")
        n.fail = True
        n.put(p=.6271, projection=29.7, grade="A-", units=2, read_rev="r-new", **({"line": n.was["offer"]["line"] + 1} if what == "line" else {}))
        of_one_moment(n, says(p, "62.7%"), behind=False)
        p.wait_for_timeout(2500)
        assert n.lines                                           # asked, and refused
        now = p.evaluate(SEE)
        of_one_moment(n, now, behind=False)
        assert now["chance"] == "62.7%" and "unavailable for this line" not in now["text"], now
        n.fail = False
        n.lines.clear()
        n.put(units=1.5)                                         # the next news brings it
        p.wait_for_function(MEDIAN, arg=med(), timeout=9000)
        assert n.lines and not g.errs


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
def test_a_moved_line_is_the_cards_line_at_once(engine, env, nba, size):  # noqa: F811
    n = nba
    with Page(engine, env, size) as g:
        p = g.p
        n.open(p)
        p.evaluate(WAITS)
        research = len(g.asked("player-research"))
        n.put(p=.6271, projection=29.7, line=n.was["offer"]["line"] + 1, read_rev="r-new")
        now = says(p, "62.7%")
        assert not n.lines and len(g.asked("player-research")) == research          # neither its document nor its research yet
        of_one_moment(n, now)
        end = time.time() + 9
        while len(g.asked("player-research")) == research and time.time() < end:
            p.wait_for_timeout(100)
        p.wait_for_timeout(700)
        assert n.lines and len(g.asked("player-research")) > research
        of_one_moment(n, p.evaluate(SEE))
        assert not g.errs


def test_a_new_number_asks_nothing_until_the_cards_own_moment(engine, env, nba):  # noqa: F811
    """A card that is open for more than two minutes: its deeper research is old enough to be read again whenever the card has a new document."""
    n = nba
    with Page(engine, env, DESK, init="{const real=Date.now;window.__later=0;Date.now=()=>real()+window.__later}") as g:
        p = g.p
        n.open(p)
        p.evaluate(WAITS)
        p.evaluate("()=>{__later=130000}")
        seen = len(g.reads)
        n.put(p=.6271, projection=29.7, read_rev="r-new")
        says(p, "62.7%")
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
        n.put(p=.6271, projection=29.7)
        says(p, "62.7%")
        assert p.evaluate(f"()=>document.querySelector('{test}').value") == mine and not n.lines
        end = time.time() + 9
        while not n.lines and time.time() < end:
            p.wait_for_timeout(100)
        p.wait_for_timeout(1500)
        of_one_moment(n, p.evaluate(SEE), behind=None)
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
        was = p.evaluate(SEE)
        p.evaluate(WAITS)

        def news(recs):
            r = next(r for r in recs if key(r) == a)
            s = r["scout"]
            s.update(p_side=.6271, projection=round(s["projection"] + 3, 1), read_rev="r-new", **{"p_" + s["side"]: .6271})
        board.put(news)
        now = says(p, "62.7%")
        say = lambda x, k: {float(v) for v in x[k]}  # noqa: E731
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
                f"{r['offer']['platform']}|{r['offer']['offer_id']}": {"line": r["offer"]["line"], "l5": {**t, "n": 5, "over": 3, "under": 2}, "l10": t, "l20": {**t, "n": 20, "over": 12, "under": 8}} for r in recs}}))
        p.route("**/api/upgrade/hits", answer)
        p.evaluate("()=>{const r=Date.now;Date.now=()=>r()+61000;Math.random=()=>.1}")
        timed(g)
        p.wait_for_function("k=>/60%/.test(document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).textContent)", arg=a, timeout=9000)
        p.evaluate("()=>{const r=Date.now;Date.now=()=>r()+31000}")
        had, line = hits["n"], dict(p.evaluate(SHOWN))[a]
        board.put(lambda recs: [r["offer"].update(line=r["offer"]["line"] + 1, revision=r["offer"]["revision"] + "+") for r in recs if key(r) == a])
        g.shows(a, f"{float(line) + 1:g}")
        p.wait_for_function("k=>/60%/.test(document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).textContent)", arg=a, timeout=9000)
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


def test_what_stays_of_a_document_under_a_newer_row():
    """onRow by itself, for the parts no board here has: a Dota estimate, and a row that has no projection any more."""
    if not shutil.which("node"):
        pytest.skip("no node")
    web = Path(__file__).resolve().parent.parent / "web"
    src, up = (web / "upgrade-hub.js").read_text(encoding="utf-8"), (web / "upgrade.js").read_text(encoding="utf-8")
    at = src.index("  function pastOnly(d,r){")
    js = "const num=x=>typeof x==='number'&&Number.isFinite(x),LINES_ON=()=>true,key=r=>'k',C={};{" + up[up.index("  const FORECAST = ["):up.index("  const sameShown = sameNumbers;")] + "Object.assign(C,{sameForecast,sameNumbers});}" \
        + src[at:src.index("  function keepPast(r,want){")] + """
    const row=(scout,more={})=>({offer:{revision:'a',line:5.5},scout:{side:'over',p_side:.6,p_over:.6,p_under:.4,projection:6,...scout},...more});
    const est=p=>({label:'Model estimate',chances:{over:p},projection:9*p}), d={record:row({},{dota_estimate:est(.6)}),research:{games:[1]},forecast:{sample:9,made_at:'t',grade:'B'},grade_inputs:{sport:'dota',matchup:'m',letter:'B',chance:.6},
      sports_card:{forecast:{mean:6,median:5.9,contributions:[1]},detail:{ladder:[1]},rest:1},dota:{estimate:{...est(.6),median:5,p_push:.1,reasons:[1],lane:{lane:'mid'},explanation:'x'}}};
    const a=onRow(d,row({p_side:.7,projection:7},{dota_estimate:est(.7)}),true), none=onRow(d,row({p_side:.7,projection:null}),true), only=onRow(d,row({grade:'A',units:1},{dota_estimate:est(.6)}),true);
    const two=onRow(a,row({p_side:.71,projection:7.1},{dota_estimate:est(.71)}),true), line={...row({p_side:.7},{dota_estimate:est(.7)}),offer:{revision:'b',line:6.5}}, m=onRow(d,line,true);
    console.log(JSON.stringify({a,none,only:[only.same===d,only.sports_card===d.sports_card,only.dota===d.dota,only.forecast,only.grade_inputs],two:[two.same===d,two.sports_card.forecast.mean],m,
      after:[onRow(m,{...line,scout:{...line.scout,p_side:.8}},true).waits===true,!!onRow(m,line).waits,'same' in onRow(m,line)]}))"""
    got = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    a, m = got["a"], got["m"]
    assert a["dota"]["estimate"] == {"label": "Model estimate", "explanation": "x", "lane": {"lane": "mid"}, "chances": {"over": .7}, "projection": 9 * .7}
    # live5-1225: everything the earlier forecast worked out goes, its sample and inputs too
    assert a["sports_card"] == {"rest": 1, "forecast": {"mean": 7}} and "forecast" not in a and a["grade_inputs"] == {"sport": "dota", "matchup": "m"} and a["research"] == {"games": [1]} and "waits" not in a
    assert "dota" not in got["none"] and got["none"]["sports_card"] == {"rest": 1}
    # a letter or a stake alone takes only what is about the letter
    assert got["only"] == [True, True, True, {"sample": 9, "made_at": "t"}, {"sport": "dota", "matchup": "m", "chance": .6}] and got["two"] == [True, 7.1]
    assert m["waits"] and "same" not in m and "dota" not in m and "forecast" not in m and m["sports_card"] == {"rest": 1, "forecast": {"mean": 6}} and m["record"]["offer"]["line"] == 6.5
    assert got["after"] == [True, False, False]
