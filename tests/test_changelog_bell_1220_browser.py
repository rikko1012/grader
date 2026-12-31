"""changelog-bell-1220 in a real browser, against the real Handler with fixture data only (SCOUT_WB_POLISH + SCOUT_WB_ALERTS on, the
walkthrough on, card layout 3 and the member flags production has on). Desktop: Chromium 1440x900. Phone: WebKit 390x844 with touch
and real taps.

- The header bar still fits with the bell and "?" (nothing off screen, no sideways scroll, every bar button 44 px or more apart).
- The bell's count, the panel (For you + What's new), every item ending in Grader's number, an item opening its row / view, Share
  copying a Discord-ready text, Mark all read clearing the count, and the first visit on a device being a baseline (no "16 new").
- "?" opens the page menu; the Board tour walks filters, row, grade, add on the walkthrough's engine, its coach card never covers the
  element it points at (the Add button included, at 390), it never opens by itself and never writes the walkthrough's key, and its
  close sends one counted POST.
- SCOUT_WB_POLISH=0: no bell, no "?", no request to the new routes.
BELL_SHOTS=<folder> keeps screenshots."""
import json
import os
import time
from pathlib import Path

import pytest

import bell_feed
import potd
import workspace_api
from tests.test_upgrade_browser import env, context, no_h_scroll, sync_api  # noqa: F401
from tests.test_ui_v3_org_browser import prod
from tests.test_potd_browser import pick

SHOTS = Path(os.environ.get("BELL_SHOTS") or "")
DESK = {"width": 1440, "height": 900}
PHONE = {"width": 390, "height": 844}
ROW = "#hub-rows>tr[data-record][data-sc='1']"
BASELINE_DONE = "localStorage.setItem('scout-tour-v1','seen');"
BELL_KEY = "scout-bell-v1:" + workspace_api.member_key("whop:a-member")
BELL_BASELINE = "localStorage.setItem(" + json.dumps(BELL_KEY) + ", JSON.stringify({base: {bell: 1, potd: 1, mine: 1}}));"


def flags(monkeypatch, on="1"):
    prod(monkeypatch)
    for k, v in (("SCOUT_UI_V3", "1"), ("SCOUT_WORKSPACE_V2", "1"), ("SCOUT_CARD_LAYOUT", "3"), ("SCOUT_POTD", "1"), ("SCOUT_GENIE", "1"),
                 ("SCOUT_PUBLIC_RECORD", "1"), ("SCOUT_TOUR", "1"), ("SCOUT_WB_POLISH", on), ("SCOUT_WB_ALERTS", on)):
        monkeypatch.setenv(k, v)


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(450)
        p.screenshot(path=str(SHOTS / f"{name}.png"))


@pytest.fixture(scope="module")
def pw():
    with sync_api.sync_playwright() as p:
        yield p


@pytest.fixture(scope="module")
def browser(pw):
    try:
        b = pw.chromium.launch()
    except sync_api.Error as e:
        pytest.skip(f"chromium missing: {e}")
    yield b
    b.close()


@pytest.fixture(scope="module")
def webkit(pw):
    try:
        b = pw.webkit.launch()
    except sync_api.Error as e:
        pytest.skip(f"webkit missing: {e}")
    yield b
    b.close()


@pytest.fixture
def seeded(env, monkeypatch):     # noqa: F811
    potd.reset()
    potd.freeze("cs2", pick())
    yield env
    potd.reset()


def member(b, env, size, phone=False, init=BASELINE_DONE):
    import whop_auth
    if phone:
        c = b.new_context(viewport=size, has_touch=True, is_mobile=True, device_scale_factor=2)
    else:
        c = b.new_context(viewport=size)
        try:
            c.grant_permissions(["clipboard-read", "clipboard-write"], origin=env.url)
        except sync_api.Error:
            pass
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-a-member", "url": env.url}])
    c.add_init_script("try{localStorage.setItem('scout-theme','dark');" + init + "}catch(e){}")
    p = c.new_page()
    p.errors, p.urls, p.posts = [], [], []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.on("request", lambda r: (p.urls.append(r.url), r.method == "POST" and "tour-step" in r.url and p.posts.append(r.post_data)))
    return c, p


def board(p, env, path="/#all-sports"):
    p.goto(env.url + path)
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_function("!!window.ScoutV3 && !!window.scoutTour && !!window.scoutBell && !!window.scoutPageTours")


def press(p, sel, tap):
    loc = p.locator(sel).first
    loc.wait_for(state="visible", timeout=10000)
    if tap:
        loc.tap()
    else:
        loc.click()


