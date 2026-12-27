"""delacct-1224: a member who subscribed in the iPhone app. Real cookies of apple_purchase.py, Apple itself is a stand-in."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests

pytest.importorskip("appstoreserverlibrary", reason="Apple's library (requirements.txt) is not on this machine")
from appstoreserverlibrary.models.Status import Status

import account_delete as ad
import apple_purchase as ap
import whop_auth as w
from tests.test_apple_purchase import apple, both, http  # noqa: F401
from tests.test_stay_signed_in_1223 import APP


@pytest.fixture
def bought(apple, http, monkeypatch, tmp_path):  # noqa: F811
    for k in ("SPORTS_API", "SPORTS_UI", "SPORTS_UPSTREAM"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SCOUT_DELETE_ACCOUNT", raising=False)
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
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "0")
    assert "at" not in w._unsign(buy()[len(ap.PREFIX):])                  # switched off: the cookie of before
    assert ap.session(renewed)["ok"]


def test_app_verified_renewal_counts_as_recent_but_keeps_signout_id(bought):
    client, url, buy = bought
    old = aged(buy(), 40 * 86400)

    def page(token):
        return client.get(url + ad.PAGE, headers={"Cookie": f"{w.COOKIE}={token}"}, allow_redirects=False).text

    assert "Open the app again first" in page(old)
    response = client.post(url + "/auth/apple/purchase", json={"transaction": "a.b.c"},
                           headers={"Cookie": f"{w.COOKIE}={old}", "X-PropGrader-Renew": "1"})
    assert response.status_code == 200 and response.json()["renewed"] is True
    renewed = response.cookies.get(w.COOKIE)
    assert w.signed_in_at(renewed) == pytest.approx(time.time(), abs=5)
    assert ap._read(renewed)[1]["i"] == ap._read(old)[1]["i"]
    assert 'id="w"' in page(renewed)
    w.end_session(old)
    assert not ap.session(renewed)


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
        assert "Your account data is deleted." in get(old).text
    for junk in (None, "", "apple.", "apple.x", "apple.x.y", "apple." + w._sign({"apple": None}), "apple." + w._sign({"env": "Production", "until": 9e9})):
        assert w.session(junk) is None and not w.cookie_valid(junk) and not w.cookie_refused(junk)
    time.sleep(1.1)
    new = buy()                                                           # the app sends its purchase again: in, and empty
    assert ap.user_of(new) == user and w.session(new)["ok"] and w.cookie_valid(new) and not w.cookie_valid(held)
    # only by a tap: an app that finds the plan by itself at its start hears no, and gets no cookie
    alone = client.post(url + "/auth/apple/purchase", json={"transaction": "a.b.c"}, headers={"X-PropGrader-Open": "1"})
    assert (alone.status_code, alone.json()["reason"]) == (403, "account_deleted") and "Set-Cookie" not in alone.headers


def test_the_app_may_open_a_running_plan_by_itself(bought, monkeypatch):
    client, url, buy = bought
    ask = lambda **h: client.post(url + "/auth/apple/purchase", json={"transaction": "a.b.c"}, headers=h)      # noqa: E731
    with monkeypatch.context() as m:                       # the list of deleted accounts cannot be read: a tap opens, the app alone waits
        m.setattr(ad, "was_deleted", lambda user: None)
        assert ask(**{"X-PropGrader-Open": "1"}).status_code == 429 and buy()
    with monkeypatch.context() as m:                       # deleted on another device while Apple was being asked
        said = iter((False, True))
        m.setattr(ad, "was_deleted", lambda user: next(said))
        r = ask(**{"X-PropGrader-Open": "1"})
        assert r.status_code == 403 and "Set-Cookie" not in r.headers
    r = ask(**{"X-PropGrader-Open": "1"})
    assert r.status_code == 200 and w.session(r.headers["Set-Cookie"].split(";")[0].partition("=")[2])["ok"]
    assert ask(**{"X-PropGrader-Open": "yes"}).status_code == 400
    assert ask(**{"X-PropGrader-Open": "1", "X-PropGrader-Renew": "1"}).status_code == 400


@pytest.mark.parametrize("status, screen", [("EXPIRED", "apple-ended"), ("BILLING_RETRY", "apple-due")])
def test_somebody_whose_apple_plan_ended_or_was_not_paid_can_delete(bought, apple, monkeypatch, status, screen):  # noqa: F811
    """The app's start signs in only who has a running plan, so "open the app again" would never end for them."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    client, url, buy = bought
    held = aged(buy(), 40 * 86400)
    app = {"Cookie": f"{w.COOKIE}={held}", "User-Agent": APP}
    get = lambda path: client.get(url + path, headers=app, allow_redirects=False).text                # noqa: E731
    assert "Open the app again first" in get(ad.PAGE)                     # a plan that runs: a new sign-in is to be had, and asked for
    apple.row.status = getattr(Status, status)
    ap._main.stale["12345"] = time.time()                                      # Apple's notice
    assert ap.session(held)["ok"] is False
    assert client.post(url + "/auth/apple/purchase", json={"transaction": "a.b.c"}).status_code == 403
    first = get("/")
    assert f'data-account="{screen}"' in first and ">Delete account</a>" in first
    form = get(ad.PAGE)
    assert 'id="w"' in form and "Open the app again first" not in form and "Subscribed through Apple" in form
    post = lambda word: client.post(url + ad.ROUTE, json={"word": word, "member": ad._member(ap.user_of(held))},          # noqa: E731
                                    headers={**app, "Origin": "https://cs2-scout.onrender.com"})
    assert post("delete").status_code == 400 and w.session(held)          # the typed word stays
    r = post("DELETE")
    assert (r.status_code, r.json()["done"]) == (200, True), r.text
    assert w.session(held) is None and "Your account data is deleted." in get(ad.PAGE)


