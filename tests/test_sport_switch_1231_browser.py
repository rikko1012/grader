"""Owner's recording of Dec 31: NBA was tapped 1.7 s after the board opened and empty card shapes stood there for 2.2 s. The short first
copies of the other sports are asked for once, right after the open board's own first cards, and a tap draws from them at once, also for a
member who chose the sort everybody starts with. Made-up lines, the real page in a phone-sized WebKit."""
import json
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, cut, flags, line, stamp  # noqa: F401
from tests.test_ui_v3_board_browser import ROW

SPORTS = ("cs2", "nba", "nfl", "soccer", "nhl")
SORT = {"none": None, "the usual one": {"key": "edge", "dir": "desc"}, "another": {"key": "player", "dir": "asc"}}
OPEN = "s => !!document.querySelector(`#hub-rows tr[data-record^='${s}|']`)"
# a tap, then what the member has in front of him two frames later
TAP = """async s => { document.querySelector(`#hub-sports [data-id=${s}]`).click();
  for (let i = 0; i < 2; i++) await new Promise(requestAnimationFrame);
  return !!document.querySelector(`#hub-rows tr[data-record^='${s}|']`); }"""


class Api:
    def __init__(self):
        self.now, self.asks, self.held, self.hold, self.no_copy, self.inventory, self.sort = time.time(), [], [], True, (), True, None
        self.slow, self.late, self.looked = False, [], []
        self.lines = {s: [line(i * 10 + j, self.now, s, stat=stat) for j, stat in enumerate(("points", "assists", "rebounds"))] for i, s in enumerate(SPORTS, 1)}

    def copy(self, s):
        if s in self.no_copy:
            return {"sport": s, "first": None}
        doc = cut(self.lines[s], s, self.now)[1]
        doc["first"]["until"] = self.now + 80
        return doc

    def board(self, route, s):
        route.fulfill(content_type="application/json", body=board_of(self.lines[s], s, board_at=stamp(self.now)))

    def release(self):
        self.hold, held, self.held = False, self.held, []
        for route, s in held:
            self.board(route, s)

    def answer_all(self):
        self.slow = False
        for route in self.late:
            self(route)

    def __call__(self, route):
        url = urlsplit(route.request.url)
        key, s = url.path.rsplit("/", 1)[-1], parse_qs(url.query).get("sport", ["cs2"])[0]
        if key == "me":
            me = route.fetch().json()
            me["sports"] = dict.fromkeys(SPORTS, True)
            me["features"]["new_sports"] = {"nhl": "NHL"}
            return route.fulfill(json=me)
        if key == "state" and route.request.method == "GET":
            doc = route.fetch().json()
            doc["prefs"] = {**(doc.get("prefs") or {}), "researchHub": {"sort": self.sort} if self.sort else {}}
            return route.fulfill(json=doc)
        if key == "sport-lines" and s in SPORTS:
            return route.fulfill(json={"sport": s, "books": ["underdog"]}) if self.inventory else self.looked.append(route)
        if key == "board-first":
            self.asks.append(s)
            if s == "all" and self.slow:
                return self.late.append(route)
            return route.fulfill(json={"sport": "all", "first": {"v": 1, "until": self.now + 80}, "packs": {x: self.copy(x) for x in SPORTS if x not in self.no_copy}}
                                 if s == "all" else self.copy(s))
        if key == "board" and s in SPORTS:
            if self.hold:
                return self.held.append((route, s))
            return self.board(route, s)
        route.fallback()


def until(p, ready):
    for _ in range(25):
        if ready():
            return
        p.wait_for_timeout(100)
    raise AssertionError("not within 2.5 s")