BAR = """(() => {
  const bar = document.querySelector('.sc-v3-bar'), end = bar.querySelector('.sc-appbar__end');
  const bs = [...bar.querySelectorAll('button, a')].filter(b => b.offsetWidth && getComputedStyle(b).visibility !== 'hidden').map(b => {
    const r = b.getBoundingClientRect(); return {k: b.getAttribute('data-v3') || b.getAttribute('data-v3-nav') || (b.hasAttribute('data-v3-bell') ? 'bell' : b.hasAttribute('data-v3-help') ? 'help' : b.className),
      l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height}; });
  const over = [];
  for (let i = 0; i < bs.length; i++) for (let j = i + 1; j < bs.length; j++) {
    const a = bs[i], c = bs[j];
    if (a.l < c.r - 1 && c.l < a.r - 1 && a.t < c.b - 1 && c.t < a.b - 1) over.push([a.k, c.k]); }
  return {vw: innerWidth, bell: bs.find(b => b.k === 'bell'), help: bs.find(b => b.k === 'help'), off: bs.filter(b => b.r > innerWidth + 1 || b.l < -1).map(b => b.k), over,
    order: [...end.children].map(e => e.getAttribute('data-v3') || (e.hasAttribute('data-v3-bell') ? 'bell' : e.hasAttribute('data-v3-help') ? 'help' : e.tagName))};
})()"""


def bar_fits(p):
    s = p.evaluate(BAR)
    assert s["bell"] and s["help"], s
    assert not s["off"] and not s["over"], s
    assert s["bell"]["w"] >= 40 and s["bell"]["h"] >= 40 and s["help"]["w"] >= 40, s
    assert s["order"][:2] == ["bell", "help"], s
    no_h_scroll(p)
    return s


COACH = """(() => {
  const c = document.querySelector('.sc-tour__card'), o = document.querySelector('.sc-tour');
  if (!o || o.hidden || !c) return null;
  const r = c.getBoundingClientRect(), s = document.querySelector('.sc-tour__spot').getBoundingClientRect();
  const add = document.querySelector('#hub-rows>tr[data-record] [data-hub="add"]'), ar = add && add.getBoundingClientRect();
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
  return {step: c.getAttribute('data-step'), busy: c.hasAttribute('aria-busy'), n: document.getElementById('sc-tour-n').textContent,
    body: document.getElementById('sc-tour-b').textContent, coversSpot: hit(r, s), spot: [s.width, s.height],
    coversAdd: !!(ar && ar.width && hit(r, ar)), inView: r.left >= 0 && r.top >= 0 && r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1,
    done: !!c.querySelector('[data-tour=finish]')};
})()"""


def walk_page_tour(p, tap, tag):
    seen = []
    for _ in range(8):
        p.wait_for_function("(() => { const c = document.querySelector('.sc-tour__card'); return c && !c.hasAttribute('aria-busy') && c.getAttribute('data-step'); })()", timeout=20000)
        p.wait_for_timeout(500)
        s = p.evaluate(COACH)
        assert s and s["step"] not in seen, (s, seen)
        seen.append(s["step"])
        assert s["spot"][0] > 8 and s["spot"][1] > 8, s
        assert s["inView"] and not s["coversSpot"], s                                      # the card never covers what it explains
        if s["step"] == "add":
            assert not s["coversAdd"], s                                                    # spec acceptance: never over Add
        shot(p, f"{tag}-tour-{s['step']}")
        if s["done"]:
            break
        press(p, ".sc-tour__card [data-tour=next]", tap)
    return seen


def bell_open(p, tap):
    press(p, ".sc-v3-bar [data-v3-bell]", tap)
    p.wait_for_selector("#sc-bell:not([hidden]) .sc-bi", timeout=15000)


def seed_drop(p, env):
    """A board drop made of the page's own rows (the shape the board snapshot carries), stored as the background pass stores it."""
    recs = p.evaluate("GraderBell().records.filter(r => r.sport === 'cs2' && r.offer && r.offer.platform === 'prizepicks').slice(0, 8)")
    assert len(recs) >= 2, recs
    return bell_feed.record_drop("cs2", "prizepicks", recs, time.time())          # data dir = CS2_DATA_DIR (the fixture's tmp_path)


