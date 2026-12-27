"""signin-1224: Whop sends an iPhone back twice for one sign-in, each time with a code of its own. The first answer is dropped by the browser,
so the second has to work. And Sign out in the app asks first."""
import threading
import time
from pathlib import Path

import pytest

import whop_auth as w
from tests.test_stay_signed_in_1223 import BRAND, SAFARI, cookie as member_cookie, site, whop  # noqa: F401
from tests.test_app_frame_1222_browser import app, env, webkit  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def way(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-only")
    monkeypatch.setenv("WHOP_CLIENT_ID", "app_test")
    monkeypatch.setattr(w, "_USED_LOGIN", {})
    monkeypatch.setattr(w, "_ANSWERS", {})
    url, cookie = w.start_login()
    return w._unsign(cookie)["s"], cookie


def test_the_second_answer_gets_the_sign_in_of_the_first(way, monkeypatch):
    state, cookie = way
    asked, go = [], threading.Event()

    def exchange(code, p):
        asked.append(code)
        go.wait(5)
        return "session-" + code, "ok"
    monkeypatch.setattr(w, "_exchange", exchange)
    got = {}
    ts = [threading.Thread(target=lambda c=c: got.__setitem__(c, w.finish_login(c, state, cookie))) for c in ("one", "two")]
    ts[0].start()
    while not asked:
        time.sleep(.005)
    ts[1].start()
    time.sleep(.05)
    go.set()
    [t.join(5) for t in ts]
    assert got == {"one": ("session-one", "ok"), "two": ("session-one", "ok")} and asked == ["one"]      # Whop is asked once
    assert w.finish_login("one", state, cookie) == ("session-one", "ok")                                 # and also after it


def test_the_second_code_counts_when_the_first_did_not_work(way, monkeypatch):
    state, cookie = way
    asked = []
    monkeypatch.setattr(w, "_exchange", lambda code, p: asked.append(code) or ((None, "Whop sign-in failed at the token step") if code == "one" else ("ok-two", "ok")))
    assert w.finish_login("one", state, cookie)[0] is None
    assert w.finish_login("one", state, cookie) == (None, "Whop sign-in failed at the token step")       # the same code is not tried again
    assert w.finish_login("two", state, cookie) == ("ok-two", "ok")
    assert w.finish_login("two", state, cookie)[0] is None and asked == ["one", "two"]


def test_nobody_else_gets_it(way, monkeypatch):
    state, cookie = way
    monkeypatch.setattr(w, "_exchange", lambda code, p: ("session", "ok"))
    assert w.finish_login("one", state, cookie)[0]
    other = w.start_login()[1]
    for held in (None, "", "x.y", cookie[:-1] + ("0" if cookie[-1] != "0" else "1"), other):
        assert w.finish_login("two", state, held) == (None, "Sign-in expired - please try again")


def test_it_is_forgotten_soon_and_an_error_releases_the_waiting_one(way, monkeypatch):
    state, cookie = way
    monkeypatch.setattr(w, "_exchange", lambda code, p: ("session", "ok"))
    assert w.finish_login("one", state, cookie)[0]
    real = time.monotonic
    monkeypatch.setattr(w.time, "monotonic", lambda: real() + w.TWICE_S + 1)
    assert w.finish_login("two", state, cookie)[0] is None and not w._ANSWERS

    def broken(code, p):
        raise RuntimeError("x")
    monkeypatch.setattr(w, "_exchange", broken)
    fresh = w.start_login()[1]
    s2 = w._unsign(fresh)["s"]
    with pytest.raises(RuntimeError):
        w.finish_login("one", s2, fresh)
    t0 = real()
    assert w.finish_login("one", s2, fresh)[0] is None and real() - t0 < 2


def test_sign_out_in_the_app_asks_first():
    js = (ROOT / "web/v3/account.js").read_text(encoding="utf-8")
    at = js.index("Sign out on this phone?")
    assert "hasAttribute('data-app-feel')" in js[at - 620:at] and "e.preventDefault()" in js[at:at + 400]


def test_an_iphone_that_comes_back_twice_is_signed_in_the_first_time(site, monkeypatch):  # noqa: F811
    """The live log of Dec 23: the first answer dropped by the browser, a second one with another code within the second."""
    monkeypatch.setattr(w, "_USED_LOGIN", {})
    monkeypatch.setattr(w, "_ANSWERS", {})
    now, asked = int(time.time()), []
    good = w._sign({"u": "user_1", "n": "m", "ok": True, "chk": now, "exp": now + 180 * 86400, "i": "sid"})
    monkeypatch.setattr(w, "_exchange", lambda code, p: asked.append(code) or (good, "ok"))
    a = site.ask("/auth/login?next=%2F%23%2Fboard")
    held = {k: v.split(";")[0] for k, v in a.sent.items()}
    assert w.PKCE_COOKIE in held
    state, jar = w._unsign(held[w.PKCE_COOKIE])["s"], "; ".join(f"{k}={v}" for k, v in held.items())
    for code in ("one", "two"):
        b = site.ask(f"/auth/callback?code={code}&state={state}", Cookie=jar)
        assert b.to == "/#/board" and b.sent[w.COOKIE].startswith(good), code
    assert asked == ["one"]
    late = site.ask(f"/auth/callback?code=two&state={state}")                       # without the browser's own cookie: nothing
    assert "signin_error=expired" in late.to and w.COOKIE not in late.sent


def test_an_old_answer_opened_by_a_member_shows_no_error(site):  # noqa: F811
    assert site.ask("/auth/callback?code=x&state=y", member_cookie()).to == "/"
    assert site.ask("/auth/callback?code=x&state=y").to == "/?signin_error=expired"
    assert site.ask("/auth/callback?code=x&state=y", member_cookie("user_none", ok=False)).to == "/?signin_error=expired"


def test_a_tap_on_sign_out_in_the_app_asks_and_cancel_stays(app):  # noqa: F811
    p = app()
    went, asked = [], []
    p.on("request", lambda r: went.append(r.url) if "/auth/logout" in r.url else None)
    p.evaluate("location.hash = '#/tools'")
    link = p.locator("#hub-tools-body .v3-acct a[href='/auth/logout']")
    link.wait_for()

    def answer(yes):
        def f(d):
            asked.append(d.message)
            d.accept() if yes else d.dismiss()
        return f
    p.once("dialog", answer(False))
    link.tap()
    p.wait_for_timeout(500)
    assert asked == ["Sign out on this phone? You will need to sign in with Whop again."] and not went and link.is_visible()
    p.evaluate("document.querySelector('#u-hub').dataset.billing = 'apple'")      # an Apple plan needs no sign-in to come back
    p.once("dialog", answer(False))
    link.tap()
    p.wait_for_timeout(300)
    assert asked.pop() == "Sign out on this phone? Your Apple subscription stays active, so the app can open your board again next time." and not went
    p.once("dialog", answer(True))
    with p.expect_request("**/auth/logout"):
        link.tap()
    assert len(asked) == 2
