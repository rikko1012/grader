"""What the iPhone app opens with for someone without a board (SCOUT_APP_TOUR): the opening screen, the way in, the tour and the app's own
plan step. First who gets which bytes from the real Handler, then the screens in WebKit, the engine the app runs on. No network."""
import json
import re
import threading
import time
from datetime import date
from html.parser import HTMLParser
from http.client import HTTPConnection
from urllib.parse import urlsplit

import pytest

import iphone_welcome
import legal
import plans
import reviews
import server
import tour_v2
import whop_auth
from tests.test_tour_v2_1222 import APPS, SPORTS
from tests.test_upgrade_gate import env  # noqa: F401

APP = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 PropGraderApp/1.0"
SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 Version/17.4 Mobile/15E148 Safari/604.1"
CODES = ("expired", "whop", "no_account", "failed")
SIZES = [(320, 568), (375, 647), (390, 763), (402, 778), (430, 839)]                  # what is left of the screen inside the app
LANDING = b"<html><title>the landing</title></html>"
REAL = whop_auth.session, whop_auth.cookie_valid, whop_auth.has_access, whop_auth.cookie_user                          # the shared fixture puts simple stand-ins in their place
F0 = {"step": 0, "calls": {}, "app": "", "k": 1, "mode": "", "sport": "all", "plan": "", "door": 0, "in": False}


@pytest.fixture
def site(env, monkeypatch):
    """A local server with real session cookies. `site.access[user]` is what Whop answers about a user."""
    for name in ("SCOUT_APP_TOUR", "SCOUT_IPHONE_WELCOME", "SCOUT_RESEARCH_1220", "SCOUT_PAY", "SCOUT_PAY_APP", "PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
    for name in ("SCOUT_UI_V3", "SCOUT_SEO"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("SESSION_SECRET", "only-for-this-test")
    env.access, env.asked = {}, []
    monkeypatch.setattr(iphone_welcome, "catalog", lambda: (SPORTS, tuple((*a, "app") for a in APPS)))
    monkeypatch.setattr(server, "landing_v3_page", lambda: LANDING)
    monkeypatch.setattr(whop_auth, "session", REAL[0])
    monkeypatch.setattr(whop_auth, "cookie_valid", REAL[1])
    monkeypatch.setattr(whop_auth, "cookie_user", REAL[3])
    for name in ("_ACCESS_CACHE", "_UNCLEAR", "_ENDED", "_CHECKING"):
        monkeypatch.setattr(whop_auth, name, {})
    monkeypatch.setattr(whop_auth, "_DUE", set())
    secure = whop_auth.set_cookie                          # this server speaks plain http: a renewed "Secure" cookie would not come back
    monkeypatch.setattr(whop_auth, "set_cookie", lambda *a: secure(*a).replace("; Secure", ""))
    monkeypatch.setattr(server, "_APPLE_CHECK_HITS", {})
    monkeypatch.setattr(whop_auth, "has_access", lambda user, force=False, last_known=None: env.asked.append(user) or env.access.get(user, False))
    monkeypatch.setattr(tour_v2, "_FAILED", {})
    return env


def cookie(ok, user="user_1", age=0):
    now = int(time.time())
    return whop_auth._sign({"u": user, "n": "Tester", "ok": ok, "chk": now - age, "exp": now + 86400})


def get(site, path="/", ua=APP, session=None, **headers):
    conn = HTTPConnection("127.0.0.1", urlsplit(site.base).port, timeout=20)
    try:
        conn.request("GET", path, headers={"Host": "propsgrader.com", "User-Agent": ua, **headers,
                                           **({"Cookie": f"{whop_auth.COOKIE}={session}"} if session else {})})
        r = conn.getresponse()
        return r.status, r.headers, r.read()
    finally:
        conn.close()


def _has_app_mode(body):
    """Match an HTML attribute. Shared styles and scripts also mention [data-app]."""
    class AppMarker(HTMLParser):
        enabled = False

        def handle_starttag(self, tag, attrs):
            if "data-app" in dict(attrs):
                self.enabled = True

    marker = AppMarker()
    marker.feed(body.decode("utf-8"))
    marker.close()
    return marker.enabled


def data_of(body):
    return json.loads(re.search(rb'<script type="application/json" id="pg-tour-data">(.*?)</script>', body, re.S)[1])


# ---------------------------------------------------------------- who gets it
def test_the_signed_out_app_gets_it_with_the_headers_of_before(site, monkeypatch):
    status, h, body = get(site)
    assert status == 200 and _has_app_mode(body) and b"Get started" in body and h.get_content_type() == "text/html"
    assert not re.search(rb"__[A-Z][A-Z_]+__|/\*TOUR_|<!--part:", body)
    assert b">Pay on Whop in your browser" in body and b">Pay here in the app<" in body        # each way to pay says where it happens
    monkeypatch.setenv("SCOUT_APP_TOUR", "0")
    old = get(site)[1]
    for name in ("Cache-Control", "Vary", "X-Robots-Tag", "Referrer-Policy", "Permissions-Policy", "X-Content-Type-Options", "Content-Type"):
        assert h.get_all(name) == old.get_all(name) and h[name], name
    assert h["Cache-Control"] == "private, no-store" and h["Referrer-Policy"] == "no-referrer" and "Set-Cookie" not in h
    monkeypatch.delenv("SCOUT_APP_TOUR")
    import gzip
    status, z, wire = get(site, **{"Accept-Encoding": "gzip"})
    assert z["Content-Encoding"] == "gzip" and gzip.decompress(wire) == body and len(wire) < 160_000
    assert site.asked == []


def test_a_sign_in_that_came_back_gets_the_same_bytes_and_any_other_address_does_not(site):
    body = get(site)[2]
    for code in whop_auth.SIGNIN_ERROR_CODES:
        assert get(site, "/?signin_error=" + code)[2] == body, code
    assert set(CODES) == set(whop_auth.SIGNIN_ERROR_CODES)
    for path in ("/?signin_error=unknown", "/?signin_error=%3Cscript%3E", "/?signin_error=expired&next=/", "/?view=classic", "/index.html", "/save50"):
        assert get(site, path)[2] == LANDING, path


def test_safari_members_and_the_website_never_see_it(site, monkeypatch):
    for ua in (SAFARI, "", APP + "-spoof", "PropGraderApp/1.1"):
        assert get(site, ua=ua)[2] == LANDING, ua
    site.access["user_1"] = True
    for ok, age in ((True, 0), (True, 4000)):              # also with a check older than five minutes: the page itself still asks nobody
        member, web = get(site, session=cookie(ok, age=age)), get(site, ua=SAFARI, session=cookie(ok, age=age))
        monkeypatch.setenv("SCOUT_APP_TOUR", "0")
        before = get(site, session=cookie(ok, age=age))
        monkeypatch.delenv("SCOUT_APP_TOUR")
        assert member[2] == before[2] and not _has_app_mode(member[2])
        assert "Set-Cookie" not in member[1] and "Set-Cookie" not in before[1]
        monkeypatch.setenv("SCOUT_APP_FEEL", "0")
        assert get(site, session=cookie(ok, age=age))[2] == get(site, ua=SAFARI, session=cookie(ok, age=age))[2]
        monkeypatch.delenv("SCOUT_APP_FEEL")
    assert site.asked == []
    tour = get(site, "/tour", ua=SAFARI)[2]
    assert get(site, "/tour?plan=yearly", ua=APP)[2] == tour
    assert not _has_app_mode(tour)


def test_an_account_without_a_membership_is_told_so(site, monkeypatch):
    status, h, body = get(site, session=cookie(False))
    assert status == 200 and b'<html lang="en" data-account="none"' in body and b"No membership on this account" in body
    assert h["Cache-Control"] == "private, no-store" and site.asked == ["user_1"]
    assert b"Tester" not in body and b"user_1" not in body                                     # the same bytes for everybody
    said = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body.decode()))                          # Whop knows a buyer by the email, so that is what is named
    assert "Use the email you paid with on Whop." in said and "Paid with another email? Sign in with that one." in said and "the Whop account that paid" not in said
    assert get(site, session=cookie(False, "user_2"))[2] == body
    assert get(site, ua=SAFARI, session=cookie(False))[2] != body
    site.access["user_1"] = True                           # paid a minute ago: Whop's answer of now decides, not the cookie's
    assert b"data-account" not in get(site, session=cookie(False))[2]
    site.access.clear()
    monkeypatch.setenv("SCOUT_APP_TOUR", "0")              # off = the member page and its own gate, as before
    monkeypatch.setenv("SCOUT_APP_FEEL", "0")
    assert get(site, session=cookie(False))[2] == get(site, ua=SAFARI, session=cookie(False))[2]
    monkeypatch.delenv("SCOUT_APP_FEEL")
    assert whop_auth.cookie_refused(cookie(False)) and not whop_auth.cookie_refused(cookie(True))
    assert not whop_auth.cookie_refused(cookie(False)[:-1] + "x") and not whop_auth.cookie_refused(None)
    old = whop_auth._sign({"u": "u", "ok": False, "chk": 0, "exp": int(time.time()) - 5})
    assert not whop_auth.cookie_refused(old)


def test_an_account_whose_payment_failed_is_told_that_and_not_that_it_has_nothing(site, monkeypatch):
    monkeypatch.setattr(whop_auth, "past_due", lambda user: user == "user_late")
    status, h, body = get(site, session=cookie(False, "user_late"))
    assert status == 200 and b'<html lang="en" data-account="due"' in body and h["Cache-Control"] == "private, no-store" and b"user_late" not in body
    assert b'data-account="none"' in get(site, session=cookie(False))[2]                       # and nobody else reads it
    me = lambda user: json.loads(get(site, "/auth/me", session=cookie(False, user))[2])         # noqa: E731
    assert me("user_late")["past_due"] is True and "past_due" not in me("user_1")
    site.access["user_late"] = True                        # the payment went through: the board, and no word about it
    assert b"data-account" not in get(site, session=cookie(False, "user_late"))[2] and "past_due" not in me("user_late")


