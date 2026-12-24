"""cardswitch-1223 (owner 2026-12-23: "make sure player cards don't refresh after switching a different prop so people can check maps
easily"), SCOUT_CARD_SWITCH: the open card stays one card from prop to prop, map to map and line to line. The iPhone app (WebKit, 402x778)
and a desktop (Chromium, 1440x900), real Handler, fixture data. Before this change a tap on another prop took every node of the card away,
showed a loading card for as long as the read took and put the member back at the top (measured: 21 blocks replaced, 180 -> 0 px)."""
import os
from datetime import datetime, timezone

from urllib.parse import unquote

import pytest

import whop_auth
import workspace_api
from tests.test_upgrade_browser import env, OWNER, sync_api  # noqa: F401
from tests.test_ui_v3_card_layout3_browser import ready3, open3, flags, tab3  # noqa: F401
from tests.test_ui_v3_player_browser import setup
from tests.workspace_fixture import iso, row
from tests.workspace_other_fixture import forecast, market, quote

UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 PropGraderApp/1.0"
VIEWS = pytest.mark.parametrize("view", ["app", "desk"])
CS2 = [("kills", "12", 38.5), ("kills", "1", 19.5), ("hs", "12", 17.5), ("hs", "1", 8.5)]
PILL = "#hub-detail [data-hub=player-market]"
INIT = """try{localStorage.setItem('scout-theme','dark');localStorage.setItem('scout-tour-v1','seen')}catch(e){}
window.__lag = 0; window.__fail = false; window.__reads = []; (() => { const real = window.fetch; window.fetch = function (u, o) {
  const s = String(u && u.url || u); if (s.includes('/api/upgrade/')) window.__reads.push(s.split('/api/upgrade/')[1]);
  const slow = /\\/api\\/upgrade\\/(line|player-research|player-maps)\\?/.test(s), go = () => window.__fail && slow ? Promise.resolve(new Response('{"error":"x"}', {status: 500})) : real.call(window, u, o);
  return window.__lag && slow ? new Promise(r => setTimeout(r, window.__lag)).then(go) : go(); }; })();"""

# every frame: is it the same head, picture, chart and scroller, is anything loading, does the chart speak of the prop the card names
WATCH = """() => {
  const box = document.getElementById('hub-detail'), q = s => box.querySelector(s), w = window.W = {frames: [], gone: [], on: true, t0: performance.now(),
    kept: [':scope > .h-card-head', '.h-card-head .u-face, .h-card-head .v3p-avatar', '#hub-card-title', ':scope > .v3p-lead', ':scope > .h-player-markets', ':scope > .v3p-tabs3', ':scope > .v3p-top2'].map(q)};
  new MutationObserver(ms => ms.forEach(m => m.removedNodes.forEach(n => { if (n.nodeType === 1 && m.target === box) w.gone.push(n.className); }))).observe(box, {childList: true});
  const text = s => (q(s) || {}).textContent || '';
  const f = () => { if (!w.on) return; const wait = box.hasAttribute('data-v3wait');
    w.frames.push({t: Math.round(performance.now() - w.t0), top: Math.round(box.scrollTop), tabs: Math.round((q(':scope > .v3p-tabs3') || box).getBoundingClientRect().top), wait,
      load: !!box.querySelector('.v3p-c2.is-loading, .h-detail-loading'), kept: w.kept.every(n => n && n.isConnected),
      title: text('#hub-card-title span'), sel: [...box.querySelectorAll('.v3p-sel3__mk span')].map(n => n.textContent).join(', '), line: text('.v3p-sel3 h4'),
      chart: wait ? null : text('.v3p-c2__ctx'), id: box.dataset.id, tab: box.dataset.v3tab});
    requestAnimationFrame(f); };
  requestAnimationFrame(f);
}"""


@pytest.fixture(scope="module")
def engines():
    with sync_api.sync_playwright() as pw:
        got = {}
        for view, engine in (("app", pw.webkit), ("desk", pw.chromium)):
            try:
                got[view] = engine.launch()
            except sync_api.Error as e:
                got[view] = str(e)
        yield got
        for b in got.values():
            if not isinstance(b, str):
                b.close()


