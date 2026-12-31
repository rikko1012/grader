"""speed-1217: the board drawn with less work (SCOUT_FAST_PAGES, default on) is the same board. One page load per switch value on the
same lines and the same clock; after every step (each sort, side, grade, search, book, page, expanded player, refresh, a minute
passing, changed lines) the rows, counts, tabs, chips, filters and notes must be equal, markup for markup. And the point of the price
ages: a refresh answered 304 (nothing changed on the server) still ages every price, and a changed price replaces the old one."""
import copy
import json
import time
from pathlib import Path

import pytest

import server
import whop_auth
import workspace_api
from tests.test_upgrade_browser import browser, env  # noqa: F401

N = 260
SNAP = """()=>{const g=s=>document.querySelector(s)?.outerHTML||'', v=s=>document.querySelector(s)?.value??'';
 // Hidden can be set before or after the skeleton marker. Compare the
 // complete element and every value, independent of attribute order.
 const empty=()=>{const n=document.querySelector('#hub-empty');if(!n)return '';
   return JSON.stringify([n.tagName,n.getAttributeNames().sort().map(k=>[k,n.getAttribute(k)]),n.innerHTML]);};
 return {rows:g('#hub-rows'),count:document.querySelector('#hub-count').textContent,tabs:g('#hub-sports'),chips:g('#hub-chips'),quick:g('#hub-quick9'),
  pages:g('#hub-pagination'),head:g('#hub-table thead'),books:g('#hub-platform'),stat:g('#hub-stat'),views:g('#hub-views'),
  note:g('#hub-sort-note'),health:g('#hub-health'),empty:empty(),values:['side','stat','minGrade','sort','views','q'].map(k=>v('#hub-'+k)).join('|')}}"""


def pick(i, v):
    ev = "input" if i == "hub-q" else "change"
    return f"(()=>{{const q=document.getElementById('{i}');q.value={json.dumps(v)};q.dispatchEvent(new Event('{ev}',{{bubbles:true}}))}})()"


def click(s):
    return f"document.querySelector({json.dumps(s)})?.click()"


SORTS = ("chance", "line", "player", "start", "l5", "l10", "l20", "h2h", "season", "medge", "hit", "edge")
STEPS = ([("load", "0")] + [(f"sort {k}", pick("hub-sort", k)) for k in SORTS] + [(f"sort {k} again", pick("hub-sort", k) + ";" + click("#hub-sort-dir")) for k in SORTS]
         + [("search", pick("hub-q", "player 1")), ("search accents and case", pick("hub-q", "  PLÁYER   2 ")), ("no match", pick("hub-q", "zzzz")), ("search off", pick("hub-q", "")),
            ("over", pick("hub-side", "over")), ("under", pick("hub-side", "under")), ("any side", pick("hub-side", "all")),
            ("grade B", pick("hub-minGrade", "B")), ("any grade", pick("hub-minGrade", "all")),
            ("underdog", click('#hub-platform [data-id="underdog"]')), ("prizepicks", click('#hub-platform [data-id="prizepicks"]')), ("all books", click('#hub-platform [data-id="all"]')),
            ("page 2", click('#hub-pagination [data-id="1"]')), ("page 1", click('#hub-pagination [data-id="-1"]')),
            ("expand", click("#hub-rows .h-prop-toggle")), ("star", click("#hub-rows .h-star")), ("unstar", click("#hub-rows .h-star[aria-pressed=true]")),
            ("card", click("#hub-rows tr[data-record] .h-player")), ("card closed", click('#hub-card [data-hub="card-close"]')),
            ("304", "REFRESH"), ("2 minutes later, 304", "LATER"), ("changed lines", "CHANGE")])


