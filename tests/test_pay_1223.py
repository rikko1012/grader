"""/pay and /pay/done (pay-1223): Whop's own checkout form inside our look, and the words Whop's return address leads to.

Whop is never called here. The browser tests answer the form's real address (cdn.whop.com) with a stand-in that throws on any option
Whop's docs do not name, and every other outside request is refused and counted. No payment, card or account exists in this file."""
import base64
import hashlib
import json
import re
import threading
import time

import pytest

import pay
import plans
import seo
import server
import tour_v2
import whop_auth
from tests.test_audit13_site import get, site  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401

try:
    from tests.test_upgrade_browser import browser  # noqa: F401
except pytest.skip.Exception:                    # a job without Playwright still runs every test above the browser ones
    @pytest.fixture
    def browser():
        pytest.skip("Playwright is not installed here")

SAFARI_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.7 Mobile/15E148 Safari/604.1"
APP_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 PropGraderApp/1.0"
ELSEWHERE = {"weekly": "plan_4zOzRl7roBDFf", "monthly": "plan_8d2GVuU7671mD", "yearly": "plan_G9ohvBxAxCheT"}
STATES = ("succeeded", "pending", "failed", "canceled", "unknown")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in ("SCOUT_PAY", "SCOUT_PAY_WHY", "SCOUT_HOME_WHOP_PROOF", "PUBLIC_URL", "SCOUT_CSP", "SCOUT_CSP_POLICY", "SCOUT_HSTS", "SCOUT_FRAME_ANCESTORS", *plans.URL_ENV.values()):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SCOUT_PAY_APP", "1")               # both forms are looked at here; what holds without it has a test of its own


def hdr(h, name):
    return [v for k, v in h.sent if k == name]


def in_app(path, **headers):
    """Inside the app /pay and /pay/done are sent on to "/", the only address the app draws no bar of its own over."""
    who = {**headers, "User-Agent": APP_UA}
    h = get(path, headers=who)
    to = hdr(h, "Location")[0] if h.code == 302 else ""
    return get(to, headers=who) if to.startswith("/?pay=") else h


def page(path, **headers):
    h = in_app(path, **headers) if headers.get("User-Agent") == APP_UA else get(path, headers=headers)
    assert h.code == 200, path
    return h, h.wfile.getvalue().decode("utf-8")


def data(html):
    return json.loads(re.search(r'<script type="application/json" id="pg-pay-data">(.*?)</script>', html, re.S).group(1))