def test_the_page_gives_nobody_a_session(site):
    for path in ("/api/upgrade/me", "/api/upgrade/board?sport=nba", "/api/board"):
        for session in (None, cookie(False)):
            assert get(site, path, session=session)[0] in (401, 403, 404), path
    status, h, _ = get(site, "/auth/me", session=cookie(False))
    assert status == 200


# ---------------------------------------------------------------- switches and what happens when something is broken
def test_the_switch_brings_the_welcome_back_and_a_broken_page_never_strands_anyone(site, monkeypatch):
    new = get(site)[2]
    welcome = iphone_welcome.page(server.web_file)
    assert new != welcome != LANDING
    monkeypatch.setenv("SCOUT_APP_TOUR", "0")
    assert get(site)[2] == welcome and get(site, "/?signin_error=whop")[2] == welcome
    monkeypatch.delenv("SCOUT_APP_TOUR")
    monkeypatch.setenv("SCOUT_IPHONE_WELCOME", "0")        # the older switch still takes the app back to the landing
    assert get(site)[2] == LANDING
    monkeypatch.delenv("SCOUT_IPHONE_WELCOME")

    real, stats = server.web_file, server.STATS
    before = stats.get("app_tour_fallback", 0), stats.get("iphone_welcome_fallback", 0)
    for name, bad in (("tour/app.html", b"nothing"), ("tour/day.json", b"{}"), ("tour/tour.html", b"__NOT_FILLED__")):
        monkeypatch.setattr(server, "web_file", lambda n, name=name, bad=bad: bad if n == name else real(n))
        assert get(site)[2] == welcome, name
        gate = get(site, session=cookie(False))[2]         # a broken page leaves this visitor the member page's own gate
        assert not _has_app_mode(gate) and gate != welcome, name
    assert stats["app_tour_fallback"] == before[0] + 6
    monkeypatch.setattr(server, "web_file", lambda n: b"{}" if n == "v3/landing-multi3.json" else real(n))
    assert get(site)[2] == LANDING and stats["iphone_welcome_fallback"] == before[1] + 1
    monkeypatch.setattr(server, "web_file", real)
    assert get(site)[2] == new


def test_no_saved_prop_left_means_the_older_page(site, monkeypatch):
    monkeypatch.setattr(iphone_welcome, "catalog", lambda: (("nhl",), tuple((*a, "app") for a in APPS)))
    with pytest.raises(ValueError, match="no saved prop"):
        tour_v2.app_page(server.web_file)


def test_a_crowd_waits_for_one_build_and_a_broken_one_is_not_rebuilt_for_each(site, monkeypatch):
    """700 people open the app after a deploy: one of them builds the page, the others wait for it, and nobody after them costs a build,
    a question to Whop or a different answer."""
    builds, real = [], tour_v2._genie
    monkeypatch.setattr(tour_v2, "_genie", lambda card: (builds.append(1), time.sleep(.2), real(card))[2])
    tour_v2._render.cache_clear()
    got, took, gate = [], [], threading.Barrier(60)
    lines = [HTTPConnection("127.0.0.1", urlsplit(site.base).port, timeout=30) for _ in range(60)]
    for c in lines:
        c.connect()

    def visit(c):
        gate.wait()
        for i in range(12):
            start = time.perf_counter()
            c.request("GET", "/", headers={"Host": "propsgrader.com", "User-Agent": APP, "Accept-Encoding": "gzip"})
            r = c.getresponse()
            got.append((r.status, r.headers["ETag"], hash(r.read())))
            if i:
                took.append(time.perf_counter() - start)
    crowd = [threading.Thread(target=visit, args=(c,)) for c in lines]
    [t.start() for t in crowd]; [t.join(30) for t in crowd]; [c.close() for c in lines]
    assert len(got) == 720 and len(set(got)) == 1 and got[0][0] == 200 and len(builds) == 1 and site.asked == []
    took.sort()
    print(f"660 warm answers over 60 lines: half within {took[330] * 1000:.0f} ms, 95% within {took[627] * 1000:.0f} ms")

    fails = []
    monkeypatch.setattr(tour_v2, "_genie", lambda card: fails.append(1) or 1 / 0)
    tour_v2._render.cache_clear()
    welcome = iphone_welcome.page(server.web_file)
    assert {get(site)[2] for _ in range(5)} == {welcome} and len(fails) == 1
    monkeypatch.setattr(tour_v2, "RETRY_S", 0)
    tour_v2._FAILED.clear()
    get(site), get(site)
    assert len(fails) == 3                                 # after the pause it is tried again


# ---------------------------------------------------------------- what it says
def test_it_only_says_what_is_true(site, monkeypatch):
    monkeypatch.setattr(tour_v2, "pay_on", lambda: True)
    body = get(site)[2]
    data, html = data_of(body), body.decode("utf-8")
    said = re.sub(r"data:[a-z/0-9]+;base64,[A-Za-z0-9+/=]+", "", html).lower()
    for word in ("hit rate", "guarantee", "win rate", "no bet", "free trial", "coming soon", "beta", "trusted by", "best price", " he ", " she "):
        assert word not in said, word
    assert "/api/" not in said and "t.whop.tw" not in said
    assert set(re.findall(r"https?://[a-z0-9.\-]+", said)) == {"https://whop.com"} and len(re.findall(r"https?://", said)) == 4      # the three plans' own pages and the member's card there, as links; nothing is loaded from anyone else
    assert legal.PLAY_NOTICE in html and "4.83" in said
    assert "not affiliated" not in said and 'href="tel:18004262537"' in html
    assert [(p["key"], p["price"], p["text"]) for p in data["plans"]] == [
        (k, plans.money(plans.get(k).price_cents), plans.price_text(plans.get(k))) for k in plans.DEFAULT_SHOWN]
    assert [p["price"] for p in data["plans"]] == ["$9.99", "$24.99", "$249.99"] and data["pick"] == plans.FEATURED
    assert [p["url"] for p in data["plans"]] == [plans.checkout(k) for k in plans.DEFAULT_SHOWN] and "site" not in data
    assert "purchases" not in data                         # Apple only once the server itself says so
    day = json.loads(server.web_file("tour/day.json"))
    rows = {(sp, r["name"], r["stat"]): r for sp, s in json.loads(server.web_file("v3/landing-multi3.json"))["sets"].items() for r in s["rows"]}
    assert len(data["door"]) == 6 and data["date"] == iphone_welcome.VERSION
    sides = {next(l["side"] for l in p["lines"] if l["app"] == p["app"]) for p in data["door"]}
    grades = {next(l["g"] for l in p["lines"] if l["app"] == p["app"]) for p in data["door"]}
    assert sides == {"over", "under"} and "Lean" in grades and "A" in grades
    for p in data["door"]:                                 # every one is a saved row of that day, with its own ten games, and never its result
        saved = rows[(p["sport"], p["name"], p["stat"])]
        assert p["proj"] == saved["proj"] and p["hist"]["l10"] == {k: v for k, v in saved["hist"]["l10"].items() if k in ("n", "over", "under")}
        assert p["hist"]["l10"]["n"] == 10 and not {"result", "won", "actual"} & set(p)
        mine, line = next(l for l in p["lines"] if l["app"] == p["app"]), next(l for l in saved["lines"] if l["app"] == p["app"])
        assert (mine["line"], mine["side"], mine["p"], mine["g"]) == (line["line"], line["side"], line["p"], line["g"])
        assert mine["line"] % 1 == .5 and mine["side"] in p["hist"]["l10"]                     # no game can land on it, so ten games are ten sides
        assert p["name"] not in {day["nba"]["name"], day["cs2"]["name"], "Ladd McConkey"}


def test_the_plan_step_asks_the_pay_page_itself(site, monkeypatch):
    import sys
    from types import SimpleNamespace
    monkeypatch.setattr(tour_v2, "_has_pay", lambda: False)
    assert tour_v2.pay_on() is False and data_of(get(site)[2])["pay"] is False
    monkeypatch.setattr(tour_v2, "_has_pay", lambda: True)
    monkeypatch.setenv("SCOUT_PAY_APP", "0")
    assert tour_v2.pay_on() is False and data_of(get(site)[2])["pay"] is False               # the form inside the app has a switch of its own (Apple's review)
    monkeypatch.delenv("SCOUT_PAY_APP")
    assert tour_v2.pay_on() is True and data_of(get(site)[2])["pay"] is True
    for answer in (True, False):
        monkeypatch.setitem(sys.modules, "pay", SimpleNamespace(on_in_app=lambda: answer))
        assert tour_v2.pay_on() is answer and data_of(get(site)[2])["pay"] is answer


def test_the_way_in_is_the_existing_one(site):
    html = get(site)[2].decode("utf-8")
    links = set(re.findall(r'href="(/auth/[^"]+)"', html)) | set(re.findall(r"'(/auth/login[^']*)'", html))
    assert links == {"/auth/login?next=%2F%23%2Fboard"}
    assert reviews.safe_next("/#/board") == "/#/board"
    assert set(re.findall(r'href="(/[a-z]*)"', html)) <= {"/tour", "/privacy", "/terms", "/contact"}


# ---------------------------------------------------------------- the screens
@pytest.fixture(scope="module")
def kit():
    """WebKit, as in the app. A PC that only has Chromium runs the same checks there."""
    sync_api = pytest.importorskip("playwright.sync_api")  # asked for here, so the server's half above also runs where there is no browser
    with sync_api.sync_playwright() as pw:
        b = None
        for engine in (pw.webkit, pw.chromium):
            try:
                b = engine.launch()
                break
            except sync_api.Error:
                continue
        if b is None:
            pytest.skip("no browser for Playwright on this machine")
        yield b
        b.close()


