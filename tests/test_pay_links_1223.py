"""Owner 2026-12-23 ("Make our life easier", Whop Pay): every Weekly, Monthly and Yearly button of the site leads to our own pay page, which
holds Whop's form. Covered: where a button leads and when it stays Whop's own link (an owner's link, another plan, both switches), the served
pages, the ad's utm tags, /save50, the Whop Pixel's visitor on the way to the form, and that nothing of Whop's form loads anywhere else.
No network and no payment: Whop's form is the stand-in of test_pay_1223, every other outside address is refused."""
import json
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

import landing_funnel
import landing_multi3
import landing_v3
import pay
import plans
import seo
import server
import whop_auth
from tests.test_audit13_site import get, site  # noqa: F401
from tests.test_landing_v3 import srv  # noqa: F401
from tests.test_pay_1223 import APP_UA, HOME, STAND_IN, data, hdr, page, words
from tests.test_plans_three_served import fetch
from tests.test_plans_three_served import live as plain  # noqa: F401
from tests.test_landing import cookie
from tests.test_landing_multi import _flags
from tests.test_landing_multi3 import everything_on

try:
    from tests.test_upgrade_browser import browser  # noqa: F401
except ImportError:
    pass

KEYS = ["weekly", "monthly", "yearly"]
OURS = {k: "/pay?plan=" + k for k in KEYS}
WHOP = {k: plans.default_checkout(plans.get(k)) for k in KEYS}


@pytest.fixture
def live(plain, monkeypatch, tmp_path):  # noqa: F811
    """The server with the pages the live site shows today: the home page of Dec 23, /start and the sport pages."""
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD", "SCOUT_LANDING_1223", "SCOUT_HOME_HERO", "SCOUT_START_V2", "SCOUT_START_PAGE"):
        monkeypatch.delenv(k, raising=False)
    for k in ("SCOUT_LANDING_STORY", "SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED", "SCOUT_SEO", "SCOUT_CSP", "SCOUT_GRADE_EVERY"):
        monkeypatch.setenv(k, "1")
    _flags(monkeypatch, SCOUT_LANDING_MULTI2="1", SCOUT_LANDING_MULTI3="1")
    everything_on(monkeypatch)
    monkeypatch.setattr(seo, "_CACHE", {})
    monkeypatch.setattr(landing_funnel, "_schedule", lambda: None)
    landing_multi3._CACHE.clear()
    landing_v3.reset()
    yield plain
    landing_multi3._CACHE.clear()


@pytest.fixture(autouse=True)
def unset(monkeypatch):
    for k in ("SCOUT_PAY", "SCOUT_PAY_LINKS", "SCOUT_PAY_APP", "SCOUT_WHOP_PIXEL", "LANDING_WEEKLY_URL", "LANDING_MONTHLY_URL", "LANDING_JOIN_URL", "PLANS_SHOW",
              "PLANS_HIDE", "PUBLIC_URL"):
        monkeypatch.delenv(k, raising=False)
    landing_v3.reset()
    yield
    landing_v3.reset()


# ---------------------------------------------------------------------------------------------------- where a button leads
def test_a_plan_button_leads_to_our_page_and_checkout_stays_whops_own():
    assert {k: plans.button_url(k) for k in KEYS} == OURS and {k: plans.checkout(k) for k in KEYS} == WHOP
    assert {k: plans.button_url(k) for k in plans.KEYS if k not in KEYS} == {k: plans.checkout(k) for k in plans.KEYS if k not in KEYS}      # pay.py does not sell these
    assert set(KEYS) == {p["key"] for p in pay._plan_rows()}                                # and every plan it is asked for, it has


@pytest.mark.parametrize("name", ["SCOUT_PAY_LINKS", "SCOUT_PAY"])
def test_either_switch_gives_the_direct_links_back(monkeypatch, name):
    a = plans.public_list()
    monkeypatch.setenv(name, "0")
    assert {k: plans.button_url(k) for k in KEYS} == WHOP and plans.public_list() is not a
    assert [(p["checkout"], p["pay"]) for p in plans.public_list()] == [(WHOP[k], "") for k in KEYS]
    assert (server.landing_monthly_url(), server.landing_weekly_url(), server.landing_join_url()) == (WHOP["monthly"], WHOP["weekly"], WHOP["monthly"])


def test_a_link_the_owner_put_there_stays_whops_own(monkeypatch):
    """It can carry an affiliate code (a) or a promo code, which Whop's own page reads and ours does not."""
    mine = WHOP["monthly"] + "?a=somebody&promoCode=X"
    monkeypatch.setenv("LANDING_MONTHLY_URL", mine)
    assert plans.button_url("monthly") == mine and plans.pay_url("monthly") == "" and plans.button_url("weekly") == OURS["weekly"]
    assert mine.replace("&", "&amp;") in plans.grid_html() and server.landing_monthly_url() == mine