@pytest.fixture
def opened(phone, monkeypatch, flags):  # noqa: F811
    for k in ("SCOUT_BOARD_FIRST", "SCOUT_SPORTS_IDLE", "SCOUT_MY_SPORTS"):
        monkeypatch.setenv(k, "1")
    api, pages = Api(), []

    def launch(sport="cs2", rows=True, init=None, **kw):
        def setup(p):
            pages.append(p)
            if init:
                p.add_init_script(init)
            p.route(re.compile(r"/api/upgrade/(?:me|state|board|board-first|sport-lines)(?:[?]|$)"), api)
        p = phone(path="/#/board?sport=" + sport, h=844, setup=setup, wait=None, w=kw.get("w", 402))
        if rows:
            p.wait_for_function(OPEN, arg=sport)
        return p
    yield launch, api
    for p in pages:                                      # nothing of this page is still being answered while the next test starts
        p.unroute_all(behavior="ignoreErrors")


@pytest.mark.parametrize("sort", ["none", "the usual one"])
def test_a_tapped_sport_is_there_at_once(opened, sort):
    launch, api = opened
    api.sort = SORT[sort]
    p = launch()
    assert api.held, "the first cards come from the short copy, the full board is still away"
    until(p, lambda: "all" in api.asks)
    p.wait_for_timeout(300)
    for s in ("nba", "nfl"):
        assert p.evaluate(TAP, s), s
    assert api.asks == ["cs2", "all"], "one request for all the other sports"
    p.wait_for_timeout(1500)
    assert api.asks == ["cs2", "all"]
    api.release()
    p.wait_for_function("()=>GraderBell().records.length>0")
    p.wait_for_timeout(400)
    assert p.evaluate(OPEN, "nfl") and not p.errors, p.errors


def test_a_member_with_another_sort_sees_no_default_page(opened):
    launch, api = opened
    api.sort = SORT["another"]
    p = launch(rows=False)
    p.wait_for_function("window.GraderBell")
    p.wait_for_timeout(1500)
    assert not p.locator(ROW).count()
    api.release()
    p.wait_for_function(OPEN, arg="cs2")
    assert not p.errors


def test_the_copies_that_come_after_the_tap_are_drawn(opened):
    """The tap came first and its own answer had nothing: the shared answer fills the open tab."""
    launch, api = opened
    api.slow, api.no_copy = True, ("nba",)
    p = launch()
    until(p, lambda: api.late)
    assert len(api.late) == 1 and not p.evaluate(TAP, "nba")
    p.wait_for_timeout(500)
    assert api.asks == ["cs2", "all", "nba"] and not p.evaluate(OPEN, "nba")
    api.no_copy = ()
    api.answer_all()
    p.wait_for_function(OPEN, arg="nba", timeout=3000)
    assert api.held and not p.errors


def test_the_markets_row_does_not_push_the_cards_down(opened):
    launch, api = opened
    api.no_copy = SPORTS
    p = launch(rows=False)
    api.release()
    p.wait_for_function(OPEN, arg="cs2")
    p.wait_for_selector("#hub-sports [data-id=nba]")
    p.wait_for_selector(".rx-markets-open:enabled")
    p.wait_for_function("n=>document.querySelector('.rx-sport-list').textContent.trim()===n+' sports'", arg=len(SPORTS))
    bar = p.locator(".rx-sport-list").inner_text().strip()
    api.hold = True
    top = "()=>{const n=document.querySelector('.rx-markets-nav');return n.hidden?null:[Math.round(n.getBoundingClientRect().top),Math.round(n.getBoundingClientRect().height)]}"
    p.evaluate(TAP, "nba")
    p.wait_for_timeout(300)
    empty = p.evaluate(top)
    assert p.locator(".rx-sport-list").inner_text().strip() == bar, "the number of sports does not drop on a tap"
    assert not p.locator(ROW).count() and empty, "the row keeps its place over the empty shapes"
    assert p.locator(".rx-markets-open").is_disabled()
    api.release()
    p.wait_for_function(OPEN, arg="nba")
    p.wait_for_timeout(300)
    assert p.evaluate(top) == empty and p.locator(".rx-markets-open").is_enabled()
    assert not p.errors