def words(html):
    """What a person reads: no code, no pictures, no tags."""
    html = re.sub(r"<(style|script|noscript)\b.*?</\1>", " ", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


# ---------------------------------------------------------------------------------------------------- the page itself, no browser
@pytest.mark.parametrize("asked, got", [("weekly", "weekly"), ("monthly", "monthly"), ("yearly", "yearly"), ("Yearly", "yearly"), (None, "monthly"),
                                        ("", "monthly"), ("trial", "monthly"), ("lifetime", "monthly"), ("3months", "monthly"),
                                        ("plan_llXQ8ebwMzfRd", "monthly"), ("%3Cscript%3Ealert(1)%3C%2Fscript%3E", "monthly")])
def test_only_the_three_plans_on_sale_can_ever_be_bought(asked, got):
    _, html = page("/pay" + ("" if asked is None else "?plan=" + asked))
    d = data(html)
    assert d["plan"] == got and [p["key"] for p in d["plans"]] == ["weekly", "monthly", "yearly"]
    assert {p["key"]: p["plan"] for p in d["plans"]} == ELSEWHERE
    assert set(re.findall(r"plan_[A-Za-z0-9]+", html)) == set(ELSEWHERE.values())             # no trial, no other plan, nowhere in the page
    assert re.findall(r'<a href="[^"]+" data-plan="(\w+)" aria-current="true">', html) == [got]
    assert set(re.findall(r'data-whop href="([^"]+)"', html)) == {plans.checkout(got)}        # right before any script runs
    assert plans.money(plans.get(got).price_cents) in words(html)
    assert "alert(1)" not in html


def test_the_page_says_what_happens_next_and_nothing_it_may_not_say():
    for path in ("/pay", *("/pay/done?status=" + s for s in ("succeeded", "failed", "canceled", "processing", ""))):
        _, html = page(path)
        assert not re.search(r"__[A-Z][A-Z_]+__|/\*PAY_", html)
        said = words(html).lower()
        for bad in ("hit rate", "guarantee", "win rate", "free trial", "promo", "discount", "coming soon", "beta", "prizepicks", "underdog", "apple"):
            assert bad not in said, (path, bad)
    said = words(page("/pay")[1])
    assert "Billed by Whop as 1Time Esports. Cancel any time in Whop." in said and "Your card goes straight to Whop. We never see it." in said
    assert "$9.99 a week" in said and "$24.99 a month" in said and "$249.99 a year" in said


@pytest.mark.parametrize("status, payment, state, heading, first", [
    ("succeeded", "pay_9aZ3kQ1bT7", "succeeded", "You’re in.", ("Sign in with Whop", pay.LOGIN)),
    ("processing", "pay_9aZ3kQ1bT7", "pending", "Your payment is still going through.", ("See it on Whop", pay.MEMBERSHIPS)),
    ("requires_action", "pay_9aZ3kQ1bT7", "pending", "Your payment is still going through.", ("See it on Whop", pay.MEMBERSHIPS)),
    ("pending", "", "pending", "Your payment is still going through.", ("See it on Whop", pay.MEMBERSHIPS)),
    ("failed", "pay_9aZ3kQ1bT7", "failed", "That payment did not go through.", ("Try again", "/pay?plan=yearly#form")),
    ("canceled", "", "canceled", "You left before paying.", ("Try again", "/pay?plan=yearly#form")),
    ("cancelled", "", "canceled", "You left before paying.", ("Try again", "/pay?plan=yearly#form")),
    ("", "", "unknown", "Did you finish paying?", ("Sign in with Whop", pay.LOGIN)),
    ("surprise", "", "unknown", "Did you finish paying?", ("Sign in with Whop", pay.LOGIN)),
    ("surprise", "not-a-payment", "unknown", "Did you finish paying?", ("Sign in with Whop", pay.LOGIN))])
def test_the_way_back_picks_words_and_gives_nothing_else(status, payment, state, heading, first):
    h, html = page(f"/pay/done?plan=yearly&status={status}&payment={payment}")
    assert re.findall(r'data-end="(\w+)"', html) == [state]
    assert re.search(r"<h1[^>]*>(.*?)</h1>", html).group(1) == heading
    links = [(re.sub(r"<[^>]+>", "", label), href) for href, label in re.findall(r'<a class="(?:cta|alt)" href="([^"]+)">(.*?)</a>', html)]
    assert links[0] == first
    if state in ("failed", "canceled"):
        assert links[1] == ("Finish on Whop", plans.checkout("yearly"))
    assert hdr(h, "Set-Cookie") == [] and "<script" not in html                               # no session, no code: words only
    if payment:
        assert payment not in html


def test_nothing_from_the_address_is_printed_back():
    nasty = "%22%3E%3Cimg%20src%3Dx%20onerror%3Dalert(7)%3E"
    for path in (f"/pay?plan={nasty}&from={nasty}&utm_source={nasty}&promo={nasty}",
                 f"/pay/done?plan={nasty}&from={nasty}&status={nasty}&payment=pay_{nasty}&next={nasty}"):
        h, html = page(path)
        assert "alert(7)" not in html and "onerror=" not in html and "<img src=x" not in html
        assert all("\n" not in v and "alert" not in v for _, v in h.sent)
    assert page("/pay/done?plan=weekly&next=https://evil.example")[1].count("evil") == 0


def test_inside_the_app_it_says_your_browser_and_a_browser_on_the_way_back_says_the_app():
    app = page("/pay?plan=weekly&from=app", **{"User-Agent": APP_UA})[1]
    assert "Finish in your browser" in words(app) and "Whop’s own page?" in words(app) and "Finish on Whop" not in words(app) and data(app)["place"] == "app"
    for path in ("/pay?plan=weekly&from=app", *(f"/pay/done?plan=weekly&from=app&status={s}" for s in ("succeeded", "processing", "failed", "canceled", ""))):
        assert "safari" not in words(page(path, **{"User-Agent": APP_UA})[1]).lower(), path     # the app opens whatever browser the phone's owner picked
    [side] = re.findall(r'<p class="side" id="side">(.*?)</p>', app)                       # an open form: this link is a new checkout, no bank's question waits there
    assert re.sub(r'<span class="onsite">.*?</span>', "", side).startswith('<span class="inapp">Nothing happens after Join?</span> <a ')
    assert words(side).endswith("Start again in your browser") and "Bank asks" not in words(app) and "Your bank wants to confirm it." in words(app)
    for where in ("&from=app", "&from=site", ""):                                          # somebody in a browser is not sent to "your browser" because of the address
        html = page("/pay?plan=weekly" + where)[1]
        assert "Finish on Whop" in words(html) and "Finish in your browser" not in words(html)
        assert data(html)["place"] == ("away" if where == "&from=app" else "site")
    back = page("/pay/done?plan=weekly&from=app&status=succeeded")[1]
    assert "Go back to the Prop Grader app and sign in with the email you paid with." in words(back)
    inside = page("/pay/done?plan=weekly&from=app&status=succeeded", **{"User-Agent": APP_UA})[1]
    assert "Sign in with the email you paid with to open your board." in words(inside)
    assert re.search(r'<a class="cta" href="([^"]+)">Sign in with Whop', inside).group(1) == pay.LOGIN
    for state in ("failed", "canceled"):
        assert 'href="/pay?plan=yearly&amp;from=app#form">Try again' in page(f"/pay/done?plan=yearly&from=app&status={state}")[1]


def test_a_buyer_who_only_gave_an_email_is_told_what_to_sign_in_with():
    """The form asks for an email, not for an account: Whop finds or makes the account by that email (docs.whop.com). Words about "the same
    Whop account" leave that buyer in front of a sign-in without knowing what to type."""
    for who in ({}, {"User-Agent": APP_UA}):
        for came in ("", "&from=app"):
            pages = {s: words(page(f"/pay/done?plan=weekly{came}&status={s}", **who)[1]) for s in ("succeeded", "processing", "failed", "canceled", "")}
            pages["form"] = words(page("/pay?plan=weekly" + came, **who)[1])                  # with its own panels: paid, and the bank's page
            assert not [s for s, said in pages.items() if "same Whop account" in said], (who, came)
            for s in ("succeeded", "processing", "", "form"):
                assert re.search(r"[Ss]ign in with the email you (paid with|used)", pages[s]), (s, who, came)


def test_whoever_paid_reads_under_which_name_and_how_to_get_past_another_whop_account():
    """In a browser Whop signs the account in again that it knows there. Somebody who paid with another email came out in front of a shop."""
    other = "Signed in to Whop with another email? Sign out at whop.com, then sign in here with the one you paid with."
    for who, came, place in (({}, "", "site"), ({}, "&from=app", "away"), ({"User-Agent": APP_UA}, "&from=app", "app")):
        done = page(f"/pay/done?plan=weekly{came}&status=succeeded", **who)[1]
        [here] = re.findall(r'<main id="in" hidden>(.*?)</main>', page("/pay?plan=weekly" + came, **who)[1], re.S)
        assert here in done and "Billed by Whop as 1Time Esports." in words(here), place
        assert (other in words(here).replace(" ,", ",")) is (place == "site") is ('<a href="https://whop.com/" target="_blank" rel="noopener">whop.com</a>' in here), place      # the app's sign-in never knows an account
        if place == "site":
            assert here.index("another email") < here.index("Sign in with Whop</a>")          # read before the button is pressed
    for status in ("failed", "canceled", "processing", ""):
        assert "another email" not in words(page("/pay/done?plan=weekly&status=" + status)[1])


def test_the_pay_page_carries_the_question_for_somebody_who_left_in_the_middle():
    """Every load of the page is a new checkout at Whop, so a reload after "Join" must not be a silent, empty form."""
    for who, came in (({}, ""), ({}, "&from=app"), ({"User-Agent": APP_UA}, "&from=app")):
        [ask] = re.findall(r'<main id="ask" hidden>(.*?)</main>', page("/pay?plan=yearly" + came, **who)[1], re.S)
        assert ask in page("/pay/done?plan=yearly" + came, **who)[1] and "Did you finish paying?" in ask          # the words of a way back that says nothing


def test_the_price_is_written_beside_the_form_for_the_moment_of_the_press():
    """Whop's own button says only "Join", and on a phone the tag on the line has scrolled away by then. Whop adds tax on top of these prices."""
    for key in plans.DEFAULT_SHOWN:
        html = page("/pay?plan=" + key)[1]
        [line] = re.findall(r'<p class="due" id="due">(.*?)</p>', html)
        assert words(line) == plans.price_text(plans.get(key)) + " plus any tax · cancel any time"


def test_a_member_whose_plan_runs_gets_the_board_and_no_second_form(site):
    who = {"good-in": True, "good-out": False}
    site.setattr(whop_auth, "enabled", lambda: True)
    site.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": "Tester", "ok": who[v]} if v in who else None)
    form = page("/pay?plan=yearly")[1]
    assert "cdn.whop.com/elements" in form and page("/pay?plan=yearly", Cookie="cs2s=good-out")[1] == form == page("/pay?plan=yearly", Cookie="cs2s=old")[1]
    for ua in ({}, {"User-Agent": APP_UA}):
        h, html = page("/pay?plan=yearly&from=app", Cookie="cs2s=good-in", **ua)
        assert re.findall(r'data-end="(\w+)"', html) == ["member"] and "You already have Prop Grader." in words(html)
        assert "<script" not in html and "cdn.whop.com" not in html and "plan_" not in html and "Tester" not in html     # nothing to pay with, and nobody's name
        links = [(re.sub(r"<[^>]+>", "", label), href) for href, label in re.findall(r'<a class="(?:cta|alt)" href="([^"]+)">(.*?)</a>', html)]
        assert links == [("Open your board", "/#/board"), ("See your plan on Whop", pay.MEMBERSHIPS)]
        assert hdr(h, "Cache-Control") == ["no-store"]                                       # so no copy of it can reach somebody else
    assert "You’re in." in page("/pay/done?status=succeeded", Cookie="cs2s=good-in")[1]      # the way back keeps its own words


@pytest.mark.parametrize("status, state", [("past_due", "due"), ("active", "member"), ("canceled", None), ("expired", None)])
def test_a_renewal_that_failed_leads_to_the_card_and_never_to_a_second_plan(site, status, state):
    from tests.test_whop import WEEKLY, _whop
    _whop(site, [{"user_id": "user_late", "plan_id": WEEKLY, "status": status}])
    site.setattr(whop_auth, "enabled", lambda: True)
    now = int(time.time())
    cookie = "cs2s=" + whop_auth._sign({"u": "user_late", "n": "Tester", "ok": False, "chk": now, "exp": now + 86400})
    for ua in ({}, {"User-Agent": APP_UA}):
        h, html = page("/pay?plan=yearly", Cookie=cookie, **ua)
        assert hdr(h, "Cache-Control") == ["no-store"] and "Tester" not in html
        if state is None:                                                                    # the plan is over: they may buy one again
            assert "pg-pay-data" in html
            continue
        assert re.findall(r'data-end="(\w+)"', html) == [state] and "<script" not in html and "plan_" not in html
        if state == "due":
            assert "Your last payment did not go through. Update your card on Whop." in words(html)
            links = [(re.sub(r"<[^>]+>", "", label), href) for href, label in re.findall(r'<a class="(?:cta|alt)" href="([^"]+)">(.*?)</a>', html)]
            assert links == [("Update your card on Whop", pay.MEMBERSHIPS), ("Open your board", "/#/board")]


# ---------------------------------------------------------------------------------------------------- headers
HOME = "https://cs2-scout.onrender.com"


@pytest.mark.parametrize("host", ["propsgrader.com", "www.propsgrader.com", "somebody.example"])
def test_the_form_is_only_given_out_where_a_member_can_be_told_apart(site, host):
    """The sign-in cookie lives on PUBLIC_URL alone. On propsgrader.com a member looked like a stranger and was offered the plan again."""
    site.setattr(whop_auth, "enabled", lambda: True)
    site.setattr(whop_auth, "session", lambda v: None)
    site.setenv("PUBLIC_URL", HOME)
    h = get("/pay?plan=Yearly&from=app&utm_source=x&utm_content=clip+7&status=succeeded&next=https://evil.example&secret=1", headers={"Host": host})
    assert h.code == 302 and hdr(h, "Location") == [HOME + "/pay?plan=yearly&from=app&utm_source=x&utm_content=clip+7"]      # what the page reads, nothing else
    assert b"pg-pay-data" not in h.wfile.getvalue() and hdr(h, "Set-Cookie") == []
    assert hdr(get("/pay", headers={"Host": host}), "Location") == [HOME + "/pay?plan=monthly"]
    # somebody Whop just charged reads the words at once, wherever Whop sent them back to
    h = get("/pay/done?status=succeeded&payment=pay_abc123456", headers={"Host": host})
    assert h.code == 200 and b"You\xe2\x80\x99re in." in h.wfile.getvalue()


def test_at_home_and_without_a_sign_in_the_form_stays_where_it_is(site):
    site.setattr(whop_auth, "session", lambda v: None)
    for on, public, host in ((True, HOME, "cs2-scout.onrender.com"), (True, HOME + "/", "CS2-Scout.onrender.com"), (True, None, "propsgrader.com"),
                             (True, "no address", "propsgrader.com"), (False, HOME, "propsgrader.com")):
        site.setattr(whop_auth, "enabled", lambda: on)
        site.setenv("PUBLIC_URL", public) if public else site.delenv("PUBLIC_URL", raising=False)
        h = get("/pay?plan=weekly", headers={"Host": host})
        assert h.code == 200 and b"pg-pay-data" in h.wfile.getvalue(), (on, public, host)


def test_the_headers_of_the_pay_page(monkeypatch):
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "1")                                            # as live (tests/conftest.py turns it off)
    h, html = page("/pay?plan=weekly")
    assert hdr(h, "Cache-Control") == ["no-store"] and hdr(h, "X-Robots-Tag") == ["noindex, nofollow"]
    [perm] = hdr(h, "Permissions-Policy")
    assert "geolocation=(), microphone=(), camera=()" in perm and 'payment=(self "https://cdn.whop.com"' in perm
    [csp] = hdr(h, "Content-Security-Policy")
    rows = dict(part.split(" ", 1) for part in csp.split("; "))
    assert rows["default-src"] == rows["base-uri"] == rows["frame-ancestors"] == "'none'"
    script = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert len(script) == 1 and "\r" not in script[0]                                      # one script of ours, allowed by what it is
    assert rows["script-src"].split()[0] == "'sha256-" + base64.b64encode(hashlib.sha256(script[0].encode()).digest()).decode() + "'"
    assert "unsafe-inline" not in rows["script-src"] and "unsafe-eval" not in csp and "*" not in csp
    assert [n for n, v in rows.items() if "t.whop.tw" in v] == ["script-src", "connect-src"]       # Whop's own two rows for its pixel, which the site has too
    assert rows["frame-src"].split()[0] == "https://cdn.whop.com" and "https://api.whop.com" in rows["connect-src"].split()
    assert rows["font-src"] == "data: https://applepay.cdn-apple.com" and rows["img-src"] == "'self' data: https://www.paypalobjects.com"
    done, _ = page("/pay/done?status=succeeded")
    [csp] = hdr(done, "Content-Security-Policy")
    assert "script-src" not in csp and "whop" not in csp and "frame-ancestors 'none'" in csp and "form-action 'none'" in csp
    assert hdr(done, "Cache-Control") == ["no-store"] and hdr(done, "Permissions-Policy") == ["geolocation=(), microphone=(), camera=(), payment=()"]


