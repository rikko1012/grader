"""Whop's affiliates (checker, Dec 24, 2026): a sale on our /pay page carries no affiliate's credit, because only whop.com can read the cookie an
affiliate's link leaves. So a buyer who has a partner's code in our address, or who came to us from whop.com, ends on Whop's own page again
(referral.py), on every button, also later in the visit and over the sign-in. Everybody else keeps our form. No network, no payment."""
from urllib.parse import parse_qs, urlsplit

import pytest

import legal
import referral
import server
import whop_auth
from tests.test_audit13_site import get, site  # noqa: F401
from tests.test_landing_v3 import srv  # noqa: F401
from tests.test_pay_1223 import APP_UA, HOME, hdr, words
from tests.test_pay_links_1223 import WHOP, live, unset, visit  # noqa: F401
from tests.test_plans_three_served import live as plain  # noqa: F401

try:
    from tests.test_upgrade_browser import browser  # noqa: F401
except pytest.skip.Exception:
    @pytest.fixture
    def browser():
        pytest.skip("Playwright is not installed here")

FROM_WHOP = {"Referer": "https://whop.com/"}


@pytest.fixture(autouse=True)
def _switch(monkeypatch):
    monkeypatch.delenv("SCOUT_PAY_REFERRAL", raising=False)


@pytest.fixture
def two(site):
    """Both addresses, sign-in on, nobody signed in."""
    site.setattr(whop_auth, "enabled", lambda: True)
    site.setattr(whop_auth, "session", lambda v: None)
    site.setenv("PUBLIC_URL", HOME)
    return site


def to(path, **headers):
    h = get(path, headers={k.replace("_", "-"): v for k, v in headers.items()})
    assert h.code == 302, (path, h.code)
    return hdr(h, "Location")[0]


def kept(h):
    return [c.partition(";")[0].partition("=")[2] for c in hdr(h, "Set-Cookie") if c.startswith(referral.COOKIE + "=")]


# ---------------------------------------------------------------------------------------------------- /pay
def test_a_partners_code_ends_on_whops_own_page_with_the_code_and_the_ads_tags(two):
    there = to("/pay?plan=yearly&a=anna-1&utm_source=ig&next=https://evil.example", Host="propsgrader.com")
    assert there == HOME + "/pay?plan=yearly&utm_source=ig&a=anna-1"
    assert to(there[len(HOME):], Host="cs2-scout.onrender.com") == WHOP["yearly"] + "?a=anna-1&utm_source=ig"


def test_whoever_came_from_whop_ends_there_too_and_whop_knows_who_sent_them(two):
    for ref in ("https://whop.com/", "https://dash.whop.com/x"):
        there = to("/pay?plan=weekly", Host="propsgrader.com", Referer=ref)
        assert there == HOME + "/pay?plan=weekly&via=whop" and to(there[len(HOME):], Host="cs2-scout.onrender.com") == WHOP["weekly"]
    for ref in ("https://propsgrader.com/", "https://whop.com.evil.example/", "https://notwhop.com/", "https://x.com/whop.com", "https://[", ""):
        assert to("/pay?plan=weekly", Host="propsgrader.com", Referer=ref) == HOME + "/pay?plan=weekly", ref


@pytest.mark.parametrize("bad", ["a%0d%0aSet-Cookie:x=1", "%3Cscript%3E", "a" * 256, "a b", "a%26promoCode=X", "~whop"])
def test_what_is_no_code_still_leads_to_whop_and_is_repeated_nowhere(live, two, bad):
    assert to("/pay?plan=weekly&a=" + bad, Host="cs2-scout.onrender.com") == WHOP["weekly"]
    assert kept(get("/start?a=" + bad)) == [referral.VIA]


def test_a_cookie_somebody_wrote_themselves_is_checked_as_well(two):
    assert get("/pay?plan=weekly", headers={"Host": "cs2-scout.onrender.com", "Cookie": "pg_ref=<b>"}).code == 200
    assert to("/pay?plan=weekly", Host="cs2-scout.onrender.com", Cookie="pg_ref=anna") == WHOP["weekly"] + "?a=anna"