def test_desktop_bell_items_share_and_page_tour(browser, seeded, monkeypatch):
    flags(monkeypatch)
    # a returning device (each source read before): what the server has now counts as new
    c, p = member(browser, seeded, DESK, init=BASELINE_DONE + BELL_BASELINE)
    try:
        board(p, seeded)
        d = seed_drop(p, seeded)
        p.reload()
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_function("!!window.scoutBell")
        p.wait_for_function("(() => { const n = document.querySelector('[data-v3-bell] .sc-bellbtn__n'); return n && !n.hidden; })()", timeout=15000)
        assert p.locator(".sc-tour:not([hidden])").count() == 0                            # no tour by itself
        s = bar_fits(p)
        assert p.locator("[data-v3-bell] .sc-bellbtn__n").inner_text() == "9+"
        assert "new" in p.get_attribute("[data-v3-bell]", "aria-label")
        shot(p, "desktop-bar")
        bell_open(p, False)
        box = p.evaluate("document.querySelector('#sc-bell .sc-bell__box').getBoundingClientRect().toJSON()")
        assert box["right"] <= DESK["width"] and box["top"] >= s["bell"]["b"], box
        text = p.locator("#sc-bell .sc-bell__list").text_content()
        assert "Pick of the Day" in text and "vargo Over 38.5" in text and "60.8%" in text and "model estimate" in text, text
        assert f"{d['n']} new CS2 lines" in text and "Top:" in text, text
        for bad in ("hit rate", "win rate", "No bet", "NaN", "undefined", "null", "0.0%"):
            assert bad not in text, bad
        shot(p, "desktop-bell-for-you")
        # Share on Pick of the Day: a Discord-ready text with Grader's letter and chance, no member id
        p.locator("#sc-bell .sc-bi--potd [data-share-discord]").first.click()
        p.wait_for_function("[...document.querySelectorAll('[role=status]')].some(e => /copied for Discord/.test(e.textContent))", timeout=5000)
        try:
            clip = p.evaluate("navigator.clipboard.readText()")
        except sync_api.Error:
            clip = None
        if clip is not None:
            assert clip.startswith("**vargo Over 38.5") and "Grader: **B**" in clip and "60.8% model estimate" in clip, clip
            assert "/?sport=cs2&player=" in clip and "a-member" not in clip, clip
        # What's new: dated entries
        p.locator('#sc-bell [data-bell-tab="news"]').click()
        news = p.locator("#sc-bell .sc-bell__list").text_content()
        assert "2026-12-17" in news and "Auto-build" in news, news
        shot(p, "desktop-bell-whats-new")
        p.locator('#sc-bell [data-bell="read"]').click()
        p.wait_for_function("document.querySelector('[data-v3-bell] .sc-bellbtn__n').hidden")
        # an item opens its view
        p.locator('#sc-bell [data-bell-tab="alerts"]').click()
        p.locator("#sc-bell .sc-bi--potd .sc-bi__t").first.click()
        p.wait_for_selector("#potd-section:not([hidden])", timeout=15000)
        assert p.locator("#sc-bell").is_hidden()
        # the drop opens its best row's card
        press(p, ".sc-v3-bar .sc-nav [data-v3-nav=board]", False)
        p.wait_for_selector(ROW, timeout=15000)
        bell_open(p, False)
        p.locator("#sc-bell .sc-bi--drop .sc-bi__t").first.click()
        p.wait_for_function("window.scoutTour.cardOpen()", timeout=15000)
        p.keyboard.press("Escape")
        p.wait_for_function("!window.scoutTour.cardOpen()", timeout=10000)
        # "?" -> this page's tour
        press(p, ".sc-v3-bar [data-v3-help]", False)
        p.wait_for_selector("#sc-help:not([hidden])")
        menu = p.locator("#sc-help").text_content()
        assert "Board" in menu and "Tour this page" in menu and "4 steps" in menu and "Take the full tour" in menu, menu
        assert "Watch 60 s" not in menu                                                     # no clip set yet: no button
        shot(p, "desktop-help-menu")
        press(p, '#sc-help [data-help="page"]', False)
        seen = walk_page_tour(p, False, "desktop")
        assert seen == ["filters", "row", "grade", "add"], seen
        press(p, ".sc-tour__card [data-tour=finish]", False)
        p.wait_for_selector(".sc-tour", state="hidden")
        p.wait_for_timeout(600)
        assert [json.loads(x) for x in p.posts] == [{"tour": "board", "seen": ["filters", "row", "grade", "add"], "done": True}], p.posts
        assert p.evaluate("localStorage.getItem('scout-tour-v1')") == "seen"
        b = next(t for t in bell_feed.admin_doc()["tours"] if t["tour"] == "board")
        assert (b["starts"], b["finished"]) == (1, 1), b
        assert not p.errors, p.errors
    finally:
        c.close()


def test_first_visit_is_a_baseline(browser, seeded, monkeypatch):
    flags(monkeypatch)
    c, p = member(browser, seeded, DESK)
    try:
        board(p, seeded)
        p.wait_for_function("key => { const s = JSON.parse(localStorage.getItem(key) || '{}'); return s.base && s.base.bell && s.base.potd; }", arg=BELL_KEY, timeout=20000)
        p.wait_for_timeout(500)
        assert p.locator("[data-v3-bell] .sc-bellbtn__n").is_hidden()                      # no "16 new" on a first visit
        assert p.locator(".sc-tour:not([hidden])").count() == 0
        assert not p.errors, p.errors
    finally:
        c.close()