def test_every_other_page_keeps_its_headers_whatever_the_switch(site, monkeypatch):
    def sent(path):
        h, other = get(path), ("Date", "X-Scout-Build", *(("Content-Length", "ETag") if path in ("/privacy", "/", "/start", "/tour") else ()))      # their words and plan links follow the switch
        return h.code, [(k, v) for k, v in h.sent if k not in other]
    paths = ("/", "/tour", "/start", "/health", "/privacy", "/terms", "/api/nothing", "/reviews", "/favicon-96.png")
    on = [sent(p) for p in paths]
    monkeypatch.setenv("SCOUT_PAY", "0")
    assert [sent(p) for p in paths] == on
    for code, headers in on:
        h = dict(headers)
        assert h["Permissions-Policy"] == "geolocation=(), microphone=(), camera=(), payment=()" and "Content-Security-Policy" not in h, headers


def test_the_site_wide_policy_never_joins_the_pay_pages_own(site, monkeypatch):
    own = hdr(get("/pay"), "Content-Security-Policy")
    monkeypatch.setenv("SCOUT_HSTS", "1")
    for mode, name in (("1", "Content-Security-Policy"), ("report", "Content-Security-Policy-Report-Only")):
        monkeypatch.setenv("SCOUT_CSP", mode)
        h = get("/pay")
        assert hdr(h, "Content-Security-Policy") == own and hdr(h, "Content-Security-Policy-Report-Only") == []
        assert hdr(h, "Strict-Transport-Security") == ["max-age=31536000"]                 # the rest of the site-wide headers still come
        for other in ("/tour", "/health", "/api/nothing"):                                 # and every other page keeps the site's policy
            assert hdr(get(other), name) == [v for k, v in server.csp_headers() if k == name], other


