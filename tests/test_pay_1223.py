"""/pay and /pay/done (pay-1223): Whop's own checkout form inside our look, and the words Whop's return address leads to.

Whop is never called here. The browser tests answer the form's real address (cdn.whop.com) with a stand-in that throws on any option
Whop's docs do not name, and every other outside request is refused and counted. No payment, card or account exists in this file."""
import base64
import hashlib
import json
import re
import threading

import pytest

import pay
import plans
import server
import whop_auth
from tests.test_audit13_site import get, site  # noqa: F401
from tests.test_upgrade_browser import browser  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401

APP_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 PropGraderApp/1.0"
ELSEWHERE = {"weekly": "plan_4zOzRl7roBDFf", "monthly": "plan_8d2GVuU7671mD", "yearly": "plan_G9ohvBxAxCheT"}
STATES = ("succeeded", "pending", "failed", "canceled", "unknown")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in ("SCOUT_PAY", "SCOUT_CSP", "SCOUT_CSP_POLICY", "SCOUT_HSTS", "SCOUT_FRAME_ANCESTORS", *plans.URL_ENV.values()):
        monkeypatch.delenv(name, raising=False)


def hdr(h, name):
    return [v for k, v in h.sent if k == name]


def page(path, **headers):
    h = get(path, headers=headers)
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
    assert "Billed by Whop. Cancel any time in Whop." in said and "Your card goes straight to Whop. We never see it." in said
    assert "$9.99 a week" in said and "$24.99 a month" in said and "$249.99 a year" in said


@pytest.mark.parametrize("status, payment, state, heading, first", [
    ("succeeded", "pay_9aZ3kQ1bT7", "succeeded", "You’re in.", ("Sign in with Whop", pay.LOGIN)),
    ("processing", "pay_9aZ3kQ1bT7", "pending", "Your payment is still going through.", ("See it on Whop", pay.MEMBERSHIPS)),
    ("requires_action", "pay_9aZ3kQ1bT7", "pending", "Your payment is still going through.", ("See it on Whop", pay.MEMBERSHIPS)),
    ("pending", "", "pending", "Your payment is still going through.", ("See it on Whop", pay.MEMBERSHIPS)),
    ("failed", "pay_9aZ3kQ1bT7", "failed", "That payment did not go through.", ("Try again", "/pay?plan=yearly")),
    ("canceled", "", "canceled", "You left before paying.", ("Try again", "/pay?plan=yearly")),
    ("cancelled", "", "canceled", "You left before paying.", ("Try again", "/pay?plan=yearly")),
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


def test_inside_the_app_it_says_safari_and_a_browser_on_the_way_back_says_the_app():
    app = page("/pay?plan=weekly&from=app", **{"User-Agent": APP_UA})[1]
    assert "Finish in Safari" in words(app) and "Finish on Whop" not in words(app) and data(app)["place"] == "app"
    assert "Bank asks you to confirm?" in words(app)
    for where in ("&from=app", "&from=site", ""):                                          # a browser never reads "Safari" because of the address
        html = page("/pay?plan=weekly" + where)[1]
        assert "Finish on Whop" in words(html) and "Finish in Safari" not in words(html)
        assert data(html)["place"] == ("away" if where == "&from=app" else "site")
    back = page("/pay/done?plan=weekly&from=app&status=succeeded")[1]
    assert "Go back to the Prop Grader app and sign in with the same Whop account." in words(back)
    inside = page("/pay/done?plan=weekly&from=app&status=succeeded", **{"User-Agent": APP_UA})[1]
    assert "Sign in with the same Whop account to open your board." in words(inside)
    assert re.search(r'<a class="cta" href="([^"]+)">Sign in with Whop', inside).group(1) == pay.LOGIN
    for state in ("failed", "canceled"):
        assert 'href="/pay?plan=yearly&amp;from=app">Try again' in page(f"/pay/done?plan=yearly&from=app&status={state}")[1]


# ---------------------------------------------------------------------------------------------------- headers
def test_the_headers_of_the_pay_page():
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
    assert "unsafe-inline" not in rows["script-src"] and "unsafe-eval" not in csp and "*" not in csp and "t.whop.tw" not in csp
    assert rows["frame-src"].split()[0] == "https://cdn.whop.com" and "https://api.whop.com" in rows["connect-src"].split()
    done, _ = page("/pay/done?status=succeeded")
    [csp] = hdr(done, "Content-Security-Policy")
    assert "script-src" not in csp and "whop" not in csp and "frame-ancestors 'none'" in csp and "form-action 'none'" in csp
    assert hdr(done, "Cache-Control") == ["no-store"] and hdr(done, "Permissions-Policy") == ["geolocation=(), microphone=(), camera=(), payment=()"]


def test_every_other_page_keeps_its_headers_whatever_the_switch(site, monkeypatch):
    def sent(path):
        h = get(path)
        return h.code, [(k, v) for k, v in h.sent if k not in ("Date", "X-Scout-Build")]
    paths = ("/", "/tour", "/start", "/health", "/privacy", "/api/nothing", "/reviews", "/favicon-96.png")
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


def test_switched_off_both_pages_are_gone_for_everybody(site, monkeypatch):
    monkeypatch.setattr(whop_auth, "enabled", lambda: True)                                # as live: signed out, inside the app, and signed in
    monkeypatch.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": "Tester", "ok": True} if v and v.startswith("good-") else None)
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    monkeypatch.setenv("SCOUT_PAY", "0")
    assert not pay.on()
    for path in ("/pay", "/pay?plan=weekly&from=app", "/pay/done?status=succeeded"):
        for who in ({}, {"User-Agent": APP_UA}, {"Cookie": "cs2s=good-u1"}):
            h = get(path, headers=who)
            assert h.code == 404 and b"whop.com" not in h.wfile.getvalue(), (path, who)
    monkeypatch.setenv("SCOUT_PAY", "1")
    assert pay.on() and get("/pay").code == 200


def test_the_owners_own_link_to_the_same_plan_is_used(site, monkeypatch):
    monkeypatch.setenv("LANDING_WEEKLY_URL", "https://whop.com/checkout/plan_4zOzRl7roBDFf?d2c=true")
    html = page("/pay?plan=weekly")[1]
    assert set(re.findall(r'data-whop href="([^"]+)"', html)) == {"https://whop.com/checkout/plan_4zOzRl7roBDFf?d2c=true"}


def test_seven_hundred_people_at_once_share_nine_pages():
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