def more_props(env):  # noqa: F811
    s = env.rows[0]["start"]
    for i, (prop, scope, line) in enumerate(CS2[1:]):
        env.rows.append(row(f"pp:72{i:02d}", "prizepicks", "vargo", "Halcyon", "Norrland", line, "More", 0.6 - i / 100, 900, s, prop=prop, scope=scope))
    doc, view = env.sports.boards["nba"]
    now = iso(datetime.now(timezone.utc))
    for i, (stat, line) in enumerate((("rebounds", 10.5), ("assists", 4.5))):
        ids = [f"fc-dddddddd0000000{2 * i + n}" for n in (1, 2)]
        m = market("nba", "nba:espn:1", "nba:player:espn:301", "Karl Anders", "C", "NYK", "nba:team:espn:NYK", stat,
                   [quote("prizepicks", f"pp:9{i}", line, ids[0]), quote("underdog", f"ud:9{i}", line, ids[1], mult=[1.0, 1.0])])
        doc["markets"].append(m)
        for n in ids:
            doc["fc"][n] = forecast(0.56, 0.44, line + 1.1, line=line, iv=[line - 4, line + 5])
        view["rows"][m["k"]] = {"lines": {str(line): [6, 4, 0, 10, 3, 2, 0, 5]}, "played": 14, "seasons10": [2027], "from10": now, "to10": now, "sd10": 2.2}
    for i, g in enumerate(env.sports.history["nba:player:espn:301"]["games"]):
        g["values"].update(rebounds=8 + (i * 3) % 7, assists=2 + (i * 2) % 6)