def test_switched_off_the_form_is_gone_and_whoever_paid_a_moment_ago_still_gets_an_answer(site, monkeypatch):
    monkeypatch.setattr(whop_auth, "enabled", lambda: True)                                # as live: signed out, inside the app, and signed in
    monkeypatch.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": "Tester", "ok": True} if v and v.startswith("good-") else None)
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    monkeypatch.setenv("SCOUT_PAY", "0")
    assert not pay.on()
    for who in ({}, {"User-Agent": APP_UA}, {"Cookie": "cs2s=good-u1"}):
        for path in ("/pay", "/pay?plan=weekly&from=app"):
            h = get(path, headers=who)
            assert h.code == 302 and hdr(h, "Location") == [plans.checkout("weekly" if "weekly" in path else "monthly")], (path, who)       # a tab from before the switch
        for status, heading in (("succeeded", "You’re in."), ("processing", "Your payment is still going through."), ("failed", "That payment did not go through."),
                                ("canceled", "You left before paying."), ("", "Did you finish paying?")):
            for came in ("", "&from=app"):                                                 # Whop sends the bank's customer back here: words, never a 404
                html = page(f"/pay/done?plan=weekly{came}&status={status}&payment=pay_abc123456", **who)[1]
                assert heading in words(html) and 'href="/pay' not in html and "go back to the form" not in html, (status, came, who)
                if status in ("failed", "canceled", ""):                                    # no form to lead back to: the same plan on Whop's own page
                    assert f'href="{plans.checkout("weekly")}">' + ("Finish in your browser" if "User-Agent" in who else "Finish on Whop") in html
    monkeypatch.setenv("SCOUT_PAY", "1")
    assert pay.on() and get("/pay").code == 200
    assert 'href="/pay?plan=weekly#form">Try again' in page("/pay/done?plan=weekly&status=failed")[1]       # and the copy without the form is not kept for later


def test_inside_the_app_the_form_has_a_switch_of_its_own_and_starts_switched_on(site, monkeypatch):
    app = {"User-Agent": APP_UA}
    for pay_app in (None, "", "0", "1"):
        monkeypatch.setenv("SCOUT_PAY_APP", pay_app) if pay_app is not None else monkeypatch.delenv("SCOUT_PAY_APP")
        there = pay_app != "0"                                                                      # =0 while Apple reviews the app
        assert pay.on() and pay.on_in_app() is there and tour_v2.pay_on() is there                 # the app's plan step offers what is there
        h = in_app("/pay?plan=weekly&from=app")
        assert h.code == (200 if there else 302) and (there or hdr(h, "Location") == [plans.checkout("weekly")]) and (b"pg-pay-data" in h.wfile.getvalue()) is there
        for status in ("failed", "canceled", ""):
            html = page(f"/pay/done?plan=weekly&from=app&status={status}", **app)[1]
            assert ('href="/pay?plan=weekly&amp;from=app#form"' in html) is there
            assert there or f'href="{plans.checkout("weekly")}">Finish in your browser' in html
        for came in ("", "&from=app"):                                                              # a browser has its form either way
            assert "pg-pay-data" in page("/pay?plan=weekly" + came)[1]
            assert "Try again" in page(f"/pay/done?plan=weekly{came}&status=failed")[1]
    monkeypatch.setenv("SCOUT_PAY", "0")                                                            # the one switch takes both forms away
    assert not pay.on_in_app() and not tour_v2.pay_on() and get("/pay", headers=app).code == 302


def test_the_owners_own_link_to_the_same_plan_is_used(site, monkeypatch):
    monkeypatch.setenv("LANDING_WEEKLY_URL", "https://whop.com/checkout/plan_4zOzRl7roBDFf?d2c=true")
    html = page("/pay?plan=weekly")[1]
    assert set(re.findall(r'data-whop href="([^"]+)"', html)) == {"https://whop.com/checkout/plan_4zOzRl7roBDFf?d2c=true"}


def test_whops_script_is_asked_for_on_this_page_only(site):
    asks = "cdn.whop.com/elements"
    site.setattr(whop_auth, "enabled", lambda: True)                                       # as live, signed out
    assert asks in page("/pay")[1]
    for path in ("/pay/done?status=succeeded", "/tour", "/privacy", "/terms", "/"):
        h = get(path)
        assert h.code == 200 and asks not in h.wfile.getvalue().decode("utf-8"), path


def test_seven_hundred_people_at_once_share_four_pages():
    get("/pay")                                                                            # the modules are loaded, as they are on the live server
    pay._render.cache_clear()
    asked = ["/pay?plan=weekly", "/pay?plan=monthly", "/pay?plan=yearly&from=app", "/pay/done?plan=monthly&status=succeeded&payment=pay_abcdef123"]
    gate, out, lock = threading.Barrier(700), [], threading.Lock()

    def visit(i):
        gate.wait(30)
        h = get(asked[i % 4], headers={"Accept-Encoding": "gzip"})
        with lock:
            out.append((h.code, i % 4, hashlib.md5(h.wfile.getvalue()).hexdigest()))

    crowd = [threading.Thread(target=visit, args=(i,)) for i in range(700)]
    [t.start() for t in crowd]
    [t.join(60) for t in crowd]
    assert len(out) == 700 and {code for code, _, _ in out} == {200}
    assert len({(which, body) for _, which, body in out}) == 4                              # everybody got the same bytes
    assert pay._render.cache_info().misses == 4                                            # and each page was built once