# ------------------------------------------------------------------ "not known right now" is not "ended" (two checkers, Dec 25)
def last_month(value):
    """The cookie as another browser kept it: signed in 45 days ago, paid for the 30 days after that. The plan itself has renewed since."""
    s, now = w._unsign(value[len(ap.PREFIX):]), int(time.time())
    return ap.PREFIX + w._sign(dict(s, at=now - 45 * 86400, chk=now - 45 * 86400, paid=now - 15 * 86400))


def restart():
    for held in (ap._main.known, ap._main.quiet, ap._main.stale, ap._main.flights):
        held.clear()


def order(client, url, held):
    return client.post(url + ad.ROUTE, json={"word": "DELETE", "member": ad._member(ap._user({"env": "Production", "apple": "12345"}))},
                       headers={"Cookie": f"{w.COOKIE}={held}", "Origin": "https://cs2-scout.onrender.com"})


def test_an_old_sign_in_deletes_nothing_while_apple_does_not_answer(bought, apple):  # noqa: F811
    client, url, buy = bought
    fresh = buy()
    held = last_month(fresh)
    restart()
    assert order(client, url, held).json() == {"error": "sign_in_again"}      # Apple answers: the plan runs
    restart()
    apple.down = True
    for _ in range(2):                                                        # and again while nobody asks Apple in the background
        r = order(client, url, held)
        assert (r.status_code, r.json()) == (503, {"error": "in_a_minute"}), r.text
    assert w.session(fresh)["ok"] and not ad._ST["jobs"] and not ad._path().exists()
    apple.down = False
    apple.row.status = Status.EXPIRED                                         # Apple's own word: now it is ended
    assert order(client, url, held).json()["done"] is True


