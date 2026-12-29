"""community-1223 in a real browser on synthetic boards: one member builds and shares a slip, another adds it and reports it; the page asks
again only while it is on screen; it fits every size; the off switch leaves nothing. COMMUNITY_SHOTS=<folder> keeps the pictures."""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

import community_slips as cs
import server
import whop_auth
import workspace_listings as listings
from tests.test_research_views_browser import select_view
from tests.test_ui_v3_board_browser import PROD_FLAGS, ROW
from tests.test_upgrade_browser import browser, context, env, no_h_scroll  # noqa: F401
from tests.test_workspace_api import fresh

SHOTS = os.environ.get("COMMUNITY_SHOTS")
PHONE = {"width": 402, "height": 778}
APP = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 PropGraderApp/1.0"
NAMES = {"anna": "Anna Tester", "ben": "Ben Tester"}
API = "/api/upgrade/"


@pytest.fixture
def site(env, monkeypatch):
    for k in PROD_FLAGS + ("SCOUT_UI_V3",):
        monkeypatch.setenv(k, "1")
    for k in ("SCOUT_COMMUNITY_SLIPS", "SCOUT_RESEARCH_1220"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": "handle" + v[5:], "first": NAMES.get(v[5:], "Tester Person").split()[0], "ok": True}
                        if v and v.startswith("good-") else None)
    cs.reset()
    return env