# ---------------------------------------------------------------------------------------------------- the page in a real browser, with a stand-in for Whop
# Names from Whop's docs, read Dec 23, 2026 (elements 1.10.0): getting-started, appearance, checkout/overview and checkout/checkout.
STAND_IN = """(() => {
  const only = (what, given, known) => { for (const k of Object.keys(given || {})) if (!known.includes(k)) throw new Error(what + ' has no ' + k); };
  const W = window.__whop = {forms: []};
  window.WhopElements = g => {
    only('WhopElements', g, ['appearance', 'locale', 'environment', 'toasts', 'skipPixel']);
    only('appearance', g.appearance, ['theme', 'variables', 'classes']);
    only('theme', g.appearance.theme, ['appearance', 'accentColor', 'grayColor', 'dangerColor', 'warningColor', 'successColor', 'infoColor']);
    only('variables', g.appearance.variables, Object.keys(g.appearance.variables).filter(k => k.startsWith('--')));
    only('classes', g.appearance.classes, DOCUMENTED);
    W.global = g;
    return {checkout: {create: o => {
      only('checkout.create', o, ['plan', 'quantity', 'items', 'checkoutConfiguration', 'promoCode', 'affiliateCode', 'attribution', 'metadata', 'returnUrl', 'appearance', 'locale', 'onComplete', 'onLoadingChange']);
      only('attribution', o.attribution, ['utmSource', 'utmMedium', 'utmCampaign', 'utmTerm', 'utmContent', 'trackingLinkId', 'funnelId', 'source', 'utm']);
      if (window.__refuse) throw new Error('refused');
      const form = {sent: JSON.parse(JSON.stringify(o)), done: o.onComplete, closed: false};
      W.forms.push(form);
      return {
        create: (kind, e) => {
          only('elements', {[kind]: 1}, ['checkout']);
          only('checkout element', e, ['buyerEmail', 'lockBuyerEmail', 'defaultValues', 'onLoaderStart', 'onReady', 'onError']);
          form.on = e;
          return {mount: box => {
            if (form.closed) throw new Error('mounted after destroy');
            const f = form.frame = document.createElement('iframe');
            f.allow = 'payment; publickey-credentials-get; clipboard-write';
            f.style.cssText = 'display:block;width:100%;height:881px;border:0';
            f.src = 'https://cdn.whop.com/elements/amber/checkout/checkout/en/index.html';
            f.onload = () => { if (!form.closed && !window.__hold) e.onReady(); };
            box.append(f);
          }};
        },
        destroy: () => { form.closed = true; if (form.frame) form.frame.remove(); },
      };
    }}};
  };
})();""".replace("DOCUMENTED", json.dumps(["whop-" + n for n in (
    "AddressFieldInput AddressFieldSelect AddressGroup AddressSearchInput CardFieldGroup CheckoutCollection CheckoutDetails CheckoutDetailsToggle "
    "CheckoutItem CheckoutItemHeadline CheckoutPayButton CheckoutPhoneVerificationInput CheckoutPrice CheckoutPriceContext CheckoutPromoInput "
    "CheckoutRequirementInput CheckoutSeller CheckoutSellerLogo CheckoutSummary CheckoutSummaryHead CheckoutTotal EmailInput PaymentFieldInput "
    "PaymentMethods TaxIdInput TaxIdTypeSelect VerificationInput "
    "EmailCodeHint EmailSignIn EmailSignInError EmailSignOut "      # checkout/checkout, "Styling hooks"
    "EmailNotYou").split()]))                                       # in the live form's own list of names, not in the docs yet
WATCH = "window.__v = []; document.addEventListener('securitypolicyviolation', e => window.__v.push(e.effectiveDirective + ' ' + e.blockedURI));"
FITS = """() => { const bad = [], W = document.documentElement.clientWidth;
  if (innerWidth !== W) bad.push('zoomed out ' + innerWidth);
  for (const e of [document.documentElement, document.body]) if (e.scrollWidth > W) bad.push(e.tagName + ' is ' + e.scrollWidth + ' wide');
  for (const e of document.querySelectorAll('body *')) {
    if (!e.checkVisibility({visibilityProperty: true}) || e.closest('.sr,.grain,#whops-form')) continue;
    const r = e.getBoundingClientRect(), text = [...e.childNodes].some(n => n.nodeType === 3 && n.data.trim()), what = e.textContent.trim().slice(0, 30);
    if (text && parseFloat(getComputedStyle(e).fontSize) < 11) bad.push('small: ' + what);
    if (text && (r.left < -.5 || r.right > W + .5)) bad.push('cut: ' + what);
    if (/^(A|BUTTON)$/.test(e.tagName) && r.height < 43.5) bad.push('low: ' + what + ' ' + r.height); }
  const row = [...document.querySelectorAll('.plans small > *')].filter(e => e.checkVisibility()).map(e => e.getBoundingClientRect());
  row.slice(1).forEach((r, i) => { if (r.left - row[i].right < 8) bad.push('prices touch: ' + (r.left - row[i].right)); });
  return bad; }"""


class Visit:
    """One visitor. `how` answers Whop's script address: ok, blocked, missing, broken, or hold (answered later by let_go)."""

    def __init__(self, browser, env, path, how="ok", app=False, size=(402, 778), clock=False, before="", **more):
        self.how, self.held, self.errors, self.outside = how, [], [], []
        phone = size[0] < 700
        self.ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, is_mobile=phone, has_touch=phone, user_agent=APP_UA if app else SAFARI_UA, **more)
        self.ctx.set_default_timeout(8000)
        self.ctx.route(lambda url: not url.startswith((env.base, "data:")), self.answer)
        self.ctx.add_init_script("if (window === top) { " + WATCH + before + " }")
        self.page = p = self.ctx.new_page()
        if clock:
            p.clock.install()
        p.on("pageerror", lambda e: self.errors.append(str(e)))
        p.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        assert p.goto(env.base + path, wait_until="commit").status == 200
        p.wait_for_selector("body[data-state]", state="attached")

    def answer(self, route):
        url = route.request.url
        if url == "https://cdn.whop.com/elements/amber/elements.js":
            if self.how == "hold":
                self.held.append(route)
            elif self.how == "blocked":
                route.abort("blockedbyclient")
            else:
                route.fulfill(status=404 if self.how == "missing" else 200, content_type="text/javascript",
                              body={"ok": STAND_IN, "missing": "", "broken": "window.nothing = 1;"}[self.how])
        elif url.startswith("https://cdn.whop.com/elements/amber/checkout/"):
            route.fulfill(content_type="text/html", body="<!doctype html><body style='margin:0;background:#14171c;color:#f2f5f9;font:16px sans-serif'><p>Stand-in for the form</p>")
        else:
            self.outside.append(url)
            route.fulfill(content_type="text/html", body="<!doctype html><title>elsewhere</title>elsewhere")

    def let_go(self):
        self.how = "ok"
        for route in self.held:
            self.answer(route)
        self.held = []

    def state(self, name):
        self.page.wait_for_selector(f"body[data-state={name}]", state="attached")
        return self.page

    def until(self, js):
        """wait_for_function would need eval, which this page's own policy refuses."""
        end = time.monotonic() + 8
        while not self.page.evaluate(js):
            assert time.monotonic() < end, js
            time.sleep(0.03)

    def forms(self):
        return self.page.evaluate("window.__whop ? window.__whop.forms.map(f => ({...f.sent, closed: f.closed})) : []")

    def quiet(self):
        """No refused request, no script error, nobody else called."""
        assert self.page.evaluate("window.__v") == [] and self.errors == [] and self.outside == []
        self.ctx.close()


def test_the_form_opens_for_the_picked_plan_with_our_look_and_the_ads_own_tags(browser, env):
    v = Visit(browser, env, "/pay?plan=weekly&utm_source=meta&utm_campaign=x%26y&fbclid=secret&promo=FREE&trial=1&affiliate=me")
    p = v.state("form")
    [form] = v.forms()
    assert form == {"plan": ELSEWHERE["weekly"], "returnUrl": env.base + "/pay/done?plan=weekly", "closed": False,       # no promo code, trial, amount or person
                    "attribution": {"source": "propsgrader-site", "utmSource": "meta", "utmCampaign": "x&y"}}
    assert p.evaluate("window.__whop.global.skipPixel") is True
    assert p.evaluate("Object.keys(window.__whop.global).sort().join()") == "appearance,skipPixel"
    link = plans.checkout("weekly") + "?utm_source=meta&utm_campaign=x%26y"
    assert p.eval_on_selector_all("[data-whop]", "a => a.map(x => x.href)") == [link, link]
    assert p.locator("#whops-form iframe").bounding_box()["width"] == p.locator("#card").bounding_box()["width"]
    assert p.evaluate("window.__whop.global.appearance.classes['whop-CheckoutCollection'].padding") == "8px 16px 18px"
    v.until("getComputedStyle(document.querySelector('#whops-form')).opacity === '1'")
    assert p.locator("#stuck").is_hidden() and p.locator(".outline").is_hidden() and p.locator("#side a").is_visible()
    assert p.evaluate("""['https://cdn.whop.com', 'https://evil.example'].map(o => document.featurePolicy.allowsFeature('payment', o))""") == [True, False]
    v.quiet()