SHELL = """window.__sent = []; const take = name => ({postMessage: m => __sent.push([name, JSON.parse(JSON.stringify(m))])});
  window.webkit = {messageHandlers: {propGraderResearch: take('research')%s}};"""


@pytest.fixture
def phone(kit, site):
    """open(path, size, state, shell, moving, session): the app's web view. `p.away` is every address it tried to leave for."""
    contexts, errors = [], []

    def make(size=(402, 778), session=None, moving=False, shell=None, state=None, once="", direct=False):
        ctx = kit.new_context(user_agent=APP, viewport={"width": size[0], "height": size[1]}, is_mobile=True, has_touch=True,
                              reduced_motion="no-preference" if moving else "reduce")
        ctx.set_default_timeout(8000)
        ctx.away = []
        contexts.append(ctx)
        if session:
            ctx.add_cookies([{"name": whop_auth.COOKIE, "value": session, "url": site.base}])

        def route(r):
            url = r.request.url
            if url.startswith(site.base) and "/auth/login" not in url and urlsplit(url).path != "/pay":
                return r.continue_()
            ctx.away.append(url.removeprefix(site.base))   # the shell stops the page from leaving for a sign-in: it stays as it is
            return r.fulfill(status=204, body="")
        ctx.route("**/*", route)
        if shell is not None:
            ctx.add_init_script(SHELL % (", pgPurchase: take('buy')" if shell in ("apple", "priceless") else ""))
            if direct:                                     # an app that opens Apple's payment sheet itself: the test says what that answers (pgPurchase)
                ctx.add_init_script("window.pgDirect = 1")
            if shell == "apple":                           # what the App Store sheet of the app answers: its own prices
                ctx.add_init_script("""webkit.messageHandlers.pgPurchase.postMessage = m => { __sent.push(['buy', JSON.parse(JSON.stringify(m))]);
                  if (m.action === 'prices') setTimeout(() => window.pgPrices({monthly: '$24.99', yearly: '$249.99'})); };""")
        if state is not None:
            ctx.add_init_script("if (!history.state && location.pathname === '/') history.replaceState({pgTour: %s}, '')" % json.dumps({**F0, **state}))
        if once:
            ctx.add_init_script(once)
        return ctx

    def show(ctx, path="/"):
        p = ctx.new_page()
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 and r.status != 502 else None)     # 502 = a test's own restart
        assert p.goto(site.base + path).status == 200
        p.wait_for_function("document.documentElement.dataset.open !== undefined && document.querySelector('.vd, h1 .in')")
        p.evaluate("document.fonts.ready")
        return p

    yield make, show
    for ctx in contexts:
        ctx.close()
    assert not errors, errors


CHECK = """() => {
  const W = innerWidth, H = innerHeight, bad = [], way = document.documentElement.dataset.open === 'in', live = document.querySelector(way ? '#in' : '.frame');
  const seen = e => { const c = getComputedStyle(e), r = e.getBoundingClientRect(); return c.visibility !== 'hidden' && r.width > 0 && r.height > 0 && e.checkVisibility({opacityProperty: true}); };
  if (document.documentElement.scrollWidth > W || scrollY) bad.push('the page scrolls');
  const within = (e,r) => {
    for (let parent=e.parentElement; parent && parent!==document.body; parent=parent.parentElement) {
      if (!['auto','scroll'].includes(getComputedStyle(parent).overflowY) || !parent.clientHeight) continue;
      const top = parent.getBoundingClientRect().top + parent.clientTop - parent.scrollTop;
      if (getComputedStyle(e).position==='sticky' || e.closest('#top')) break;
      return r.top >= top - 3 && r.bottom <= top + parent.scrollHeight + 3;
    }
    return r.top >= -1 && r.bottom <= H + 6;
  };
  for (const e of live.querySelectorAll('a, button')) {
    if (!seen(e) || e.closest('.modes, .sports, .scroll, [inert]')) continue;
    const r = e.getBoundingClientRect(), t = (e.textContent.trim() || e.getAttribute('aria-label') || '').slice(0, 30);
    if (r.height < 43.5 || r.width < 40) bad.push('small: ' + t + ' ' + Math.round(r.width) + 'x' + Math.round(r.height));
    if (r.left < -.5 || r.right > W + .5 || !within(e, r)) bad.push('outside: ' + t + ' ' + Math.round(r.bottom));
  }
  const walk = document.createTreeWalker(live, NodeFilter.SHOW_TEXT);
  for (let n; (n = walk.nextNode());) {
    const e = n.parentElement;
    if (!n.data.trim() || !seen(e) || e.closest('.sr, script, style, .scroll, .modes, .sports, svg, .bead, [aria-hidden=true]:not(.vd):not(.vd *)')) continue;
    if (parseFloat(getComputedStyle(e).fontSize) < 11) bad.push('tiny: ' + n.data.trim().slice(0, 30));
    const g = document.createRange(); g.selectNodeContents(n);
    for (const r of g.getClientRects()) if (r.left < -.5 || r.right > W + .5 || !within(e,r)) bad.push('cut: ' + n.data.trim().slice(0, 30));
  }
  const parts = (way ? ['.hello', '#note', '.go'] : ['#top', '#head', '#who', '#field', '#slip', '#more', '#dock']).map(s => [s, document.querySelector(s)]).filter(([, e]) => e && seen(e) && e.childElementCount)
    .map(([s, e]) => {
      const r = e.getBoundingClientRect();
      // Compare the header's layout space with the other sections. Its
      // painted position stays pinned while a plan scrolls underneath it.
      if (s === '#top' && live.scrollTop && getComputedStyle(e).position === 'sticky') {
        if (r.top < -1 || r.bottom > H) bad.push('header not pinned');
        return [s, {top:r.top-live.scrollTop,bottom:r.bottom-live.scrollTop}];
      }
      return [s,r];
    }).sort((a, b) => a[1].top - b[1].top);
  parts.forEach(([s, r], i) => { if (i && r.top < parts[i - 1][1].bottom - 1 &&
    !(parts[i-1][0] === '#top' && document.querySelector('.tour-scroll')?.scrollTop) &&
    !(s === '#dock' && document.querySelector('.tour-scroll')?.clientHeight)) bad.push(s + ' lies on ' + parts[i - 1][0]); });
  return bad;
}"""


# rows of "what you get" that are cut in half by the edge above the buttons (a row wholly below it is not seen at all)
HALF = """() => { const list = document.querySelector('.gets'), edge = (getComputedStyle(list.parentElement).display === 'contents' ? list : list.parentElement).getBoundingClientRect().bottom;
  return [...document.querySelectorAll('.gets li')].map(e => e.getBoundingClientRect()).filter(r => r.height && r.top < edge - 3 && r.bottom > edge + 3).length; }"""


def choose_path(p, key):
    p.locator("#dock [data-act=start]").tap()
    p.locator(f"dialog.tour-path[open] [data-go={key}]").tap()