def open_as(browser, site, user, size=PHONE, theme="dark", ua=None, path="/#all-sports"):
    if ua:
        c = browser.new_context(viewport=size, user_agent=ua, has_touch=True, is_mobile=True, device_scale_factor=2)
        for host in ("https://fonts.*/**", "https://a.espncdn.com/**"):
            c.route(host, lambda r: r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{user}", "url": site.url}])
    else:
        c = context(browser, site, size, user)
    c.add_init_script(f"try{{localStorage.setItem('scout-theme','{theme}')}}catch(e){{}}")
    p = c.new_page()
    p.errors, p.asked = [], []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.on("request", lambda r: p.asked.append(r.url) if r.method == "GET" and "community-slips" in r.url else None)
    p.set_default_timeout(20000)
    p.goto(site.url + path)
    p.wait_for_selector(ROW)
    p.wait_for_function("!!window.ScoutV3 && !!document.querySelector('.rx-bar')")
    return c, p


def shot(p, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(450)
        p.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


def ask(site, user, name, body=None):
    req = urllib.request.Request(site.url + API + name, data=json.dumps(body).encode() if body else None, method="POST" if body else "GET",
                                 headers={"Cookie": f"{whop_auth.COOKIE}=good-{user}", "Origin": site.url, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def offers(site, sport="cs2", app="underdog"):
    out = {}
    for r in ask(site, "anna", "board?sport=" + sport)["records"]:
        if r["offer"]["platform"] == app and r["state"]["kind"] == "ok" and r["market"]["line_type"] == "standard":
            out.setdefault(r["player"]["name"], {"sport": sport, "app": app, "id": r["offer"]["offer_id"], "side": r["scout"].get("side") or "over"})
    return out


def seed(site, user, *names, app="underdog", first=False):
    o = offers(site, app=app)
    ls = [o[n] for n in names]
    pre = ask(site, user, "community-slips", {"action": "preview", "legs": ls})
    return ask(site, user, "community-slips", {"action": "share", "legs": ls, "proof": pre["proof"], "first": first})["id"]


def fits(p, where):
    """No sideways scroll; every control of the feed and the open sheet can be hit by a thumb; text is at least 11 px; nothing is cut."""
    no_h_scroll(p)
    bad = p.evaluate("""() => { const out = [], seen = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
      for (const e of document.querySelectorAll('.cs button, dialog.cs-sheet[open] button, .cs-share')) {
        if (!seen(e)) continue;
        const r = e.getBoundingClientRect(), a = getComputedStyle(e, '::after'), grow = a.content !== 'none' && a.position === 'absolute' ? -2 * (parseFloat(a.top) || 0) : 0;
        if (r.height + Math.max(0, grow) < 43.5) out.push(['low', e.className || e.textContent, r.height]);
        if (r.right > innerWidth + 1 && !e.closest('.cs-tabs')) out.push(['wide', e.className, r.right]);
      }
      for (const e of document.querySelectorAll('.cs *, dialog.cs-sheet[open] *')) {
        if (!seen(e) || ![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
        const s = parseFloat(getComputedStyle(e).fontSize); if (s < 11) out.push(['small', e.className, s]);
      }
      return out.slice(0, 8); }""")
    assert not bad, (where, bad)


def add_two(p):
    p.wait_for_selector("#hub-platform [data-id=underdog], [data-hub=book][data-id=underdog]", state="attached")
    p.evaluate("(document.querySelector('#hub-platform [data-id=underdog]')||document.querySelector('[data-hub=book][data-id=underdog]')).click()")
    for who in ("vargo", "orlo"):
        p.locator("#hub-rows tr[data-record]").filter(has_text=who).first.locator("[data-hub=add]").first.click()
    p.wait_for_timeout(200)


def open_slip(p):
    p.evaluate("document.querySelector('[data-hub=studio-open][data-id=slip],[data-hub=section][data-id=studio]').click()")
    tab = p.locator("[role=tab][data-hub=studio-tab][data-id=slip]")
    tab.click()
    p.wait_for_selector("#hub-studio-body .u-leg")


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_private_demo_checks_and_shares_without_public_link_or_report(browser, site, monkeypatch, width):
    from tests.test_demo_workspace_1229 import DEMO, SESSION

    normal = whop_auth.session
    monkeypatch.setattr(whop_auth, "session", lambda v: dict(SESSION) if v == "good-" + DEMO else normal(v))
    monkeypatch.setenv("SCOUT_TOUR", "0")
    monkeypatch.setenv("SCOUT_MY_SPORTS_ASK", "0")
    sid = seed(site, "anna", "vargo", "orlo")
    ctx, p = open_as(browser, site, DEMO, size={"width": width, "height": 805})
    try:
        writes = []
        p.on("request", lambda req: writes.append(req.post_data_json)
             if req.method == "POST" and "community-slips" in req.url else None)
        select_view(p, "community")
        card = p.locator(f".cs-card[data-slip='{sid}']")
        card.wait_for()
        assert "Private demo" in p.locator(".cs-head").inner_text()
        assert not p.locator("[data-cs=copy]").count()
        card.locator("[data-cs=add]").click()
        p.wait_for_function("document.querySelector('.cs-card [data-cs=add]').textContent==='On your slip'")
        card.locator("[data-cs=like]").click()
        p.wait_for_function("document.querySelector('.cs-card [data-cs=like]').getAttribute('aria-pressed')==='true'")
        card.locator("[data-cs=menu]").click()
        sheet = p.locator("dialog.cs-sheet")
        sheet.locator("[data-reason=spam]").wait_for()
        assert "No report goes to staff" in sheet.inner_text() and not sheet.locator("[data-cs=copy-chosen]").count()
        sheet.locator("[data-reason=spam]").click()
        card.wait_for(state="detached")
        open_slip(p)
        p.wait_for_selector("#hub-studio-body [data-u=track]:not([disabled])")
        button = p.locator("#hub-studio-body [data-cs-share=slip]")
        assert "Share in demo" in button.inner_text()
        button.click()
        sheet.locator(".cs-card .cs-leg").first.wait_for()
        assert "Private preview" in sheet.inner_text()
        fits(p, "private preview")
        sheet.locator("[data-cs=share]").click()
        sheet.locator("[data-cs=see]").wait_for()
        assert "Only this workspace" in sheet.inner_text() and not sheet.locator("[data-cs=copy-shared]").count()
        sheet.locator("[data-cs=see]").click()
        own = p.locator(".cs-card[data-slip^='demo-']")
        own.wait_for()
        assert "cslip=" not in p.url and not own.locator("[data-cs=copy]").count()
        fits(p, "private share")
        assert all(w["demo_private"] is True for w in writes)
        assert {"share", "preview", "report", "like"} <= {w["action"] for w in writes}
        assert not p.errors and site_slips(site) == [sid]
        public = ask(site, "ben", "community-slips")
        assert not public["likes"] and [s["id"] for s in public["slips"]] == [sid]
    finally:
        ctx.close()


def test_build_share_see_add_report(browser, site):
    ca, a = open_as(browser, site, "anna", ua=APP)
    try:
        add_two(a)
        open_slip(a)
        a.wait_for_selector("#hub-studio-body [data-u=track]:not([disabled])")                      # the slip is checked: its last repaint
        a.locator("#hub-studio-body [data-cs-share=slip]").wait_for()
        a.evaluate("document.querySelector('#hub-studio-body [data-cs-share=slip]').scrollIntoView({block:'center'})")
        shot(a, "j1-slip")
        a.locator("#hub-studio-body [data-cs-share=slip]").click()                                  # tap 1: exactly what others will see
        sheet = a.locator("dialog.cs-sheet")
        sheet.locator(".cs-card .cs-leg").first.wait_for()
        text = sheet.inner_text()
        assert "vargo" in text and "orlo" in text and "Member " in text and "Tester" not in text and site_slips(site) == []
        shot(a, "j2-confirm")
        fits(a, "confirm")
        sheet.locator("[data-csf=first]").check()
        assert "Anna" in sheet.locator(".cs-who").inner_text()
        sheet.locator("[data-cs=share]").click()                                                    # tap 2 shares
        sheet.locator("[data-cs=see]").wait_for()
        shot(a, "j3-shared")
        sheet.locator("[data-cs=see]").click()
        mine = a.locator(".cs-feed .cs-card:not(.cs-ours)")
        mine.first.wait_for()
        assert mine.count() == 1 and "Anna" in mine.inner_text()
        shot(a, "j4-in-feed")
        assert not a.errors
    finally:
        ca.close()
    sid, = site_slips(site)
    server_side = ask(site, "ben", "community-slips")["slips"][0]
    cb, b = open_as(browser, site, "ben")
    try:
        select_view(b, "community")
        card = b.locator(f".cs-card[data-slip='{sid}']")
        card.wait_for()
        words = card.inner_text()
        for leg in server_side["legs"]:
            assert leg["player"] in words and str(leg["line"]) in words
            if "chance" in leg:
                assert f"{100 * leg['chance']:.1f}%" in words
        assert "Tester" not in b.locator(".cs").inner_text()
        card.locator("[data-cs=add]").click()
        b.wait_for_function("document.querySelector('.cs-card [data-cs=add]').textContent==='On your slip'")
        card.locator("[data-cs=like]").click()
        b.wait_for_function("document.querySelector('.cs-card [data-cs=like]').getAttribute('aria-pressed')==='true'")
        shot(b, "j5-added")
        card.locator("[data-cs=menu]").click()
        b.locator("dialog.cs-sheet [data-reason=spam]").wait_for()
        shot(b, "j6-report")
        fits(b, "options")
        b.locator("dialog.cs-sheet [data-reason=spam]").click()
        card.wait_for(state="detached")
        shot(b, "j7-after-report")
        assert ask(site, "ben", "community-slips")["slips"] == [] and site_slips(site) == [sid]      # gone for this member only
        open_slip(b)
        assert b.locator("#hub-studio-body .u-leg").count() == 2                                     # the picks stay on the slip they added them to
        assert not b.errors
    finally:
        cb.close()


def site_slips(site):
    cs._state().feed = None                                                                      # not the copy of up to 3 seconds ago
    return [s["id"] for s in ask(site, "someone", "community-slips")["slips"]]


@pytest.mark.parametrize("name,size,theme,ua", [
    ("402app-dark", PHONE, "dark", APP), ("402app-light", PHONE, "light", APP), ("402-dark", {"width": 402, "height": 700}, "dark", None),
    ("402-light", {"width": 402, "height": 700}, "light", None),
    ("320-light", {"width": 320, "height": 568}, "light", None), ("320-dark", {"width": 320, "height": 568}, "dark", None),
    ("768-dark", {"width": 768, "height": 1024}, "dark", None), ("1440-dark", {"width": 1440, "height": 900}, "dark", None),
    ("1440-light", {"width": 1440, "height": 900}, "light", None)], ids=lambda v: v if isinstance(v, str) and len(v) < 14 else "")
def test_the_feed_fits(browser, site, name, size, theme, ua):
    seed(site, "u1", "vargo", "orlo")
    seed(site, "u2", "vargo", "orlo", "brandr", first=True)
    sid = seed(site, "u3", "vargo", "orlo", app="prizepicks", first=True)
    for u in ("u4", "u5"):
        ask(site, u, "community-slips", {"action": "like", "slip": sid})
    cs._state().feed = None
    c, p = open_as(browser, site, "ben", size, theme, ua)
    try:
        tab = p.locator(".rx-tabs [data-rx=pane][data-rid=community]")
        assert tab.is_visible() and p.locator(".rx-tabs [data-rx=pane][data-rid=form]").is_visible()            # one tap away at every width
        tab.click()
        p.wait_for_function("document.querySelectorAll('.cs-feed .cs-card').length===3")
        shot(p, "feed-" + name)
        fits(p, name)
        tops = p.evaluate("""() => { const m = document.querySelector('.rx-bar').getBoundingClientRect(); return [...document.querySelectorAll('.rx-bar button')]
          .filter(b => b.getClientRects().length).map(b => b.getBoundingClientRect()).map(r => [r.left, r.right, r.top, r.bottom]); }""")
        for i, x in enumerate(tops):
            for y in tops[i + 1:]:
                assert x[1] <= y[0] + 1 or y[1] <= x[0] + 1 or x[3] <= y[2] + 1 or y[3] <= x[2] + 1, (name, "tabs overlap", x, y)
        p.locator(f".cs-card[data-slip='{sid}'] [data-cs=menu]").scroll_into_view_if_needed()
        shot(p, "feed2-" + name)
        assert not p.errors
    finally:
        c.close()


def test_the_owner_stops_a_member_and_allows_it_again(browser, site, monkeypatch):
    monkeypatch.setenv("SPORTS_UI_ALLOW", server.sports_allow_id("boss"))
    sid = seed(site, "anna", "vargo", "orlo")
    c, p = open_as(browser, site, "boss", ua=APP)
    sheet, card = p.locator("dialog.cs-sheet"), p.locator(f".cs-card[data-slip='{sid}']")
    try:
        select_view(p, "community")
        card.locator("[data-cs=menu]").click()
        sheet.locator("[data-cs=stop]").wait_for()
        fits(p, "owner options")
        shot(p, "owner-options")
        sheet.locator("[data-cs=stop]").click()
        p.wait_for_function("[...document.querySelectorAll('.u-toast')].some(t => t.textContent.includes('can no longer share'))")
        with pytest.raises(urllib.error.HTTPError) as no:
            ask(site, "anna", "community-slips", {"action": "preview", "legs": list(offers(site).values())[:2]})
        assert no.value.code == 403 and json.load(no.value)["message"] == "The owner has turned off sharing for you."
        ask(site, "anna", "community-slips", {"action": "delete", "slip": sid})                  # no slip of theirs is left
        p.locator(".cs-tabs [data-v=review]").click()
        p.locator(".cs-end [data-cs=allow]").wait_for()
        shot(p, "owner-stopped")
        fits(p, "stopped members")
        p.locator(".cs-end [data-cs=allow]").click()
        p.locator(".cs-end [data-cs=allow]").wait_for(state="detached")
        assert seed(site, "anna", "vargo", "orlo") and not p.errors
    finally:
        c.close()


def test_no_frame_around_a_sheets_title(browser, site):
    """The title takes the focus when a sheet opens, so that a screen reader starts there. The page's own focus ring was drawn around it: in
    Safari after every tap, in Chromium when the sheet was opened with a key."""
    sid = seed(site, "u1", "vargo", "orlo", first=True)
    c, p = open_as(browser, site, "ben", {"width": 402, "height": 700})
    look = """() => { const h = document.activeElement, s = getComputedStyle(h); return [h.id, h.matches(':focus-visible'), s.outlineStyle]; }"""
    try:
        select_view(p, "community")
        menu = p.locator(f".cs-card[data-slip='{sid}'] [data-cs=menu]")
        menu.wait_for()
        for name, opener in (("menu", menu), ("empty-slip", p.locator(".rx-share-slip"))):
            opener.focus()
            p.keyboard.press("Enter")
            p.locator("dialog.cs-sheet #cs-title").wait_for()
            shot(p, f"title-{name}")
            assert p.evaluate(look) == ["cs-title", True, "none"], name
            p.locator("dialog.cs-sheet [data-cs=close]").last.click()
            p.locator("dialog.cs-sheet").wait_for(state="detached")
        menu.focus()
        p.keyboard.press("Enter")
        p.locator("dialog.cs-sheet #cs-title").wait_for()
        p.keyboard.press("Tab")                                                                 # every control of the sheet keeps its ring
        assert p.evaluate(look)[1:] == [True, "solid"]
    finally:
        c.close()


def toast(p):
    p.wait_for_function("[...document.querySelectorAll('.u-toast')].some(t => t.textContent.trim())")
    return " ".join(" ".join(t.split()) for t in p.locator(".u-toast").all_inner_texts() if t.strip())


def app_changed(p, monkeypatch, *names, replacement="only", wait=True):
    """The app has these players one higher since the last full board: members' board has that row to look at only (workspace_listings), and
    the server says so about a shared pick. On NBA and NFL this is every moved line until the next full board."""
    real = cs._leg_now
    at = int(time.time()) - 2
    view = {"cards": {}, "stop": at + listings.FRESH}

    def leg_now(leg, *a):
        if leg["player"] not in names:
            return real(leg, *a)
        state = {"st": "moved", "now": leg["line"] + 1, "wait": wait}
        if replacement != "reused":
            state["nid"] = "i-" + leg["player"]
        return state

    def board(route):
        if "/board-first" in route.request.url:                    # the small first page: the whole board follows and says what moved
            return route.fallback()
        r = route.fetch(headers={k: v for k, v in route.request.headers.items() if k != "if-none-match"})
        d = r.json()
        for x in list(d["records"]):
            if x["player"]["name"] in names and x["offer"]["platform"] == "underdog":
                if replacement in ("missing", "reused"):
                    continue
                y = json.loads(json.dumps(x))
                rid = "i-" + x["player"]["name"]
                y["offer"].update(offer_id=rid, line=x["offer"]["line"] + (2 if replacement == "different" else 1),
                                  revision="moved-" + rid, seen_at=listings._iso(at))
                y.update(key=y["key"] + "-i", inventory_only=True, inventory_until=at if replacement == "expired" else view["stop"],
                         view_only=True, research_only=True, slip_ok=False)
                if replacement == "undated":
                    y.pop("inventory_until")
                y["scout"].update(side=None, p_side=None, grade=None, units=0, read_rev="line-only")
                y["player"].setdefault("role", "")
                view["cards"]["underdog", rid] = (listings._dump(y), b"[]")
                i = d["records"].index(x)
                if replacement == "only":
                    d["records"][i] = y
                else:
                    d["records"].insert(i + (1 if replacement == "last" else 0), y)
        route.fulfill(response=r, body=json.dumps(d))

    def line(route):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(route.request.url).query)
        key = query["book"][0], query["id"][0]
        if key not in view["cards"]:
            return route.fallback()
        status, data = listings.line(view, *key)
        route.fulfill(status=status, body=data, content_type="application/json")

    monkeypatch.setattr(cs, "_leg_now", leg_now)
    cs._state().feed = None
    p.route("**/api/upgrade/board*", board)
    p.route("**/api/upgrade/line?*", line)
    p.reload()
    p.wait_for_selector(ROW)
    p.wait_for_function("!!window.ScoutV3 && !!document.querySelector('.rx-bar')")


def test_a_slip_whose_lines_the_app_changed_says_when_they_can_be_added(browser, site, monkeypatch):
    sid = seed(site, "u1", "vargo", "orlo")
    c, p = open_as(browser, site, "ben", ua=APP)
    try:
        app_changed(p, monkeypatch, "vargo", "orlo")
        select_view(p, "community")
        card = p.locator(f".cs-card[data-slip='{sid}']")
        card.wait_for()
        words = card.inner_text()
        assert "now 39.5" in words and "now 34.5" in words and "Lines changed" in words
        assert "Add to my slip" not in words and "closed" not in words and "Off the board" not in words
        fits(p, "changed lines")
        card.locator("[data-cs=add]").click()
        assert toast(p) == "vargo is now 39.5, orlo is now 34.5. The new lines can be added after the next board update."
        shot(p, "changed-lines")
        with p.expect_response("**/api/upgrade/line?*id=i-vargo*") as detail:
            card.locator("[data-cs=leg]").first.click()                                         # the pick itself still opens its line of now
        assert detail.value.ok and detail.value.json()["record"]["offer"]["line"] == 39.5
        p.locator("#hub-card:visible").wait_for()
        assert "39.5" in p.locator("#hub-card").inner_text() and not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("order", ["first", "last"])
def test_community_leg_opens_only_the_linked_replacement_in_either_order(browser, site, monkeypatch, order):
    sid = seed(site, "u1", "vargo", "orlo")
    c, p = open_as(browser, site, "ben", ua=APP)
    try:
        app_changed(p, monkeypatch, "vargo", replacement=order)
        select_view(p, "community")
        leg = p.locator(f".cs-card[data-slip='{sid}'] [data-cs=leg][data-st=moved]")
        with p.expect_response("**/api/upgrade/line?*id=i-vargo*") as detail:
            leg.click()
        assert detail.value.ok and detail.value.json()["record"]["offer"]["line"] == 39.5
        p.locator("#hub-card:visible").wait_for()
        assert "39.5" in p.locator("#hub-card").inner_text() and not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("replacement", ["missing", "expired", "undated", "different", "reused"])
def test_a_stale_community_link_cannot_substitute_the_old_line(browser, site, monkeypatch, replacement):
    sid = seed(site, "u1", "vargo", "orlo")
    c, p = open_as(browser, site, "ben", ua=APP)
    try:
        app_changed(p, monkeypatch, "vargo", replacement=replacement)
        select_view(p, "community")
        card = p.locator(f".cs-card[data-slip='{sid}']")
        card.wait_for()
        opened = []
        p.on("request", lambda r: opened.append(r.url) if "/api/upgrade/line?" in r.url else None)
        card.locator("[data-cs=leg][data-st=moved]").click()
        p.wait_for_function("""() => !document.getElementById('hub-card').hidden ||
            Array.from(document.querySelectorAll('.u-toast')).some(t=>t.textContent.trim())""", timeout=3000)
        assert not p.locator("#hub-card").is_visible() and not opened
        assert "vargo’s updated line isn’t available" in toast(p) and not p.errors
    finally:
        c.close()


def test_community_add_cannot_copy_an_old_price_while_a_linked_line_is_missing(browser, site, monkeypatch):
    sid = seed(site, "u1", "vargo", "orlo")
    c, p = open_as(browser, site, "ben", ua=APP)
    try:
        app_changed(p, monkeypatch, "vargo", replacement="missing", wait=False)
        select_view(p, "community")
        p.locator(f".cs-card[data-slip='{sid}'] [data-cs=add]").click()
        assert toast(p).startswith("Added 1 pick to your slip.")
        open_slip(p)
        picks = p.locator("#hub-studio-body .u-leg")
        assert picks.count() == 1 and "orlo" in picks.inner_text().lower() and not p.errors
    finally:
        c.close()


def test_a_slip_with_one_changed_line_adds_the_others(browser, site, monkeypatch):
    sid = seed(site, "u1", "vargo", "orlo")
    c, p = open_as(browser, site, "ben", ua=APP)
    try:
        app_changed(p, monkeypatch, "vargo")
        select_view(p, "community")
        button = p.locator(f".cs-card[data-slip='{sid}'] [data-cs=add]")
        button.get_by_text("Add to my slip", exact=True).click()
        assert toast(p).startswith("Added 1 pick to your slip. vargo is now 39.5. The new line can be added after the next board update.")
        shot(p, "one-changed-line")
        assert button.inner_text().strip() == "Line changed"                                    # the pick left cannot be added now: no button that refuses
        open_slip(p)
        assert p.locator("#hub-studio-body .u-leg").count() == 1 and not p.errors
    finally:
        c.close()


def test_held_grades_say_so_once_and_the_lines_stay_on_the_board(browser, site):
    sid = seed(site, "u1", "vargo", "orlo")
    for n in ("vargo", "orlo"):
        site.by(n).update(hltv_retry=True)
    fresh()
    st = cs._state()
    st.feed = None
    st.lines.clear()
    c, p = open_as(browser, site, "ben", ua=APP)
    try:
        select_view(p, "community")
        card = p.locator(f".cs-card[data-slip='{sid}']")
        card.wait_for()
        assert "Off the board" not in card.inner_text() and "Every pick closed" not in card.inner_text()
        card.get_by_text("Add to my slip", exact=True).click()
        assert toast(p) == "Nothing was added. The grade on this line is held (vargo, orlo)."
        shot(p, "held")
        assert not p.errors
    finally:
        c.close()


def test_the_start_stays_inside_a_card_without_buttons_on_the_narrowest_phone(browser, site):
    """the "Built by Prop Grader" slip has no like or link before its start time: at 320 px the time stood on the card's border"""
    seed(site, "u1", "vargo", "orlo")
    cs._state().feed = None
    c, p = open_as(browser, site, "ben", {"width": 320, "height": 640})
    try:
        p.locator(".rx-tabs [data-rid=community]").click()
        p.locator(".cs-card").first.wait_for()
        got = p.evaluate("""() => { const card = document.querySelector('.cs-card'), acts = card.querySelector('.cs-acts'), t = acts.querySelector('.cs-starts');
          for (const b of [...acts.children]) if (b !== t && !b.classList.contains('cs-add')) b.remove();
          const r = document.createRange(); r.selectNodeContents(t); return [r.getBoundingClientRect().left, card.querySelector('.cs-leg').getBoundingClientRect().left]; }""")
        assert got[0] >= got[1] - 1, got
        assert not p.errors
    finally:
        c.close()


def test_the_page_asks_again_only_while_it_is_on_screen(browser, site):
    seed(site, "u1", "vargo", "orlo")
    c, p = open_as(browser, site, "ben")
    try:
        p.clock.install()
        assert p.asked == []                                                                    # the board alone never reads the feed
        select_view(p, "community")
        p.locator(".cs-card").first.wait_for()
        n = len(p.asked)
        assert n >= 1
        p.clock.run_for(21000)
        p.wait_for_timeout(400)
        assert len(p.asked) == n + 1                                                            # once in 20 seconds
        p.evaluate("""() => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => true}); document.dispatchEvent(new Event('visibilitychange')); }""")
        p.clock.run_for(90000)
        p.wait_for_timeout(400)
        assert len(p.asked) == n + 1                                                            # phone locked: nothing
        p.evaluate("""() => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => false}); document.dispatchEvent(new Event('visibilitychange')); }""")
        p.wait_for_timeout(600)
        back = len(p.asked)
        assert back == n + 2                                                                    # back on screen: asked at once
        select_view(p, "board")
        p.clock.run_for(90000)
        p.wait_for_timeout(400)
        assert len(p.asked) == back
    finally:
        c.close()


def test_the_more_row_opens_the_tab(browser, site):
    c, p = open_as(browser, site, "ben", ua=APP)
    try:
        assert p.locator(".cs").count() == 0
        tab = p.locator(".rx-bar [data-rx=pane][data-rid=community]")
        assert tab.is_visible() and p.asked == []
        p.locator("[data-v3=more]:visible").first.click()
        row = p.locator(".sc-v3-more:not([hidden])").get_by_text("Community slips", exact=True)
        shot(p, "more")
        row.click()
        p.locator(".cs-feed").wait_for()
        p.locator(".sc-v3-more").wait_for(state="hidden")
        shot(p, "empty")
        assert "No open slips" in p.locator(".cs").inner_text() or p.locator(".cs-ours").count()   # never a blank page
        select_view(p, "board")
        p.locator(".cs-feed").wait_for(state="hidden")
        tab.tap()
        p.locator(".cs-feed").wait_for()
        assert p.asked
        assert not p.errors
    finally:
        c.close()


def test_the_button_stands_on_auto_build_and_on_an_open_tracked_slip(browser, site):
    """Auto-build and My picks share the same way: one tap opens the sheet with that slip's own picks."""
    c, p = open_as(browser, site, "ben", {"width": 1280, "height": 900})
    sheet = p.locator("dialog.cs-sheet")

    try:
        p.locator(".h-sidebar [data-id=studio]").evaluate("b => b.click()")
        p.locator("[role=tab][data-hub=studio-tab][data-id=build]").click()
        for sport in ("lol", "nba", "nfl"):
            box = p.locator(f"#hub-generation-sports input[value={sport}]")
            if box.count():
                box.uncheck(force=True)
        p.locator("#hub-generate").click()
        card = p.locator("#hub-generated .h-generated-card").first
        card.locator(".cs-share").wait_for()
        words = card.inner_text()
        card.locator(".cs-share").click()
        sheet.locator(".cs-card .cs-leg").first.wait_for()
        names = sheet.locator(".cs-leg strong").all_inner_texts()
        assert len(names) >= 2 and all(n in words for n in names) and sheet.locator("[data-cs=share]").is_enabled()
        sheet.locator("[data-cs=close]").first.click()
        sheet.wait_for(state="detached")
        p.goto(site.url + "/#all-sports")
        p.wait_for_selector(ROW)
        add_two(p)
        open_slip(p)
        p.wait_for_selector("#hub-studio-body [data-u=track]:not([disabled])")
        p.locator("#hub-studio-body [data-u=track]").first.click()
        p.wait_for_selector("#hub-studio-body .u-note.good")
        p.goto(site.url + "/#/picks")
        p.locator("#hub-picks-body .cs-share").first.wait_for()
        p.locator("#hub-picks-body .cs-share").first.click()
        sheet.locator(".cs-card .cs-leg").first.wait_for()
        assert sorted(sheet.locator(".cs-leg strong").all_inner_texts()) == ["orlo", "vargo"]
        assert site_slips(site) == [] and not p.errors                                          # nothing is shared before the second tap
    finally:
        c.close()


def test_off_leaves_nothing(browser, site, monkeypatch):
    monkeypatch.setenv("SCOUT_COMMUNITY_SLIPS", "0")
    c, p = open_as(browser, site, "ben")
    try:
        assert p.evaluate("typeof window.ScoutCommunity") == "undefined"
        assert not p.locator(".rx-tabs [data-rx=pane][data-rid=community]").is_visible()        # phone: Community is the old view, inside Explore
        p.locator("[data-v3=more]:visible").first.click()
        p.wait_for_selector(".sc-v3-more:not([hidden])")
        assert p.locator(".sc-v3-more").get_by_text("Community slips", exact=True).count() == 0
        p.keyboard.press("Escape")
        add_two(p)
        open_slip(p)
        assert p.locator(".cs-share, .cs, [data-v3x-community]").count() == 0
        assert p.asked == [] and not p.errors
        shot(p, "off")
    finally:
        c.close()