def test_returning_to_a_complete_board_keeps_its_markets(opened):
    launch, api = opened
    api.lines["cs2"] = [line(10 + i, api.now, "cs2", stat=stat, period="maps12", market__stat_label=label)
                        for i, (stat, label) in enumerate((("kills", "Kills"), ("hs", "Headshots")))]
    api.hold = False
    p = launch(w=390)
    p.wait_for_selector('.rx-markets-nav [data-rid="cs2|hs"]')
    p.wait_for_selector("#hub-sports [data-id=nhl]")
    until(p, lambda: "all" in api.asks)
    api.hold = True
    p.evaluate(TAP, "nhl")
    p.wait_for_function(OPEN, arg="nhl")
    until(p, lambda: any(sport == "nhl" for _, sport in api.held))
    assert p.locator(".rx-market-wait").is_visible()
    assert p.evaluate(TAP, "cs2")
    p.locator(".rx-markets-open").click()
    choices = p.locator('dialog[data-kind="markets"] .rx-market-results [data-rx=market]')
    assert set(choices.evaluate_all("bs=>bs.map(b=>b.dataset.rid)")) == {"cs2|kills", "cs2|hs"}
    assert not p.locator(".rx-market-wait").is_visible()
    p.locator('dialog[data-kind="markets"] [data-rx=close]').last.click()
    p.evaluate(TAP, "all")
    p.wait_for_selector(".rx-market-wait")  # All still includes the partial NHL board.
    api.release()
    assert not p.errors


def test_a_sport_in_full_view_stays_where_it_was_tapped(opened):
    launch, api = opened
    api.hold = False
    p = launch()
    p.wait_for_selector("#hub-sports[aria-busy=false] [data-id=nba]")
    p.wait_for_timeout(500)
    at = "()=>Math.round(document.querySelector('#hub-sports [data-id=nba]').getBoundingClientRect().left)"
    box = p.evaluate("()=>{const b=document.querySelector('#hub-sports').getBoundingClientRect(),t=document.querySelector('#hub-sports [data-id=nba]').getBoundingClientRect();return [t.left-b.left,b.right-t.right]}")
    assert box[0] >= 9 and box[1] >= 14, box
    was = p.evaluate(at)
    p.evaluate(TAP, "nba")
    p.wait_for_function(OPEN, arg="nba")
    p.wait_for_timeout(600)
    assert abs(p.evaluate(at) - was) <= 1
    assert not p.errors


def test_a_sport_still_being_looked_up_has_its_name_not_three_dots(opened):
    launch, api = opened
    api.inventory = False
    p = launch(init="""window.__strip=[];window.__wide={wait:{},real:{}};
      window.look=()=>requestAnimationFrame(()=>{for(const b of document.querySelectorAll('#hub-sports button')){const w=Math.round(b.getBoundingClientRect().width);
        if(w&&document.querySelector('#hub-board-section[data-rx-mode]'))__wide[b.dataset.reserving?'wait':'real'][b.dataset.reserving||b.dataset.id]=w;}});addEventListener('DOMContentLoaded',()=>new MutationObserver(()=>{
      for(const b of document.querySelectorAll('#hub-sports [data-reserving]'))__strip.push([b.dataset.reserving,b.textContent.trim(),b.disabled]);
      look();
    }).observe(document.documentElement,{childList:true,subtree:true}))""")
    p.wait_for_function("()=>window.__strip.length>0")
    seen = p.evaluate("window.__strip")
    p.wait_for_timeout(600)
    api.inventory = True
    for route in api.looked:
        api(route)
    p.wait_for_selector("#hub-sports[aria-busy=false] [data-id=nfl]")
    p.evaluate("look()")
    p.wait_for_timeout(300)
    wide = p.evaluate("window.__wide")
    print("WIDTHS", wide)
    ids = [s for s in wide["wait"] if s in wide["real"]]
    assert "nfl" in ids, wide
    assert all(abs(wide["wait"][s] - wide["real"][s]) <= 1 for s in ids), wide
    assert all(off and re.search("[A-Za-z]", text) and "…" not in text for _, text, off in seen), json.dumps(seen[:5])
    assert not p.errors