@pytest.fixture
def card(engines, env, monkeypatch):  # noqa: F811
    monkeypatch.delenv("SCOUT_CARD_LAYOUT", raising=False)
    for flag in ("SCOUT_BOOKS_ON_CARDS", "SCOUT_WB_POLISH"):
        monkeypatch.setenv(flag, "1")
    more_props(env)
    setup(env, monkeypatch, "dark")
    workspace_api.reset()
    opened = []

    def launch(view, sport, settle=2500, who=None, ahead=True):
        b = engines[view]
        if isinstance(b, str):
            pytest.skip("engine missing: " + b)
        c = b.new_context(user_agent=UA, viewport={"width": 402, "height": 778}, has_touch=True) if view == "app" else b.new_context(viewport={"width": 1440, "height": 900})
        opened.append(c)
        c.route("https://**/*", lambda r: r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        c.add_init_script(INIT)
        if not ahead:                                       # data saver: no prop is read before it is tapped
            c.add_init_script("Object.defineProperty(navigator, 'connection', {value: {saveData: true}, configurable: true})")
        p = c.new_page()
        p.errors = []
        p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
        p.goto(env.url + "/#all-sports")
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
        if who:                                             # a player with one prop: no row of props to wait for
            open3(p, sport, who)
            return p
        open3(p, sport, "vargo" if sport == "cs2" else "Karl")
        p.wait_for_function("!!document.querySelector('#hub-detail .h-player-markets')")
        p.wait_for_timeout(settle)                          # the two nearest props are read by now
        return p

    yield launch
    for c in opened:
        c.close()


def others(p):
    return p.evaluate("[...document.querySelectorAll('#hub-detail .h-player-markets button[aria-pressed=false]')].map(b => b.dataset.id)")


def press(p, rid):
    p.evaluate("id => [...document.querySelectorAll('#hub-detail .h-player-markets button')].find(b => b.dataset.id === id).click()", rid)


def settled(p, rid, lag=0):
    p.wait_for_function("id => { const b = document.getElementById('hub-detail'); return b.dataset.id === id && !b.hasAttribute('data-v3wait') && !b.querySelector('[aria-busy=true]'); }", arg=rid, timeout=20000)
    p.wait_for_timeout(400 + 2 * lag)


def frames(p):
    return p.evaluate("(W.on = false, {gone: W.gone, frames: W.frames})")


def pic(p, name):
    if os.environ.get("SHOT_DIR"):
        p.screenshot(path=f"{os.environ['SHOT_DIR']}/{name}.png")


def whole(w, rid):
    """one card from the first frame to the last, and never a figure of one prop under the name of another"""
    fs = w["frames"]
    assert fs[-1]["id"] == rid and not fs[-1]["wait"], fs[-1]
    assert not [x for x in fs if x["load"]], "a loading card was shown"
    assert not [x for x in fs if not x["kept"]], ("the card was built anew", w["gone"])
    assert not [c for c in w["gone"] if not c.startswith(("v3p-lines", "v3p-game3", "v3p-tmh", "v3p-extra", "v3p-map"))], w["gone"]
    for x in fs:
        assert x["chart"] is None or x["chart"].lower() == x["sel"].lower(), x
        assert x["title"].lower().replace(" · ", ", ") == x["sel"].lower(), x


@pytest.mark.parametrize("sport", ["cs2", "nba"])
@VIEWS
@pytest.mark.parametrize("lag", [0, 700], ids=["ready", "slow"])
def test_the_card_stays_one_card(card, view, sport, lag):
    p = card(view, sport)
    ids = others(p)
    rid = ids[0] if lag == 0 else ids[-1]                   # slow: the farthest one, never read ahead
    p.evaluate("n => { document.getElementById('hub-detail').scrollTop = n; }", 180)
    p.wait_for_timeout(250)
    before = p.evaluate("[document.getElementById('hub-detail').scrollTop, history.length, location.href]")
    p.evaluate("n => { window.__lag = n; window.__reads.length = 0; }", lag)
    p.evaluate(WATCH)
    press(p, rid)
    if lag:
        p.wait_for_timeout(450)
        pic(p, f"wait-{sport}-{view}")
    settled(p, rid, lag)
    pic(p, f"{'slow' if lag else 'ready'}-{sport}-{view}")
    w, reads = frames(p), p.evaluate("window.__reads")
    whole(w, rid)
    assert p.evaluate("[document.getElementById('hub-detail').scrollTop, history.length, location.href]") == before
    new = next(x for x in w["frames"] if x["id"] == rid)
    print(view, sport, lag, "new line after", new["t"] - w["frames"][0]["t"], "ms", reads)
    if not lag:
        assert not [r for r in reads if r.startswith("line?") and unquote(r).endswith(rid.split("|")[-1])], reads      # read ahead: nothing to wait for
    assert not [r for r in reads if r.startswith("player-maps")], reads          # one HLTV read per player and match
    assert not p.errors, p.errors


@VIEWS
def test_fast_taps_end_on_the_last_one(card, view):
    p = card(view, "cs2", settle=300)
    ids = others(p)
    p.evaluate("window.__lag = 350")
    p.evaluate(WATCH)
    for rid in (ids + ids)[:5]:
        press(p, rid)
        p.wait_for_timeout(70)
    last = (ids + ids)[4]
    settled(p, last, 350)
    whole(frames(p), last)
    assert p.locator("#hub-detail .h-player-markets [aria-pressed=true]").get_attribute("data-id") == last
    assert not p.errors, p.errors


@VIEWS
def test_maps_tab_picks_sample_and_folds_go_along(card, view):
    p = card(view, "cs2")
    p.locator('#hub-detail [data-v3p-n="5"]').first.click()
    tab3(p, "maps")
    tiles = p.locator("#hub-detail .v3p-t3:not([disabled])")
    p.locator("#hub-detail .v3p-clear").click()
    names = [tiles.nth(i).get_attribute("data-v3p-map") for i in (1, 2)]
    for n in names:
        p.locator(f'#hub-detail [data-v3p-map="{n}"]').click()
    p.evaluate("document.querySelectorAll('#hub-detail > .v3p-maps details').forEach(d => { d.open = true; })")
    p.evaluate("(() => { const b = document.getElementById('hub-detail'), t = b.querySelector('.v3p-tiles3'); b.scrollTop += t.getBoundingClientRect().top - 260; })()")
    p.wait_for_timeout(250)
    look = "[...document.querySelectorAll('#hub-detail [data-v3p-map][aria-pressed=true]')].map(b => b.dataset.v3pMap)"
    where = "document.querySelector('#hub-detail .v3p-tiles3').getBoundingClientRect().top"
    y = p.evaluate(where)
    for rid in others(p)[:3]:
        p.evaluate(WATCH)
        press(p, rid)
        settled(p, rid)
        whole(frames(p), rid)
        assert p.evaluate("document.getElementById('hub-detail').dataset.v3tab") == "maps"
        assert sorted(p.evaluate(look)) == sorted(names)
        assert p.evaluate("[...document.querySelectorAll('#hub-detail > .v3p-maps details')].every(d => d.open)")
        assert abs(p.evaluate(where) - y) <= 4, (p.evaluate(where), y)        # a wrapped word above the tiles is 2 px; it was 243
    pic(p, f"maps-{view}")
    # the second row of props, right above the tabs: the tapped button stays under the finger
    row = p.locator("#hub-detail .rx-markets [data-hub=player-market][aria-pressed=false]")
    if row.count():
        rid = row.first.get_attribute("data-id")
        p.evaluate("document.querySelector('#hub-detail .rx-markets').scrollIntoView({block: 'center'})")
        p.wait_for_timeout(250)
        spot = f"[...document.querySelectorAll('#hub-detail .rx-markets [data-id]')].find(b => b.dataset.id === {rid!r}).getBoundingClientRect().top"
        y = p.evaluate(spot)
        row.first.click()
        settled(p, rid)
        assert abs(p.evaluate(spot) - y) <= 1.5, (p.evaluate(spot), y)
    tab3(p, "results")
    assert p.locator('#hub-detail [data-v3p-n="5"]').first.get_attribute("aria-pressed") == "true"
    assert not p.errors, p.errors


@VIEWS
def test_a_failed_read_leaves_the_card_as_it_was(card, view):
    p = card(view, "cs2")
    was, rid = p.locator("#hub-detail").get_attribute("data-id"), others(p)[-1]
    p.evaluate("window.__fail = true")
    p.evaluate(WATCH)
    press(p, rid)
    p.wait_for_timeout(900)
    w = frames(p)
    whole(w, was)
    assert p.locator("#hub-detail [aria-busy=true]").count() == 0
    p.evaluate("window.__fail = false")
    press(p, rid)
    settled(p, rid)
    assert not p.errors, p.errors


def test_back_closes_the_card_after_switching(card):
    p = card("app", "cs2")
    for rid in others(p)[:2]:
        press(p, rid)
        settled(p, rid)
    p.go_back()
    p.wait_for_function("document.getElementById('hub-card').hidden")
    assert p.locator("#hub-rows tr[data-record]").count()
    assert not p.errors, p.errors


@VIEWS
def test_kept_props_answer_at_once_later_and_reads_stay_few(card, view):
    p = card(view, "cs2")
    opened = [r for r in p.evaluate("window.__reads") if r.startswith("line?")]
    assert len(opened) <= 3, opened                         # the card's own and the two nearest
    first, rid = p.locator("#hub-detail").get_attribute("data-id"), others(p)[0]
    press(p, rid)
    settled(p, rid)
    p.wait_for_timeout(1200)
    p.evaluate("(() => { const now = Date.now; Date.now = () => now() + 25000; window.__lag = 900; window.__reads.length = 0; })()")
    p.evaluate(WATCH)
    press(p, first)
    settled(p, first)
    w = frames(p)
    whole(w, first)
    assert next(x for x in w["frames"] if x["id"] == first)["t"] - w["frames"][0]["t"] < 600
    assert not [r for r in p.evaluate("window.__reads") if r.startswith(("line?", "player-research", "player-maps"))], p.evaluate("window.__reads")
    p.evaluate("window.__reads.length = 0")
    p.mouse.move(1, 1)                                      # a mouse resting on a board row reads that row, as before
    p.locator('#hub-card [data-hub="card-close"]').first.evaluate("b => b.click()")
    p.wait_for_timeout(1500)
    assert not [r for r in p.evaluate("window.__reads") if r.startswith("line?")]       # closed: nothing is read ahead any more


def test_closing_the_card_ends_the_reading_ahead(card):
    p = card("app", "cs2", settle=100)
    p.mouse.move(1, 1)
    p.evaluate("""() => { document.querySelector('#hub-card [data-hub="card-close"]').click(); window.__reads.length = 0; }""")
    p.wait_for_timeout(1800)
    assert not [r for r in p.evaluate("window.__reads") if r.startswith("line?")]


@VIEWS
def test_another_apps_line_changes_in_place(card, view):
    p = card(view, "nba")
    rid = p.evaluate("(() => { const s = document.getElementById('hub-card-line'); return [...s.options].map(o => o.value).find(v => v !== s.value); })()")
    assert rid
    p.evaluate("document.getElementById('hub-detail').scrollTop = 180")
    p.wait_for_timeout(200)
    p.evaluate("window.__lag = 500")
    p.evaluate(WATCH)
    p.evaluate("v => { const s = document.getElementById('hub-card-line'); s.value = v; s.dispatchEvent(new Event('change', {bubbles: true})); }", rid)
    settled(p, rid, 500)
    whole(frames(p), rid)
    assert p.evaluate("[document.getElementById('hub-detail').scrollTop, document.getElementById('hub-card-line').value]") == [180, rid]
    assert not p.errors, p.errors


@VIEWS
def test_a_new_price_changes_the_figures_in_place(card, env, view):  # noqa: F811
    p = card(view, "cs2")
    rid = p.locator("#hub-detail").get_attribute("data-id")
    p.evaluate("document.getElementById('hub-detail').scrollTop = 180")
    p.wait_for_timeout(200)
    p.evaluate(WATCH)
    x = next(r for r in env.rows if r["id"] == rid.split("|")[-1])
    x.update(line=x["line"] + 1, graded_line=x["line"] + 1, open_line=x["line"], p=0.571, updated_at=iso(datetime.now(timezone.utc)))
    workspace_api.reset()
    p.evaluate("document.querySelector('#u-hub [data-hub=refresh]').click()")
    p.wait_for_function("t => (document.querySelector('.v3p-sel3 h4') || {}).textContent === t", arg=f"Over {x['line']}", timeout=20000)
    p.wait_for_timeout(800)
    w = frames(p)
    assert not [f for f in w["frames"] if f["load"] or not f["kept"]], w["gone"]
    assert p.evaluate("document.getElementById('hub-detail').scrollTop") == 180
    assert not p.errors, p.errors


@pytest.mark.parametrize("who", ["orlo", "raiko"])
@VIEWS
def test_a_card_with_one_prop_opens_at_its_top(card, view, who):
    """the Lines block grows a moment after the card is up: the member at the very top stays there, the face and name whole"""
    p = card(view, "cs2", who=who)
    p.wait_for_function("(() => { const n = document.querySelector('#hub-detail > .v3p-lines'); return n && !n.querySelector('[aria-busy=true]'); })()", timeout=20000)
    p.wait_for_timeout(900)
    assert p.locator("#hub-detail .h-player-markets").count() == 0
    pic(p, f"one-{who}-{view}")
    assert p.evaluate("document.getElementById('hub-detail').scrollTop") == 0
    assert not p.errors, p.errors


@pytest.mark.parametrize("sport,tab", [("cs2", "maps"), ("cs2", "duo"), ("cs2", "game"), ("cs2", "evidence"), ("nba", "game"), ("nba", "role"), ("nba", "lines")])
@VIEWS
def test_a_tab_tapped_during_the_read_is_the_tab_that_opens(card, view, sport, tab):
    """Headshots Map 1, then Maps before its results are in: the tab lights up at once and is what the member gets"""
    p = card(view, sport, ahead=False)
    rid, btn = others(p)[-1], f'#hub-detail [data-v3p-tab="{tab}"]'
    assert p.locator(btn).count(), p.evaluate("[...document.querySelectorAll('#hub-detail [data-v3p-tab]')].map(b => b.dataset.v3pTab)")
    place = "document.querySelector('#hub-detail > .v3p-tabs3').getBoundingClientRect().top"
    p.evaluate(f"document.getElementById('hub-detail').scrollTop += Math.max(0, {place} - 400)")      # the tabs are on screen, as for a finger
    p.wait_for_timeout(250)
    p.evaluate("window.__lag = 3500")
    p.evaluate(WATCH)
    press(p, rid)
    p.wait_for_function("document.getElementById('hub-detail').hasAttribute('data-v3wait')")
    now = p.evaluate("""s => { const b = document.getElementById('hub-detail'); document.querySelector(s).click();
      return [b.hasAttribute('data-v3wait'), [...b.querySelectorAll('[data-v3p-tab][aria-selected=true]')].map(x => x.dataset.v3pTab), document.querySelector('#hub-detail > .v3p-tabs3').getBoundingClientRect().top]; }""", btn)
    assert now[:2] == [True, [tab]], now
    if tab == "maps":
        p.wait_for_timeout(1700)
        assert p.evaluate("getComputedStyle(document.querySelector('#hub-detail > .v3p-tabs3'), '::after').opacity") == "1"      # a long read: the placeholder, not black
        pic(p, f"tab-wait-{view}")
    settled(p, rid)
    pic(p, f"tab-{tab}-{sport}-{view}")
    assert p.evaluate("[document.getElementById('hub-detail').dataset.v3tab, ...[...document.querySelectorAll('#hub-detail [data-v3p-tab][aria-selected=true]')].map(x => x.dataset.v3pTab)]") == [tab, tab]
    whole(frames(p), rid)
    # the tabs stay where the finger was; only a card that ends sooner, or one at its very top, lets them down
    y, top, end = p.evaluate(f"(() => {{ const b = document.getElementById('hub-detail'); return [{place}, b.scrollTop, b.scrollHeight - b.clientHeight - b.scrollTop]; }})()")
    assert abs(y - now[2]) <= 4 or y > now[2] and (top <= 1 or end <= 1), (y, top, end, now)
    assert not p.errors, p.errors


def test_the_share_link_names_the_switched_prop(card):
    """the board's address never named the line; the card's share button does"""
    p = card("app", "cs2")
    rid = others(p)[0]
    press(p, rid)
    settled(p, rid)
    assert p.locator("#hub-detail .h-share").get_attribute("data-id") == rid


@pytest.mark.parametrize("sport", ["cs2", "nba"])
def test_reads_of_a_visit(card, monkeypatch, sport):
    """what the server is asked for: a card opened and left alone, and one where every prop is looked at and the first one again"""
    got = {}
    for on in ("0", "1"):
        monkeypatch.setenv("SCOUT_CARD_SWITCH", on)
        p = card("desk", sport)
        count = "window.__reads.filter(r => /^(line|player-maps|player-research|card-lines)[?]/.test(r)).length"
        opened = p.evaluate(count)
        n = p.locator("#hub-detail .h-player-markets button").count()
        at = p.evaluate("[...document.querySelectorAll('#hub-detail .h-player-markets button')].findIndex(b => b.getAttribute('aria-pressed') === 'true')")
        for i in [i for i in range(n) if i != at] + [at]:
            rid = p.locator("#hub-detail .h-player-markets button").nth(i).get_attribute("data-id")
            press(p, rid)
            p.wait_for_function("id => document.getElementById('hub-detail').dataset.id === id", arg=rid, timeout=20000)
            p.wait_for_timeout(1500)
        got[on] = (opened, p.evaluate(count))
    print("READS", sport, "as before", got["0"], "now", got["1"])
    assert got["1"][0] <= got["0"][0] + 2 and got["1"][1] <= got["0"][1], got


def test_switch_off_is_the_card_as_before(card, monkeypatch):
    monkeypatch.setenv("SCOUT_CARD_SWITCH", "0")
    p = card("desk", "cs2")
    assert p.evaluate("document.documentElement.dataset.pgSwitch") is None
    assert len([r for r in p.evaluate("window.__reads") if r.startswith("line?")]) == 1
    rid = others(p)[0]
    p.evaluate(WATCH)
    press(p, rid)
    ready3(p)
    w = frames(p)
    assert [x for x in w["frames"] if x["load"]] and not w["frames"][-1]["kept"]