def test_phone_webkit_real_taps(webkit, seeded, monkeypatch):
    flags(monkeypatch)
    seed_pending()
    c, p = member(webkit, seeded, PHONE, phone=True, init=BASELINE_DONE + BELL_BASELINE)
    try:
        board(p, seeded)
        bar_fits(p)
        shot(p, "phone-bar")
        bell_open(p, True)
        box = p.evaluate("document.querySelector('#sc-bell .sc-bell__box').getBoundingClientRect().toJSON()")
        assert box["left"] >= -1 and box["right"] <= PHONE["width"] + 1 and abs(box["bottom"] - PHONE["height"]) < 3, box   # a bottom sheet
        assert "60.8%" in p.locator("#sc-bell .sc-bell__list").inner_text()
        p.wait_for_selector("#sc-bell .sc-bi--moved", timeout=15000)
        moved_matches_the_board(p)
        p.locator("#sc-bell .sc-bi--moved").first.scroll_into_view_if_needed()
        shot(p, "phone-bell-moved")
        no_h_scroll(p)
        shot(p, "phone-bell")
        press(p, '#sc-bell .sc-bell__x', True)
        p.wait_for_selector("#sc-bell", state="hidden")
        # More > Community > What's new
        press(p, ".sc-v3-tabs [data-v3=more]", True)
        p.wait_for_selector(".sc-v3-more:not([hidden]) [data-v3-bell-news]")
        p.locator(".sc-v3-more [data-v3-bell-news]").scroll_into_view_if_needed()
        shot(p, "phone-more-community")
        press(p, ".sc-v3-more [data-v3-bell-news]", True)
        p.wait_for_selector('#sc-bell:not([hidden]) [data-bell-tab="news"][aria-selected="true"]')
        press(p, '#sc-bell .sc-bell__x', True)
        p.wait_for_selector("#sc-bell", state="hidden")
        p.wait_for_function("document.querySelector('[data-v3-bell] .sc-bellbtn__n').hidden", timeout=5000)   # both tabs seen: no count left
        # "?" -> Board tour with taps; the card never covers Add
        press(p, ".sc-v3-bar [data-v3-help]", True)
        p.wait_for_selector("#sc-help:not([hidden])")
        shot(p, "phone-help-menu")
        press(p, '#sc-help [data-help="page"]', True)
        seen = walk_page_tour(p, True, "phone")
        assert seen[0] == "filters" and seen[-1] == "add", seen
        press(p, ".sc-tour__card [data-tour=finish]", True)
        p.wait_for_selector(".sc-tour", state="hidden")
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("engine", ["browser", "webkit"])
def test_narrow_bell_ignores_quote_sheet_only_contracts(request, engine, seeded, monkeypatch):
    from tests.test_exchange_filters_1221_browser import choose, supplemental
    from tests.test_iphone_welcome_member_browser import ROW as BOARD_ROW, settled
    flags(monkeypatch)
    for name in ("SCOUT_MARKET_COLUMN", "SCOUT_IPHONE_WELCOME", "SCOUT_RESEARCH_1220"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("SCOUT_POTD", "0")
    supplemental(seeded)
    c, p = member(request.getfixturevalue(engine), seeded, {"width": 320, "height": 844}, phone=True)
    try:
        board(p, seeded, "/#/board?sport=nba")
        settled(p, "nba")
        p.evaluate("document.fonts.ready")
        bar_fits(p)
        star = p.locator(BOARD_ROW, has_text="Jay Brown").first.locator(".h-star")
        star.evaluate("b => b.click()")
        p.wait_for_function("GraderBell().watch.length === 1")
        p.evaluate("scoutBell.refresh()")
        p.wait_for_function("k => JSON.parse(localStorage.getItem(k)).base.mine", arg=BELL_KEY)
        choose(p, "kalshi")
        # the chip is pressed before the board has repainted: wait for the Kalshi row itself (a row being replaced reads as '')
        p.wait_for_function("s => [...document.querySelectorAll(s)].some(r => /Jay Brown/.test(r.innerText) && /View only/.test(r.innerText))",
                            arg=BOARD_ROW, timeout=10000)
        press(p, "[data-v3-bell]", True)
        assert p.evaluate("GraderBell().records.length > 0 && !GraderBell().records.some(r => r.exchange_only)")
        assert not p.locator("#sc-bell .sc-bi--follow").count()
        assert not p.evaluate("k => JSON.parse(localStorage.getItem(k)).items.some(x => x.id.includes('|kalshi|'))", BELL_KEY)
        assert not any("/api/upgrade/potd" in u for u in p.urls)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("engine", ["browser", "webkit"])
def test_bell_rejects_cookie_switch_in_an_open_tab(request, engine, seeded, monkeypatch):
    import whop_auth
    flags(monkeypatch)
    # A background team-odds 409 would lock the tab before the bell can recheck /mine.
    monkeypatch.setenv("SCOUT_TEAM_ODDS", "0")
    seed_settled("other-member")
    c, p = member(request.getfixturevalue(engine), seeded, PHONE, phone=True)
    try:
        board(p, seeded)
        p.evaluate("scoutBell.refresh()")
        p.wait_for_function("k => JSON.parse(localStorage.getItem(k)).base.mine", arg=BELL_KEY)
        c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-other-member", "url": seeded.url}])
        p.clock.set_fixed_time(time.time() + 150)   # next panel open is due for its two-minute recheck
        with p.expect_response("**/api/upgrade/mine", timeout=6000) as read:
            p.evaluate("scoutBell.open('alerts')")
        assert read.value.request.headers["x-upgrade-member"] == workspace_api.member_key("whop:a-member")
        assert read.value.status == 409
        p.wait_for_selector("#u-account-changed[open]", timeout=6000)
        assert not p.locator("#sc-bell .sc-bi--settled").count()
        assert not p.errors
    finally:
        c.close()


def test_switch_off_no_bell_no_help(browser, seeded, monkeypatch):
    flags(monkeypatch, "0")
    c, p = member(browser, seeded, DESK)
    try:
        p.goto(seeded.url + "/#all-sports")
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_function("!!window.ScoutV3 && !!window.scoutTour")
        p.wait_for_timeout(3500)
        assert p.evaluate("[typeof window.scoutBell, typeof window.scoutPageTours, typeof window.scoutShare]") == ["undefined"] * 3
        assert p.locator("[data-v3-bell], [data-v3-help]").count() == 0
        assert not [u for u in p.urls if "/api/upgrade/bell" in u or "tour-step" in u], p.urls
        assert not p.errors, p.errors
    finally:
        c.close()


def test_drop_pass_on_the_real_board_snapshot(seeded, monkeypatch):
    """The background pass on the snapshot the board route itself builds (no hand-made records): both apps read with their feed
    state, a first pass is a baseline, a new batch of PrizePicks lines is one stored drop that names Grader's best, and an Underdog
    feed blip stores nothing."""
    import server
    from datetime import datetime, timedelta, timezone
    from tests.workspace_fixture import iso, row
    flags(monkeypatch)
    monkeypatch.setattr(bell_feed, "_WATCH", {"w": bell_feed.Watcher(drop_min=4)})
    boards = bell_feed._boards(server)
    pp, ud = boards[("cs2", "prizepicks")], boards[("cs2", "underdog")]
    now = time.time()
    assert pp[0] is True and ud[0] is True, (pp[0], ud[0])                                 # the board's own feed state
    assert len(pp[1]) >= 5 and len(ud[1]) >= 4
    assert sum(bell_feed._live(r, now) for r in pp[1]) == len(pp[1])                       # every fixture line is open and not started
    assert all(bell_feed.row_key(r).startswith("cs2|prizepicks|") for r in pp[1])
    assert bell_feed.pass_once(server, now) == []                                          # baseline after a start
    s = iso(datetime.now(timezone.utc) + timedelta(hours=4))
    seeded.rows += [row(f"pp:80{i}", "prizepicks", f"newp{i}", "Halcyon", "Norrland", 20.5 + i, "More", 0.66 + i / 100, 902, s) for i in range(5)]
    seeded.feed_ok["underdog"] = False
    seeded.seed(seeded.rows[-5:])
    server._GB.clear()                                                                      # the next board read rebuilds (5 s copies)
    server._RESULTS.clear()
    got = bell_feed.pass_once(server, now + 130)
    assert len(got) == 1 and (got[0]["sport"], got[0]["book"], got[0]["n"]) == ("cs2", "prizepicks", 5), got
    assert got[0]["best"][0]["player"] == "newp4" and got[0]["best"][0]["p"] == 0.70 and got[0]["bplus"] >= 1, got[0]
    assert [d["id"] for d in bell_feed.recent_drops(["cs2"], now + 140)] == [got[0]["id"]]


def seed_settled(user="a-member"):
    """One tracked CS2 leg that settled an hour ago (a hit), straight into the store as Track and the settler write it."""
    from datetime import datetime, timedelta, timezone
    import workspace_api
    st, m = workspace_api.store(), workspace_api.member_key("whop:" + user)
    now = datetime.now(timezone.utc)
    t, s = (now - timedelta(hours=6)).isoformat(timespec="seconds"), (now - timedelta(hours=1)).isoformat(timespec="seconds")
    payload = json.dumps({"player": "vargo", "stat_label": "Kills", "period_label": "Maps 1-2", "platform_label": "Underdog", "grade": "B",
                          "displayed_p": 0.612, "scout_side": "over", "on_side": True})

    def op(con):
        con.execute("INSERT INTO slips(slip_id, member, tracked_at, platform, entry_type, sports, legs, rules_version, checks, scratch) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)", ("s1", m, t, "underdog", "standard", '["cs2"]', 2, "r1", "null", 0))
        con.execute("INSERT INTO receipts(receipt_id, member, slip_id, leg_no, tracked_at, sport, platform, row_id, offer_rev, side, line, "
                    "line_type, pick_id, forecast_id, match_slug, match_id, match_key, nick, prop, scope, start_utc, model_version, scratch, payload, settle_key) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("s1-r0", m, "s1", 0, t, "cs2", "underdog", "ud:1", "rev1", "over", 38.5, "standard", 1000, "f0", "match-s1", None, "hltv-s1",
                     "vargo", "kills", "12", None, "perf", 0, payload, None))
        con.execute("INSERT INTO settlements(receipt_id, revision, result, actual, recorded_at) VALUES(?,?,?,?,?)", ("s1-r0", 1, "hit", 41.0, s))
        st._bump(con, m)
    st.submit(op)