def clean(p):
    p.wait_for_function("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
    assert p.evaluate(CHECK) == []


@pytest.mark.parametrize("size", SIZES)
def test_every_screen_fits_its_phone_or_scroll_area(phone, monkeypatch, size):
    monkeypatch.setattr(tour_v2, "pay_on", lambda: True)
    make, show = phone
    ctx = make(size)
    p = show(ctx)
    clean(p)
    p.locator(".more-players").tap()                       # the carousel with each of its six lines
    for _ in range(6):
        clean(p)
        p.locator(".again").tap()
    for path in ("/?signin_error=" + c for c in CODES):    # the way in, with the longest and the shortest message
        p = show(ctx, path)
        clean(p)
    p = show(make(size, session=cookie(False)))
    assert p.locator("#in-title").inner_text() == "No membership on this account"
    clean(p)
    p = show(make(size, state={"step": 4}))                # the plan step, whichever plan is on
    for plan in ("weekly", "yearly", "monthly"):
        p.locator(f"[data-act='plan'][data-id='{plan}']").tap()
        clean(p)


def test_the_first_picture_needs_no_script(site):
    """The words and both buttons are in the page itself, so nothing is blank while the script starts."""
    html = get(site)[2].decode("utf-8")
    first = html[:html.index("<script type=\"application/json\"")]
    for words in ("Player props, graded.", "Get started", "About Prop Grader", "Sign in", "18+"):
        assert words in first, words
    assert "<noscript>" not in html


def test_a_pull_or_a_tap_brings_the_next_saved_prop(phone):
    make, show = phone
    p = show(make())
    p.locator(".more-players").tap()
    data = json.loads(p.locator("#pg-tour-data").text_content())
    name, mid = p.locator(".who-t b"), (201, None)

    def says(i):
        q = data["door"][i % 6]
        l = next(x for x in q["lines"] if x["app"] == q["app"])
        p.wait_for_function("n => document.querySelector('.who-t b').textContent === n && document.querySelector('.vd .on')", arg=q["name"])
        verdict = p.locator(".vd").inner_text()
        assert f"{l['p']:.1f}%" in verdict and l["g"] in verdict and l["side"].title() + " " + f"{l['line']:.1f}" in verdict, verdict
        assert p.locator(".vd").get_attribute("data-side") == l["side"]
        own = q["hist"]["l10"][l["side"]]
        assert f"{own} of the last 10" in p.locator("#legend").inner_text()
        assert p.locator(".bead." + l["side"]).count() == own and p.locator(".bead.over").count() + p.locator(".bead.under").count() == 10
    says(0)
    p.locator(".again").tap(); says(1)
    box = p.locator(".knob span").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    p.mouse.move(x, y); p.mouse.down(); p.mouse.move(x, y + 10, steps=3); p.mouse.up()         # a small pull changes nothing
    p.wait_for_timeout(500); says(1)
    p.mouse.move(x, y); p.mouse.down(); p.mouse.move(x + 6, y - 90, steps=8); p.mouse.up()
    says(2)
    p.wait_for_timeout(500)
    for i in range(3, 7):
        p.locator(".again").focus(); p.keyboard.press("Enter"); says(i)
    assert name.inner_text() == data["door"][0]["name"] and mid
    assert not re.search(r"\b(won|lost|hit|missed|cashed)\b", p.locator("#tour").inner_text(), re.I)


def test_the_first_line_takes_its_grade_by_itself(phone):
    make, show = phone
    p = show(make(moving=True))
    p.locator(".more-players").tap()
    p.wait_for_function("document.querySelector('.vd .on') && document.querySelector('.vd b span').textContent === '61.5'")
    assert p.locator(".who-t b").inner_text() == "VJ Edgecombe" and p.locator(".vd .g").inner_text() == "A"
    p.wait_for_function("document.querySelector('.who-t b').textContent === 'IceBerg'", timeout=9000)       # and the next one comes
    p.locator("#dock [data-login]").tap()                  # behind the sign-in screen nothing goes on
    who = p.locator(".who-t b").text_content()
    p.wait_for_timeout(4300)
    assert p.locator(".who-t b").text_content() == who
    q = show(make(moving=True, shell="lab"))               # a line that moves by itself is never felt; one that was asked for is, when it lands
    q.locator(".more-players").tap()
    q.wait_for_function("document.querySelector('.vd .on')")
    assert q.evaluate("__sent") == []
    q.locator(".again").tap()
    q.wait_for_function("__sent.length === 2")
    assert [m["kind"] for _, m in q.evaluate("__sent")] == ["light", "medium"]


def test_the_apps_first_screen_never_shows_a_chance_nobody_calculated(phone):
    """launch-1225 4.1, the third place that counted up: the app's opening screen."""
    from tests.test_tour_v2_1222 import WATCH, _never_false
    make, show = phone
    p = show(make(moving=True))
    p.locator(".more-players").tap()
    p.evaluate(WATCH, [".vd b", ".vd .g"])
    p.wait_for_function("document.querySelector('.who-t b').textContent === 'IceBerg' && document.querySelector('.vd .on') && __f.length > 60", timeout=12000)
    p.wait_for_timeout(700)
    door = {f"{l['p']:.1f}%": l["g"] for q in json.loads(p.locator("#pg-tour-data").text_content())["door"] for l in q["lines"] if l["app"] == q["app"]}
    frames = [[f[0].split("\n")[0].replace("chance", "").strip(), *f[1:]] for f in p.evaluate("__f")]
    assert len({f[0] for f in frames}) >= 2
    _never_false(frames, door)


def test_both_doors_and_the_way_back(phone):
    make, show = phone
    p = show(make())
    at = lambda: p.evaluate("document.documentElement.dataset.open")
    assert at() == "" and p.locator("#in").evaluate("e => e.inert")
    p.locator("#dock [data-login]").tap()
    p.wait_for_function("document.documentElement.dataset.open === 'in'")
    assert p.locator("#in-title").inner_text() == "Sign in" and "Use the email you paid with on Whop." in p.locator("#in").inner_text()
    assert p.evaluate("document.activeElement.id") == "in-title" and p.locator(".frame").evaluate("e => e.inert")
    assert p.locator("#whop").inner_text() == "Continue with Whop" and p.locator("#note").inner_text() == ""
    assert p.locator("#in .links a").first.get_attribute("href") == "/contact"
    p.locator("#in .back").tap()
    p.wait_for_function("document.documentElement.dataset.open === ''")
    p.go_forward(); p.wait_for_function("document.documentElement.dataset.open === 'in'")
    p.go_back(); p.wait_for_function("document.documentElement.dataset.open === ''")            # the phone's own swipe back
    p.locator("#dock [data-login]").tap(); p.wait_for_function("document.documentElement.dataset.open === 'in'")
    p.keyboard.press("Escape"); p.wait_for_function("document.documentElement.dataset.open === ''")
    p.locator("#dock [data-login]").tap()
    p.locator("#in [data-act='start']").tap()              # "New to Prop Grader? Start here"
    p.wait_for_selector("#tour[data-scene='0']")
    assert at() == "" and "Make the call." in p.locator("h1").inner_text()
    p.locator("[data-act='back']").first.tap()
    p.wait_for_selector("#tour[data-scene='door']")
    assert "Player props, graded." in p.locator("h1").inner_text()
    choose_path(p, "full")
    p.wait_for_selector("#tour[data-scene='0']")


def test_every_code_the_server_can_send_has_its_own_words(phone):
    make, show = phone
    ctx, seen = make(), set()
    for code, words in (("expired", "ran out of time"), ("whop", "Whop could not finish"), ("no_account", "did not say which account"), ("failed", "did not go through")):
        p = show(ctx, "/?signin_error=" + code)
        note = p.locator("#note").inner_text()
        assert p.evaluate("document.documentElement.dataset.open") == "in" and words in note and code + "=" not in note
        assert "ontinue again" in note and p.locator("#note").get_attribute("role") == "alert"
        seen.add(note)
        p.locator("#in .back").tap()
        p.wait_for_function("document.documentElement.dataset.open === ''")
        assert p.locator("#note").text_content() == "" and p.locator("#tour").get_attribute("data-scene") == "door"
    assert len(seen) == 4


def test_the_sign_in_button_waits_out_a_restart_of_the_site(phone):
    """The owner's phone, Dec 24: a sign-in begun while a new version was starting broke off, because the app gives up at its first unanswered call."""
    make, show = phone
    ctx = make()
    p = show(ctx)
    p.locator("#dock [data-login]").tap()
    left = [2]

    def me(route):
        if left[0]:
            left[0] -= 1
            return route.fulfill(status=502, body="restarting")
        return route.fulfill(status=200, content_type="application/json", body='{"signed_in":false,"member":false}')
    p.route("**/auth/me", me)
    p.locator("#whop").tap()
    p.wait_for_function("document.getElementById('whop').textContent === 'Opening sign in'")
    p.locator("#whop").tap()                               # an impatient second tap starts nothing twice
    assert ctx.away == [] and p.evaluate("localStorage.length") == 0
    p.wait_for_function("localStorage.length === 1", timeout=15000)
    p.wait_for_timeout(300)
    assert left == [0] and ctx.away == ["/auth/login?next=%2F%23%2Fboard"]
    p.wait_for_function("!document.getElementById('whop').hasAttribute('aria-busy')", timeout=5000)
    assert "Whop" in p.locator("#whop").inner_text()       # Whop's sheet was closed: the button is itself again


def test_the_phone_keeps_a_yes_and_a_day_and_nothing_else(phone):
    make, show = phone
    ctx = make()
    kept = lambda p: p.evaluate("[Object.fromEntries(Object.entries(localStorage)), sessionStorage.length, document.cookie]")
    p = show(ctx)
    assert kept(p) == [{}, 0, ""]
    p.locator("#dock [data-login]").tap()
    p.locator("#whop").tap()
    p.wait_for_function("localStorage.length === 1")
    p.wait_for_timeout(300)
    assert ctx.away == ["/auth/login?next=%2F%23%2Fboard"]
    stored, session, jar = kept(p)
    note = json.loads(stored["pgDoor"])
    assert list(stored) == ["pgDoor"] and set(note) == {"in", "on"} and note["in"] == 1 and session == 0 and jar == ""
    assert abs((date.fromisoformat(note["on"]) - date.today()).days) <= 1
    p2 = show(ctx)                                         # the next start: straight on the way in, and the other door is one tap away
    assert p2.evaluate("document.documentElement.dataset.open") == "in" and p2.locator("#in-title").inner_text() == "Welcome back"
    p2.locator("#in .back").tap()
    p2.wait_for_function("document.documentElement.dataset.open === ''")
    assert p2.locator("#cover .card-grade").inner_text() == "Why a B?"
    assert p2.locator("#dock [data-act=auto]").is_hidden()
    assert p2.locator("#dock .cta").inner_text() == "Get started"
    p.wait_for_timeout(1300)                               # Whop's window was closed again: this phone has not signed in after all
    p.locator("#in .hello").tap()
    p.wait_for_function("localStorage.length === 0")
    assert show(ctx).evaluate("document.documentElement.dataset.open") == ""
    for value in ('{"in":1,"on":"2020-01-01"}', '{"in":0,"on":"2099-01-01"}', "not json", '{"in":1}'):
        p.evaluate("v => localStorage.setItem('pgDoor', v)", value)
        assert show(ctx).evaluate("document.documentElement.dataset.open") == "", value


def test_the_plan_step_pays_here_first_and_suggests_whops_page_in_the_browser(phone, monkeypatch):
    monkeypatch.setattr(tour_v2, "pay_on", lambda: True)
    make, show = phone
    p = show(make(state={"step": 4}))
    names = lambda: [" ".join(t.split()) for t in p.locator("#dock .acts > *").all_inner_texts()]
    links = lambda: p.locator("#dock .acts a").evaluate_all("l => l.map(a => a.getAttribute('href'))")
    assert names() == ["Pay here in the app", "Suggested: pay on Whop in your browser"]
    assert links() == ["/pay?plan=monthly&from=app", plans.checkout("monthly")]
    for key, text in (("weekly", "$9.99 a week"), ("monthly", "$24.99 a month"), ("yearly", "$249.99 a year")):
        p.locator(f"[data-act='plan'][data-id='{key}']").tap()
        assert links() == [f"/pay?plan={key}&from=app", plans.checkout(key)]
        assert p.locator(".stop[aria-checked='true']").count() == 1 and text in p.locator("#dock .fine").inner_text()
        assert plans.terms(plans.get(key)) in p.locator("#dock .fine").inner_text() and text == picked(p)
    assert p.evaluate("getComputedStyle(document.querySelector('#dock .cta')).backgroundImage") != "none"      # the first one is the loud one
    p.locator("#signin").tap()                             # "Sign in" at the top, and back to the plans
    p.wait_for_function("document.documentElement.dataset.open === 'in'")
    assert p.locator("#in [data-act='start']").is_hidden()
    p.locator("#in .back").tap()
    p.wait_for_function("document.documentElement.dataset.open === ''")
    assert picked(p) == "$249.99 a year"
    p.reload(); p.wait_for_selector("#tour[data-scene='4']")                                   # the plan stays through a pull to refresh
    assert links()[0] == "/pay?plan=yearly&from=app"
    monkeypatch.setattr(tour_v2, "pay_on", lambda: False)
    q = show(make(state={"step": 4}))
    assert q.locator("#dock .acts > *").all_inner_texts() == ["Pay on Whop in your browser"] and "/pay" not in q.locator("#dock").inner_html()


@pytest.fixture
def sells(monkeypatch):
    """The server says that Apple subscriptions can be bought (apple_purchase has tests of its own)."""
    import apple_purchase
    monkeypatch.setattr(apple_purchase, "enabled", lambda: True)
    monkeypatch.setattr(apple_purchase, "offered", lambda: True)
    server._RESULTS.clear()
    yield
    server._RESULTS.clear()


@pytest.fixture
def waits(monkeypatch):
    """SCOUT_APPLE_LISTED=0: the step waits for the App Store's answer, as before Dec 27. The step as it is: tests/test_app_apple_first_1227.py."""
    monkeypatch.setenv("SCOUT_APPLE_LISTED", "0")


@pytest.fixture
def whop(site, monkeypatch):
    """Our real membership check with a Whop of our own behind it: .paid, .slow (seconds), .down, .asked."""
    from types import SimpleNamespace
    w = SimpleNamespace(paid=False, slow=0, down=False, asked=0)

    def plan_access(user):
        w.asked += 1
        paid = w.paid                                      # read when the question arrives
        time.sleep(w.slow)
        if w.down:
            raise RuntimeError("memberships HTTP 500")
        return paid
    monkeypatch.setattr(whop_auth, "has_access", REAL[2])
    monkeypatch.setattr(whop_auth, "plan_access", plan_access)
    monkeypatch.setattr(whop_auth, "products", lambda: [])
    monkeypatch.setitem(whop_auth._DOWN, "until", 0.0)
    return w


MONTH, YEAR = "Subscribe for $24.99 a month", "Subscribe for $249.99 a year"
WAIT = "Getting Apple’s price\nOne moment"


def late(p):
    """The App Store has not answered: the step waits a few seconds, then it is the one without Apple's plans, with a line that leads to Apple's own sheet."""
    p.wait_for_selector("#dock button.have[data-act='apple']", timeout=9000)


def bought(p):
    return [m for name, m in p.evaluate("__sent") if name == "buy" and m["action"] != "prices"]


PLUS = "Prop Grader + 1Time Esports plays\nPay on Whop, {}"


def picked(p):
    """The price on the card of the chosen plan."""
    return " ".join(p.locator(f".stop[aria-checked='true'] {part}").inner_text() for part in ("span", "small"))


def dock(p):
    return p.locator("#dock .acts").locator("a, button").all_inner_texts()


@pytest.mark.usefixtures("waits")
def test_apple_only_when_the_server_and_the_app_both_have_it(phone, monkeypatch):
    import apple_purchase
    make, show = phone
    html = lambda **k: show(make(state={"step": 4}, **k)).locator("#dock").inner_html()          # noqa: E731
    today = html()
    assert "Apple" not in today and html(shell="apple") == today                                # the shell alone is not enough
    monkeypatch.setattr(apple_purchase, "enabled", lambda: True)
    monkeypatch.setattr(apple_purchase, "offered", lambda: True)
    server._RESULTS.clear()
    assert html() == today and html(shell="lab") == today                                       # nor is the server: the app on the phones of today
    q = show(make(state={"step": 4}, shell="priceless"))                                         # the App Store does not say its prices: after a moment the step of today
    assert dock(q) == [WAIT, PLUS.format("$24.99 a month")] and "$" not in q.locator("#field").inner_text()
    late(q)
    assert [" ".join(t.split()) for t in dock(q)] == ["Pay here in the app", "Suggested: pay on Whop in your browser"]
    assert " ".join(q.locator("#dock > .have").first.inner_text().split()) == "Or Prop Grader alone, through Apple" and q.locator("#dock [data-act='restore']").count() == 1
    p = show(make(state={"step": 4}, shell="apple"))
    p.wait_for_selector("[data-act='apple']")
    assert dock(p) == [MONTH, PLUS.format("$24.99 a month")]
    assert "Prop Grader Pro, $24.99 a month. Renews through Apple every month until you cancel in Settings, at least 24 hours before." in " ".join(p.locator("#dock .fine").inner_text().split())
    assert p.locator("#dock .links a").evaluate_all("l => l.map(a => a.getAttribute('href'))") == ["/privacy", "/terms", "/contact"]
    assert p.locator("#dock [data-act='restore']").inner_text() == "Restore purchases"
    p.locator("[data-act='apple']").tap(); p.locator("#dock [data-act='restore']").tap()
    p.locator("[data-act='plan'][data-id='yearly']").tap()
    assert "Renews through Apple every year" in " ".join(p.locator("#dock .fine").inner_text().split())
    p.locator("[data-act='apple']").tap()
    sent = [m for name, m in p.evaluate("__sent") if name == "buy"]
    assert [(m["action"], m.get("plan")) for m in sent] == [("prices", None), ("subscribe", "monthly"), ("restore", "monthly"), ("subscribe", "yearly")]
    assert {m["next"] for m in sent[1:]} == {"/#/board?welcome=1&sports=&apps=&focus=board"} and reviews.safe_next(sent[1]["next"]) == sent[1]["next"]
    p.evaluate("document.querySelector(\"[data-act='apple']\").click()")                       # only a finger opens Apple's sheet
    assert len([1 for name, _ in p.evaluate("__sent") if name == "buy"]) == 4
    assert p.locator(".stop").evaluate_all("l => l.map(b => b.dataset.id)") == ["monthly", "yearly"]      # weekly is sold on Whop only: no card beside Apple's
    p = show(make(state={"step": 4, "plan": "weekly"}, shell="apple"))                           # unless it was tapped before Apple's prices came
    p.wait_for_function("document.querySelectorAll('.stop em').length === 2")
    today = ["Pay here in the app", "Suggested: pay on Whop in your browser"]
    said = lambda: [" ".join(t.split()) for t in dock(p)]                                        # noqa: E731
    assert said() == today and "Apple" not in p.locator("#dock .fine").inner_text()
    p.evaluate("delete webkit.messageHandlers.pgPurchase")
    p.locator("#dock [data-act='restore']").tap()                                                # the app took it back: the step of today
    assert said() == today and p.locator("#dock [data-act='restore']").count() == 0


@pytest.mark.usefixtures("waits")
def test_apples_prices_are_the_app_stores_own(phone, sells):
    make, show = phone
    p = show(make(state={"step": 4}, shell="priceless"))
    price = lambda key: p.locator(f".stop[data-id='{key}'] span").inner_text()                  # noqa: E731
    late(p)
    for bad in ("null", "'x'", "{monthly: '$24.99'}", "{monthly: 24.99, yearly: 249.99}", "{monthly: '<b>1</b> and much more text', yearly: '$1'}"):
        p.evaluate(f"pgPrices({bad})")
        assert not any("Subscribe for" in t for t in dock(p)) and price("monthly") == "$24.99" and p.locator(".stop em").count() == 0
    p.evaluate("pgPrices({monthly: '27,99 €', yearly: '279,99 €'})")
    assert (p.locator(".stop").count(), price("monthly"), price("yearly")) == (2, "27,99 €", "279,99 €")
    assert picked(p) == "27,99 € a month"
    assert "27,99 € a month. Renews through Apple every month until you cancel in Settings" in " ".join(p.locator("#dock .fine").inner_text().split()) and "Subscribe for 27,99 € a month" in dock(p)[0]
    assert p.locator(".stop[data-id='yearly'] em").inner_text() == "23,34 € a month"             # 279,99 over twelve months, rounded up
    clean(p)


def test_a_late_price_answer_leaves_the_focus_on_the_plan(phone, sells):
    make, show = phone
    p = show(make(state={"step": 4}, shell="priceless"))
    focused = lambda: p.evaluate("[document.activeElement.dataset.act, document.activeElement.dataset.id]")      # noqa: E731
    p.locator("[data-act='plan'][data-id='yearly']").tap()
    p.locator("[data-act='plan'][data-id='yearly']").focus()
    p.evaluate("pgPrices({monthly: '$19.99', yearly: '$199.99'})")
    assert "Subscribe for $199.99 a year" in dock(p)[0] and focused() == ["plan", "yearly"]
    p.evaluate("sessionStorage.setItem('pgTried', Date.now()); dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")      # and when the offer goes again
    assert "Apple" not in " ".join(dock(p)) and focused() == ["plan", "yearly"]
    q = show(make(state={"step": 4}, shell="priceless"))
    q.evaluate("pgPrices({monthly: '$19.99', yearly: '$199.99'})")
    assert q.evaluate("document.activeElement === document.body")                                # nobody was there: it is not taken there


@pytest.mark.usefixtures("waits")
def test_beside_apples_button_the_list_is_true_for_apples_plan(phone, sells):
    """An Apple member gets no notifications (workspace_api: background_alerts), so no "alerts" where Apple's plan is sold."""
    make, show = phone
    p = show(make(state={"step": 4}, shell="priceless"))
    said = lambda: p.locator(".gets li").all_inner_texts()                                       # noqa: E731
    honest = lambda: len(said()) == 3 and "sports" in said()[0] and not any(w in " ".join(said()) for w in ("alert", "1Time", "Track"))      # noqa: E731
    assert honest()                                        # also while Apple's price is on its way
    late(p)
    assert honest() and "Prop Grader plus the 1Time Esports plays." in p.locator(".frame").inner_text()
    p.evaluate("pgPrices({monthly: '$19.99', yearly: '$199.99'})")
    assert honest() and "Prop Grader plus" not in p.locator(".frame").inner_text()
    clean(p)


def test_one_lost_price_answer_does_not_hide_apples_button(phone, sells):
    make, show = phone
    p = show(make(state={"step": 4}, shell="priceless"))
    asked = lambda: sum(n == "buy" and m["action"] == "prices" for n, m in p.evaluate("__sent"))      # noqa: E731
    back = lambda: p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")                  # noqa: E731
    later = lambda: p.evaluate("(n => { performance.now = () => n() + 7000; })(performance.now.bind(performance))")      # noqa: E731
    assert asked() == 1
    back()
    assert asked() == 1                                    # too soon: the app would drop the question under way
    later(); back(); back()
    assert asked() == 2
    p.evaluate("pgPrices({monthly: '$19.99', yearly: '$199.99'})")
    assert "Subscribe for $19.99 a month" in dock(p)[0]
    later(); back()
    assert asked() == 2                                    # answered: nothing more to ask
    clean(p)


@pytest.mark.usefixtures("waits")
def test_apple_is_prop_grader_alone_for_less_and_whop_has_the_plays_too(phone, sells):
    """Owner, Dec 25: paying outside the app brings the 1Time Esports plays, Apple's plan is Prop Grader only at a lower price."""
    make, show = phone
    p = show(make(state={"step": 4}, shell="priceless"))
    price = lambda key: p.locator(f".stop[data-id='{key}'] span").inner_text()                  # noqa: E731
    page = lambda: " ".join(p.locator("body").inner_text().split())                              # noqa: E731
    late(p)
    assert "Prop Grader plus the 1Time Esports plays." in page() and "reviews on Whop" not in page()       # Apple's app: the store's rating is not this plan's
    p.evaluate("pgPrices({monthly: '$14.99', yearly: '$149.99'})")
    assert price("monthly") == "$14.99" and picked(p) == "$14.99 a month"
    assert page().count("1Time Esports plays") == 1 and "Prop Grader plus" not in page()         # said once: at the button that brings them
    assert dock(p)[:2] == [MONTH.replace("24", "14"), PLUS.format("$24.99 a month")]
    p.locator("[data-act='plan'][data-id='yearly']").tap()
    assert picked(p) == "$149.99 a year" and dock(p)[1] == PLUS.format("$249.99 a year")
    assert p.locator("#dock [data-out]").get_attribute("href") == plans.checkout("yearly")
    p.locator("[data-act='plan'][data-id='monthly']").tap()
    p.locator("#dock [data-out]").tap()                                                          # to Whop and back: Apple's button is there again, so its price is too
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    assert (price("monthly"), price("yearly")) == ("$14.99", "$149.99") and picked(p) == "$14.99 a month"
    assert dock(p) == ["I paid, sign me in", MONTH.replace("24", "14"), PLUS.format("$24.99 a month")]
    clean(p)


@pytest.mark.parametrize("session", [None, "none"])
def test_apples_button_is_back_after_a_look_at_whops_page(phone, sells, whop, session):
    """App Review, 3.1.1: "Pay on Whop" took Apple's button away until the app was closed. The sign-in still comes first for whoever paid there."""
    make, show = phone
    p = show(make(state={"step": 4}, shell="apple", session=session and cookie(False, "user_look")))
    back = lambda: p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")          # noqa: E731
    again = ["I paid, sign me in", MONTH, PLUS.format("$24.99 a month")]
    p.wait_for_selector("[data-act='apple']")
    p.locator("#dock [data-out]").tap()
    assert dock(p)[0] == MONTH                                                                  # nothing moves under the finger
    back()
    assert dock(p) == again and p.locator("#dock [data-out]").get_attribute("href") == plans.checkout("monthly")
    assert p.locator("#dock .acts > *").first.get_attribute("data-login") is not None and p.locator("#dock [data-act='restore']").count() == 1
    clean(p)
    p.locator("[data-act='plan'][data-id='yearly']").tap()                                       # nobody went out for that one: the plain offer
    assert dock(p) == [YEAR, PLUS.format("$249.99 a year")]
    p.locator("[data-act='plan'][data-id='monthly']").tap()
    p.locator("#top [data-act='back']").tap(); p.wait_for_selector("#tour[data-scene='3']")      # a step back and forward again
    p.evaluate("document.querySelector('#dock .cta').click()"); p.wait_for_selector("#tour[data-scene='4']")
    assert MONTH in dock(p)
    p.evaluate("dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
    assert dock(p) == again
    p.reload(); p.wait_for_selector("#tour[data-scene='4'] [data-act='apple']")                    # the phone closed the page meanwhile
    assert dock(p) == again
    p.locator("[data-act='apple']").tap()
    p.wait_for_function("__sent.some(([n, m]) => n === 'buy' && m.action === 'subscribe')")        # and it opens Apple's sheet


def test_whoever_really_paid_on_whop_gets_the_board_and_no_second_plan(phone, site, sells, whop):
    make, show = phone
    p = show(make(state={"step": 4}, shell="apple", session=cookie(False, "user_paid_out")))
    p.wait_for_selector("[data-act='apple']")
    p.locator("#dock [data-out]").tap()
    whop.paid = site.access["user_paid_out"] = True
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_function("!document.querySelector('#dock [data-act=apple]') && !document.querySelector('#in')")
    assert not bought(p)


@pytest.mark.parametrize("size", SIZES)
def test_the_apple_step_after_whops_page_fits_every_phone(phone, sells, size):
    make, show = phone
    for key in ("yearly", "monthly"):
        p = show(make(size, state={"step": 4, "plan": key, "out": key}, shell="apple"))
        p.wait_for_selector("[data-act='apple']")
        assert dock(p) == ["I paid, sign me in", YEAR if key == "yearly" else MONTH, PLUS.format("$249.99 a year" if key == "yearly" else "$24.99 a month")]
        clean(p)
        assert p.evaluate(HALF) == 0, key


@pytest.mark.parametrize("mark", ["pgTried", "pgPaid"])
def test_someone_who_was_in_the_pay_form_is_not_offered_a_second_plan(phone, sells, mark):
    make, show = phone
    p = show(make(state={"step": 4}, shell="apple"))
    p.wait_for_selector("[data-act='apple']")
    p.evaluate("k => { sessionStorage.setItem(k, Date.now()); dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true})); }", mark)      # web/pay/pay.js keeps it an hour
    assert MONTH not in dock(p)
    p.evaluate("k => { sessionStorage.setItem(k, Date.now() - 37e5); dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true})); }", mark)
    assert MONTH in dock(p)


@pytest.mark.usefixtures("waits")
@pytest.mark.parametrize("shell, key", [("apple", "weekly"), ("lab", "yearly")])
def test_back_from_paid_whop_checkout_leaves_sign_in_without_another_order(phone, sells, shell, key):
    make, show = phone
    p = show(make(state={"step": 4, "plan": key}, shell=shell))
    here = p.locator("#dock a[href^='/pay?']")
    outside = p.locator("#dock [data-out]")
    checkout = p.locator(".frame :is([data-out], a[href^='/pay'], a[href^='https://whop.com/checkout/'], "
                         "[data-act=apple], [data-act=ask])")

    # The in-app form shares this tab. Back restores Plans without a trip to an external checkout.
    def back_from_form(mark, age=0):
        p.evaluate("""([key, age]) => {
            sessionStorage.setItem(key, Date.now() - age);
            dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
        }""", [mark, age])

    back_from_form("pgTried")
    assert here.is_visible() and outside.is_visible()  # entering the form did not confirm payment
    back_from_form("pgPaid")
    clean(p)
    assert not checkout.count()
    p.locator(".frame [data-login]:visible").last.tap()
    p.wait_for_function("document.documentElement.dataset.open === 'in'")
    assert p.locator("#in").get_by_role("link", name=re.compile("Whop", re.I)).is_visible()
    p.locator("#in .back").tap()
    p.wait_for_function("document.documentElement.dataset.open === ''")
    assert not checkout.count() and not bought(p) and not p.context.away

    p.reload()
    p.wait_for_selector("#tour[data-scene='4'] .frame [data-login]:visible")
    assert not checkout.count()
    back_from_form("pgTried", 37e5)
    back_from_form("pgPaid", 37e5)
    assert here.is_visible() and outside.is_visible()
    assert outside.get_attribute("href") == plans.checkout(key)


@pytest.mark.parametrize("link", ["a[data-out]", "a[href^='/pay?']"])
def test_an_old_checkout_link_cannot_reopen_payment_before_pageshow(phone, sells, link):
    make, show = phone
    p = show(make((320, 568), state={"step": 4, "plan": "weekly"}, shell="lab"))
    old = p.locator("#dock " + link)
    assert old.is_visible()
    # On a history restore the payment marker may be visible before the new dock paints.
    p.evaluate("sessionStorage.setItem('pgPaid', Date.now())")
    old.tap()
    clean(p)
    assert p.locator("#dock .cta[data-login]").is_visible()
    assert not p.locator("#dock :is([data-out], a[href^='/pay?'], [data-act=apple])").count()
    assert not bought(p) and not p.context.away


@pytest.mark.parametrize("act", ["apple", "restore"])
def test_a_whop_account_without_a_plan_steps_aside_for_the_purchase(phone, site, sells, whop, act):
    make, show = phone
    mine = cookie(False, "user_aside")
    p = show(make(state={"step": 4}, shell="apple", session=mine))
    p.wait_for_selector("[data-act='apple']")
    assert dock(p)[0] == MONTH and not whop_auth.session_ended(mine)
    with p.expect_request("**/auth/logout"):
        p.locator(f"#dock [data-act='{act}']").tap()
    p.wait_for_function("__sent.some(([n, m]) => m.action !== 'prices' && n === 'buy')")
    assert whop_auth.session_ended(mine)                   # the app refuses a purchase while another account is signed in
    assert [m["action"] for m in bought(p)] == ["restore" if act == "restore" else "subscribe"]
    assert p.evaluate("document.documentElement.dataset.account") is None and dock(p)[0] == MONTH


def test_a_whop_payment_that_just_came_through_opens_the_board(phone, site, sells, whop):
    """The no of the page itself is seconds old and kept for 30: the payment came after it."""
    make, show = phone
    mine = cookie(False, "user_paid")
    p = show(make(state={"step": 4}, shell="apple", session=mine))
    p.wait_for_selector("[data-act='apple']")
    p.wait_for_load_state("networkidle")
    whop.paid = True
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")                         # back from the browser they paid in
    p.wait_for_function("!document.documentElement.dataset.account")
    assert p.locator("[data-act='apple']").count() == 0 and not whop_auth.session_ended(mine)


def test_a_slow_whop_never_leads_to_a_second_plan(phone, site, sells, whop):
    """Paid on Whop, and Whop takes its time to say so: the tap neither signs them out nor opens Apple's sheet."""
    make, show = phone
    mine = cookie(False, "user_slow")
    p = show(make(state={"step": 4}, shell="apple", session=mine))
    p.wait_for_selector("[data-act='apple']")
    p.wait_for_load_state("networkidle")
    whop.paid, whop.slow = True, 2.5
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    b = p.locator("[data-act='apple']")
    b.tap()
    assert b.inner_text() == "One moment" and b.is_disabled()
    p.wait_for_selector("#dock .told[role='alert']")
    assert p.locator("#dock .told").inner_text().strip() == "Could not check your membership. Tap again." and b.inner_text() == MONTH
    clean(p)
    b.tap()                                                # and again, still before the answer
    p.wait_for_function("!document.documentElement.dataset.account")                            # Whop's yes: the board
    assert not whop_auth.session_ended(mine)


def test_without_whops_answer_nobody_is_signed_out(phone, site, sells, whop):
    make, show = phone
    mine = cookie(False, "user_down")
    p = show(make(state={"step": 4}, shell="apple", session=mine))
    p.wait_for_selector("[data-act='apple']")
    p.wait_for_load_state("networkidle")
    whop.down = True
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.locator("[data-act='apple']").tap()
    p.wait_for_selector("#dock .told[role='alert']")
    assert p.locator("#signin").is_visible()                                 # the sign-in stays beside it
    assert bought(p) == [] and not whop_auth.session_ended(mine)
    p.wait_for_selector("#dock .told", state="detached", timeout=9000)
    assert p.locator("#signin").is_visible()
    whop.down = False
    p.locator("[data-act='apple']").tap()
    p.wait_for_function("__sent.some(([n, m]) => m.action === 'subscribe')")
    assert whop_auth.session_ended(mine)


def test_the_check_before_apples_sheet_is_whops_answer_of_now(site, sells, whop, monkeypatch):
    ask = lambda user, ok=False: json.loads(get(site, "/auth/apple/check", session=cookie(ok, user))[2])      # noqa: E731
    assert ask("user_a") == {"clear": True, "member": False}
    whop.paid = True                                       # one breath later: the kept no would say no for 30 seconds
    assert json.loads(get(site, "/auth/me", session=cookie(False, "user_a"))[2])["member"] is False
    status, h, body = get(site, "/auth/apple/check", session=cookie(False, "user_a"))
    assert json.loads(body) == {"clear": True, "member": True} and h["Cache-Control"] == "no-store"
    whop.down = True
    assert ask("user_b") == {"clear": False, "member": False}
    whop.down, whop.paid = False, False
    monkeypatch.setattr(whop_auth, "past_due", lambda user: True)
    assert ask("user_c") == {"clear": True, "member": False, "past_due": True}
    asked = whop.asked
    assert json.loads(get(site, "/auth/apple/check")[2]) == {"clear": True, "member": False} and whop.asked == asked      # nobody signed in: nothing to ask
    import apple_purchase
    monkeypatch.setattr(apple_purchase, "enabled", lambda: False)
    assert ask("user_d") == {"clear": False, "member": False} and whop.asked == asked


def test_the_check_costs_whop_little_even_in_a_crowd(site, sells, whop):
    """700 taps of 700 accounts at once: at most WHOP_PARALLEL questions at a time, the others are told "not clear". One account: 20 a minute."""
    from concurrent.futures import ThreadPoolExecutor
    running, most, guard, real = [0], [0], threading.Lock(), whop_auth.plan_access

    def watched(user):
        with guard:
            running[0] += 1
            most[0] = max(most[0], running[0])
        try:
            time.sleep(.01)
            return real(user)
        finally:
            with guard:
                running[0] -= 1
    whop_auth.plan_access = watched                        # the `whop` fixture puts the real one back
    with ThreadPoolExecutor(max_workers=60) as pool:
        said = list(pool.map(lambda i: whop_auth.ask_now(f"user_{i}"), range(700)))
        assert set(said) <= {False, None} and False in said and 0 < most[0] <= whop_auth.WHOP_PARALLEL
        whop.slow, before = .3, whop.asked
        list(pool.map(lambda i: whop_auth.ask_now("user_one"), range(8)))
        assert whop.asked - before <= 2                    # one person's questions share an answer
    whop.slow = 0
    said = [json.loads(get(site, "/auth/apple/check", session=cookie(False, "user_fast"))[2])["clear"] for _ in range(22)]
    assert said == [True] * 20 + [False] * 2


@pytest.mark.parametrize("size", [(320, 568), (402, 778)])
@pytest.mark.parametrize("offer", [True, False])
def test_an_apple_subscriber_finds_the_way_back_after_signing_out(phone, sells, monkeypatch, size, offer):
    import apple_purchase
    monkeypatch.setattr(apple_purchase, "offered", lambda: offer)                               # SCOUT_APPLE_OFFER=0: nothing new is sold, restoring stays
    make, show = phone
    p = show(make(size, shell="apple"))
    p.locator("#dock [data-login]").tap()
    p.wait_for_function("document.documentElement.dataset.open === 'in'")
    back = p.locator("#in [data-act='restore']")
    assert " ".join(back.inner_text().split()) == "Subscribed through Apple? Restore purchases" and "Continue with Whop" == p.locator("#whop").inner_text()
    clean(p)
    back.tap()
    assert [(m["action"], m["next"]) for m in bought(p)] == [("restore", "/#/board?welcome=1&sports=&apps=&focus=board")]
    q = show(make(size, state={"step": 4}, shell="apple"))
    if offer:
        q.wait_for_selector("[data-act='apple']")
    for plan in ("yearly", "monthly") if offer else ("weekly", "yearly", "monthly"):
        q.locator(f"[data-act='plan'][data-id='{plan}']").tap()
        assert q.locator("#dock [data-act='restore']").count() == 1 and any("Subscribe for" in t for t in dock(q)) == offer
        clean(q)
        assert q.evaluate(HALF) == 0, plan
    q.locator("#signin").tap()
    q.wait_for_function("document.documentElement.dataset.open === 'in'")
    assert q.locator("#in [data-act='restore']").is_visible()
    old = show(make(size, shell="lab"))                    # an app without Apple's sheet reads nothing about it
    old.locator("#dock [data-login]").tap()
    assert old.locator("#in [data-act='restore']").is_hidden()


@pytest.mark.parametrize("size", [(320, 568), (402, 778)])
def test_the_way_back_fits_beside_a_message_and_on_every_account(phone, sells, monkeypatch, size):
    make, show = phone
    with monkeypatch.context() as m:
        m.setattr(whop_auth, "past_due", lambda user: True)
        p = show(make(size, shell="apple", session=cookie(False)))
        assert p.locator("#in [data-act='restore']").is_visible() and "Your last payment did not go through" in p.locator("#in").inner_text()
        clean(p)
    for path in ("/?signin_error=no_account", "/?signin_error=expired"):
        p = show(make(size, shell="apple"), path)
        assert p.locator("#in [data-act='restore']").is_visible()
        clean(p)
    p = show(make(size, shell="apple", session=cookie(False)))
    assert p.locator("#in [data-act='restore']").is_visible()
    clean(p)


def test_without_apple_the_sign_in_screen_says_nothing_of_it(site):
    for session in (None, cookie(False)):
        page = get(site, session=session)[2].decode("utf-8")
        assert 'data-act="restore">Subscribed through Apple? <b>' not in page.split('<script type="application/json"')[0] and "restore" not in data_of(page.encode())


def test_a_running_plan_never_sees_the_apple_offer(phone, site, sells, monkeypatch):
    make, show = phone
    monkeypatch.setattr(whop_auth, "past_due", lambda user: True)
    assert "purchases" not in data_of(get(site, session=cookie(False))[2])                       # Whop is still trying their card
    site.access["user_1"] = True
    assert b"pg-tour-data" not in get(site, session=cookie(True))[2]                             # a member gets the board, never the plans


@pytest.mark.parametrize("size", [(320, 568), (402, 778)])
@pytest.mark.parametrize("due", [False, True])
def test_an_apple_subscription_that_ended_or_was_not_paid(phone, sells, monkeypatch, size, due):
    import apple_purchase
    state = {"ok": False, "user": "apple_x", "name": "Apple member", "billing_provider": "apple", **({"due": True} if due else {})}
    monkeypatch.setattr(apple_purchase, "user_of", lambda value: "apple_x")
    monkeypatch.setattr(apple_purchase, "refused", lambda value: True)
    monkeypatch.setattr(apple_purchase, "session", lambda value: dict(state))
    make, show = phone
    ctx = make(size, shell="apple", session="apple.x.y")
    p = show(ctx)
    clean(p)
    assert p.locator("#in-title").inner_text() == ("Apple could not take your last payment" if due else "Your Apple subscription has ended")
    said = p.locator("#in .go :is(a, button):visible").all_inner_texts()
    assert len(set(p.locator("#in .go :is(.cta, .alt):visible").evaluate_all("l => l.map(b => Math.round(b.getBoundingClientRect().width))"))) == 1
    assert said[:2] == ["Open my Apple subscription" if due else "See the plans", "Sign in with Whop"]
    if due:
        p.locator("[data-act='manage']").tap()
        assert [m for n, m in p.evaluate("__sent") if n == "buy"] == [{"action": "manage"}]     # no plan to buy twice
        q = show(make(size, state={"step": 4}, shell="apple", session="apple.x.y"))              # nor on the plan step, which the tour leads to
        assert dock(q) == ["Open my Apple subscription"] and "whop.com" not in q.locator("#dock").inner_html()
        clean(q)
        q.evaluate("pgPrices({monthly: '$19.99', yearly: '$199.99'})")                          # an answer of the App Store changes nothing here
        page = " ".join(q.locator("body").inner_text().split())
        assert "Your plan through Apple is Prop Grader." in page and q.locator(".knob").inner_text() == "Prop Grader"
        for wrong in ("1Time Esports plays", "1Time plays", "reviews on Whop", "$", "a month", "alerts"):      # Whop's plan, its price and its store's rating
            assert wrong not in page, wrong
        assert q.locator("[data-act='plan']").count() == 0 and all(t.strip() for t in q.locator(".gets li").all_inner_texts())
        clean(q)
    else:
        p.locator("#in [data-act='offers']:visible").tap()
        p.wait_for_selector("[data-act='apple']")
        assert dock(p)[0] == MONTH
        assert ctx.cookies()                               # their own Apple sign-in stays: the app renews that very one


@pytest.mark.parametrize("size", SIZES)
def test_the_apple_plan_step_fits_every_phone(phone, sells, size):
    make, show = phone
    p = show(make(size, state={"step": 4}, shell="apple"))
    p.wait_for_selector("[data-act='apple']")
    for plan in ("yearly", "monthly"):
        p.locator(f"[data-act='plan'][data-id='{plan}']").tap()
        clean(p)
        assert p.evaluate(HALF) == 0, plan


def test_the_whole_way_and_what_the_app_is_told(phone):
    make, show = phone
    p = show(make(shell="lab"))
    next_ = lambda act="next": p.locator(f"#dock [data-act='{act}']").tap()
    scene = lambda n: p.wait_for_selector(f"#tour[data-scene='{n}']")
    choose_path(p, "full"); scene(0)
    p.locator(".half.under").tap()
    assert "So did the grader." in p.locator("h1").inner_text()
    clean(p)
    next_(); scene(1); clean(p)
    p.locator("[data-act='lab']").tap()                    # the app's own Line Lab, with this very line
    lab = [m for _, m in p.evaluate("__sent") if m["action"] == "lab"][-1]["study"]
    assert lab["title"] == "Ladd McConkey · Receptions" and lab["target"] == 5.5 and len(lab["samples"]) == 10
    assert sum(s["value"] < 5.5 for s in lab["samples"]) == 8
    assert [s["label"] for s in lab["samples"]] == [f"Game {n}" for n in range(1, 11)]
    assert set(lab) == {"title", "subtitle", "target", "samples", "historyNote"} and lab["historyNote"] == "Replay"
    p.locator("[data-act='app'][data-id='prizepicks']").tap()
    assert "The A is gone." in p.locator("h1").inner_text()
    next_(); scene(2)
    for _ in range(2):
        p.locator(".half.over").tap(); clean(p); next_("turn")
    next_("swap"); clean(p)
    next_(); scene(3); clean(p)
    next_(); scene(4); clean(p)
    assert p.locator("#when").text_content() == "Replay"
    touches = [m for name, m in p.evaluate("__sent") if m["action"] != "lab"]
    kinds = [m.get("kind") for m in touches]
    assert kinds.count("light") >= 6 and "medium" in kinds, touches
    assert all(set(m) == {"action", "kind"} and m["action"] == "haptic" and m["kind"] in ("light", "medium") for m in touches), touches
    assert not [n for n, _ in p.evaluate("__sent") if n != "research"]
    for n in (3, 2, 1, 0, "door"):                         # and all the way back
        p.locator("#top [data-act='back']").tap(); scene(n)


def test_without_the_apps_own_calls_nothing_is_missing(phone):
    make, show = phone
    p = show(make(state={"step": 1, "calls": {"nfl": "under"}}))
    assert p.locator("[data-act='lab']").count() == 0 and p.locator("#dock .acts > *").count() == 2
    q = show(make(state={"step": 1, "calls": {"nfl": "under"}}, once="window.webkit = {messageHandlers: {propGraderResearch: {postMessage() { throw new Error('gone'); }}}}"))
    assert q.locator("[data-act='lab']").inner_text() == "Line Lab"
    q.locator("[data-act='lab']").tap()                    # a shell that refuses the call: the button goes, the tour stays
    assert q.locator("[data-act='lab']").count() == 0 and q.locator("#dock [data-act='next']").is_visible()


def test_no_membership_leads_to_the_plans_or_another_account(phone, site):
    make, show = phone
    ctx = make(session=cookie(False))
    p = show(ctx)
    assert p.evaluate("document.documentElement.dataset.open") == "in" and p.locator("#whop").inner_text() == "Use another Whop account"
    assert p.locator("#in").get_by_text("New to Prop Grader?").is_hidden()
    p.locator("[data-act='offers']").tap()
    p.wait_for_selector("#tour[data-scene='4']")
    assert "Pay here in the app" in p.locator("#dock").inner_text() and "pay on Whop in your browser" in p.locator("#dock").inner_text()
    p.locator("[data-act='back']").first.tap()             # back is back to where the plans were asked for
    p.wait_for_function("document.documentElement.dataset.open === 'in'")
    p.locator("#whop").tap()
    p.wait_for_function("localStorage.length === 1")
    p.wait_for_timeout(300)
    assert ctx.away == ["/auth/login?next=%2F%23%2Fboard"]
    site.access["user_1"] = True                           # paid meanwhile: the page asks, and the board opens by itself
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_function("!document.documentElement.dataset.account")
    assert p.locator("#in").count() == 0


@pytest.mark.parametrize("size", [(320, 568), (402, 778)])
def test_a_failed_payment_leads_to_the_card_not_to_the_plans(phone, site, monkeypatch, size):
    monkeypatch.setattr(whop_auth, "past_due", lambda user: True)
    make, show = phone
    ctx = make(size=size, session=cookie(False))
    p = show(ctx)
    said = " ".join(p.locator("#in").inner_text().split())
    assert "Your last payment did not go through Update your card on Whop. Your board opens here by itself once the payment is through." in said
    assert "No membership" not in said and p.locator("[data-act='offers']").is_hidden() and p.evaluate(CHECK) == []
    card = p.get_by_role("link", name="Update your card on Whop")
    assert card.get_attribute("href") == "https://whop.com/@me/settings/memberships" and p.locator("#whop").inner_text() == "Use another Whop account"
    a, b = card.bounding_box(), p.locator("#whop").bounding_box()
    assert min(a["height"], b["height"]) >= 44 and a["y"] + a["height"] <= b["y"] and b["y"] + b["height"] <= size[1]
    site.access["user_1"] = True                           # paid: the page asks, and the board opens by itself
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_function("!document.documentElement.dataset.account")


def test_reload_and_our_own_pages_bring_the_same_screen_back(phone):
    make, show = phone
    p = show(make())
    p.locator(".more-players").tap()
    p.locator(".again").tap()
    p.wait_for_function("document.querySelector('.who-t b').textContent === 'IceBerg'")
    p.locator("#top [data-act=tourInfo]").tap()
    p.locator("dialog.tour-info nav a").first.tap()        # the privacy page, in the same web view
    p.wait_for_url("**/privacy")
    p.go_back()
    p.wait_for_function("document.querySelector('.who-t b') && document.querySelector('.who-t b').textContent === 'IceBerg'")
    p.locator("#dock [data-login]").tap()
    p.wait_for_function("document.documentElement.dataset.open === 'in'")
    p.reload()
    p.wait_for_function("document.documentElement.dataset.open === 'in' && document.querySelector('.vd')")
    p.locator("#in .back").tap()
    p.wait_for_function("document.documentElement.dataset.open === ''")
    # More already offers the individual tools. Its Start button enters the tour directly.
    assert p.locator("#tour[data-players] .who-t b").inner_text() == "IceBerg"
    assert p.locator("#dock .tools").is_visible()
    p.locator("#dock [data-act=start]").tap()
    p.wait_for_selector("#tour[data-scene='0']")
    assert p.locator("dialog.tour-path[open]").count() == 0
    p.locator(".half.over").tap()
    p.reload()
    p.wait_for_selector("#tour[data-scene='0']")
    assert "You said Over." in p.locator("h1").inner_text() and p.locator(".big .g").inner_text() == "A"