def _links(html):
    """href -> count of every plan link a visitor can press; the page script's own copy of Whop's link is not one."""
    return re.findall(r'<a\b[^>]*?\shref="((?:/pay\?|https://whop\.com/checkout/)[^"]*)"', html)


@pytest.mark.parametrize("path", ["/", "/start", "/cs2-props", "/nba-props", "/save50"])
def test_every_plan_button_of_the_public_pages_follows_the_switch(live, monkeypatch, path):
    monkeypatch.delenv("SCOUT_PAY_LINKS", raising=False)
    st, _h, html = fetch(live, path)
    on = _links(html)
    assert st == 200 and on and set(on) <= set(OURS.values()), (path, set(on))
    assert "cdn.whop.com" not in html                                                       # the form's script is the pay page's alone
    monkeypatch.setenv("SCOUT_PAY_LINKS", "0")
    landing_v3.reset()
    off = _links(fetch(live, path)[2])
    assert [WHOP[u.rsplit("=", 1)[1]] for u in on] == off, path                             # the same buttons, one for one, with today's links


def test_the_tour_and_the_members_only_answers_name_both_links(live, monkeypatch):
    html = fetch(live, "/tour")[2]
    assert all(f'"pay":"{OURS[k]}"' in html.replace('": "', '":"') and WHOP[k] in html for k in KEYS)
    for path, headers in (("/auth/me", {}), ("/auth/me", cookie(ok=False)), ("/api/board", cookie(ok=False)), ("/api/reviews/me", cookie(ok=False))):
        d = json.loads(fetch(live, path, headers)[2])
        assert (d["join"], d["join_pay"]) == (WHOP["monthly"], OURS["monthly"]) and [p["pay"] for p in d["plans"]] == list(OURS.values()), path
    monkeypatch.setenv("SCOUT_PAY_LINKS", "0")
    d = json.loads(fetch(live, "/auth/me")[2])
    assert (d["join"], d["join_pay"]) == (WHOP["monthly"], "") and '"pay":""' in fetch(live, "/tour")[2].replace('": "', '":"')


@pytest.mark.parametrize("rel", ["web/index.html", "web/lol.html", "web/sports/shell.js", "web/v3/views.js", "web/reviews.js"])
def test_a_gate_draws_our_page_only_when_it_is_exactly_that(rel):
    src = (server.WEB.parent / rel).read_text(encoding="utf-8")
    assert src.count(r"/^\/pay\?plan=[a-z]+$/.test(u)") == 1 and "join_pay" in src and "payPage(p.pay) || p.checkout" in src


# ---------------------------------------------------------------------------------------------------- /pay hands on what belongs to the visit
def test_the_pixels_visitor_goes_along_to_the_address_of_the_form(site):
    site.setattr(whop_auth, "enabled", lambda: True)
    site.setattr(whop_auth, "session", lambda v: None)
    site.setenv("PUBLIC_URL", HOME)
    to = lambda q: hdr(get("/pay?" + q, headers={"Host": "propsgrader.com"}), "Location")
    assert to("plan=weekly&utm_source=x&wuid=wuid_Ab-9_z") == [HOME + "/pay?plan=weekly&utm_source=x&wuid=wuid_Ab-9_z"]
    for bad in ("", "abc", "wuid_", "wuid_a%0d%0aX:1", "wuid_" + "a" * 129, "%22%3E%3Cscript%3E"):
        assert to("plan=weekly&wuid=" + bad) == [HOME + "/pay?plan=weekly"], bad


def test_without_a_form_the_visitor_is_handed_on_to_whop_with_the_ads_tags(site):
    site.setenv("SCOUT_PAY", "0")
    h = get("/pay?plan=yearly&utm_source=ig&utm_campaign=a+b&next=https://evil.example")
    assert h.code == 302 and hdr(h, "Location") == [WHOP["yearly"] + "?utm_source=ig&utm_campaign=a+b"]
    site.delenv("SCOUT_PAY")
    site.setenv("SCOUT_PAY_APP", "0")                                                       # while Apple reviews the app
    assert hdr(get("/pay?plan=weekly&from=app", headers={"User-Agent": APP_UA}), "Location") == [WHOP["weekly"]]
    assert get("/pay?plan=weekly").code == 200