def seed_pending(user="a-member"):
    """review M4: one open tracked leg on the fixture's PrizePicks brandr offer (pp:7002, now at 34.5), tracked at 33.5: the offer
    still lists under the same id at another line, so the bell shows the recheck item."""
    from datetime import datetime, timedelta, timezone
    import workspace_api
    st, m = workspace_api.store(), workspace_api.member_key("whop:" + user)
    t = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
    payload = json.dumps({"player": "brandr", "stat_label": "Kills", "period_label": "Maps 1-2", "platform_label": "PrizePicks", "grade": "B",
                          "displayed_p": 0.59, "scout_side": "under", "on_side": True})

    def op(con):
        con.execute("INSERT INTO slips(slip_id, member, tracked_at, platform, entry_type, sports, legs, rules_version, checks, scratch) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)", ("s2", m, t, "prizepicks", "power", '["cs2"]', 2, "r1", "null", 0))
        con.execute("INSERT INTO receipts(receipt_id, member, slip_id, leg_no, tracked_at, sport, platform, row_id, offer_rev, side, line, "
                    "line_type, pick_id, forecast_id, match_slug, match_id, match_key, nick, prop, scope, start_utc, model_version, scratch, payload, settle_key) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("s2-r0", m, "s2", 0, t, "cs2", "prizepicks", "pp:7002", "rev0", "under", 33.5, "standard", 1001, "f1", "match-s2", None, "hltv-s2",
                     "brandr", "kills", "12", None, "perf", 0, payload, None))
        st._bump(con, m)
    st.submit(op)