def test_the_pages_own_policy_refuses_everybody_else(browser, env):
    v = Visit(browser, env, "/pay")
    p = v.state("form")
    p.evaluate("""() => { const s = document.createElement('script'); s.src = 'https://evil.example/x.js'; document.head.append(s);
      const i = document.createElement('script'); i.textContent = 'window.hurt = 1'; document.head.append(i);
      const f = document.createElement('iframe'); f.src = 'https://evil.example/'; document.body.append(f); fetch('https://evil.example/y').catch(() => 0); }""")
    v.until("window.__v.length >= 4")
    assert {x.split(" ")[0] for x in p.evaluate("window.__v")} == {"script-src-elem", "frame-src", "connect-src"}
    assert p.evaluate("window.hurt === undefined") and v.outside == []
    v.ctx.close()


@pytest.mark.parametrize("how, before", [("blocked", ""), ("missing", ""), ("broken", ""), ("ok", "window.__refuse = true;"), ("error", "window.__hold = true;")])
def test_a_form_that_cannot_open_becomes_a_button_to_the_same_plan(browser, env, how, before):
    v = Visit(browser, env, "/pay?plan=yearly&utm_source=meta", how="ok" if how == "error" else how, before=before)
    p = v.page
    if how == "error":
        v.until("!!(window.__whop && window.__whop.forms.length && window.__whop.forms[0].on)")
        p.evaluate("window.__whop.forms[0].on.onError({message: 'x', code: 'y'})")
    v.state("stuck")
    assert p.locator("#why").inner_text() == "The form did not open."
    button = p.locator("#finish")
    assert button.is_visible() and button.inner_text().strip() == "Finish on Whop"
    assert button.get_attribute("href") == plans.checkout("yearly") + "?utm_source=meta"
    assert "The form did not open. Finish on Whop" in p.locator("#say").inner_text()
    assert p.locator("#whops-form iframe").count() in (0, 1) and p.locator(".outline").is_hidden()
    assert p.evaluate(FITS) == []
    p.evaluate("window.__refuse = window.__hold = false")                                     # and once whatever was in the way is gone, the form still opens
    v.how = "ok"
    p.get_by_role("button", name="Try the form again").tap()
    v.state("form")
    assert v.forms()[-1]["plan"] == ELSEWHERE["yearly"] and [f["closed"] for f in v.forms()].count(False) == 1
    v.ctx.close()


def test_a_slow_form_gives_the_button_after_eight_seconds_and_still_opens_later(browser, env):
    v = Visit(browser, env, "/pay?plan=weekly", how="hold", clock=True)
    p = v.page
    v.until("!!document.querySelector('script[data-whop-elements]')")
    p.clock.run_for(5000)
    assert p.evaluate("document.body.dataset.state") == "wait" and p.locator(".outline").is_visible() and p.locator("#side a").is_visible()
    p.clock.run_for(3200)
    v.state("stuck")
    assert p.locator("#why").inner_text() == "The form is slow to open." and p.locator("#finish").is_visible()
    v.let_go()
    v.state("form")
    assert p.locator("#stuck").is_hidden() and len(v.forms()) == 1
    p.clock.run_for(20000)
    assert p.evaluate("document.body.dataset.state") == "form"                               # the clock of a form that opened has stopped
    v.quiet()


def test_the_switch_closes_one_form_and_opens_one_other(browser, env):
    v = Visit(browser, env, "/pay?plan=monthly&utm_source=meta&from=site")
    p = v.state("form")
    first = p.evaluate_handle("window.__whop.forms[0]")
    for name in ("Weekly", "Monthly", "Yearly"):                                             # three quick taps
        p.locator("#plans a", has_text=name).tap()
    assert p.locator("#price").inner_text() == "$249.99/yr" and p.evaluate("document.body.dataset.state") == "wait"
    assert p.locator("#plans a[aria-current]").inner_text().split() == ["Yearly", "renews", "yearly"]
    v.state("form")
    made = v.forms()
    assert [(f["plan"], f["closed"]) for f in made] == [(ELSEWHERE["monthly"], True), (ELSEWHERE["yearly"], False)]
    assert made[1]["returnUrl"].endswith("/pay/done?plan=yearly") and p.locator("#whops-form iframe").count() == 1
    assert p.url == env.base + "/pay?plan=yearly&utm_source=meta&from=site"
    assert set(p.eval_on_selector_all("[data-whop]", "a => a.map(x => x.href)")) == {plans.checkout("yearly") + "?utm_source=meta"}
    p.evaluate("f => { f.on.onError({message: 'late'}); f.done({result: 'payment', paymentId: 'pay_x'}); f.on.onReady(); }", first)
    assert p.evaluate("document.body.dataset.state") == "form" and p.locator("#in").is_hidden()        # a closed form has no say any more
    p.locator("#plans a", has_text="Yearly").tap()
    p.wait_for_timeout(500)
    assert len(v.forms()) == 2                                                                # the plan that is on already: nothing opens again
    p.reload()
    v.state("form")
    assert v.forms()[0]["plan"] == ELSEWHERE["yearly"]
    v.quiet()


@pytest.mark.parametrize("size", [(320, 568), (402, 778), (768, 1024), (1000, 700), (1440, 900)])
def test_the_price_is_on_the_screen_at_every_place_of_the_form(browser, env, size):
    v = Visit(browser, env, "/pay?plan=monthly", size=size)
    p = v.state("form")
    seen = """a => [...document.querySelectorAll('#price, #due b')].some(e => { const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
      return e.textContent.startsWith(a) && e.checkVisibility({visibilityProperty: true, opacityProperty: true}) && r.top >= 0 && r.bottom <= innerHeight &&
        (e.id === 'price' || e.parentNode.contains(document.elementFromPoint(x, y))); })"""      # the tag lets a tap through, the line does not
    for name, amount in (("Monthly", "$24.99"), ("Yearly", "$249.99"), ("Weekly", "$9.99")):
        p.evaluate("scrollTo(0, 0)")
        p.locator("#plans a", has_text=name).click()
        v.state("form")
        p.wait_for_timeout(500)
        end = p.evaluate("document.querySelector('#card').getBoundingClientRect().bottom + scrollY")
        for y in range(0, int(end), 90):                                                      # as long as any of the form is on the screen
            p.evaluate("y => new Promise(r => { scrollTo(0, y); requestAnimationFrame(() => requestAnimationFrame(r)); })", y)
            for _ in range(20):                                                              # the line fades in over 0.15 s once the tag has left the screen
                if there := p.evaluate(seen, amount):
                    break
                p.wait_for_timeout(20)
            assert there, (size, name, y)
        assert p.evaluate(FITS) == []
    v.quiet()


