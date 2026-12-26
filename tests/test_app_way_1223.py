"""The whole way of somebody new in the iPhone app, over both halves at once: opening screen, tour, plan step (tour_v2.app_page), the pay
page and its end (pay.py), the sign-in; the way of somebody who paid already; Back from everywhere; and both switches off.
The browser follows the iPhone app's own rule for links. Whop's form is the stand-in of test_pay_1223. No network, no payment."""
from urllib.parse import urlsplit

import pytest

import pay
import plans
import server
import whop_auth
from tests.test_app_tour_1223 import CHECK, SIZES, cookie, get, kit, phone, site  # noqa: F401
from tests.test_pay_1223 import FITS, STAND_IN
from tests.test_upgrade_gate import env  # noqa: F401

# ios/Grader/Research.swift `hosts`, read Dec 23, 2026: an https address on one of these stays inside the app, whatever was tapped and
# whatever target it has. Any other https address opens in the phone's browser, after a real tap and only then (Member.swift).
STAYS = {"propsgrader.com", "www.propsgrader.com", "cs2-scout.onrender.com"}
LOGIN = "/auth/login?next=%2F%23%2Fboard"


class Way:
    """One phone. `browser` is every address the app handed to the phone's own browser, `whop` every sign-in it opened."""

    def __init__(self, make, show, site, path="/", form="ok", **how):
        self.base, self.form, self.browser, self.whop = site.base, form, [], []
        self.ctx = make(**how)
        self.ctx.route("**/*", self.shell)                 # asked before the fixture's own rule
        self.page = show(self.ctx, path)

    def shell(self, route):
        r, u = route.request, urlsplit(route.request.url)
        if r.url.startswith("https://cdn.whop.com/"):      # what the form's own frames load is allowed inside a page
            if self.form != "ok":
                return route.abort()
            js = u.path.endswith(".js")
            return route.fulfill(content_type="text/javascript" if js else "text/html", body=STAND_IN if js else "<!doctype html><title>form</title>")
        if r.url.startswith(self.base) and u.path != "/auth/login":
            return route.continue_()
        if r.is_navigation_request() and r.frame == self.page.main_frame:
            (self.whop if r.url.startswith(self.base) else self.browser).append(r.url.removeprefix(self.base))
        return route.fulfill(status=204, body="")          # the page itself stays as it is

    def on(self, what):
        self.page.wait_for_selector(what, state="attached")
        return self.page

    def scene(self, n):
        return self.on(f"#tour[data-scene='{n}']")

    def tap(self, what):
        self.page.locator(what).first.tap()

    def names(self, where):
        return [" ".join(t.split()) for t in self.page.locator(where).all_inner_texts() if t.strip()]

    def fits(self):
        self.page.evaluate("document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(1)))))")
        assert self.page.evaluate(FITS if self.page.locator("#tour").count() == 0 else CHECK) == []

    def paid(self, result):
        self.page.evaluate("r => window.__whop.forms.at(-1).done(r)", result)

    def left(self, browser=(), whop=()):
        """Exactly these addresses were handed on: awaited, then a moment longer, so that one too many would show."""
        for _ in range(200):
            if (self.browser, self.whop) == (list(browser), list(whop)):
                break
            self.page.wait_for_timeout(40)
        self.page.wait_for_timeout(120)
        assert (self.browser, self.whop) == (list(browser), list(whop))

    def came_back(self):
        """The person is in the app again: iOS tells the page so."""
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")


@pytest.fixture
def way(phone, site, monkeypatch):
    monkeypatch.delenv("SCOUT_PAY_APP", raising=False)     # the form inside the app is on unless somebody turns it off
    return lambda path="/", **how: Way(*phone, site, path, **how)


ACTS = "#dock .acts > *"
TWO = ["Pay here in the app", "Suggested: pay on Whop in your browser"]
OUTSIDE = "#dock .acts [data-out]"