def test_the_pixel_is_asked_for_in_a_browser_and_never_in_the_app(site):
    for who, came, on, want in (({}, "", None, True), ({}, "", "0", False), ({}, "&from=app", None, False), ({"User-Agent": APP_UA}, "&from=app", None, False)):
        site.setenv("SCOUT_WHOP_PIXEL", on) if on else site.delenv("SCOUT_WHOP_PIXEL", raising=False)
        h, html = page("/pay?plan=weekly" + came, **who)
        assert data(html)["pixel"] is want and ("t.whop.tw" in hdr(h, "Content-Security-Policy")[0]) is want, (who, came, on)


def test_whoever_is_signed_in_when_the_payment_is_through_goes_straight_to_the_board(site):
    who = {"good-in": True, "good-out": False}
    site.setattr(whop_auth, "enabled", lambda: True)
    site.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": "Tester", "ok": who[v]} if v in who else None)
    first = lambda path, **h: re.search(r'<a class="cta" href="([^"]+)">', page(path, **h)[1]).group(1)
    done = "/pay/done?plan=weekly&status=succeeded&payment=pay_abc123456"
    assert first(done, Cookie="cs2s=good-in") == "/#/board" and "You are signed in already" in words(page(done, Cookie="cs2s=good-in")[1])
    assert first(done, Cookie="cs2s=good-out") == first(done) == pay.LOGIN                    # Whop does not say so yet, or nobody is signed in: the sign-in asks Whop anew
    assert "Tester" not in page(done, Cookie="cs2s=good-in")[1]
    assert first("/pay/done?plan=weekly&status=failed", Cookie="cs2s=good-in") == "/pay?plan=weekly#form"


@pytest.mark.parametrize("status, to", [("active", "/#/board"), ("expired", pay.LOGIN)])
def test_a_buyer_who_was_signed_in_without_a_plan_is_a_member_as_soon_as_whop_says_so(site, status, to):
    """The usual buyer: signed in, no plan, pays. Their cookie still says no; Whop is asked, and its answer decides, not the address."""
    from tests.test_whop import WEEKLY, _whop
    _whop(site, [{"user_id": "user_new", "plan_id": WEEKLY, "status": status}])
    site.setattr(whop_auth, "enabled", lambda: True)
    now = int(time.time())
    cookie_ = "cs2s=" + whop_auth._sign({"u": "user_new", "n": "Tester", "ok": False, "chk": now - 60, "exp": now + 86400})
    html = page("/pay/done?plan=weekly&status=succeeded&payment=pay_abc123456", Cookie=cookie_)[1]
    assert re.search(r'<a class="cta" href="([^"]+)">', html).group(1) == to


def test_the_connection_is_opened_early_only_where_a_button_leads_away(monkeypatch):
    body = b'<html><head></head><body><a href="/pay?plan=weekly">x</a></body></html>'
    assert landing_v3._warm_pay(body) is body                                               # no PUBLIC_URL: the form is right here
    monkeypatch.setenv("PUBLIC_URL", HOME)
    out = landing_v3._warm_pay(body)
    assert out.endswith(b"</script></body></html>") and out.count(HOME.encode()) == 1 and b"whop" not in out
    other = b"<html><head></head><body><p>x</p></body></html>"
    assert landing_v3._warm_pay(other) is other


# ---------------------------------------------------------------------------------------------------- in a real browser
def until(p, js):
    """Playwright's own wait uses eval, which the site's policy refuses."""
    for _ in range(150):
        if p.evaluate(js):
            return
        p.wait_for_timeout(100)
    raise AssertionError(js)


class Visit:
    def __init__(self, browser, port, cookies=(), init=""):
        self.base, self.asked = f"http://127.0.0.1:{port}", []
        self.ctx = browser.new_context(viewport={"width": 402, "height": 778}, reduced_motion="reduce")
        if init:
            self.ctx.add_init_script(init)
        self.ctx.add_cookies([{"name": n, "value": v, "url": self.base} for n, v in cookies])
        self.ctx.route("**/*", self.rule)
        self.page = self.ctx.new_page()

    def rule(self, route):
        url = route.request.url
        if url.startswith(self.base):
            return route.continue_()
        self.asked.append(url)
        if url.startswith("https://cdn.whop.com/"):
            js = urlsplit(url).path.endswith(".js")
            return route.fulfill(content_type="text/javascript" if js else "text/html", body=STAND_IN if js else "<!doctype html><title>form</title>")
        return route.abort()

    def open(self, path):
        self.page.goto(self.base + path, wait_until="domcontentloaded")
        return self.page

    def hrefs(self):
        return self.page.eval_on_selector_all('a[href^="/pay?"],a[href*="whop.com/checkout/"]', "as => as.map(a => a.getAttribute('href'))")