MOVED_EDGE = """(() => { const H = GraderBell(), r = H.records.find(r => r.sport === 'cs2' && r.offer.platform === 'prizepicks' && r.offer.offer_id === 'pp:7002');
  return r ? {line: r.offer.line, edge: H.edge(r)} : null; })()"""


def moved_matches_the_board(p):
    """The moved item names the new line and prints exactly the board's own Edge value for that row (or none when the board has none)."""
    got = p.evaluate(MOVED_EDGE)
    assert got and got["line"] == 34.5, got
    text = p.locator("#sc-bell .sc-bi--moved").first.text_content()
    assert "brandr Under 33.5 Kills · line now 34.5" in text and "line moved, recheck" in text, text
    e = got["edge"]
    if e:
        v = e["v"]
        fig = ("+" if v > 0 else "\u2212" if v < 0 else "\u00b1") + f"{abs(v):.1f}" + (" pts vs break-even" if e["kind"] == "pts" else "% EV")
        assert fig in text, (fig, text)
    else:
        assert "break-even" not in text and "% EV" not in text, text
    return text


def test_desktop_every_item_kind_opens_its_row(browser, seeded, monkeypatch):
    """A returning member with a saved view (CS2, B or better) and a starred player: a settled pick, Pick of the Day, the saved view's
    new line, the starred player's new line and a board drop that matches the view each show with Grader's number; the drop that
    matches is counted (a drop that matches nothing stays quiet); each opens its row or view."""
    import league_ready
    import server
    import workspace_api
    from datetime import datetime, timedelta, timezone
    from tests.workspace_fixture import iso, row
    flags(monkeypatch)
    seed_settled()
    seed_pending()
    c, p = member(browser, seeded, DESK, init=BASELINE_DONE + "if(!sessionStorage.getItem('bt')){sessionStorage.setItem('bt','1');"
                  + BELL_BASELINE + "}")
    try:
        board(p, seeded)
        pk = p.evaluate("(() => { const H = GraderBell(), r = H.records.find(r => r.player.name === 'brandr' && r.sport === 'cs2'); return H.playerKey(r); })()")
        m = workspace_api.member_key("whop:a-member")
        st = workspace_api.store()
        cur = st.get_state(m)
        res = st.put_state(m, cur["rev"], {"prefs": {**(cur.get("prefs") or {}), "researchHub": {
            "alerts": [{"id": "a1", "name": "CS2 B or better", "filters": {"sport": "cs2", "minGrade": "B"}}], "watch": [pk]}}})
        assert res["ok"], res
        p.reload()
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_function("!!window.scoutBell && GraderBell().alerts.length === 1 && GraderBell().watch.length === 1", timeout=20000)
        p.evaluate("scoutBell.refresh()")                                                   # first sight of the starred player: a baseline
        p.wait_for_timeout(500)
        # a new batch: brandr (starred) gets a new graded line; it matches the saved view too
        s = iso(datetime.now(timezone.utc) + timedelta(hours=4))
        new = [row("pp:8101", "prizepicks", "brandr", "Norrland", "Halcyon", 9.5, "More", 0.664, 900, s, prop="hs", scope="12")]
        new += [row(f"pp:82{i}", "prizepicks", f"qq{i}", "Vanta", "Kestrel Five", 10.5, "Less", 0.52, 903, s) for i in range(4)]
        seeded.rows += new
        seeded.seed(new)
        server._GB.clear()
        server._RESULTS.clear()
        league_ready.reset()               # the finished CS2 answer is kept 20 s and no worker makes the next one here: a read now builds it
        press(p, ".sc-v3-bar .sc-nav [data-v3-nav=board]", False)
        p.evaluate("document.querySelector('[data-hub=refresh]') ? document.querySelector('[data-hub=refresh]').click() : null")
        p.wait_for_function("GraderBell().records.some(r => r.offer.offer_id === 'pp:8101' || String(r.offer.offer_id).endsWith('8101'))", timeout=30000)
        keys = p.evaluate("GraderBell().records.filter(r => r.sport === 'cs2' && r.offer.platform === 'prizepicks' && /8101$|82[0-3]$/.test(String(r.offer.offer_id)))")
        assert len(keys) == 5, len(keys)
        p.wait_for_function("GraderBell().notices.length >= 1", timeout=20000)
        p.evaluate("scoutBell.refresh()")                                                   # view + starred items kept on this device
        p.wait_for_function("key => JSON.parse(localStorage.getItem(key)).items.length >= 1", arg=BELL_KEY, timeout=10000)
        bell_feed.record_drop("cs2", "prizepicks", keys, time.time())                       # what the background pass stores
        p.reload()                                                                          # the bell doc is read again (5 min cadence)
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_function("(() => { const n = document.querySelector('[data-v3-bell] .sc-bellbtn__n'); return n && !n.hidden; })()", timeout=15000)
        bell_open(p, False)
        p.wait_for_function("document.querySelectorAll('#sc-bell .sc-bi--drop').length === 1", timeout=15000)
        kinds = p.evaluate("[...document.querySelectorAll('#sc-bell .sc-bi')].map(a => a.className.match(/sc-bi--(\\w+)/)[1])")
        for k in ("settled", "potd", "drop", "moved"):
            assert k in kinds, (k, kinds)
        moved_matches_the_board(p)
        p.locator("#sc-bell .sc-bi--moved").first.scroll_into_view_if_needed()
        shot(p, "desktop-bell-moved")
        p.evaluate("document.querySelector('#sc-bell .sc-bell__list').scrollTop = 0")
        assert kinds.count("view") + kinds.count("follow") == 1, kinds                        # brandr's new line: starred and in the view, shown once                        # brandr's new line: starred and in the view, shown once
        text = p.locator("#sc-bell .sc-bell__list").text_content()
        assert "vargo Over 38.5 Kills went Over (41)" in text and "Tracked at 38.5 on Underdog" in text, text
        assert "Your view · CS2 B or better" in text or "Starred player · new line" in text, text
        drop = p.locator("#sc-bell .sc-bi--drop").first.text_content()
        assert "5 new CS2 lines" in drop and "match CS2 B or better" in drop and "brandr Over 9.5" in drop and "66.4%" in drop, drop
        assert p.evaluate("document.querySelector('#sc-bell .sc-bi--drop').classList.contains('is-new')")      # matched: counted
        for bad in ("NaN", "undefined", "null", "0.0%", "[object"):
            assert bad not in text, bad
        shot(p, "desktop-bell-all-kinds")
        # each opens its row or view
        p.locator("#sc-bell .sc-bi--follow .sc-bi__t, #sc-bell .sc-bi--view .sc-bi__t").first.click()
        p.wait_for_function("window.scoutTour.cardOpen()", timeout=15000)
        assert "brandr" in p.locator("#hub-detail").text_content()
        p.keyboard.press("Escape")
        p.wait_for_function("!window.scoutTour.cardOpen()", timeout=10000)
        bell_open(p, False)
        p.locator("#sc-bell .sc-bi--settled .sc-bi__t").first.click()
        p.wait_for_function("location.hash.indexOf('#/picks') === 0", timeout=10000)
        assert not p.errors, p.errors
    finally:
        c.close()