def test_paid_on_the_page_reads_the_same_as_the_way_back(browser, env):
    v = Visit(browser, env, "/pay?plan=monthly")
    p = v.state("form")
    p.evaluate("window.__whop.forms[0].done({result: 'waitlist_entry', entryId: 'ent_1', sessionId: 'chs_1'})")
    assert p.evaluate("document.body.dataset.state") == "form"                               # only a payment is a payment
    p.evaluate("window.__whop.forms[0].done({result: 'payment', paymentId: 'pay_1', sessionId: 'chs_1'})")
    v.state("done")
    assert p.locator("#buy").is_hidden() and p.locator("#bank").is_hidden() and p.evaluate("document.activeElement.tagName") == "H1"
    here = p.locator("#in").inner_text()
    shown = p.locator("body").inner_text().split()
    p.evaluate("window.__whop.forms[0].on.onError({message: 'late'})")
    assert p.evaluate("document.body.dataset.state") == "done" and p.evaluate(FITS) == []
    assert "cs2s" not in {c["name"] for c in v.ctx.cookies()}
    p.goto(env.base + "/pay/done?plan=monthly&payment=pay_1&status=succeeded")
    assert p.locator("#in").inner_text() == here and here.split("\n")[0] == "You’re in."
    assert p.locator("body").inner_text().split() == shown                     # nothing else on it either: one sign-in, no word about a card
    assert p.get_by_role("link", name="Sign in with Whop").get_attribute("href") == pay.LOGIN
    v.quiet()


def test_whoever_paid_never_finds_an_empty_form_by_going_back_or_reloading(browser, env):
    v = Visit(browser, env, "/pay?plan=weekly")
    p = v.state("form")
    p.evaluate("window.__whop.forms[0].done({result: 'payment', paymentId: 'pay_1'})")
    v.state("done")
    p.reload()
    v.state("done")
    assert p.locator("#in h1").inner_text() == "You’re in." and p.locator("#buy").is_hidden() and v.forms() == []
    p.goto(env.base + "/pay/done?plan=weekly&status=succeeded&payment=pay_abcdef1")          # what Whop's script does next
    p.go_back()
    v.state("done")
    assert p.locator("#in h1").inner_text() == "You’re in." and v.forms() == []
    for path in ("/pay?plan=monthly", "/pay?plan=yearly&utm_source=meta#form"):              # another plan, asked for anew in this tab: they have paid
        p.goto(env.base + path)
        v.state("done")
        assert p.locator("#in h1").inner_text() == "You’re in." and p.locator("#buy").is_hidden() and v.forms() == [], path
    assert p.evaluate("[sessionStorage.length, /^\\d{13}$/.test(sessionStorage.pgPaid)]") == [1, True]      # a time, and nothing else about them
    p.evaluate("sessionStorage.setItem('pgPaid', Date.now() - 36e5)")                        # an hour later the page is a page again
    p.goto(env.base + "/pay?plan=weekly")
    v.state("form")
    v.quiet()


def test_leaving_in_the_middle_of_paying_asks_before_it_shows_a_form_again(browser, env):
    v = Visit(browser, env, "/pay?plan=yearly&utm_source=meta")
    p = v.state("form")
    p.reload()                                                                                # nobody touched the form: it simply opens again
    v.state("form")
    p.locator("#whops-form iframe").click(position={"x": 30, "y": 30})                              # a buyer in Whop's fields, and whatever follows there
    v.until("!!(history.state && history.state.pgTried)")
    p.reload()
    v.state("done")
    assert p.locator("#ask h1").inner_text() == "Did you finish paying?" and v.forms() == [] and p.evaluate(FITS) == []
    assert p.locator("#buy").is_hidden() and p.locator("#in").is_hidden() and p.locator("#ask .cta").get_attribute("href") == pay.LOGIN
    p.locator("#ask .alt").tap()                                                              # not paid: the same plan's form, without a detour
    v.state("form")
    assert [f["plan"] for f in v.forms()] == [ELSEWHERE["yearly"]] and p.locator("#ask").is_hidden() and p.locator("#buy").is_visible()
    assert p.url == env.base + "/pay?plan=yearly&utm_source=meta" and p.evaluate("history.state") is None
    v.quiet()


def test_after_join_no_plan_and_no_address_brings_a_silent_second_form(browser, env):
    v = Visit(browser, env, "/pay?plan=weekly&utm_source=meta")
    p = v.state("form")
    p.locator("#whops-form iframe").click(position={"x": 30, "y": 30})                              # "Join" is pressed in there; nobody tells us what follows
    v.until("!!sessionStorage.pgTried")
    p.locator("#plans a", has_text="Yearly").tap()
    v.until("location.search.includes('yearly') && document.body.dataset.state === 'form'")
    p.reload()
    for path in (None, "/pay?plan=monthly"):                                                 # the same page again, and one with another plan
        if path:
            p.goto(env.base + path)
        v.state("done")
        assert p.locator("#ask h1").inner_text() == "Did you finish paying?" and p.locator("#buy").is_hidden() and v.forms() == [], path
    p.goto(env.base + "/pay/done?plan=monthly&status=failed&payment=pay_abcdef1")            # Whop answered the question itself: no asking again
    p.get_by_role("link", name="Try again").tap()
    v.state("form")
    assert p.url == env.base + "/pay?plan=monthly" and p.evaluate("[sessionStorage.length, history.state]") == [0, None]
    p.reload()
    v.state("form")
    v.quiet()


def test_a_browser_that_lets_us_store_nothing_still_asks_after_a_reload(browser, env):
    v = Visit(browser, env, "/pay?plan=weekly", before="Object.defineProperty(window, 'sessionStorage', {get() { throw new Error('refused'); }});")
    p = v.state("form")
    p.locator("#whops-form iframe").click(position={"x": 30, "y": 30})
    v.until("!!(history.state && history.state.pgTried)")
    p.reload()
    v.state("done")
    assert p.locator("#ask h1").inner_text() == "Did you finish paying?"
    p.locator("#ask .alt").tap()
    v.state("form")
    p.evaluate("window.__whop.forms[0].done({result: 'payment', paymentId: 'pay_1'})")
    v.state("done")
    p.reload()
    v.state("done")
    assert p.locator("#in h1").inner_text() == "You’re in." and v.forms() == []
    v.quiet()


def test_a_banks_own_page_becomes_a_button_inside_the_app(browser, env):
    bank = "https://bank.example/3ds?token=abc&x=1"
    v = Visit(browser, env, "/pay?plan=monthly&from=app", app=True)
    p = v.state("form")
    assert v.forms()[0]["returnUrl"] == env.base + "/pay/done?plan=monthly&from=app" and v.forms()[0]["attribution"] == {"source": "propsgrader-app"}
    assert " ".join(p.locator("#side").inner_text().split()) == "Nothing happens after Join? Start again in your browser"
    p.locator("#plans a", has_text="Monthly").tap()                                           # a tap on a link that stays here is not a way out
    p.evaluate("u => location.assign(u)", bank)                                              # what Whop's own script does for an off-site step
    v.state("done")
    assert p.url.startswith(env.base) and v.outside == []                                     # nothing left the app by itself
    assert p.locator("#bank h1").inner_text() == "Your bank wants to confirm it." and p.locator("#in").is_hidden()
    assert p.locator("#bank .cta").inner_text().strip() == "Finish in your browser" and p.locator("#bank .cta").get_attribute("href") == bank
    assert p.locator("#bank .alt").get_attribute("href") == pay.LOGIN and p.evaluate(FITS) == []
    p.locator("#bank .cta").tap()                                                             # a real tap on a link is left alone: the app opens it in the phone's browser
    p.wait_for_url(bank)
    v.ctx.close()
    v = Visit(browser, env, "/pay?plan=monthly")                                              # in a browser the bank's page simply opens
    v.state("form").evaluate("u => location.assign(u)", bank)
    v.page.wait_for_url(bank)
    v.ctx.close()