@pytest.fixture
def visit(browser, live):  # noqa: F811
    made = []

    def go(**how):
        made.append(Visit(browser, live, **how))
        return made[-1]
    yield go
    for v in made:
        v.ctx.close()


@pytest.mark.parametrize("path", ["/", "/start"])
def test_the_ads_tags_go_along_and_nothing_else_of_the_address(visit, path):
    v = visit()
    v.open(path + "?utm_source=ig&utm_campaign=c1&plan=trial&next=https://evil.example")
    until(v.page, "document.querySelector('a[href^=\"/pay?\"]').href.includes('utm_')")
    for h in v.hrefs():
        q = parse_qs(urlsplit(h).query)
        assert urlsplit(h).path == "/pay" and q.pop("plan")[0] in KEYS and q == {"utm_source": ["ig"], "utm_campaign": ["c1"]}, h
    assert not [u for u in v.asked if "cdn.whop.com" in u]                                   # Whop's form is not touched before the pay page


def test_the_win_back_link_still_leads_to_whop_with_its_code(visit):
    v = visit()
    v.open("/save50?utm_source=dm")
    until(v.page, "document.querySelector('a.btn-nav').href.includes('promoCode')")
    got = v.hrefs()
    monthly = [h for h in got if "monthly" in h or plans.get("monthly").plan_id in h]
    assert monthly and set(monthly) == {WHOP["monthly"] + "?promoCode=SAVE50&utm_source=dm"}
    assert {urlsplit(h).query.split("&")[0] for h in got if h not in monthly} <= {"plan=weekly", "plan=yearly"}


def test_a_tap_takes_the_pixels_visitor_to_the_form_and_out_of_the_address(visit):
    v = visit(cookies=[("_wuid", "wuid_Visitor-1")])
    v.open("/start?utm_source=ig")
    a = v.page.locator('a[href^="/pay?plan=monthly"]:visible').first
    before = a.get_attribute("href")
    with v.page.expect_request(lambda r: "/pay?" in r.url) as req:
        a.click()
    assert parse_qs(urlsplit(req.value.url).query) == {"plan": ["monthly"], "utm_source": ["ig"], "wuid": ["wuid_Visitor-1"]} and "wuid" not in before
    v.page.wait_for_selector("body[data-state='form']")
    assert "wuid" not in v.page.url and "utm_source=ig" in v.page.url
    assert v.page.evaluate("window.__whop.global.skipPixel") is False
    assert v.page.evaluate("window.whop === undefined")                                    # an element with that id would be taken for the pixel, and none would load
    assert v.page.evaluate("localStorage.getItem('_wuid')") == "wuid_Visitor-1" and "_wuid=wuid_Visitor-1" in v.page.evaluate("document.cookie")
    form = v.page.evaluate("window.__whop.forms[0].sent")
    assert form["plan"] == plans.get("monthly").plan_id and form["attribution"]["utmSource"] == "ig"


def test_who_asks_not_to_be_followed_is_not(visit):
    v = visit(cookies=[("_wuid", "wuid_Visitor-1")], init="Object.defineProperty(navigator, 'globalPrivacyControl', {value: true})")
    v.open("/start")
    v.page.locator('a[href^="/pay?plan=monthly"]:visible').first.click()
    v.page.wait_for_selector("body[data-state='form']")
    assert v.page.evaluate("window.__whop.global.skipPixel") is True and not [u for u in v.asked if "t.whop.tw" in u]


def test_the_buttons_work_without_a_script(browser, live):  # noqa: F811
    ctx = browser.new_context(java_script_enabled=False, viewport={"width": 402, "height": 778})
    try:
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(f"http://127.0.0.1:{live}") else r.abort())
        p = ctx.new_page()
        for path in ("/", "/start"):
            p.goto(f"http://127.0.0.1:{live}{path}", wait_until="domcontentloaded")
            p.goto(f"http://127.0.0.1:{live}" + p.locator('a[href="/pay?plan=weekly"]').first.get_attribute("href"), wait_until="domcontentloaded")
            assert p.locator("a[data-whop]:visible").first.get_attribute("href") == WHOP["weekly"]      # no form without a script: Whop's own page is one tap away
    finally:
        ctx.close()


@pytest.mark.parametrize("path", ["/start"])
def test_the_page_still_counts_the_tap(visit, path):
    v = visit()
    v.open(path)
    sent = []
    v.page.on("request", lambda r: sent.append((r.url, r.post_data)) if r.method == "POST" else None)
    a = v.page.locator('a[data-ev][href^="/pay?"]:visible').first
    name = a.get_attribute("data-ev")
    a.click()
    v.page.wait_for_selector("body[data-place]")
    assert [b for _u, b in sent if name in (b or "") or name in _u], (name, sent)