@pytest.fixture
def big(env, monkeypatch):  # noqa: F811
    """The fixture's own CS2 board, its lines copied to N players with mixed chances, letters, starts, books and missing values."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("UI_NEXT", "1")
    real = workspace_api.snapshot(server)
    doc = json.loads(real["body"])
    base, now, recs = doc["records"], time.time(), []
    stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    for i in range(N):
        r = copy.deepcopy(base[i % len(base)])
        r["offer"].update(offer_id=f"sp-{i}", revision=f"rev-{i}", line=10.5 + (i * 7) % 23, seen_at=stamp(now - 20 - 45 * (i % 9)), moved_from=9.5 if i % 11 == 0 else None)
        n = i // 2                                                                  # two lines a player
        r["player"].update(key=f"player-{n}", name=f"Player {n % 90:02d}")          # some names repeat: ties are part of the order
        r["event"].update(start_utc=stamp(now + 7200 + 600 * (i % 5)), id=f"e{i % 12}")
        if r["event"].get("lock_utc"):
            r["event"]["lock_utc"] = r["event"]["start_utc"]
        s = r["scout"]
        if i % 7 == 0:
            s["side"] = None
        if i % 13 == 0:
            s["units"] = 0
        for k in ("win_prob", "prob", "chance"):
            if isinstance(s.get(k), (int, float)):
                s[k] = round(0.5 + (i * 37 % 30) / 100, 3)
        recs.append(r)
    doc.update(records=recs, board_at=stamp(now))
    state = {"doc": doc, "gen": 1}

    def put():
        import grade_every
        import league_ready
        state.update(snap={**real, "body": json.dumps(state["doc"]).encode(), "gen": state["gen"]})
        league_ready.reset()                    # the answers kept ready for this league (boards-1223) are those of the board before this one
        grade_every.reset()
    put()
    monkeypatch.setattr(workspace_api, "snapshot", lambda srv: state["snap"])
    original = copy.deepcopy(doc)

    def change():
        for i, r in enumerate(state["doc"]["records"]):
            if i % 5 == 0:
                r["offer"].update(line=r["offer"]["line"] + 1, revision=f"new-{i}", seen_at=stamp(now + 100))
            if i % 17 == 0 and r["scout"].get("units"):
                r["scout"]["units"] = 4.5
        state["doc"]["records"] = [r for i, r in enumerate(state["doc"]["records"]) if i % 19]
        state["gen"] += 1
        put()

    def reset():
        state["doc"] = copy.deepcopy(original)
        state["gen"] += 1
        put()
    env.change, env.reset, env.now, env.at = change, reset, now, now + 5
    real_date = server.Handler.date_time_string                                     # the page corrects its clock by the server's Date
    monkeypatch.setattr(server.Handler, "date_time_string", lambda self, t=None: real_date(self, env.at))
    return env


def run(browser, env, size, flag, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_FAST_PAGES", flag)
    env.reset()
    c = browser.new_context(viewport=size)
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-sp{flag}{size['width']}", "url": env.url}])
    c.route("https://**/*", lambda r: r.abort())
    p, errs, reads, out = c.new_page(), [], [], []
    p.on("pageerror", lambda e: errs.append(str(e)))
    p.on("response", lambda r: reads.append(r.status) if "/api/upgrade/board" in r.url and "sport=" not in r.url else None)
    env.at = env.now + 5
    p.clock.set_fixed_time(env.at)
    # Compare the same instant in both runs. Only the explicit LATER step
    # advances time in this fixture. Real rendering time must not age quotes.
    p.add_init_script("""
        const testClockEpoch = Date.now() - 5000;
        Object.defineProperty(performance, 'now', {
            configurable: true, value: () => Date.now() - testClockEpoch
        });
    """)
    p.goto(env.url + "/#scout/board?sport=cs2")
    p.wait_for_selector("#hub-rows tr[data-record][data-sc]", state="attached", timeout=30000)
    p.wait_for_selector('#hub-sports[aria-busy="false"]', state="attached", timeout=15000)
    assert p.evaluate("window.scoutFast===true") == (flag != "0")
    p.wait_for_timeout(1500)
    try:
        for name, js in STEPS:
            if js in ("REFRESH", "LATER", "CHANGE"):
                if js == "LATER":
                    env.at = env.now + 125
                    p.clock.set_fixed_time(env.at)
                if js == "CHANGE":
                    env.change()
                before = len(reads)
                p.evaluate(click("#u-hub .h-refresh"))
                for _ in range(80):
                    p.wait_for_timeout(100)
                    if len(reads) > before:
                        break
                assert len(reads) > before, name
                p.wait_for_timeout(1200)
            else:
                p.evaluate(js)
                p.wait_for_timeout(700 if name.startswith("card") else 250)
            p.wait_for_function("!document.querySelector('#hub-rows tr[data-record]:not([data-sc])')", timeout=15000)
            snap = p.evaluate(SNAP)
            for _ in range(20):                                                     # settled: the same twice, 250 ms apart
                p.wait_for_timeout(250)
                again = p.evaluate(SNAP)
                if again == snap:
                    break
                snap = again
            out.append((name, snap))
    finally:
        c.close()
    assert not errs, errs
    return out


@pytest.mark.parametrize("size", [{"width": 390, "height": 844}, {"width": 640, "height": 900}, {"width": 1280, "height": 800}], ids=["phone", "tablet", "desktop"])
def test_the_fast_board_is_the_same_board(browser, big, size, monkeypatch):  # noqa: F811
    old, new = run(browser, big, size, "0", monkeypatch), run(browser, big, size, "1", monkeypatch)
    for (name, a), (_, b) in zip(old, new):
        for part in a:
            assert a[part] == b[part], (name, part)
    assert len({a["rows"] for _, a in old}) >= 15, "the steps must really change the board"
    steps = dict(new)
    assert steps["304"]["rows"] != steps["2 minutes later, 304"]["rows"], "an unchanged price still grows older"
    assert "checked just now" not in steps["2 minutes later, 304"]["rows"]
    assert steps["changed lines"]["count"] != steps["304"]["count"]


def test_an_early_answer_that_waited_never_sets_the_clock_back(browser, big, monkeypatch):  # noqa: F811
    """The scripts arrive 40 s after the early answer: the page's clock is still the server's, so no price looks newer than it is."""
    monkeypatch.setenv("SCOUT_FAST_PAGES", "1")
    c = browser.new_context()
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-spclock", "url": big.url}])
    c.route("https://**/*", lambda r: r.abort())
    c.route("**/upgrade/upgrade.js*", lambda r: r.abort())                          # the page's own scripts never take the answer here
    p = c.new_page()
    p.clock.set_fixed_time(big.at)
    p.goto(big.url + "/#scout/board?sport=cs2")
    js = (Path(server.__file__).parent / "web" / "upgrade.js").read_text(encoding="utf8")
    fn = js[js.index("  let SKEW = 0;"):js.index("  function withRetryTime(")]
    try:
        for path in ("me", "board"):
            p.clock.set_fixed_time(big.at)
            p.wait_for_function("!!window.scoutEarly")
            p.evaluate("path=>{window.got=window.scoutEarly(path);return window.got.then(r=>r.ok)}", path)
            p.clock.set_fixed_time(big.at + 40)
            skew = p.evaluate("([fn])=>window.got.then(r=>eval(fn+';noteServerTime(r);SKEW'))", [fn])
            assert abs(skew) <= 1000, (path, skew)
    finally:
        c.close()


def test_a_market_edge_read_asked_for_meanwhile_is_not_dropped(browser, big, monkeypatch):  # noqa: F811
    """Two Refresh presses while the first market-edge read is still out: never two at once, and one more as soon as it lands, so the
    books' lines on screen are never left at the older copy."""
    monkeypatch.setenv("SCOUT_FAST_PAGES", "1")
    monkeypatch.setenv("SCOUT_MARKET_EDGE", "1")
    c = browser.new_context()
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-spedge", "url": big.url}])
    c.route("https://**/*", lambda r: r.abort())
    held, sent = [], []
    c.route("**/market-edge?sport=cs2", lambda r: (sent.append(1), held.append(r)))
    p = c.new_page()
    try:
        p.goto(big.url + "/#scout/board?sport=cs2")
        p.wait_for_selector("#hub-rows tr[data-record]", state="attached", timeout=30000)
        for _ in range(60):
            p.wait_for_timeout(100)
            if sent:
                break
        assert len(sent) == 1
        for _ in range(2):
            p.evaluate(click("#u-hub .h-refresh"))
            p.wait_for_timeout(1200)
        assert len(sent) == 1                                                       # one at a time
        held.pop().fulfill(status=200, content_type="application/json", body="{}")
        p.wait_for_timeout(1200)
        assert len(sent) == 2                                                       # the newer read follows
    finally:
        for r in held:
            r.abort()
        c.close()