def test_without_a_script_the_plan_can_still_be_bought(browser, env):
    v = Visit(browser, env, "/pay?plan=weekly", java_script_enabled=False)
    p = v.page
    assert p.locator("#finish").is_visible() and p.locator("#finish").get_attribute("href") == plans.checkout("weekly")
    assert p.locator("#again").is_hidden() and p.locator(".outline").is_hidden() and p.locator("#side").is_hidden()      # one way to the plan, said once
    p.locator("#plans a", has_text="Yearly").tap()
    p.wait_for_url(env.base + "/pay?plan=yearly")
    assert p.locator("#price").inner_text() == "$249.99/yr" and p.locator("#finish").get_attribute("href") == plans.checkout("yearly")
    v.ctx.close()


@pytest.mark.parametrize("size", [(320, 568), (390, 763), (402, 700), (402, 778), (430, 839), (768, 1024), (1000, 700), (1440, 900)])
def test_every_state_fits_every_screen(browser, env, size):
    for app in (False, True) if size[0] < 700 else (False,):
        v = Visit(browser, env, "/pay?plan=yearly", app=app, size=size, how="hold", reduced_motion="reduce")
        p = v.page
        v.until("!!document.querySelector('script[data-whop-elements]')")
        p.evaluate("document.fonts.ready.then(() => 1)")
        assert p.evaluate(FITS) == [] and p.evaluate("document.getAnimations().length") == 0  # the outline stands still for whoever asked for that
        first = p.locator(".outline .f").first.bounding_box()
        assert first["y"] + first["height"] <= size[1]                                        # the first field is on the first screen
        v.let_go()
        v.state("form")
        assert p.evaluate(FITS) == []
        slim = p.evaluate("['Collection', 'Details'].map(n => window.__whop.global.appearance.classes['whop-Checkout' + n].padding)")
        assert slim == (["8px 10px 18px", "12px 14px 0"] if size[0] < 360 else ["8px 16px 18px", "12px 20px 0"])      # 320 wide: room for a card number beside the logos
        for state in (*STATES, *(("succeeded&site=1",) if not app else ())):
            p.goto(f"{env.base}/pay/done?plan=yearly&{'' if 'site' in state else 'from=app&'}status={state}")
            p.evaluate("document.fonts.ready.then(() => 1)")
            assert p.evaluate(FITS) == [], (state, app)
            box = p.locator(".acts a").first.bounding_box()
            assert box["y"] + box["height"] <= size[1], (state, app)                          # the button is on the screen without scrolling
        v.quiet()


def test_the_app_shows_the_form_at_its_front_address_without_its_own_bar(site, monkeypatch):
    """The owner, Dec 24: the app's bar and its "On this iPhone" menu stood over the payment form. The app draws them for every path but "/"."""
    app = {"User-Agent": APP_UA}
    to = lambda path: hdr(get(path, headers=app), "Location")
    assert to("/pay?plan=weekly&from=app") == ["/?pay=weekly&from=app"] and to("/pay") == ["/?pay=monthly"]
    assert to("/pay/done?plan=yearly&from=app&status=failed&payment=pay_abc") == ["/?pay=done&plan=yearly&from=app&status=failed&payment=pay_abc"]
    for path, plan in (("/?pay=weekly&from=app", "weekly"), ("/?pay=weekly&from=app&plan=yearly", "yearly"), ("/?pay=nonsense", "monthly")):      # a plan picked there counts after a reload
        html = page(path, **app)[1]
        assert "pg-pay-data" in html and f'data-plan="{plan}"' in html and 'data-place="app"' in html and 'id="back"' in html, path
    assert "That payment did not go through." in words(page("/?pay=done&plan=weekly&status=failed", **app)[1])
    assert b"pg-pay-data" not in get("/?pay=weekly").wfile.getvalue()                               # a browser's front page stays what it is
    assert get("/pay?plan=weekly").code == 200 and get("/pay?plan=weekly&from=app").code == 200       # and /pay stays where it was
    monkeypatch.setenv("SCOUT_PAY_APP", "0")                                                        # Apple's review: no form at the front address either
    assert to("/?pay=weekly") == [plans.checkout("weekly")]


def test_apples_file_for_apple_pay_is_served_unchanged_on_both_addresses(site):
    """Apple reads it from the address the form is on. A byte more or less, or a redirect, and Apple Pay, Google Pay and PayPal stay away."""
    want = (server.WEB / ".well-known" / "apple-developer-merchantid-domain-association").read_bytes()
    assert json.loads(bytes.fromhex(want.decode().strip()))["version"] == 1
    for host in ("cs2-scout.onrender.com", "propsgrader.com"):
        h = get("/.well-known/apple-developer-merchantid-domain-association", headers={"Host": host})
        assert h.code == 200 and h.wfile.getvalue() == want, host


def test_the_page_says_what_it_is_who_says_so_and_what_yearly_saves(monkeypatch):
    """Owner 2026-12-24 (a paywall guide). Every number is read from where it is kept, and the switch gives the page of before."""
    average, reviews, day = seo.WHOP_RATING
    for who in ({}, {"User-Agent": APP_UA}):
        html = page("/pay?plan=weekly", **who)[1]
        said = words(html)
        assert [words(x) for x in re.findall(r"<h1>(.*?)</h1>", html)] == ["See the grade before you pick."]
        assert f"{average} out of 5 from {reviews} reviews on Whop" in said
        assert f"covers the whole 1Time Esports store, which includes Prop Grader. Read {day}." in said     # the store's rating, never called this membership's
        assert [words(x) for x in re.findall(r"<li>(.*?)</li>", html)] == list(pay.WHY)
        assert "Yearly is $49.89 less than 12 months of Monthly." in said
        assert not re.search(r"\bstakes?\b|\bunits?\b|\bwins?\b|accura|profit|discord|dabble", " ".join(pay.WHY).lower())
    monkeypatch.setattr(plans, "PLANS", tuple(p._replace(price_cents=29988) if p.key == "yearly" else p for p in plans.PLANS))
    monkeypatch.setattr(plans, "_BY_KEY", {p.key: p for p in plans.PLANS})
    assert "less than 12 months" not in words(page("/pay")[1])                                # nothing saved, nothing said
    monkeypatch.undo()
    monkeypatch.setenv("SCOUT_PAY_APP", "1")
    monkeypatch.setenv("SCOUT_HOME_WHOP_PROOF", "0")
    said = words(page("/pay")[1])
    assert "reviews on Whop" not in said and "Whop rating" not in said and pay.WHY[0] in said
    monkeypatch.setenv("SCOUT_PAY_WHY", "0")
    said = words(page("/pay")[1])
    assert "Join Prop Grader." in said and "plus any tax" in said and "cancel any time" not in said and pay.WHY[0] not in said and "12 months" not in said
