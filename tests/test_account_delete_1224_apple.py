"""delacct-1224: a member who subscribed in the iPhone app. Real cookies of apple_purchase.py, Apple itself is a stand-in."""
import time

import pytest

import account_delete as ad
import apple_purchase as ap
import whop_auth as w
from tests.test_apple_purchase import apple, http  # noqa: F401


@pytest.fixture
def bought(apple, http, monkeypatch, tmp_path):  # noqa: F811
    for k in ("SPORTS_API", "SPORTS_UI", "SPORTS_UPSTREAM"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "1")
    monkeypatch.setattr(ad, "begin", lambda srv: None)
    ad.reset()
    client, url = http
    # the rest of these pages runs on the test address itself
    monkeypatch.setattr(w, "member_origin", lambda host: None)

    def buy():
        r = client.post(url + "/auth/apple/purchase", json={"transaction": "a.b.c"})
        assert r.status_code == 200, r.text
        return r.headers["Set-Cookie"].split(";")[0].partition("=")[2]
    yield client, url, buy
    ad.reset()


def aged(value, seconds):
    s = w._unsign(value[len(ap.PREFIX):])
    return ap.PREFIX + w._sign(dict(s, at=s["at"] - seconds))


def test_the_cookie_says_since_when_and_keeps_it(bought, monkeypatch):
    _, _, buy = bought
    held = buy()
    assert w.signed_in_at(held) == pytest.approx(time.time(), abs=5)
    s = w._unsign(aged(held, 5000)[len(ap.PREFIX):])
    old = ap.PREFIX + w._sign(dict(s, chk=s["chk"] - 7 * 86400))          # asked long ago: renewed by the next visit
    renewed = ap.session(old)["renew"][0]
    assert w.signed_in_at(renewed) == s["at"]
    monkeypatch.delenv("SCOUT_DELETE_ACCOUNT")
    assert "at" not in w._unsign(buy()[len(ap.PREFIX):])                  # switched off: the cookie of before
    assert ap.session(renewed)["ok"]


def test_the_way_of_an_apple_subscriber(bought):
    client, url, buy = bought
    held, user = buy(), None
    user = ap.user_of(held)
    assert user.startswith("apple_")
    get = lambda c, path=ad.PAGE: client.get(url + path, headers={"Cookie": f"{w.COOKIE}={c}"}, allow_redirects=False)     # noqa: E731
    form, again = get(held).text, get(aged(held, 5000)).text
    assert "Subscribed through Apple" in form and "https://apps.apple.com/account/subscriptions" in form and 'id="w"' in form
    assert "whop.com" not in form and user not in form
    assert "Open the app again first" in again and 'id="w"' not in again and "Sign in with Whop" not in again
    r = client.post(url + ad.ROUTE, json={"word": "DELETE", "member": ad._member(user)}, headers={"Cookie": f"{w.COOKIE}={held}", "Origin": "https://cs2-scout.onrender.com"})
    assert (r.status_code, r.json()["done"]) == (200, True), r.text
    for old in (held, aged(held, 5000)):
        assert not w.cookie_valid(old) and w.cookie_user(old) is None and w.session(old) is None and not w.cookie_refused(old)
        assert "You are signed out." in get(old).text
    for junk in (None, "", "apple.", "apple.x", "apple.x.y", "apple." + w._sign({"apple": None}), "apple." + w._sign([1]), "apple." + w._sign({"env": "Production", "until": 9e9})):
        assert w.session(junk) is None and not w.cookie_valid(junk) and not w.cookie_refused(junk)
    time.sleep(1.1)
    new = buy()                                                           # the app sends its purchase again: in, and empty
    assert ap.user_of(new) == user and w.session(new)["ok"] and w.cookie_valid(new) and not w.cookie_valid(held)
