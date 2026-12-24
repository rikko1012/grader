"""The ways around /pay that an affiliate's visitor or a framed page takes (checker, Dec 24, 2026; the rule itself: test_pay_referral_1224.py): over the
sign-in to our other address, straight from Whop to /pay, back from a failed sign-in, inside another site's frame, and in a real browser. No network,
no payment."""
from urllib.parse import parse_qs, urlsplit

import pytest

import server
import whop_auth
from tests.test_pay_links_1223 import HOME, WHOP, get, hdr, live, plain, site, srv, unset, visit  # noqa: F401

try:
    from tests.test_upgrade_browser import browser  # noqa: F401
except pytest.skip.Exception:
    @pytest.fixture
    def browser():
        pytest.skip("Playwright is not installed here")

FROM_WHOP = {"Referer": "https://whop.com/"}
MEMBER = {"Host": HOME.split("//")[1]}


@pytest.fixture
def two(site):  # noqa: F811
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
    return [c.partition(";")[0].partition("=")[2] for c in hdr(h, "Set-Cookie") if c.startswith("pg_from=")]


def test_who_sent_them_goes_along_to_the_address_of_the_sign_in(two):
    login = lambda c, q="": to("/auth/login" + q, Host="propsgrader.com", Cookie=c)
    assert login("pg_from=a:anna", "?next=reviews") == HOME + "/auth/login?next=reviews&a=anna"
    assert login("pg_from=whop") == HOME + "/auth/login?via=whop" and login("x=1") == HOME + "/auth/login"
    two.setattr(whop_auth, "start_login", lambda: ("https://api.whop.com/oauth/authorize?x=1", "pkce"))
    for q, value in (("?a=anna", ["a:anna"]), ("?via=whop", ["whop"]), ("", []), ("?a=%0d%0aX:1", [])):
        h = get("/auth/login" + q, headers=MEMBER)
        assert h.code == 302 and hdr(h, "Location") == ["https://api.whop.com/oauth/authorize?x=1"] and kept(h) == value, q
    assert not kept(get("/auth/login?a=anna", headers={**MEMBER, "Cookie": "pg_from=a:anna"}))
    two.setenv("SCOUT_PAY", "0")
    assert login("pg_from=a:anna") == HOME + "/auth/login"


def test_a_link_on_whop_straight_to_the_pay_page_counts_as_well(two):
    assert to("/pay?plan=weekly", Host="propsgrader.com", **FROM_WHOP) == HOME + "/pay?plan=weekly&via=whop"
    assert to("/pay?plan=weekly", **MEMBER, **FROM_WHOP) == WHOP["weekly"]
    assert get("/pay?plan=weekly", headers={**MEMBER, "Referer": "https://propsgrader.com/"}).code == 200


def test_a_sign_in_that_failed_is_no_referral(live, two):
    assert not kept(get("/?signin_error=expired", headers={"Host": "propsgrader.com", **FROM_WHOP}))
    assert not kept(get("/", headers={**MEMBER, "Cookie": "cs2s=x", **FROM_WHOP}))
    assert kept(get("/", headers={"Host": "propsgrader.com", **FROM_WHOP})) == ["whop"]


def test_a_page_inside_another_site_gets_whops_page_not_a_refusal(two):
    for dest in ("iframe", "frame"):
        assert to("/pay?plan=weekly&utm_source=x", Host="propsgrader.com", Sec_Fetch_Dest=dest) == WHOP["weekly"] + "?utm_source=x"
    assert get("/pay?plan=weekly", headers={**MEMBER, "Sec-Fetch-Dest": "document"}).code == 200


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