def test_everybody_else_keeps_the_form(two):
    h = get("/pay?plan=weekly&utm_source=ig", headers={"Host": "cs2-scout.onrender.com", "Referer": "https://propsgrader.com/"})
    assert h.code == 200 and b"pg-pay-data" in h.wfile.getvalue() and not kept(h)


def test_a_member_is_told_so_before_anybody_gets_credit(two):
    two.setattr(whop_auth, "session", lambda v: {"user": "u", "name": "Tester", "ok": True})
    h = get("/pay?plan=weekly&a=anna", headers={"Host": "cs2-scout.onrender.com", "Cookie": "cs2s=x"})
    assert h.code == 200 and "You already have Prop Grader" in words(h.wfile.getvalue().decode("utf-8"))


def test_the_owners_own_link_keeps_its_own_name(two):
    two.setenv("LANDING_WEEKLY_URL", WHOP["weekly"] + "?a=mine")
    assert to("/pay?plan=weekly&a=anna&utm_source=ig", Host="cs2-scout.onrender.com") == WHOP["weekly"] + "?a=mine&utm_source=ig"


def test_the_code_goes_along_where_there_is_no_form_either(two):
    two.setenv("SCOUT_PAY_APP", "0")
    assert to("/pay?plan=weekly&from=app&a=anna", User_Agent=APP_UA) == WHOP["weekly"] + "?a=anna"


def test_a_page_inside_another_site_gets_whops_page_not_a_refusal(two):
    for dest in ("iframe", "frame"):
        assert to("/pay?plan=weekly&utm_source=x", Host="propsgrader.com", Sec_Fetch_Dest=dest) == WHOP["weekly"] + "?utm_source=x"
    assert get("/pay?plan=weekly", headers={"Host": "cs2-scout.onrender.com", "Sec-Fetch-Dest": "document"}).code == 200


def test_the_switch(two):
    two.setenv("SCOUT_PAY_REFERRAL", "0")
    assert to("/pay?plan=weekly&a=anna", Host="propsgrader.com", **FROM_WHOP) == HOME + "/pay?plan=weekly"
    assert get("/pay?plan=weekly&a=anna", headers={"Host": "cs2-scout.onrender.com", "Cookie": "pg_ref=anna"}).code == 200
    assert not kept(get("/start?a=anna", headers=FROM_WHOP))


# ---------------------------------------------------------------------------------------------------- what is remembered, and by whom
@pytest.mark.parametrize("path", ["/", "/start", "/cs2-props", "/reviews", "/tour", "/save50"])
def test_the_page_they_arrive_on_remembers_it(live, two, path):
    assert kept(get(path + "?a=anna", headers={"Host": "propsgrader.com"})) == ["anna"], path
    h = get(path, headers={"Host": "propsgrader.com", **FROM_WHOP})
    assert kept(h) == [referral.VIA], path
    line = next(c for c in hdr(h, "Set-Cookie") if c.startswith("pg_ref="))
    assert "Max-Age" not in line and "HttpOnly" in line and "Secure" in line and "SameSite=Lax" in line
    assert not kept(get(path, headers={"Host": "propsgrader.com", "Referer": "https://www.instagram.com/"})), path
    assert not kept(get(path, headers={"Host": "propsgrader.com", "Cookie": "pg_ref=anna", **FROM_WHOP})), path      # the name says more


def test_a_sign_in_that_comes_back_from_whop_is_no_referral(live, two):
    assert not kept(get("/?signin_error=expired", headers={"Host": "propsgrader.com", **FROM_WHOP}))
    assert not kept(get("/", headers={"Host": "cs2-scout.onrender.com", "Cookie": "cs2s=x", **FROM_WHOP}))
    assert not kept(get("/pay/done?plan=weekly&status=failed", headers=FROM_WHOP))


def test_no_answer_that_is_kept_for_others_carries_it(live, two):
    for path in ("/terms", "/privacy", "/start/film.mp4", "/v3/member.css", "/auth/me", "/robots.txt"):
        assert not kept(get(path + "?a=anna", headers=FROM_WHOP)), path