@pytest.mark.parametrize("size", SIZES)
def test_from_the_first_screen_to_paid_in_the_app_and_signed_in(way, size):
    w = way(size=size)
    w.tap("#dock [data-act='start']"); w.tap("[data-go=full]"); w.scene(0)
    w.tap("#skip"); w.scene(4)
    w.tap("[data-act='plan'][data-id='yearly']"); w.fits()
    assert w.names(ACTS) == TWO
    w.tap("#dock .cta")
    p = w.on("body[data-place='app'][data-state='form']")
    assert p.url.endswith("/?pay=yearly&from=app") and p.locator("#price").inner_text() == "$249.99/yr"
    w.fits()
    form = p.evaluate("window.__whop.forms[0].sent")
    assert form["plan"] == plans.get("yearly").plan_id and form["returnUrl"] == w.base + "/pay/done?plan=yearly&from=app"
    w.paid({"result": "payment", "paymentId": "pay_abcdef1", "sessionId": "chs_1"})
    w.on("body[data-state='done']"); w.fits()
    assert p.locator("#in h1").inner_text() == "You’re in."
    assert "Sign in with the email you paid with to open your board." in p.locator("#in").inner_text()
    assert whop_auth.COOKIE not in {c["name"] for c in w.ctx.cookies()} and w.whop == []       # paying opened nothing
    w.tap("#in .cta")
    w.left(whop=[LOGIN])                                   # Whop's sign-in, once, and nothing ever left the app


@pytest.mark.parametrize("key", plans.DEFAULT_SHOWN)
def test_the_suggested_way_really_leaves_the_app(way, key):
    """A link to our own site would stay inside the app, so this link goes to the plan's page on Whop, and says both: Whop, and your browser."""
    w = way(state={"step": 4, "plan": key})
    a = w.page.locator(OUTSIDE)
    url = urlsplit(a.get_attribute("href"))
    assert url.scheme == "https" and url.hostname not in STAYS and url.port is None and not url.username
    assert url.geturl() == plans.checkout(key) and plans.get(key).plan_id in url.path and " ".join(a.inner_text().split()) == TWO[1]
    assert a.get_attribute("aria-label") is None and a.get_attribute("target") is None        # what is read out is what is written on it
    a.tap()
    w.left(browser=[plans.checkout(key)])


def test_whoever_comes_back_from_paying_outside_finds_the_sign_in_on_top(way):
    w = way(state={"step": 4, "plan": "monthly"})
    w.tap(OUTSIDE)
    w.left(browser=[plans.checkout("monthly")])
    assert w.names(ACTS) == TWO                            # nothing moves under the finger
    w.came_back()
    assert w.names(ACTS) == ["I paid, sign me in", "Pay on Whop in your browser"]
    assert w.names("#dock .have") == ["Not yet? Pay here in the app"]
    assert w.page.locator("#dock .have").get_attribute("href") == "/pay?plan=monthly&from=app"
    w.fits()
    w.page.reload(); w.scene(4)                            # the phone closed the page meanwhile: the same screen
    assert w.names(ACTS)[0] == "I paid, sign me in"
    w.tap("[data-act='plan'][data-id='weekly']")           # another plan: nobody went out for that one
    assert w.names(ACTS) == TWO
    w.tap("[data-act='plan'][data-id='monthly']")
    w.tap("#dock .cta")
    w.on("html[data-open='in']")
    w.tap("#whop"); w.left(browser=[plans.checkout("monthly")], whop=[LOGIN])
    w.tap("#in .back"); w.on("html[data-open='']")
    assert w.names(ACTS)[0] == "I paid, sign me in"


@pytest.mark.parametrize("size", SIZES)
def test_the_screen_after_coming_back_fits_every_phone(way, size):
    for key in ("weekly", "yearly"):
        w = way(size=size, state={"step": 4, "plan": key, "out": key})
        assert w.names(ACTS)[0] == "I paid, sign me in"
        w.fits()


def test_back_leads_through_the_pay_page_to_the_same_plan_and_to_the_start(way):
    w = way()
    w.tap("#dock [data-act='start']"); w.tap("[data-go=full]"); w.scene(0)
    w.tap("#skip"); w.scene(4)
    w.tap("[data-act='plan'][data-id='weekly']")
    w.tap("#dock .cta")
    p = w.on("body[data-state='form']")
    p.locator("#plans a", has_text="Yearly").tap()         # the plan can still be changed there, and Back is one step, not two
    w.on("body[data-state='form']")
    p.go_back(); w.scene(4)                                # the app's own Back does exactly this
    assert p.locator(".stop[aria-checked='true']").get_attribute("data-id") == "weekly"
    p.go_forward(); w.on("body[data-state='form']")
    assert p.locator("#price").inner_text() == "$249.99/yr"
    w.paid({"result": "payment", "paymentId": "pay_abcdef1"})
    w.on("body[data-state='done']")
    p.go_back(); w.scene(4)
    # A recent payment returns to sign-in only. Do not offer another purchase.
    p.locator("#dock .cta[data-login]").wait_for()
    assert not p.locator("#rails [data-act=plan], #dock [data-act=apple], #dock [data-out]").count()
    w.tap("#dock .cta[data-login]"); w.on("html[data-open='in']")
    p.go_back(); w.on("html[data-open='']")
    w.tap("#top [data-act='back']"); w.scene(0)
    w.tap("#top [data-act='back']"); w.scene("door")
    assert w.browser == [] and w.whop == []