def test_a_crowd_of_page_reads_does_not_make_a_plan_look_ended(bought, apple, monkeypatch):  # noqa: F811
    """Every slot for questions to Apple is taken by the same old sign-in at the very moment it orders the deletion."""
    client, url, buy = bought
    fresh = buy()
    held, real = last_month(fresh), apple.get_all_subscription_statuses
    restart()

    def slow(original):
        time.sleep(1)
        return real(original)
    monkeypatch.setattr(apple, "get_all_subscription_statuses", slow)
    read = lambda i: requests.get(url + "/auth/me", headers={"Host": "cs2-scout.onrender.com", "Cookie": f"{w.COOKIE}={held}"}, timeout=30).status_code      # noqa: E731
    with ThreadPoolExecutor(9) as pool:
        reads = [pool.submit(read, i) for i in range(9)]
        time.sleep(.3)
        r = order(client, url, held)
        assert [f.result() for f in reads] == [200] * 9
    assert (r.status_code, r.json()) == (409, {"error": "sign_in_again"}) and w.session(fresh)["ok"] and not ad._ST["jobs"]


def test_a_payment_that_came_through_is_not_a_failed_one(bought, apple):  # noqa: F811
    client, url, buy = bought
    fresh = buy()
    held = aged(fresh, 40 * 86400)
    apple.row.status = Status.BILLING_RETRY
    ap._main.stale["12345"] = time.time()
    assert ap.session(held)["due"]
    apple.row.status = Status.ACTIVE
    time.sleep(.05)
    ap._main.stale["12345"] = time.time()                                          # Apple's notice is here, its answer is not
    apple.down = True
    r = order(client, url, held)
    assert (r.status_code, r.json()) == (503, {"error": "in_a_minute"}), r.text
    apple.down = False
    assert order(client, url, held).json() == {"error": "sign_in_again"} and not ad._ST["jobs"]


def test_no_room_to_ask_apple_is_no_answer(bought, apple, monkeypatch):  # noqa: F811
    client, url, buy = bought
    held = aged(buy(), 40 * 86400)
    apple.row.status = Status.EXPIRED
    ap._main.stale["12345"] = time.time()
    assert ap.session(held)["ok"] is False
    full = threading.BoundedSemaphore(1)
    full.acquire()
    monkeypatch.setattr(ap._main, "buying", full)
    r = order(client, url, held)
    assert (r.status_code, r.json()) == (503, {"error": "in_a_minute"}) and not ad._ST["jobs"]


def test_a_purchase_in_apples_test_store_is_deleted_by_the_same_rules(bought, both):  # noqa: F811
    """SCOUT_APPLE_TESTERS: Apple's reviewer deletes the account. The question goes to the test store, never to the live one."""
    client, url, _ = bought
    r = client.post(url + "/auth/apple/purchase", json={"transaction": both.test.record("777")})
    assert r.status_code == 200, r.text
    held = r.headers["Set-Cookie"].split(";")[0].partition("=")[2]
    user, old = ap.user_of(held), aged(held, 5000)
    assert ap.session(held)["tester"] and user == ap._user({"env": "Sandbox", "apple": "777"})
    send = lambda c: client.post(url + ad.ROUTE, json={"word": "DELETE", "member": ad._member(user)},                     # noqa: E731
                                 headers={"Cookie": f"{w.COOKIE}={c}", "Origin": "https://cs2-scout.onrender.com"})
    assert ap.state_now(old) == "yes" and send(old).json() == {"error": "sign_in_again"} and w.session(held)["ok"]
    both.test.down = True
    assert ap.state_now(old) is None and not ad._ST["jobs"]
    both.test.down = False
    r = send(held)
    assert (r.status_code, r.json()["done"]) == (200, True), r.text
    assert w.session(held) is None and w.session(old) is None and not both.live.asked


def test_the_words_for_an_apple_subscriber(bought):
    client, url, buy = bought
    held = buy()
    form, again = (client.get(url + ad.PAGE, headers={"Cookie": f"{w.COOKIE}={c}"}).text for c in (held, aged(held, 5000)))
    assert all("<li>Your plan and payments. Apple keeps those.</li>" in p and "Whop" not in p for p in (form, again))
    assert "then open More, All tools, and tap Delete account again." in again