PROBE = "(() => { const t = window.scoutPageTours, id = t.page(); return {page: id, steps: id ? t.steps(id) : [], all: Object.fromEntries(Object.keys(t.tours).map(k => [k, t.steps(k)]))}; })()"


def test_which_page_tours_show_on_this_build(browser, seeded, monkeypatch):
    """The pages main has today: Board, Card, By game, Lines differ, EV. What each detects and which steps it can show (a step whose
    element is not on the page is skipped). The Card tour explains the test line, Splits and Evidence, runs to Done and leaves the member's card open. The research panes
    (Games cards, Community, Gaps, Splits, Pricing) carry the other steps; they show once that UI lands with these selectors."""
    flags(monkeypatch)
    c, p = member(browser, seeded, DESK)
    seen = {}
    try:
        board(p, seeded)
        seen["board"] = p.evaluate(PROBE)
        p.locator(ROW + " .h-player, " + ROW + " [data-hub='open']").first.click()
        p.wait_for_function("window.scoutTour.cardOpen()", timeout=15000)
        p.wait_for_timeout(800)
        seen["card"] = p.evaluate(PROBE)
        if seen["card"]["steps"]:
            press(p, ".sc-v3-bar [data-v3-help]", False)
            press(p, '#sc-help [data-help="page"]', False)
            steps = walk_page_tour(p, False, "desktop-card")
            press(p, ".sc-tour__card [data-tour=finish]", False)
            p.wait_for_selector(".sc-tour", state="hidden")
            assert p.evaluate("window.scoutTour.cardOpen()"), "the card the member had open stays open"
            seen["card"]["ran"] = steps
        p.keyboard.press("Escape")
        p.wait_for_function("!window.scoutTour.cardOpen()", timeout=10000)
        for name, hash_ in (("bygame", "#/games"), ("differ", "#/board"), ("ev", "#/ev")):
            p.goto(seeded.url + "/" + hash_)
            p.wait_for_function("!!window.scoutPageTours", timeout=30000)
            p.wait_for_timeout(1500)
            if name == "differ":
                p.evaluate("document.getElementById('hub-diff').click()")                   # the Lines differ filter (the shell's Edge strip presses it)
                p.wait_for_timeout(800)
            seen[name] = p.evaluate(PROBE)
            if seen[name]["steps"]:
                shot(p, f"desktop-page-{name}")
        print("PAGE-TOURS", json.dumps({k: {kk: v[kk] for kk in ("page", "steps", "ran") if kk in v} for k, v in seen.items()}))
        assert seen["board"]["page"] == "board" and seen["board"]["steps"] == ["filters", "row", "grade", "add"]
        # By game includes the research builder once its real control is on this page.
        assert (seen["card"]["page"], seen["card"]["steps"], seen["card"].get("ran")) == ("card", ["stepper", "split", "evidence"], ["stepper", "split", "evidence"]), seen["card"]
        assert (seen["bygame"]["page"], seen["bygame"]["steps"]) == ("games", ["card", "props", "build"]), seen["bygame"]
        assert (seen["differ"]["page"], seen["differ"]["steps"]) == ("discrepancies", ["pair", "chance", "payout"]), seen["differ"]
        assert (seen["ev"]["page"], seen["ev"]["steps"]) == ("ev", ["fair"]), seen["ev"]
        assert not p.errors, p.errors
    finally:
        c.close()