def test_it_goes_along_to_the_address_of_the_sign_in(two):
    assert to("/auth/login?next=reviews", Host="propsgrader.com", Cookie="pg_ref=anna") == HOME + "/auth/login?next=reviews&a=anna"
    assert to("/auth/login", Host="propsgrader.com", Cookie="pg_ref=" + referral.VIA) == HOME + "/auth/login?via=whop"
    assert to("/auth/login", Host="propsgrader.com") == HOME + "/auth/login"
    two.setattr(whop_auth, "start_login", lambda: ("https://api.whop.com/oauth/authorize?x=1", "pkce"))
    h = get("/auth/login?a=anna", headers={"Host": "cs2-scout.onrender.com"})
    assert h.code == 302 and kept(h) == ["anna"] and hdr(h, "Location") == ["https://api.whop.com/oauth/authorize?x=1"]


def test_the_policy_names_the_cookie_only_while_there_is_one(monkeypatch):
    say = "until you close the browser, that a page on Whop or a partner's link brought you here"
    assert say in legal.page("/privacy").decode("utf-8")
    monkeypatch.setenv("SCOUT_PAY_REFERRAL", "0")
    assert say not in legal.page("/privacy").decode("utf-8")
    monkeypatch.delenv("SCOUT_PAY_REFERRAL")
    monkeypatch.setenv("SCOUT_PAY", "0")
    assert say not in legal.page("/privacy").decode("utf-8")


# ---------------------------------------------------------------------------------------------------- in a real browser
@pytest.fixture
def out(live, monkeypatch):  # noqa: F811
    """Where our server hands a browser on to Whop. A browser follows a redirect without asking the stand-ins, so the way ends here: Whop's real page
    is never opened by a test."""
    went, real = [], server.Handler.redirect

    def redirect(self, location, cookies=()):
        if "whop.com" not in urlsplit(location).netloc:
            return real(self, location, cookies)
        went.append(location)
        return self.send(200, b"<!doctype html><title>handed on</title>", "text/html; charset=utf-8")
    monkeypatch.setattr(server.Handler, "redirect", redirect)
    return went


def _press(v, key):
    v.page.locator(f'a[href^="/pay?plan={key}"]:visible').first.click()
    v.page.wait_for_url("**/pay?**")


def _on_whop(url, key, **want):
    u = urlsplit(url)
    return u.netloc == "whop.com" and u.path == urlsplit(WHOP[key]).path and {k: x[0] for k, x in parse_qs(u.query).items()} == want


def test_a_partners_visitor_pays_on_whop_now_and_on_a_later_page(out, visit):
    v = visit()
    v.open("/start?a=anna&utm_source=yt")
    _press(v, "monthly")
    assert v.page.title() == "handed on" and _on_whop(out[-1], "monthly", a="anna", utm_source="yt"), out
    v.open("/cs2-props")
    _press(v, "monthly")
    assert len(out) == 2 and _on_whop(out[-1], "monthly", a="anna"), out
    assert not [u for u in v.asked if "cdn.whop.com" in u]


def test_a_visitor_from_whop_pays_there_and_one_from_an_ad_gets_our_form(out, visit):
    v = visit()
    v.page.goto(v.base + "/start", referer="https://whop.com/", wait_until="domcontentloaded")
    _press(v, "monthly")
    assert len(out) == 1 and _on_whop(out[0], "monthly"), out
    w = visit()
    w.page.goto(w.base + "/start?utm_source=ig", referer="https://www.instagram.com/", wait_until="domcontentloaded")
    _press(w, "monthly")
    w.page.wait_for_selector("body[data-state='form']")
    assert len(out) == 1


def test_inside_a_frame_the_button_opens_whops_page(out, visit, monkeypatch):
    v = visit()
    answer = server.Handler._do_get
    around = f'<iframe src="{v.base}/start" width="390" height="700"></iframe>'.encode()       # sent by a real server: a browser lets no stand-in frame this machine
    monkeypatch.setattr(server.Handler, "_do_get", lambda h: h.send(200, around, "text/html; charset=utf-8") if h.path == "/around" else answer(h))
    v.open("/around")
    inside = v.page.frame_locator("iframe")
    inside.locator('a[href^="/pay?plan=weekly"], a[href^="/pay?plan=monthly"]').first.click()
    for _ in range(100):
        if out:
            break
        v.page.wait_for_timeout(100)
    assert len(out) == 1 and out[0].startswith("https://whop.com/checkout/plan_"), out