@pytest.mark.parametrize("status, first, then", [("failed", "Try again", "/?pay=weekly&from=app"), ("canceled", "Try again", "/?pay=weekly&from=app"),
                                                 ("unknown", "Back to the form", "/?pay=weekly&from=app")])
def test_a_payment_that_did_not_go_through_leads_back_to_the_form(way, status, first, then):
    w = way(state={"step": 4, "plan": "weekly"})
    w.page.goto(f"{w.base}/pay/done?plan=weekly&from=app&status={status}")
    w.fits()
    w.page.get_by_role("link", name=first).tap()
    w.on("body[data-state='form']")
    assert w.page.url == w.base + then and w.page.locator("#price").inner_text() == "$9.99/wk"


def test_a_form_that_does_not_open_offers_the_same_plan_outside(way):
    w = way(state={"step": 4, "plan": "yearly"}, form="blocked")
    w.tap("#dock .cta")
    p = w.on("body[data-state='stuck']")
    w.fits()
    assert p.locator("#finish").inner_text().strip() == "Finish in your browser"
    w.tap("#finish"); w.left(browser=[plans.checkout("yearly")])
    assert p.url.endswith("/?pay=yearly&from=app")
    p.locator("header .link").tap(); w.left(browser=[plans.checkout("yearly")], whop=[LOGIN])


@pytest.mark.parametrize("code", whop_auth.SIGNIN_ERROR_CODES)
def test_every_sign_in_error_has_a_next_step_that_works(way, code):
    w = way("/?signin_error=" + code)
    w.on("html[data-open='in']")
    assert w.page.locator("#note").inner_text() and w.names("#in .cta:visible") == ["Continue with Whop"]
    w.tap("#whop"); w.left(whop=[LOGIN])
    w.tap("#in [data-act='start']"); w.scene(0)            # or it is somebody who never paid: the tour, and the plans one tap on
    w.tap("#skip"); w.scene(4)
    w.tap("#dock .cta"); w.on("body[data-state='form']")
    w.page.go_back(); w.scene(4)


def test_an_account_without_a_membership_can_pay_in_the_app_and_gets_in(way, site):
    w = way(session=cookie(False))
    w.on("html[data-open='in']")
    assert w.names("#in .cta:visible") == ["Use another Whop account"]
    w.tap("[data-act='offers']"); w.scene(4)
    w.tap("#dock .cta"); w.on("body[data-state='form']")
    w.paid({"result": "payment", "paymentId": "pay_abcdef1"}); w.on("body[data-state='done']")
    w.page.go_back(); w.scene(4)                           # Back after paying: Whop has it by now, and the board opens
    site.access["user_1"] = True
    w.came_back()
    w.page.wait_for_function("!document.documentElement.dataset.account && !document.querySelector('#in')")


def test_with_both_switches_off_everything_is_as_it_was(way, site, monkeypatch):
    monkeypatch.setenv("SCOUT_PAY", "0")
    assert [get(site, path)[0] for path in ("/pay", "/?pay=done")] == [302, 200]      # the form is gone and leads on to Whop; whoever comes back from a bank still gets words
    w = way(state={"step": 4})                             # the pay page alone is off: the step offers Whop only, before and after
    assert w.names(ACTS) == ["Pay on Whop in your browser"] and w.names("#dock .have") == [] and w.page.locator("#signin").is_visible()
    w.fits()
    w.tap("#dock .cta"); w.left(browser=[plans.checkout("monthly")]); w.came_back()
    assert w.names(ACTS) == ["I paid, sign me in", "Pay on Whop in your browser"] and "/pay" not in w.page.locator("#dock").inner_html()
    w.fits()
    monkeypatch.setenv("SCOUT_APP_TOUR", "0")
    import iphone_welcome
    welcome = iphone_welcome.page(server.web_file)
    assert get(site)[2] == welcome and b"/pay" not in welcome
    monkeypatch.delenv("SCOUT_PAY")                        # the tour alone is off: today's welcome, and it does not know the pay page
    assert get(site)[2] == welcome and get(site, "/?pay=weekly&from=app")[0] == 200