def test_phone_refresh_keeps_unchanged_moved_row_and_replaces_expired_move(webkit, seeded, monkeypatch):
    """A late reply or periodic refresh must not detach an in-progress tap/scroll."""
    flags(monkeypatch)
    seed_pending()
    c, p = member(webkit, seeded, PHONE, phone=True, init=BASELINE_DONE + BELL_BASELINE)
    try:
        board(p, seeded)
        bell_open(p, True)
        p.wait_for_selector("#sc-bell .sc-bi--moved")
        moved_matches_the_board(p)
        kept = p.evaluate("""() => {
          const sel = '#sc-bell .sc-bi--moved', el = document.querySelector(sel);
          const btn = el.querySelector('[data-bell-go]');
          btn.focus({preventScroll:true});
          for (let i = 0; i < 3; ++i) window.scoutBell.refresh();
          return el === document.querySelector(sel) && el.isConnected && document.activeElement === btn;
        }""")
        assert kept
        moved_matches_the_board(p)
        p.evaluate("""() => {
          const original = window.GraderBell;
          window.GraderBell = () => {
            const h = original();
            return {...h, records:h.records.filter(r => !r.offer || r.offer.offer_id !== 'pp:7002')};
          };
          window.scoutBell.refresh();
        }""")
        assert "brandr Under 33.5 Kills" not in p.locator("#sc-bell .sc-bell__list").inner_text()
        assert not p.errors, p.errors
    finally:
        c.close()


def test_phone_tour_paints_clear_through_reflow(webkit, seeded, monkeypatch):
    flags(monkeypatch)
    context, p = member(webkit, seeded, PHONE, phone=True, init=BASELINE_DONE + BELL_BASELINE)
    try:
        board(p, seeded)
        press(p, ".sc-v3-bar [data-v3-help]", True)
        p.evaluate("""() => {
          window.framesSeen = 0;
          window.clashes = [];
          function check() {
            const card = document.querySelector('.sc-tour:not([hidden]) .sc-tour__card[data-step=filters]:not([aria-busy])');
            if (card) {
              const a = card.getBoundingClientRect();
              const b = document.querySelector('.sc-tour__spot').getBoundingClientRect();
              if (b.width && b.height && a.left < b.right - 1 && a.right > b.left + 1 &&
                  a.top < b.bottom - 1 && a.bottom > b.top + 1 && clashes.length < 5)
                clashes.push([framesSeen, a.top, a.bottom, b.top, b.bottom]);
              framesSeen++;
            }
            window.checkFrame = requestAnimationFrame(check);
          }
          check();
        }""")
        press(p, '#sc-help [data-help="page"]', True)
        p.wait_for_function("framesSeen > 1")
        p.wait_for_timeout(450)
        # Text metrics change late when a font settles. Force a second layout
        # pass while the overlay is visible and its buttons are actionable.
        p.add_style_tag(content="#sc-tour-b {font-size: 20px;line-height:1.8}")
        p.set_viewport_size({"width": 375, "height": 667})
        p.wait_for_timeout(500)
        assert not p.evaluate("clashes"), p.evaluate("clashes")
        p.evaluate("cancelAnimationFrame(checkFrame)")
        press(p, ".sc-tour__card [data-tour=next]", True)
        p.wait_for_selector(".sc-tour__card[data-step=row]")
        assert not p.errors, p.errors
    finally:
        context.close()
