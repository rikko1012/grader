"""Subscriptions bought in the iPhone app (apple_purchase.py). No network, receipts or keys: the real Handler and Apple's library with a store
of our own behind them."""
import base64
import hashlib
import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from types import SimpleNamespace as Record

import pytest
import requests

pytest.importorskip("appstoreserverlibrary", reason="Apple's library (requirements.txt) is not on this machine")
from appstoreserverlibrary.models.Status import Status
from appstoreserverlibrary.signed_data_verifier import VerificationException, VerificationStatus

import apple_purchase as ap
import server
import whop_auth as whop


@pytest.fixture
def apple(monkeypatch):
    monkeypatch.setenv("WHOP_CLIENT_ID", "test")
    monkeypatch.setenv("WHOP_API_KEY", "test")
    monkeypatch.setenv("SESSION_SECRET", "temporary-session-test")
    monkeypatch.setenv("SCOUT_APPLE_IAP", "1")
    monkeypatch.setenv("SCOUT_APPLE_IAP_KEY", "not-a-key")
    monkeypatch.setenv("SCOUT_APPLE_IAP_KEY_ID", "test")
    monkeypatch.setenv("SCOUT_APPLE_IAP_ISSUER_ID", "test")
    monkeypatch.setattr(whop, "has_access", lambda *a, **k: pytest.fail("Apple lookup reached Whop"))
    for name in ("_APPLE_PURCHASE_HITS", "_APPLE_NOTICE_HITS", "_APPLE_CHECK_HITS"):
        monkeypatch.setattr(server, name, {})
    monkeypatch.setattr(whop, "_ENDED", {})
    monkeypatch.setattr(ap, "_main", ap._live())
    monkeypatch.setattr(ap, "_tests", ap._small())
    monkeypatch.setattr(ap, "_proof", {"Production": {}, "Sandbox": {}})
    for name in ("SCOUT_APPLE_OFFER", "SCOUT_APPLE_TESTERS"):
        monkeypatch.delenv(name, raising=False)
    now = int(time.time()*1000)
    tx = Record(originalTransactionId="12345", transactionId="12346", bundleId=ap.BUNDLE,
                environment="Production", productId=ap.BUNDLE+".pro.monthly",
                type="Auto-Renewable Subscription", inAppOwnershipType="PURCHASED", isUpgraded=False,
                revocationDate=None, signedDate=now, purchaseDate=now-60000, expiresDate=now+600000)
    row = Record(originalTransactionId=tx.originalTransactionId, status=Status.ACTIVE,
                 signedTransactionInfo="fresh", signedRenewalInfo="grace")
    result = Record(data=[Record(lastTransactions=[row])], bundleId=ap.BUNDLE, appAppleId=ap.APPLE_ID,
                    environment="Production")
    store = Record(tx=tx, latest=Record(**vars(tx)), result=result, row=row, calls=0, down=False)

    def status(original):
        store.calls += 1
        assert original == "12345"
        if store.down:
            raise TimeoutError
        return result

    def verify(jws):
        if jws == "a.b.c":
            return tx
        if jws == "fresh":
            return store.latest
        raise VerificationException(VerificationStatus.VERIFICATION_FAILURE)

    def renewal(jws):
        assert jws == "grace"
        return Record(environment="Production", productId=tx.productId, originalTransactionId="12345",
                      gracePeriodExpiresDate=now+300000)

    store.get_all_subscription_statuses = status
    store.verify_and_decode_transaction = verify
    store.verify_and_decode_renewal_info = renewal
    monkeypatch.setattr(ap, "_services", lambda *config: (store, store))
    return store


class Site(ThreadingHTTPServer):
    request_queue_size, daemon_threads = 2048, True         # as server.py starts it


@pytest.fixture
def http(apple):
    with Site(("127.0.0.1", 0), server.Handler) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        with requests.Session() as client:
            client.trust_env = False
            client.headers["Host"] = "cs2-scout.onrender.com"
            url = f"http://127.0.0.1:{httpd.server_port}"
            yield client, url
        httpd.shutdown()
        thread.join(5)


def test_handler_grants_real_session_no_whop_login(apple, http, monkeypatch):
    client, url = http
    assert client.get(url+"/auth/apple/status").json() == {"ready": True, "environment": "Production"}
    r = client.post(url+"/auth/apple/purchase", json={"transaction": "a.b.c"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert "no-store" in r.headers["Cache-Control"]
    cookie = r.headers["Set-Cookie"]
    assert cookie.startswith("cs2s=apple.") and "HttpOnly; Secure; SameSite=Lax" in cookie
    assert "a.b.c" not in cookie and f"Max-Age={180 * 86400};" in cookie       # half a year, and started again with every answer
    headers = {"Cookie": cookie.split(";")[0]}
    access = client.get(url+"/auth/me", headers=headers)
    assert access.json()["member"] and access.json()["signed_in"]
    assert "no-store" in access.headers["Cache-Control"]
    assert not client.get(url+"/auth/me").json()["member"]
    assert apple.calls == 1
    monkeypatch.setenv("SCOUT_APPLE_IAP", "0")
    assert not client.get(url+"/auth/me", headers=headers).json()["member"]
    assert client.get(url+"/auth/apple/status").json() == {"ready": False}
    assert client.post(url+"/auth/apple/purchase", json={"transaction": "a.b.c"}).status_code == 503


def test_invalid_purchase_never_sets_cookie(apple, http):
    client, url = http
    url += "/auth/apple/purchase"
    for obj, headers, code in [
        ({"transaction": "a.b.c"}, {"Origin":"https://other.example"}, 403),
        ({"transaction": "a.b.c"}, {"Host":"other.example"}, 403),
        ({"transaction": "a.b.c"}, {"Sec-Fetch-Site":"cross-site"}, 403),
        ({"transaction": "a.b.c"}, {"Content-Type":"text/plain"}, 400),
        ({"transaction": "bad"}, {}, 400),
        ({"transaction": "x.y.z"}, {}, 403),
        ({"transaction": "a.b.c", "product":"other"}, {}, 400),
    ]:
        response = client.post(url, json=obj, headers=headers)
        assert response.status_code == code and "Set-Cookie" not in response.headers
    assert not apple.calls
    apple.down = True
    r = client.post(url, json={"transaction":"a.b.c"})
    assert r.status_code == 503 and "Set-Cookie" not in r.headers


@pytest.mark.parametrize("field,wrong", [
    ("environment","Sandbox"), ("bundleId","other"), ("productId","different"),
    ("isUpgraded",True), ("revocationDate",100), ("originalTransactionId",""),
    ("type","Consumable"), ("inAppOwnershipType","FAMILY_SHARED"), ("signedDate",None),
    ("expiresDate",0), ("purchaseDate",int(time.time()*1000)+86400000),
])
def test_reject_invalid_device_proof_before_server_api(apple, field, wrong):
    setattr(apple.tx, field, wrong)
    with pytest.raises(ap.Denied):
        ap.exchange("a.b.c")
    assert not apple.calls


@pytest.mark.parametrize("target,field,wrong", [
    ("latest","revocationDate",100), ("latest","productId","other"),
    ("latest","originalTransactionId","56789"), ("latest","isUpgraded",True),
    ("latest","environment","Sandbox"), ("latest","bundleId","other"), ("result","appAppleId",1),
    ("result","environment","Sandbox"), ("result","bundleId","other"),
    ("row","status",Status.EXPIRED), ("row","status",Status.REVOKED),
    ("row","status",Status.BILLING_RETRY), ("row","originalTransactionId","22222"),
])
def test_reject_stale_or_unrelated_server_result(apple, target, field, wrong):
    setattr(getattr(apple,target), field, wrong)
    with pytest.raises(ap.Denied):
        ap.exchange("a.b.c")


def later(monkeypatch, seconds):
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + seconds)


def settled(want=True):
    """The background question has been answered."""
    for _ in range(300):
        with ap._main.guard:
            if not ap._main.queue and not ap._main.flights and not ap._main.workers:
                return want
        threading.Event().wait(.01)
    raise AssertionError("still asking")


def cookies(n, paid=600, age=0):
    """n members with a subscription of their own, as their phones hold it."""
    now = time.time()
    return [ap._cookie(ap._config(), str(70000 + i), (now - age, "yes", now + paid), f"phone{i}") for i in range(n)]


def test_grace_period_and_a_phone_that_does_not_know_the_renewal_yet(apple):
    now = time.time()
    apple.tx.expiresDate = apple.latest.expiresDate = int((now - 5) * 1000)
    with pytest.raises(ap.Denied):
        ap.exchange("a.b.c")
    apple.row.status = Status.BILLING_GRACE_PERIOD          # Apple is still trying the card and gives the days meanwhile
    cookie, _ = ap.exchange("a.b.c")
    assert whop.session(cookie)["ok"]
    apple.row.status = Status.ACTIVE                        # renewed as Yearly: the record on the phone is one renewal old, it is the same subscription
    apple.latest.transactionId, apple.latest.productId = "12347", ap.BUNDLE + ".pro.yearly"
    apple.latest.expiresDate = int((now + 500) * 1000)
    cookie, _ = ap.exchange("a.b.c")
    assert whop.session(cookie)["ok"]


def test_a_proof_and_the_cookie_cannot_cross_flows(apple, monkeypatch):
    cookie, _ = ap.exchange("a.b.c")
    assert whop.cookie_valid(cookie) and whop.cookie_user(cookie).startswith("apple_") and not whop.cookie_refused(cookie)
    who = whop.session(cookie)
    assert who["billing_provider"] == "apple" and who["user"] == whop.cookie_user(cookie) and "12345" not in str(who)
    for bad in (cookie.removeprefix("apple."), cookie + "bad", "apple." + whop._sign({"u": "user_x", "exp": time.time() + 50}), "apple.", "apple.x.y"):
        assert not whop.session(bad) and not whop.cookie_valid(bad) and not whop.cookie_user(bad) and not whop.cookie_refused(bad)
    ap.exchange("a.b.c")                                    # the app starts again within the hour: Apple is not asked twice
    assert apple.calls == 1
    apple.row.status = Status.REVOKED
    ap._main.stale["12345"] = time.time()                        # Apple's notice
    with pytest.raises(ap.Denied):
        ap.exchange("a.b.c")
    assert whop.session(cookie)["ok"] is False and whop.cookie_refused(cookie) and apple.calls == 2


def test_the_test_store_never_opens_the_live_product(apple, http, monkeypatch):
    client, url = http
    cookie, _ = ap.exchange("a.b.c")
    apple.tx.environment = "Sandbox"
    assert client.post(url + "/auth/apple/purchase", json={"transaction": "a.b.c"}).status_code == 403
    monkeypatch.setenv("SCOUT_APPLE_IAP", "sandbox")        # a test server needs an address and a secret of its own
    assert not ap.enabled() and not whop.session(cookie)
    monkeypatch.setenv("SCOUT_APPLE_SANDBOX_HOST", "sandbox.propsgrader.com")
    monkeypatch.setenv("PUBLIC_URL", "https://sandbox.propsgrader.com")
    assert ap.readiness("sandbox.propsgrader.com") == {"ready": True, "environment": "Sandbox"}
    assert not ap.readiness("cs2-scout.onrender.com")["ready"]
    apple.latest.environment = apple.result.environment = "Sandbox"
    test_cookie, _ = ap.exchange("a.b.c")
    assert whop.session(test_cookie)["ok"] and not whop.session(cookie)
    monkeypatch.setenv("SCOUT_APPLE_IAP", "1")
    assert not whop.session(test_cookie) and whop.session(cookie)
    for host in ("propsgrader.com", "cs2-scout.onrender.com"):          # never on our own addresses
        monkeypatch.setenv("SCOUT_APPLE_IAP", "sandbox")
        monkeypatch.setenv("SCOUT_APPLE_SANDBOX_HOST", host)
        monkeypatch.setenv("PUBLIC_URL", "https://" + host)
        assert not ap.enabled()


def test_seven_hundred_members_after_a_restart_do_not_ask_apple(apple):
    with ThreadPoolExecutor(max_workers=64) as pool:
        assert all(s["ok"] and "renew" not in s for s in pool.map(whop.session, cookies(700) * 3))
    assert apple.calls == 0 and not ap._main.queue


def test_seven_hundred_due_checks_run_behind_the_members_back(apple, monkeypatch):
    running, most, asked = [0], [0], []

    def until(config, original):
        with ap._main.guard:
            running[0] += 1
            most[0] = max(most[0], running[0])
            asked.append(original)
        threading.Event().wait(.004)
        with ap._main.guard:
            running[0] -= 1
        return time.time() + 900

    monkeypatch.setattr(ap, "_active_until", until)
    jar = cookies(700, age=ap.RECHECK_S + 5)
    with ThreadPoolExecutor(max_workers=64) as pool:
        assert all(s["ok"] for s in pool.map(whop.session, jar * 3))
    settled()
    assert len(asked) == len(set(asked)) == 700 and most[0] <= ap.WORKERS
    new, ttl = whop.session(jar[0])["renew"]                # the new answer goes into the cookie, and the cookie's life starts again
    assert ttl == ap.SESSION_S and "renew" not in whop.session(new)


def test_a_question_that_was_just_answered_is_not_asked_again(apple):
    config = ap._config()
    first = ap._ask(config, "12345")                        # a request that read the old answer right before this one still queues the question
    assert ap._ask(config, "12345") == first and apple.calls == 1
    ap._main.stale["12345"] = time.time() + 1                    # a notice from Apple in between: asked
    ap._ask(config, "12345")
    assert apple.calls == 2


def test_apple_down_keeps_everyone_in_until_past_the_paid_day(apple, monkeypatch):
    monkeypatch.setattr(ap, "_active_until", lambda *a: (_ for _ in ()).throw(TimeoutError()))
    with ThreadPoolExecutor(max_workers=64) as pool:
        assert all(s["ok"] for s in pool.map(whop.session, cookies(700, paid=600, age=ap.RECHECK_S + 5)))
        settled()
        assert all(s["ok"] for s in pool.map(whop.session, cookies(700, paid=-60)))              # renews this very hour: nobody is thrown out
    assert not any(whop.session(c)["ok"] for c in cookies(3, paid=-ap.KEEP_S - 5))


def test_an_ended_or_refunded_subscription_closes(apple, monkeypatch):
    cookie, _ = ap.exchange("a.b.c")
    apple.row.status = Status.EXPIRED
    later(monkeypatch, ap.RECHECK_S + 1)
    apple.latest.expiresDate += int(2 * ap.RECHECK_S * 1000)
    whop.session(cookie); settled()
    gone = whop.session(cookie)
    assert gone["ok"] is False and whop.cookie_refused(cookie) and apple.calls == 2
    kept, _ = gone["renew"]                                 # the no is in the cookie too: a restart does not open the door again
    ap._main.known.clear()
    assert whop.cookie_refused(kept) and whop.session(kept)["ok"] is False
    later(monkeypatch, 40)
    apple.row.status = Status.BILLING_RETRY
    due = whop.session(cookie)
    assert due["ok"] is False and due["due"] is True
    later(monkeypatch, 40)
    apple.row.status = Status.ACTIVE                        # paid again
    assert whop.session(cookie)["ok"] is True


def test_apples_own_notice_makes_the_next_request_ask(apple, http):
    client, url = http
    cookie, _ = ap.exchange("a.b.c")
    note = Record(data=Record(signedTransactionInfo="a.b.c"))
    apple.verify_and_decode_notification = lambda jws: note if jws == "n.o.te" else apple.verify_and_decode_transaction("bad")
    apple.row.status = Status.REVOKED                       # refunded
    assert whop.session(cookie)["ok"] is True and apple.calls == 1
    assert client.post(url + "/auth/apple/notify", json={"signedPayload": "x.y.z"}).status_code == 403          # not from Apple
    assert whop.session(cookie)["ok"] is True and apple.calls == 1
    apple.tx.revocationDate = 100
    r = client.post(url + "/auth/apple/notify", json={"signedPayload": "n.o.te"})
    assert r.status_code == 200 and r.json() == {"ok": True} and "Set-Cookie" not in r.headers
    assert whop.session(cookie)["ok"] is False and apple.calls == 2
    note.data = None                                        # Apple's test message
    assert client.post(url + "/auth/apple/notify", json={"signedPayload": "n.o.te"}).status_code == 200
    ap._main.known.clear(); apple.down = True                    # a notice while Apple itself does not answer: what we knew stays
    ap._main.stale["12345"] = time.time()
    assert whop.session(cookie)["ok"] is True


def test_concurrent_requests_share_one_question(apple, monkeypatch):
    cookie, _ = ap.exchange("a.b.c")
    later(monkeypatch, 700)                                 # the paid day has passed: now Apple is asked inside the request
    apple.latest.expiresDate = int((time.time() + 900) * 1000)
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(s["ok"] for s in pool.map(whop.session, [cookie] * 30))
    assert apple.calls == 2


def test_billing_retry_is_not_reported_as_expiration(apple, http):
    client, url = http
    apple.row.status = Status.BILLING_RETRY
    response = client.post(url + "/auth/apple/purchase", json={"transaction": "a.b.c"})
    assert response.status_code == 403
    assert response.json() == {"error": "not_entitled", "reason": "billing_retry"}
    assert "Set-Cookie" not in response.headers


def test_background_renewal_only_refreshes_its_current_member(apple, http):
    client, url = http
    original, _ = ap.exchange("a.b.c")
    headers = {"X-PropGrader-Renew": "1", "Cookie": "cs2s=" + original}
    post = lambda h: client.post(url + "/auth/apple/purchase", headers=h, json={"transaction": "a.b.c"})
    # A new phone still restores the subscription with its signed record and a fresh session.
    restored = post({})
    assert restored.json() == {"ok": True}
    other = restored.cookies.get("cs2s")
    assert ap.user_of(other) == ap.user_of(original)
    assert ap._read(other)[1]["i"] != ap._read(original)[1]["i"]

    renewed = post(headers)
    assert renewed.status_code == 200 and renewed.json() == {"ok": True, "renewed": True}
    now = renewed.cookies.get("cs2s")
    assert ap._read(now)[1]["i"] == ap._read(original)[1]["i"]
    apple.tx.originalTransactionId = "22222"
    for h in (headers, {"X-PropGrader-Renew": "1"}, {**headers, "Cookie": "cs2s=expired"}):
        refused = post(h)
        assert refused.status_code == 409 and refused.json() == {"error": "session_changed"}
        assert "Set-Cookie" not in refused.headers
    assert apple.calls == 1
    apple.tx.originalTransactionId = "12345"
    assert client.get(url + "/auth/logout", headers=headers, allow_redirects=False).status_code in (302,303)
    assert post(headers).status_code == 409
    assert not whop.session(now) and whop.session(other)["ok"]


def test_background_ended_refusal_is_bound_to_the_old_session(apple, http):
    client, url = http
    cookie, _ = ap.exchange("a.b.c")
    with ap._main.guard:
        ap._main.known.clear()
    headers = {"X-PropGrader-Renew": "1", "Cookie": "cs2s=" + cookie}
    apple.row.status = Status.REVOKED
    res = client.post(url + "/auth/apple/purchase", headers=headers, json={"transaction": "a.b.c"})
    assert res.status_code == 403
    assert res.json() == {"error": "not_entitled", "reason": "renewal_ended"}
    assert "Set-Cookie" not in res.headers
    apple.tx.bundleId = "mismatched"
    bad = client.post(url + "/auth/apple/purchase", headers=headers, json={"transaction": "a.b.c"})
    assert bad.status_code == 403 and bad.json() == {"error": "not_entitled"}


def test_sign_out_during_apple_status_check_cannot_reopen_session(apple, monkeypatch):
    old, _ = ap.exchange("a.b.c")
    with ap._main.guard:
        ap._main.known.clear()
    ask = apple.get_all_subscription_statuses

    def status(original):
        whop.end_session(old)
        return ask(original)
    monkeypatch.setattr(apple, "get_all_subscription_statuses", status)
    with pytest.raises(ap.SessionChanged):
        ap.exchange("a.b.c", renewing=old)


def test_renewal_preserves_session_after_restart_under_load(apple, monkeypatch):
    old, _ = ap.exchange("a.b.c")
    with ap._main.guard:
        ap._main.known.clear()
    monkeypatch.setattr(ap._main, "buying", threading.Semaphore(0))
    asked = []
    monkeypatch.setattr(ap, "_later", lambda config, original: asked.append(original))
    fresh, _ = ap.exchange("a.b.c", renewing=old)
    assert asked == ["12345"]
    assert ap._read(fresh)[1]["i"] == ap._read(old)[1]["i"]
    whop.end_session(old)
    assert not ap.session(fresh)


def test_signing_out_ends_this_phone_and_no_other(apple, http):
    """An answer that was under way at the sign-out puts the cookie back: it does not sign them in again. The other phone and a restore do."""
    client, url = http
    (mine, _), (other, _) = ap.exchange("a.b.c"), ap.exchange("a.b.c")
    jar = {"Cookie": "cs2s=" + mine}
    assert client.get(url + "/auth/logout", headers=jar, allow_redirects=False).status_code == 302
    assert whop.session_ended(mine) and not whop.session_ended(other)
    assert whop.session(mine) is None and not whop.cookie_valid(mine) and not whop.cookie_user(mine) and not client.get(url + "/auth/me", headers=jar).json()["member"]
    assert whop.session(other)["ok"] and whop.session(ap.exchange("a.b.c")[0])["ok"]
    old = ap._cookie(ap._config(), "12345", (time.time() - 9000, "yes", time.time() + 60), "phone")
    new, _ = whop.session(old)["renew"]
    whop.end_session(old)                                   # the renewed copy is the same sign-in
    assert whop.session(new) is None


def test_a_crowd_of_app_starts_after_a_restart_is_let_in(apple, http, monkeypatch):
    """60 phones behind one address send their record at once and Apple is slow: nobody is told "busy", nobody is asked about twice, and a no
    from Apple still closes the door."""
    client, url = http
    asked, gate = [], threading.Event()
    apple.verify_and_decode_transaction = lambda jws: Record(**{**vars(apple.tx), "originalTransactionId": jws.split(".")[1]})

    def until(config, original):
        asked.append(original)
        gate.wait(10)
        if original == "80007":
            raise ap.Denied("ended")
        return time.time() + 900

    monkeypatch.setattr(ap, "_active_until", until)
    post = lambda i: requests.post(url + "/auth/apple/purchase", json={"transaction": f"a.{80000 + i}.c"}, headers={"Host": "cs2-scout.onrender.com"}, timeout=30)      # noqa: E731
    with ThreadPoolExecutor(max_workers=60) as pool:
        waiting = [pool.submit(post, i) for i in range(20, 26)]                # six questions to Apple are under way ...
        for _ in range(500):
            if len(asked) >= 6:
                break
            threading.Event().wait(.01)
        assert len(asked) == 6
        got = [f.result() for f in [pool.submit(post, i) for i in range(20)]]     # ... and the next ones do not wait for them
        gate.set()
        got += [f.result() for f in waiting]
    assert [r.status_code for r in got] == [200] * 26
    settled()
    assert sorted(asked) == [str(80000 + i) for i in range(26)]
    state = [whop.session(r.headers["Set-Cookie"].split(";")[0].removeprefix("cs2s="))["ok"] for r in got[:20]]
    assert state == [i != 7 for i in range(20)]


def test_the_limit_is_per_subscription_not_per_address(apple, http):
    client, url = http
    apple.verify_and_decode_transaction = lambda jws: apple.latest if jws == "fresh" else Record(**{**vars(apple.tx), "originalTransactionId": jws.split(".")[1]})
    ap._main.known.update({str(90000 + i): (time.time(), "yes", time.time() + 900) for i in range(60)})
    send = lambda n: client.post(url + "/auth/apple/purchase", json={"transaction": f"a.{n}.c"}).status_code       # noqa: E731
    assert {send(90000 + i) for i in range(60)} == {200}    # a phone network is one address
    codes = [send(90000) for _ in range(2 * ap.TRIES + 1)]
    assert 429 in codes and send(90001) == 200


def test_offer_switch_keeps_the_members(apple, monkeypatch):
    cookie, _ = ap.exchange("a.b.c")
    monkeypatch.setenv("SCOUT_APPLE_OFFER", "0")
    assert ap.readiness("propsgrader.com") == {"ready": False} and whop.session(cookie)["ok"]
    ap.exchange("a.b.c")                                    # and restoring still works


def test_nothing_secret_reaches_the_log(apple, http, monkeypatch, capfd):
    client, url = http
    for state in ("ok", "denied", "down", "broken"):
        ap._main.known.clear()
        apple.row.status = Status.REVOKED if state == "denied" else Status.ACTIVE
        apple.down = state == "down"
        if state == "broken":
            monkeypatch.setattr(ap, "_active_until", lambda *a: 1 / 0)
        client.post(url + "/auth/apple/purchase", json={"transaction": "a.b.c"})
        client.post(url + "/auth/apple/purchase", data="a.b.c not json", headers={"Content-Type": "application/json"})
    out = "".join(capfd.readouterr())
    assert not any(secret in out for secret in ("a.b.c", "not-a-key", "12345", "12346"))
    assert "a.b.c" not in str(whop.LAST_ERRORS)


@pytest.mark.parametrize("off", ["switch", "key", "library"])
def test_off_means_as_before(off):
    """A server of its own, without the switch, a key or Apple's library, whatever SCOUT_APPLE_TESTERS says: it starts, imports nothing of Apple's and sells nothing."""
    code = """
import os, sys
os.environ.update(SCOUT_APPLE_TESTERS='1', WHOP_CLIENT_ID='t', WHOP_API_KEY='t', SESSION_SECRET='t', SCOUT_APPLE_IAP='1', SCOUT_APPLE_IAP_KEY='k', SCOUT_APPLE_IAP_KEY_ID='k', SCOUT_APPLE_IAP_ISSUER_ID='k')
off = sys.argv[1]
if off == 'switch': del os.environ['SCOUT_APPLE_IAP']
if off == 'key': os.environ['SCOUT_APPLE_IAP_KEY'] = ''
if off == 'library': sys.modules['appstoreserverlibrary'] = None
import apple_purchase as ap, iphone_welcome, tour_v2, whop_auth
assert not ap.enabled() and not ap.offered() and not tour_v2.apple_on() and not iphone_welcome.purchases_ready()
assert ap.readiness('propsgrader.com') == ap.readiness('propsgrader.com', 'environment=Sandbox') == {'ready': False} and not ap.testers_on()
assert ap.check()[1]['on'] == (off == 'library') and (off == 'library' or ap.check() == (200, {'on': False, 'stores': {}}))
for store in ('Sandbox', 'Production'):
    for asked in (ap.check(store), ap.check(None, store)): assert not asked[1]['asked_now'] and asked[1]['why'] in ('store_off', 'not_ready', 'nothing_to_ask_about')
assert whop_auth.session('apple.x.y') is None and not whop_auth.cookie_valid('apple.x.y') and not whop_auth.cookie_refused('apple.x.y')
assert whop_auth.session(whop_auth._sign({'u': 'user_1', 'n': '', 'ok': True, 'chk': 9e9, 'exp': 9e9}))['ok']
assert not [m for m in sys.modules if m.startswith(('appstoreserverlibrary.', 'OpenSSL', 'jwt'))], 'imported'
"""
    done = subprocess.run([sys.executable, "-c", code, off], capture_output=True, text=True, timeout=120, cwd=ap.Path(ap.__file__).parent)
    assert done.returncode == 0, done.stderr[-1500:]


def test_the_answers_as_apples_own_library_reads_them(apple, monkeypatch):
    """The same words as Apple's documents, through the library's own classes: a store, a kind or a state it names differently would lock
    every buyer out."""
    from appstoreserverlibrary.models.JWSRenewalInfoDecodedPayload import JWSRenewalInfoDecodedPayload
    from appstoreserverlibrary.models.JWSTransactionDecodedPayload import JWSTransactionDecodedPayload
    from appstoreserverlibrary.models.LibraryUtility import _get_cattrs_converter
    from appstoreserverlibrary.models.StatusResponse import StatusResponse
    read = lambda cls, doc: _get_cattrs_converter(cls).structure(doc, cls)              # noqa: E731
    now = int(time.time() * 1000)
    bought = read(JWSTransactionDecodedPayload, {
        "transactionId": "2000000000000002", "originalTransactionId": "2000000000000001", "webOrderLineItemId": "1", "bundleId": ap.BUNDLE,
        "productId": ap.BUNDLE + ".pro.monthly", "subscriptionGroupIdentifier": "22743782", "purchaseDate": now - 9000, "expiresDate": now + 900000,
        "originalPurchaseDate": now - 9000, "quantity": 1, "type": "Auto-Renewable Subscription", "inAppOwnershipType": "PURCHASED",
        "signedDate": now - 500, "environment": "Production", "transactionReason": "PURCHASE", "storefront": "USA", "price": 24990, "currency": "USD"})
    apple.verify_and_decode_transaction = lambda jws: bought
    state = lambda n: read(StatusResponse, {"environment": "Production", "bundleId": ap.BUNDLE, "appAppleId": ap.APPLE_ID, "data": [       # noqa: E731
        {"subscriptionGroupIdentifier": "22743782", "lastTransactions": [{"originalTransactionId": "2000000000000001", "status": n,
         "signedTransactionInfo": "fresh", "signedRenewalInfo": "grace"}]}]})
    apple.verify_and_decode_renewal_info = lambda jws: read(JWSRenewalInfoDecodedPayload, {
        "originalTransactionId": "2000000000000001", "autoRenewProductId": ap.BUNDLE + ".pro.monthly", "productId": ap.BUNDLE + ".pro.monthly",
        "environment": "Production", "gracePeriodExpiresDate": now + 1800000, "signedDate": now})
    for number, want in ((1, None), (2, "ended"), (3, "due"), (4, None), (5, "ended")):
        apple.get_all_subscription_statuses = lambda original, n=number: state(n)
        ap._main.known.clear()
        if want is None:
            assert whop.session(ap.exchange("a.b.c")[0])["ok"]
        else:
            with pytest.raises(ap.Denied) as no:
                ap.exchange("a.b.c")
            assert no.value.args == (want,)


def test_the_policy_names_apple_only_while_it_can_be_bought():
    import legal
    for path in ("/terms", "/privacy", "/contact"):
        off, on = legal._body(path, "https://x"), legal._body(path, "https://x", apple_on=True)
        assert b"Apple Account" not in off and b"through Apple" not in off and b"Apple" in on and b"through Apple" in on or path == "/privacy"
    privacy = legal._body("/privacy", "https://x", apple_on=True).decode()
    assert "<b>Apple subscriptions.</b>" in privacy and "Apple for subscriptions bought in the iPhone app" in privacy


def test_sdk_rejects_unsigned_proof_and_unconfigured_key(monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
    from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption
    monkeypatch.setattr(whop, "enabled", lambda:True)
    monkeypatch.setenv("SCOUT_APPLE_IAP","1")
    monkeypatch.setenv("SCOUT_APPLE_IAP_KEY_ID","test")
    monkeypatch.setenv("SCOUT_APPLE_IAP_ISSUER_ID","test")
    monkeypatch.setenv("SCOUT_APPLE_IAP_KEY","not-a-key")
    assert not ap.enabled()
    key = generate_private_key(SECP256R1()).private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    monkeypatch.setenv("SCOUT_APPLE_IAP_KEY",key.decode().replace("\n","\\n"))
    assert ap.enabled() and not ap.testers_on()
    with pytest.raises(ap.Denied):
        ap.exchange("abc.def.ghi")
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "1")          # the test store has a verifier of its own, and the two are built once each
    ap._services.cache_clear()
    for _ in range(3):
        assert ap.enabled() and ap.testers_on()
        for word in ("Sandbox", "Production"):
            with pytest.raises(ap.Denied):
                ap.exchange(signed(environment=word))
    built = ap._services.cache_info()
    assert built.misses == built.currsize == 2
    config = ap._config()
    for picked in (config, ap._testers(config)):
        client, verifier = ap._services(*picked)
        assert verifier._environment.value == picked[0] and ("sandbox" in client._base_url) == (picked[0] == "Sandbox")
    ap._services.cache_clear()


# ---------------------------------------------------------------- Apple's test store beside the live one (SCOUT_APPLE_TESTERS)
def b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def signature(body):
    return "sig" + hashlib.sha256(body.encode()).hexdigest()[:20]


def signed(**fields):
    """A record as Apple's: it says what it is, and its signature fits these very words."""
    body = b64(json.dumps(fields).encode())
    return f"e30.{body}.{signature(body)}"


def altered(jws, **changes):
    """The same record with other words under the old signature."""
    head, body, sig = jws.split(".")
    said = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    return f"{head}.{b64(json.dumps({**said, **changes}).encode())}.{sig}"


class Store:
    """One of Apple's two stores: its verifier, its server, and every question it was asked."""

    def __init__(self, env):
        self.env, self.asked, self.read, self.state, self.until, self.gate, self.down = env, [], 0, {}, {}, None, False

    def fields(self, original, **more):
        now = int(time.time() * 1000)
        return dict(dict(originalTransactionId=original, transactionId=original + "9", bundleId=ap.BUNDLE, environment=self.env,
                         productId=ap.BUNDLE + ".pro.monthly", type="Auto-Renewable Subscription", inAppOwnershipType="PURCHASED",
                         isUpgraded=False, revocationDate=None, signedDate=now, purchaseDate=now - 60000,
                         expiresDate=int(self.until.get(original, time.time() + 900) * 1000)), **more)

    def record(self, original, **more):
        return signed(**self.fields(original, **more))

    def _open(self, jws):
        self.read += 1
        _, body, sig = jws.split(".")
        if sig != signature(body):
            raise VerificationException(VerificationStatus.VERIFICATION_FAILURE)
        return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))

    def verify_and_decode_transaction(self, jws):
        said = self._open(jws)
        if said.get("environment") != self.env:
            raise VerificationException(VerificationStatus.INVALID_ENVIRONMENT)
        return Record(**said)

    def notice(self, original):
        return signed(notificationType="REFUND", data={"environment": self.env, "signedTransactionInfo": self.record(original)})

    def verify_and_decode_notification(self, jws):
        said = self._open(jws)
        if said["data"].get("environment") != self.env:
            raise VerificationException(VerificationStatus.INVALID_ENVIRONMENT)
        return Record(data=Record(**said["data"]))

    def get_all_subscription_statuses(self, original):
        self.asked.append(original)
        if self.gate:
            self.gate.wait(20)
        if self.down:
            raise TimeoutError
        row = Record(originalTransactionId=original, status=self.state.get(original, Status.ACTIVE), signedTransactionInfo=self.record(original))
        return Record(environment=self.env, bundleId=ap.BUNDLE, appAppleId=ap.APPLE_ID if self.env == "Production" else None,
                      data=[Record(lastTransactions=[row])])


@pytest.fixture
def both(apple, monkeypatch):
    """The live server with SCOUT_APPLE_TESTERS=1. -> .live and .test, Apple's two stores."""
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "1")
    stores = {"Production": Store("Production"), "Sandbox": Store("Sandbox")}
    monkeypatch.setattr(ap, "_services", lambda env, *keys: (stores[env], stores[env]))
    return Record(live=stores["Production"], test=stores["Sandbox"])


def restart(monkeypatch):
    monkeypatch.setattr(ap, "_main", ap._live())
    monkeypatch.setattr(ap, "_tests", ap._small())


def buy(http, jws, **headers):
    client, url = http
    r = client.post(url + "/auth/apple/purchase", json={"transaction": jws}, headers=headers)
    assert (r.status_code == 200) == ("Set-Cookie" in r.headers)
    return r


def cookie_of(r):
    return r.headers["Set-Cookie"].split(";")[0].removeprefix("cs2s=")


def test_status_answers_for_the_store_the_app_asks_about(both, http, monkeypatch):
    client, url = http
    ask = lambda q="", host="cs2-scout.onrender.com": client.get(url + "/auth/apple/status" + q, headers={"Host": host}).json()      # noqa: E731
    live, test, no = {"ready": True, "environment": "Production"}, {"ready": True, "environment": "Sandbox"}, {"ready": False}
    other = ("?environment=", "?environment", "?environment=sandbox", "?environment=Production", "?environment=Xcode", "?environment=LocalTesting",
             "?environment=Sandbox%20", "?environment=Sandbox&environment=Production", "?environment=Production&environment=Sandbox",
             "?environment=Sandbox&environment=Sandbox")
    for host in ap.HOSTS:
        assert ask(host=host) == ask("?x=1", host) == live and ask("?environment=Sandbox", host) == test
    assert [ask(q) for q in other] == [no] * len(other)
    assert ask("?environment=Sandbox", "sandbox.propsgrader.com") == ask("?environment=Sandbox", "other.example") == no
    monkeypatch.setenv("SCOUT_APPLE_OFFER", "0")                  # nothing is sold: neither is ready
    assert ask() == ask("?environment=Sandbox") == no
    monkeypatch.delenv("SCOUT_APPLE_OFFER")
    for value in (None, "", "0", "true", "on", "sandbox"):         # only 1 is on
        monkeypatch.delenv("SCOUT_APPLE_TESTERS") if value is None else monkeypatch.setenv("SCOUT_APPLE_TESTERS", value)
        assert ask() == live and ask("?environment=Sandbox") == no and not ap.testers_on()
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "1")
    for name in ("SCOUT_APPLE_IAP", "SCOUT_APPLE_IAP_KEY"):        # the switch alone is nothing
        with monkeypatch.context() as m:
            m.setenv(name, "")
            assert ask() == ask("?environment=Sandbox") == no and buy(http, both.test.record("5")).status_code == 503


def test_app_review_buys_on_the_live_server(both, http):
    client, url = http
    r = buy(http, both.test.record("777"))
    assert r.status_code == 200 and r.json() == {"ok": True} and "HttpOnly; Secure; SameSite=Lax" in r.headers["Set-Cookie"]
    cookie = cookie_of(r)
    assert whop._content(cookie)["env"] == "Sandbox"
    me = client.get(url + "/auth/me", headers={"Cookie": "cs2s=" + cookie}).json()
    assert me["member"] and me["signed_in"] and me["billing"] == "apple"
    assert both.test.asked == ["777"] and not both.live.asked and not both.live.read           # the live store never heard of it
    assert not ap._main.known and list(ap._tests.known) == ["777"] and not ap._main.tries
    who = whop.session(cookie)
    assert who["ok"] and who["tester"] is True and who["name"] == "Apple member" and "777" not in str(who)
    real = whop.session(cookie_of(buy(http, both.live.record("888"))))
    assert real["ok"] and "tester" not in real and both.live.asked == ["888"] and both.test.asked == ["777"] and both.test.read == 2


def test_a_test_purchase_is_asked_about_at_the_test_store_only(both, monkeypatch):
    cookie, _ = ap.exchange(both.test.record("777"))
    both.test.until["777"] = time.time() + 3000
    later(monkeypatch, 1000)                                       # its month is over: a renewed one goes on, asked at once
    assert whop.cookie_refused(cookie)
    got = whop.session(cookie)
    assert got["ok"] and both.test.asked == ["777"] * 2 and not both.live.asked
    assert whop._content(got["renew"][0])["env"] == "Sandbox"
    both.test.state["777"] = Status.EXPIRED
    later(monkeypatch, 3000)
    assert whop.session(cookie)["ok"] is False and not both.live.asked and not ap._main.known


def test_the_same_number_in_both_stores_never_meets(both, http):
    client, url = http
    test, live = cookie_of(buy(http, both.test.record("555"))), cookie_of(buy(http, both.live.record("555")))
    assert whop.cookie_user(test) != whop.cookie_user(live) and whop.session(test)["user"] != whop.session(live)["user"]
    assert both.test.asked == both.live.asked == ["555"]           # the answer of one store is no answer for the other
    tell = lambda jws: client.post(url + "/auth/apple/notify", json={"signedPayload": jws})      # noqa: E731
    both.test.state["555"] = Status.REVOKED
    assert tell(both.test.notice("555")).json() == {"ok": True}
    assert whop.cookie_refused(test) and not whop.cookie_refused(live) and not ap._main.stale
    assert whop.session(test)["ok"] is False and whop.session(live)["ok"] is True and both.live.asked == ["555"]
    both.test.state.clear()
    both.live.state["555"] = Status.REVOKED                        # and the other way round
    test = cookie_of(buy(http, both.test.record("555")))
    assert tell(both.live.notice("555")).status_code == 200 and not ap._tests.stale
    assert whop.session(live)["ok"] is False and whop.session(test)["ok"] is True
    both.live.state.clear()
    assert 429 in [buy(http, both.test.record("555")).status_code for _ in range(2 * ap.TRIES + 1)]          # the limit of one is not the limit of the other
    assert buy(http, both.live.record("555")).status_code == 200
    asked = len(both.live.asked)                                   # a question under way at one store is not waited for at the other
    both.test.gate = threading.Event()
    with ThreadPoolExecutor(1) as pool:
        slow = pool.submit(ap._ask, ap._testers(ap._config()), "556")
        while "556" not in both.test.asked:
            threading.Event().wait(.01)
        began = time.monotonic()
        assert buy(http, both.live.record("556")).status_code == 200 and time.monotonic() - began < 5 and len(both.live.asked) == asked + 1
        both.test.gate.set()
        assert slow.result(10)[1] == "yes"


def test_what_a_record_says_about_itself_opens_nothing(both, http):
    """The word picks the verifier, the signature decides: words that were changed fit neither store."""
    client, url = http
    for home, away, claim in ((both.live, both.test, "Sandbox"), (both.test, both.live, "Production")):
        for jws in (altered(home.record("555"), environment=claim), altered(home.record("555"), environment=claim, data={"environment": home.env})):
            assert buy(http, jws).status_code == 403
        note = altered(home.notice("555"), data={"environment": claim, "signedTransactionInfo": home.record("555")})
        assert client.post(url + "/auth/apple/notify", json={"signedPayload": note}).status_code == 403
        mixed = signed(data={"environment": claim, "signedTransactionInfo": home.record("555")})        # a real notice around a record of the other store
        assert client.post(url + "/auth/apple/notify", json={"signedPayload": mixed}).status_code == 403
    for word in ("Xcode", "LocalTesting", "sandbox", "", None, 1, ["Sandbox"], {"Sandbox": 1}):          # everything else is the live store's to refuse
        assert buy(http, both.test.record("555", environment=word)).status_code == 403
    for body in ("e30", b64(b"[1]"), b64(b"\xff"), b64(b"[" * 9000), b64(b"not json"), "A"):
        assert buy(http, f"e30.{body}.x").status_code in (403, 503)
    assert client.post(url + "/auth/apple/purchase", json={"transaction": both.test.record("555"), "environment": "Sandbox"}).status_code == 400
    assert client.post(url + "/auth/apple/purchase?environment=Sandbox", json={"transaction": both.test.record("555")}).status_code == 400
    assert not both.live.asked and not both.test.asked and not ap._main.known and not ap._tests.known and not ap._main.stale and not ap._tests.stale


def test_our_own_check_of_the_store_stands_behind_the_library(both, monkeypatch):
    """A verifier that let the other store's record through would still open nothing."""
    for store, word in ((both.test, "Production"), (both.live, "Sandbox")):
        real = store.record("555")
        monkeypatch.setattr(store, "verify_and_decode_transaction", lambda jws, s=store, w=word: Record(**s.fields("555", environment=w)))
        with pytest.raises(ap.Denied):
            ap.exchange(real)
        assert ap.notified(store.notice("555")) is False
    assert not both.live.asked and not both.test.asked and not ap._main.stale and not ap._tests.stale


def test_switch_off_closes_every_test_session_at_once(both, http, monkeypatch):
    client, url = http
    tests = [cookie_of(buy(http, both.test.record(str(600 + i)))) for i in range(5)]
    paid = [cookie_of(buy(http, both.live.record(str(600 + i)))) for i in range(5)]
    seen = lambda jar: [client.get(url + "/auth/me", headers={"Cookie": "cs2s=" + c}).json()["member"] for c in jar]      # noqa: E731
    assert seen(tests) == seen(paid) == [True] * 5
    asked = len(both.test.asked)
    for off in ("0", ""):
        monkeypatch.setenv("SCOUT_APPLE_TESTERS", off)
        assert seen(tests) == [False] * 5 and seen(paid) == [True] * 5
        for c in tests:
            assert whop.session(c) is None and not whop.cookie_valid(c) and whop.cookie_user(c) is None and not whop.cookie_refused(c)
        assert buy(http, both.test.record("600")).status_code == 403                             # the live store's verifier says no
        assert client.post(url + "/auth/apple/notify", json={"signedPayload": both.test.notice("600")}).status_code == 403
        assert buy(http, both.live.record("600")).status_code == 200
        assert len(both.test.asked) == asked
        restart(monkeypatch)                                       # a new process with the switch off knows nothing of them either
        assert seen(tests) == [False] * 5 and seen(paid) == [True] * 5


def test_with_the_switch_off_no_record_is_even_looked_at(apple, monkeypatch):
    monkeypatch.setattr(ap, "_says_sandbox", lambda *a: pytest.fail("looked"))
    assert whop.session(ap.exchange("a.b.c")[0])["ok"]
    apple.verify_and_decode_notification = lambda jws: Record(data=None)
    assert ap.notified("a.b.c") is False and not ap._tests.known and not ap._tests.tries


def test_seats_of_the_test_store(both, http, monkeypatch):
    jar = [cookie_of(buy(http, both.test.record(str(1000 + i)))) for i in range(ap.SEATS)]
    assert buy(http, both.test.record("2000")).status_code == 429 and buy(http, both.live.record("2000")).status_code == 200
    ready = lambda q="": ap.readiness("propsgrader.com", q)["ready"]                             # noqa: E731
    assert not ready("environment=Sandbox") and ready()            # nobody is sent to Apple's sheet for a purchase that opens nothing
    assert buy(http, both.test.record("1003")).status_code == 200  # who has a seat can restore
    both.test.state["1003"] = Status.EXPIRED                       # one ended: its seat is free
    ap.notified(both.test.notice("1003"))
    assert whop.session(jar[3])["ok"] is False and ready("environment=Sandbox")
    later(monkeypatch, ap.DOWN_S + 1)
    late = cookie_of(buy(http, both.test.record("2000")))
    assert whop.session(late)["ok"] and buy(http, both.test.record("2001")).status_code == 429
    both.test.state["1003"] = Status.ACTIVE                        # it runs again, but everything is taken now
    later(monkeypatch, ap.NO_RECHECK_S + 5)
    assert whop.session(jar[3])["ok"] is False
    assert sum(whop.session(c)["ok"] for c in jar) == ap.SEATS - 1 and whop.session(late)["ok"]
    later(monkeypatch, 900 + ap.TEST_KEEP_S + 60)                  # everybody's time is over, nobody came back
    assert buy(http, both.test.record("2001")).status_code == 200


def test_seats_are_counted_again_after_a_restart_and_in_a_crowd(both, monkeypatch):
    config, now = ap._testers(ap._config()), time.time()
    jar = [ap._cookie(config, str(3000 + i), (now, "yes", now + 900), f"phone{i}") for i in range(70)]
    with ThreadPoolExecutor(max_workers=32) as pool:
        got = [s for s in pool.map(whop.session, jar * 3) if s]
        assert len({s["user"] for s in got}) == ap.SEATS and all(s["ok"] for s in got) and not both.test.asked
        restart(monkeypatch)

        def attempt(i):
            try:
                return ap.exchange(both.test.record(str(4000 + i)))[0]
            except ap.Busy:
                return None
        for _ in range(10):                                        # they try again until the seats are gone
            list(pool.map(attempt, range(60)))
        seats = [k for k, hit in ap._tests.known.items() if hit[1] == "yes"]
        assert len(seats) == ap.SEATS and sum(bool(attempt(i)) for i in range(60)) == ap.SEATS
    both.test.down = True                                          # Apple is silent and their time is long over: no seat, no way in
    old = ap._cookie(config, "9999", (now - 9000, "yes", now - ap.TEST_KEEP_S - 5), "phone")
    assert whop.session(old)["ok"] is False


def clock(monkeypatch):
    """A clock the test moves: at(120) = two minutes after now."""
    real, moved = time.time, [0]
    monkeypatch.setattr(time, "time", lambda: real() + moved[0])
    return lambda seconds: moved.__setitem__(0, seconds)


def closed(jws):
    with pytest.raises(ap.Denied):
        ap.exchange(jws)
    return True


@pytest.mark.parametrize("full", (False, True))
@pytest.mark.parametrize("said", (Status.ACTIVE, Status.EXPIRED))
@pytest.mark.parametrize("late", (5, 30, 120))
def test_a_test_plan_that_is_renewed_late_stays_open(both, http, monkeypatch, late, said, full):
    """Its five minutes are over and Apple still answers with the old period: the board stays, an app start is no 403 (the app would drop its
    sign-in), and nobody else gets the seat."""
    at, start = clock(monkeypatch), time.time()
    if full:
        for i in range(ap.SEATS - 1):
            ap.exchange(both.test.record(str(1000 + i)))
    both.test.until["777"] = start + 300
    proof = both.test.record("777")
    cookie = cookie_of(buy(http, proof))
    both.test.state["777"] = said
    for second in range(0, late, 5):
        at(301 + second)
        got = whop.session(cookie)
        assert got["ok"] is True and "due" not in got, second
        assert buy(http, proof).status_code == 200, second
        if full:
            assert buy(http, both.test.record("2000", expiresDate=int((time.time() + 900) * 1000))).status_code == 429, second
            assert not ap.readiness("propsgrader.com", "environment=Sandbox")["ready"]
    both.test.state["777"], both.test.until["777"] = Status.ACTIVE, start + 600
    at(301 + late)
    assert whop.session(cookie)["ok"] is True
    at(301 + late + 21)                                            # an answer is good for some seconds, then the new period is known
    got = whop.session(cookie)
    assert got["ok"] is True and ap._tests.known["777"][2] == pytest.approx(start + 600, abs=1)
    assert whop.session(got["renew"][0])["ok"] and buy(http, proof).status_code == 200


@pytest.mark.parametrize("said", (Status.ACTIVE, Status.EXPIRED))
def test_a_late_renewal_after_a_restart(both, http, monkeypatch, said):
    """A new process has no memory of the yes: Apple's signed record of the period that just ended says as much."""
    at = clock(monkeypatch)
    both.test.until["777"] = time.time() + 300
    proof = both.test.record("777")
    cookie = cookie_of(buy(http, proof))
    both.test.state["777"] = said
    at(360)
    for first in (lambda: whop.session(cookie)["ok"], lambda: buy(http, proof).status_code == 200):
        restart(monkeypatch)
        assert first() and whop.session(cookie)["ok"] is True and len(ap._tests.known) == 1


@pytest.mark.parametrize("said", (Status.ACTIVE, Status.EXPIRED))
def test_a_test_plan_that_is_not_renewed_ends_and_frees_its_seat(both, http, monkeypatch, said):
    at = clock(monkeypatch)
    for i in range(ap.SEATS - 1):
        ap.exchange(both.test.record(str(1000 + i)))
    both.test.until["777"] = time.time() + 300
    proof = both.test.record("777")
    cookie = cookie_of(buy(http, proof))
    both.test.state["777"] = said
    at(300 + ap.TEST_LATE_S - 5)
    assert whop.session(cookie)["ok"] is True and buy(http, both.test.record("2000")).status_code == 429
    at(300 + ap.TEST_LATE_S + 5)                                   # nobody has to come back for that
    assert ap.readiness("propsgrader.com", "environment=Sandbox")["ready"]
    at(300 + ap.TEST_LATE_S + 21)
    gone = whop.session(cookie)
    assert gone["ok"] is False and whop.session(gone["renew"][0])["ok"] is False and whop.cookie_refused(cookie)
    assert buy(http, proof).status_code == 403
    assert buy(http, both.test.record("2001")).status_code == 200


def test_a_refund_closes_a_test_plan_at_once_also_while_its_renewal_is_late(both, http, monkeypatch):
    at = clock(monkeypatch)
    both.test.until["777"] = time.time() + 300
    proof = both.test.record("777")
    cookie = cookie_of(buy(http, proof))
    both.test.state["777"] = Status.EXPIRED
    at(330)
    assert whop.session(cookie)["ok"] is True
    both.test.state["777"] = Status.REVOKED                        # Apple's notice: the very next request asks
    assert ap.notified(both.test.notice("777")) is True
    assert whop.session(cookie)["ok"] is False and buy(http, proof).status_code == 403
    at(400)                                                        # "ended", but the record in the answer is marked as refunded
    both.test.state["777"] = Status.EXPIRED
    fields = both.test.fields
    monkeypatch.setattr(both.test, "fields", lambda original, **more: fields(original, **{"revocationDate": 100, **more}))
    assert whop.session(cookie)["ok"] is False and buy(http, proof).status_code == 403
    monkeypatch.setattr(both.test, "fields", fields)
    both.test.state["777"] = Status.BILLING_RETRY                  # could not be charged is not late
    at(440)
    got = whop.session(cookie)
    assert got["ok"] is False and got["due"] is True


@pytest.mark.parametrize("said", (Status.ACTIVE, Status.EXPIRED))
def test_only_the_test_store_beside_the_live_one_waits_for_a_late_renewal(both, monkeypatch, said):
    at, start = clock(monkeypatch), time.time()
    both.live.until["777"] = both.test.until["777"] = start + 300
    both.live.state["777"] = both.test.state["777"] = said
    at(301)
    assert closed(both.live.record("777")) and whop.session(ap.exchange(both.test.record("777"))[0])["ok"]
    monkeypatch.setenv("SCOUT_APPLE_IAP", "sandbox")               # the separate test server is as it was
    monkeypatch.setenv("SCOUT_APPLE_SANDBOX_HOST", "sandbox.propsgrader.com")
    monkeypatch.setenv("PUBLIC_URL", "https://sandbox.propsgrader.com")
    assert ap._config()[0] == "Sandbox" and closed(both.test.record("777"))


def test_the_memory_of_the_test_store_is_small_and_never_forgets_an_open_one(both):
    config, lane = ap._testers(ap._config()), ap._tests
    keep = [ap.exchange(both.test.record(str(1000 + i)))[0] for i in range(5)]
    for i in range(ap.TEST_KEPT + 50):
        both.test.state[str(5000 + i)] = Status.EXPIRED
        assert ap._ask(config, str(5000 + i))[1] == "ended"
        ap.notified(both.test.notice(str(8000 + i)))
        with pytest.raises(ap.Denied):
            ap.exchange(both.test.record(str(6000 + i), expiresDate=0))
    assert len(lane.known) == ap.TEST_KEPT and {str(1000 + i) for i in range(5)} <= set(lane.known)
    assert max(len(lane.stale), len(lane.tries), len(lane.quiet)) <= ap.TEST_KEPT + 1
    assert all(whop.session(c)["ok"] for c in keep)


def test_a_test_purchase_never_opens_without_apples_own_answer(both, http):
    both.test.gate = threading.Event()
    with ThreadPoolExecutor(3) as pool:
        waiting = [pool.submit(ap.exchange, both.test.record(str(1000 + i))) for i in range(3)]
        while len(both.test.asked) < 3:
            threading.Event().wait(.01)
        assert buy(http, both.test.record("2000")).status_code == 429 and "2000" not in ap._tests.known and not ap._tests.queue
        both.test.gate.set()
        assert all(whop.session(f.result(20)[0])["ok"] for f in waiting)
    both.test.down = True
    assert buy(http, both.test.record("2001")).status_code == 503


def test_seven_hundred_members_while_the_test_store_is_flooded(both, http, monkeypatch):
    """Apple's test store hangs and hundreds of test purchases, notices and app starts come in: members, new buyers and Apple's notices of the
    live store notice nothing, and nothing of theirs is counted or remembered with the others."""
    client, url = http
    monkeypatch.setattr(server, "studio_rate_ok", lambda *a, **k: True)      # one address here stands for thousands
    config, tests, now = ap._config(), ap._testers(ap._config()), time.time()
    members = cookies(700, paid=900)
    due = [ap._cookie(tests, str(1000 + i), (now - 700, "yes", now - 60), f"t{i}") for i in range(25)]      # each of these has to ask first
    both.test.gate, stop, flooded = threading.Event(), threading.Event(), []

    def flood(i):
        n = 0
        while not stop.is_set():
            n += 1
            number = str(20000 + (i * 1000 + n) % 900)
            try:
                if i % 3 == 0:
                    requests.post(url + "/auth/apple/purchase", json={"transaction": both.test.record(number)}, headers={"Host": "propsgrader.com"}, timeout=30)
                elif i % 3 == 1:
                    ap.notified(both.test.notice(number))
                else:
                    whop.session(due[(i + n) % len(due)])
            except (ap.Busy, ap.Denied):
                pass
            flooded.append(i)

    with ThreadPoolExecutor(max_workers=24) as crowd, ThreadPoolExecutor(max_workers=64) as pool:
        for i in range(24):
            crowd.submit(flood, i)
        try:
            for _ in range(500):
                if len(both.test.asked) >= 4 and len(flooded) > 50:
                    break
                threading.Event().wait(.01)
            assert len(both.test.asked) >= 4
            began = time.monotonic()
            assert all(s["ok"] and "tester" not in s for s in pool.map(whop.session, members * 3))
            assert not both.live.asked
            codes = list(pool.map(lambda i: requests.post(url + "/auth/apple/purchase", json={"transaction": both.live.record(str(80000 + i))},
                                                          headers={"Host": "propsgrader.com"}, timeout=30).status_code, range(100)))
            assert codes == [200] * 100
            took = time.monotonic() - began
            for i in range(20):
                assert ap.notified(both.live.notice(str(70000 + i))) is True
            assert all(whop.session(members[i])["ok"] for i in range(20))
        finally:
            stop.set()
            both.test.gate.set()
    settled()
    assert took < 25, took
    assert set(both.live.asked) == {str(80000 + i) for i in range(100)} | {str(70000 + i) for i in range(20)}
    assert not any(k.startswith("20") or k.startswith("10") for k in [*ap._main.known, *ap._main.tries, *ap._main.stale, *ap._main.quiet])
    assert len(ap._tests.known) <= ap.TEST_KEPT and sum(h[1] == "yes" for h in ap._tests.known.values()) <= ap.SEATS
    assert ap._config() == config


def test_a_broken_test_store_leaves_the_live_one_alone(both, http, monkeypatch):
    client, url = http
    test, live = cookie_of(buy(http, both.test.record("1"))), cookie_of(buy(http, both.live.record("1")))
    built = []

    def services(env, *keys):
        built.append(env)
        if env == "Sandbox":
            raise RuntimeError
        return both.live, both.live
    monkeypatch.setattr(ap, "_services", services)
    assert whop.session(live)["ok"] and whop.session(test) is None and not ap.testers_on() and ap.enabled()
    assert client.get(url + "/auth/apple/status").json()["ready"] and not client.get(url + "/auth/apple/status?environment=Sandbox").json()["ready"]
    assert buy(http, both.test.record("1")).status_code == 503 and buy(http, both.live.record("2")).status_code == 200
    assert built.count("Sandbox") == 1                             # and it is not built again by every request


def test_the_separate_test_server_is_as_it_was(both, http, monkeypatch):
    """It knows the test store alone; the switch changes nothing there, and its memory is the full one."""
    monkeypatch.setenv("SCOUT_APPLE_IAP", "sandbox")
    monkeypatch.setenv("SCOUT_APPLE_SANDBOX_HOST", "sandbox.propsgrader.com")
    monkeypatch.setenv("PUBLIC_URL", "https://sandbox.propsgrader.com")
    ready = {"ready": True, "environment": "Sandbox"}
    for value in ("1", "0"):
        monkeypatch.setenv("SCOUT_APPLE_TESTERS", value)
        assert ap.readiness("sandbox.propsgrader.com") == ap.readiness("sandbox.propsgrader.com", "environment=Sandbox") == ready
        assert not ap.readiness("propsgrader.com", "environment=Sandbox")["ready"] and not ap.testers_on()
        jar = [cookie_of(buy(http, both.test.record(str(100 + i)), Host="sandbox.propsgrader.com")) for i in range(ap.SEATS + 5)]
        assert all(s["ok"] and "tester" not in s for s in map(whop.session, jar)) and not ap._tests.known
        assert buy(http, both.live.record("100"), Host="sandbox.propsgrader.com").status_code == 403
        assert buy(http, both.test.record("100")).status_code == 403                             # not at our own addresses


def test_a_tester_is_an_ordinary_member_and_nothing_more(both, http, monkeypatch, tmp_path):
    client, url = http
    import reviews
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    test, live = cookie_of(buy(http, both.test.record("555"))), cookie_of(buy(http, both.live.record("555")))
    users = [whop.cookie_user(c) for c in (test, live)]
    monkeypatch.setenv("SPORTS_UI_ALLOW", ",".join(server.sports_allow_id(u) for u in users))   # even if somebody put it on the owner's list

    def asks(cookie):
        h = server.Handler.__new__(server.Handler)
        h.headers, h._sess, h._renew = {"Cookie": "cs2s=" + cookie}, False, None
        return h
    assert asks(test).allowed() and asks(live).allowed()
    assert not asks(test)._sports_owner() and asks(live)._sports_owner()
    assert not asks(test).authed(None) and not asks(test).load_test()
    monkeypatch.setattr(reviews, "write_on", lambda: True)
    monkeypatch.setattr(reviews, "page_on", lambda: True)
    for cookie, may in ((test, False), (live, True)):
        mine = reviews.me(asks(cookie))
        assert mine["member"] is True and mine["can_write"] is may and mine["can_delete"] is False and "plans" not in mine
        r = client.post(url + "/api/reviews", json={}, headers={"Cookie": "cs2s=" + cookie, "Origin": "https://cs2-scout.onrender.com"})
        assert (r.status_code == 403 and r.json()["error"] == "reviews_closed") is not may, r.text[:200]
    import review_ask
    assert review_ask._user(asks(test)) is None and review_ask._user(asks(live)) == users[1]
    assert client.get(url + "/admin/switches.json", headers={"Cookie": "cs2s=" + test}).status_code in (403, 404)


def test_the_terms_name_test_purchases_only_while_the_switch_is_on(both, monkeypatch):
    import legal
    words = b"In a test version of our iPhone app (TestFlight) Apple charges nothing"
    assert words in legal.page("/terms") and b"TestFlight" not in legal.page("/privacy")
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "0")                 # the page that is kept is not the other one's
    assert words not in legal.page("/terms") and b"through Apple" in legal.page("/terms")
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "1")
    assert words in legal.page("/terms")
    monkeypatch.setenv("SCOUT_APPLE_IAP", "0")
    assert b"Apple charges" not in legal.page("/terms")


def test_nothing_secret_of_a_test_purchase_reaches_the_log(both, http, monkeypatch, capfd):
    jws = both.test.record("987654321")
    for state in ("ok", "denied", "down", "broken"):
        restart(monkeypatch)
        both.test.state["987654321"] = Status.REVOKED if state == "denied" else Status.ACTIVE
        both.test.down = state == "down"
        if state == "broken":
            monkeypatch.setattr(ap, "_active_until", lambda *a: 1 / 0)
        buy(http, jws)
    out = "".join(capfd.readouterr())
    assert jws.split(".")[1][:40] not in out and "987654321" not in out and "987654321" not in str(whop.LAST_ERRORS)


def chain():
    """A certificate chain with Apple's marks under a root of our own. -> (root, sign(fields) -> a record signed as Apple signs)."""
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.ec import ECDSA, SECP256R1, generate_private_key
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    from cryptography.hazmat.primitives.serialization import Encoding
    from cryptography.x509.oid import NameOID
    now, certs, above = datetime.datetime.now(datetime.timezone.utc), [], None
    for name, mark in (("root", None), ("middle", "1.2.840.113635.100.6.2.1"), ("leaf", "1.2.840.113635.100.6.11.1")):
        key, subject = generate_private_key(SECP256R1()), x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        by, by_key = above or (subject, key)
        cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(by).public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=2)).not_valid_after(now + datetime.timedelta(days=2))
                .add_extension(x509.BasicConstraints(ca=name != "leaf", path_length=None), critical=True)
                .add_extension(x509.KeyUsage(name == "leaf", False, False, False, False, name != "leaf", name != "leaf", False, False), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(by_key.public_key()), critical=False))
        if mark:
            cert = cert.add_extension(x509.UnrecognizedExtension(x509.ObjectIdentifier(mark), b"\x05\x00"), critical=False)
        certs.append(cert.sign(by_key, hashes.SHA256()).public_bytes(Encoding.DER))
        above = subject, key
    head = b64(json.dumps({"alg": "ES256", "x5c": [base64.b64encode(c).decode() for c in reversed(certs)]}).encode())

    def sign(fields):
        text = head + "." + b64(json.dumps(fields).encode())
        r, s = decode_dss_signature(above[1].sign(text.encode(), ECDSA(hashes.SHA256())))
        return text + "." + b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return certs[0], sign


def test_apples_own_library_keeps_the_stores_apart(both, monkeypatch):
    """Real signatures through the library's own verifiers, one for each store, with a root of ours in Apple's place."""
    from appstoreserverlibrary.models.Environment import Environment
    from appstoreserverlibrary.signed_data_verifier import SignedDataVerifier
    root, sign = chain()
    check = {env: SignedDataVerifier([root], False, Environment(env), ap.BUNDLE, ap.APPLE_ID) for env in ("Production", "Sandbox")}

    class Client:
        def __init__(self, store):
            self.store = store

        def get_all_subscription_statuses(self, original):
            got = self.store.get_all_subscription_statuses(original)
            got.data[0].lastTransactions[0].signedTransactionInfo = sign(words(self.store, original))
            return got
    words = lambda store, original, **more: {k: v for k, v in store.fields(original, **more).items() if v is not None}      # noqa: E731
    stores = {"Production": both.live, "Sandbox": both.test}
    monkeypatch.setattr(ap, "_services", lambda env, *keys: (Client(stores[env]), check[env]))
    test, live = sign(words(both.test, "555")), sign(words(both.live, "555"))
    assert check["Sandbox"].verify_and_decode_transaction(test).environment == "Sandbox"         # said here first: its reason is not lost
    for env, other in (("Sandbox", live), ("Production", test)):
        with pytest.raises(VerificationException) as no:
            check[env].verify_and_decode_transaction(other)
        assert no.value.status == VerificationStatus.INVALID_ENVIRONMENT
    a, b = ap.exchange(test)[0], ap.exchange(live)[0]
    assert whop.session(a)["ok"] and whop.session(a)["tester"] and whop.session(b)["ok"] and "tester" not in whop.session(b)
    assert both.test.asked == both.live.asked == ["555"]
    note = lambda store, **data: sign({"notificationType": "REFUND", "notificationUUID": "1", "version": "2.0", "signedDate": int(time.time() * 1000), "data": {      # noqa: E731
        "environment": store.env, "bundleId": ap.BUNDLE, "appAppleId": ap.APPLE_ID, "signedTransactionInfo": sign(words(store, "555")), **data}})
    assert ap.notified(note(both.test)) is True and list(ap._tests.stale) == ["555"] and not ap._main.stale
    ap._tests.stale.clear()
    assert ap.notified(note(both.live)) is True and list(ap._main.stale) == ["555"] and not ap._tests.stale
    ap._main.stale.clear()
    for forged in (altered(live, environment="Sandbox"), altered(test, environment="Production"), sign(words(both.test, "555", environment="Xcode")),
                   sign(words(both.test, "555", bundleId="other")), chain()[1](words(both.test, "555"))):
        with pytest.raises(ap.Denied):
            ap.exchange(forged)
    for forged in (altered(note(both.live), data={"environment": "Sandbox"}), note(both.test, signedTransactionInfo=live), note(both.live, signedTransactionInfo=test)):
        with pytest.raises(ap.Denied):
            ap.notified(forged)
    assert not ap._main.stale and not ap._tests.stale and both.test.asked == both.live.asked == ["555"]
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "0")
    with pytest.raises(ap.Denied):
        ap.exchange(test)
    assert whop.session(a) is None and whop.session(b)["ok"]


# ---------------------------------------------------------------- the owner's proof: Apple's signed TEST notification
TOKEN = "11111111-2222-3333-4444-555555555555_1700000000000"


@pytest.fixture
def proof(both, http, monkeypatch):
    """The live server with both stores of Apple able to send a test notification. -> .look(query, **headers), .tell(jws), .sent (every question)."""
    client, url = http
    monkeypatch.setattr(server, "ADMIN_TOKEN", "A" * 40)
    out = Record(sent=[], fail=None, tries=[], hook=None, live=both.live, test=both.test)

    def said(env, what, answer):
        out.sent.append((env, what))
        if out.hook:
            out.hook()
        if out.fail:
            raise out.fail
        return answer
    for store in (both.live, both.test):
        store.request_test_notification = lambda env=store.env: said(env, "ask", Record(testNotificationToken=TOKEN))
        store.get_test_notification_status = lambda token, env=store.env: said(env, token, Record(sendAttempts=out.tries, signedPayload="secret.pay.load"))
        read = store.verify_and_decode_notification

        def typed(jws, read=read):
            note = read(jws)
            note.notificationType = json.loads(base64.urlsafe_b64decode(jws.split(".")[1] + "==")).get("notificationType")
            note.data = Record(**{"signedTransactionInfo": None, "bundleId": None, **vars(note.data)})
            return note
        store.verify_and_decode_notification = typed

    def look(query="", **headers):
        r = client.get(url + "/admin/apple_check.json" + query, headers=headers or {"X-Admin-Token": "A" * 40})
        assert not any(w in r.text + str(r.headers) for w in (TOKEN, TOKEN[:36], "secret", "pay.load", "not-a-key", "Apple said"))
        return r
    out.look = look
    out.tell = lambda jws: client.post(url + "/auth/apple/notify", json={"signedPayload": jws})
    return out


def a_test_notice(env, **data):
    return signed(notificationType="TEST", data={"environment": env, "bundleId": ap.BUNDLE, **data})


def test_the_proof_from_the_question_to_the_delivery(proof):
    first = proof.look()
    assert first.status_code == 200 and "no-store" in first.headers["Cache-Control"] and not proof.sent
    assert first.json()["on"] and set(first.json()["stores"]) == {"Production", "Sandbox"} and "asked_now" not in first.json()
    for env, other in (("Sandbox", "Production"), ("Production", "Sandbox")):
        before = proof.look().json()["stores"][other]
        doc = proof.look("?ask=" + env).json()
        mine = doc["stores"][env]
        assert doc["asked_now"] and mine["request"] == {"accepted": True} and mine["asked"] and not mine["arrived"] and not mine["last_test_notice"]
        r = proof.tell(a_test_notice(env))
        assert r.status_code == 200 and r.json() == {"ok": True} and "Set-Cookie" not in r.headers
        got = proof.look().json()["stores"]
        assert got[env]["arrived"] and got[env]["last_test_notice"] and got[other] == before
        proof.tries = [Record(sendAttemptResult=Record(value="TIMED_OUT"), attemptDate=1700000000000), Record(sendAttemptResult=None, attemptDate=None)]
        told = proof.look("?status=" + env).json()
        assert told["asked_now"] and told["stores"][env]["delivery"]["answer"] == {"ok": True}
        assert told["stores"][env]["delivery"]["attempts"] == [{"result": "TIMED_OUT", "at": "2023-11-14T22:13:20Z"}, {"result": "unknown", "at": None}]
        assert proof.look("?status=" + env).json()["why"] == "too_soon"
    assert proof.sent == [("Sandbox", "ask"), ("Sandbox", TOKEN), ("Production", "ask"), ("Production", TOKEN)]
    assert not any((lane.stale, lane.known, lane.tries, lane.queue) != ({}, {}, {}, {}) for lane in (ap._main, ap._tests))


def test_the_proof_is_the_owners_alone(proof, monkeypatch):
    for headers in ({"X-Nothing": "1"}, {"X-Admin-Token": "B" * 40}, {"X-Load-Test": "A" * 40},
                    {"X-Load-Test": "A" * 40, "X-Admin-Token": "A" * 40}, {"X-Load-Test": "A" * 40, "X-Test-Member": "t1", "X-Admin-Token": "A" * 40}):
        for query in ("", "?ask=Production", "?status=Production"):
            r = proof.look(query, **headers)
            assert r.status_code in (403, 404) and "stores" not in r.text
    for query in ("?", "?ask=Production&", "?status=Production&"):    # the token in the address would end up in logs: the header alone counts
        r = proof.look(query + "token=" + "A" * 40, **{"X-Nothing": "1"})
        assert r.status_code == 404 and "stores" not in r.text
    for query in ("?ask=sandbox", "?ask=Xcode", "?status=x", "?ask=Sandbox&status=Sandbox"):
        assert proof.look(query).status_code == 400
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "0")                 # the test store only while testers are on
    doc = proof.look("?ask=Sandbox").json()
    assert doc["why"] == "store_off" and not doc["asked_now"] and set(doc["stores"]) == {"Production"}
    assert proof.look("?status=Production").json()["why"] == "nothing_to_ask_about"
    monkeypatch.setenv("SCOUT_APPLE_IAP", "0")
    monkeypatch.setattr(ap, "_services", lambda *a: pytest.fail("built while off"))
    assert proof.look().json() == {"on": False, "stores": {}} and proof.look("?ask=Production").json()["why"] == "store_off"
    assert not proof.sent


def test_one_test_notification_in_five_minutes_and_one_at_a_time(proof, monkeypatch):
    at = clock(monkeypatch)
    proof.fail = TimeoutError("no")                                # a question without an answer uses the time up too
    assert proof.look("?ask=Production").json()["stores"]["Production"]["request"] == {"accepted": False, "error": "no_clear_answer"}
    proof.fail = None
    doc = proof.look("?ask=Production").json()
    assert doc["why"] == "too_soon" and not doc["asked_now"] and 0 < doc["again_in_s"] <= ap.CHECK_S
    assert proof.look("?ask=Sandbox").json()["asked_now"]          # each store has its own five minutes
    at(ap.CHECK_S - 5)
    assert not proof.look("?ask=Production").json()["asked_now"]
    at(ap.CHECK_S + 1)
    gate, there = threading.Event(), threading.Event()
    proof.hook = lambda: (there.set(), gate.wait(20))
    with ThreadPoolExecutor(1) as pool:
        slow = pool.submit(ap.check, "Production")
        assert there.wait(10)
        try:                                                       # Apple takes its time: the owner reads, members buy, notices come in
            assert proof.look("?ask=Sandbox").json()["why"] == "busy" and proof.look().json()["stores"]["Production"]["request"] is None
            began = time.monotonic()
            assert ap.exchange(proof.live.record("888"))[0] and ap.notified(proof.live.notice("888")) is True
            assert proof.tell(a_test_notice("Production")).status_code == 200 and time.monotonic() - began < 5
        finally:
            gate.set()
        doc = slow.result(20)[1]["stores"]["Production"]
    assert doc["request"] == {"accepted": True} and doc["arrived"]                       # it came before Apple's answer to the question did
    at(2 * ap.CHECK_S + 5)
    proof.hook = None
    doc = proof.look("?ask=Production").json()["stores"]["Production"]
    assert not doc["arrived"] and doc["last_test_notice"]          # the old one is no answer to a new question


def test_apple_says_no(proof, capfd):
    from appstoreserverlibrary.api_client import APIException
    proof.fail = APIException(404, 4040007, "Apple said")
    doc = proof.look("?ask=Production").json()["stores"]["Production"]
    assert doc["request"] == {"accepted": False, "http_status": 404, "apple_error": 4040007} and not doc["arrived"]
    assert proof.look("?status=Production").json()["why"] == "nothing_to_ask_about"
    proof.fail = APIException(401)
    assert proof.look("?ask=Sandbox").json()["stores"]["Sandbox"]["request"] == {"accepted": False, "http_status": 401, "apple_error": None}
    ap._proof["Sandbox"]["token"] = TOKEN
    proof.fail = requests.ConnectionError("https://apple.example/test/" + TOKEN)
    assert proof.look("?status=Sandbox").json()["stores"]["Sandbox"]["delivery"]["answer"] == {"ok": False, "error": "no_clear_answer"}
    assert TOKEN[:36] not in "".join(capfd.readouterr())


def test_a_failed_question_about_the_delivery_shows_no_older_answer(proof, monkeypatch):
    at = clock(monkeypatch)
    proof.look("?ask=Sandbox")
    proof.tries = [Record(sendAttemptResult=Record(value="TIMED_OUT"), attemptDate=1700000000000)]
    assert len(proof.look("?status=Sandbox").json()["stores"]["Sandbox"]["delivery"]["attempts"]) == 1
    at(ap.CHECK_STATUS_S + 1)
    proof.fail = TimeoutError("no")
    doc = proof.look("?status=Sandbox").json()
    delivery = doc["stores"]["Sandbox"]["delivery"]
    assert doc["asked_now"] and delivery["answer"] == {"ok": False, "error": "no_clear_answer"} and delivery["attempts"] == []
    at(2 * ap.CHECK_STATUS_S + 2)
    proof.fail = None                                              # the question itself is not forgotten: it can be asked again
    assert len(proof.look("?status=Sandbox").json()["stores"]["Sandbox"]["delivery"]["attempts"]) == 1


def test_only_a_signed_test_notice_counts_as_arrived(proof, monkeypatch):
    real = a_test_notice("Sandbox")
    proof.look("?ask=Sandbox"), proof.look("?ask=Production")
    for forged in ("x.y.z", altered(real, data={"environment": "Production", "bundleId": ap.BUNDLE}), real[:-3] + "abc",
                   altered(proof.live.notice("5"), notificationType="TEST")):
        assert proof.tell(forged).status_code in (403, 503)
    for other in (proof.live.notice("5"), a_test_notice("Production", bundleId="other"),
                  signed(notificationType="REFUND", data={"environment": "Production", "bundleId": ap.BUNDLE})):
        assert proof.tell(other).status_code == 200                # signed, but not a test notification of our app
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "0")
    assert proof.tell(real).status_code == 403                     # testers off: the live store's verifier refuses it
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "1")
    assert not any(s["arrived"] or s["last_test_notice"] for s in proof.look().json()["stores"].values())
    assert proof.tell(real).status_code == 200 and [s["arrived"] for s in map(proof.look().json()["stores"].get, ("Sandbox", "Production"))] == [True, False]


def test_apples_own_library_reads_a_a_test_notice(both, monkeypatch):
    """Real signatures through the library's own verifiers: bundle, app number and store are checked for this type too."""
    from appstoreserverlibrary.models.Environment import Environment
    from appstoreserverlibrary.signed_data_verifier import SignedDataVerifier
    root, sign = chain()
    check = {env: SignedDataVerifier([root], False, Environment(env), ap.BUNDLE, ap.APPLE_ID) for env in ("Production", "Sandbox")}
    monkeypatch.setattr(ap, "_services", lambda env, *keys: (None, check[env]))

    def note(env, by=sign, kind="TEST", **data):
        data = {"environment": env, "bundleId": ap.BUNDLE, "appAppleId": ap.APPLE_ID, **data}
        return by({"notificationType": kind, "notificationUUID": "1", "version": "2.0", "signedDate": int(time.time() * 1000),
                   "data": {k: v for k, v in data.items() if v is not None}})
    for forged in (note("Production", bundleId="other"), note("Sandbox", bundleId="other"), note("Production", appAppleId=1), note("Production", appAppleId=None),
                   note("Xcode"), note("Production", chain()[1]), note("Sandbox", chain()[1]),
                   altered(note("Production"), data={"environment": "Sandbox", "bundleId": ap.BUNDLE}),
                   altered(note("Sandbox"), data={"environment": "Production", "bundleId": ap.BUNDLE, "appAppleId": ap.APPLE_ID}),
                   sign({"notificationType": "TEST", "notificationUUID": "1", "version": "2.0", "signedDate": int(time.time() * 1000)})):
        with pytest.raises(ap.Denied):
            ap.notified(forged)
    assert ap.notified(note("Production", kind="PRICE_INCREASE")) is False
    assert ap._proof == {"Production": {}, "Sandbox": {}}
    assert ap.notified(note("Sandbox")) is False and list(ap._proof["Sandbox"]) == ["came"] and not ap._proof["Production"]
    assert ap.notified(note("Production")) is False and list(ap._proof["Production"]) == ["came"]
    assert not ap._main.stale and not ap._tests.stale
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "0")
    with pytest.raises(ap.Denied):
        ap.notified(note("Sandbox"))


def test_the_library_asks_apple_the_way_check_expects(monkeypatch):
    """The real client with our time limits, and no network: what goes out, and Apple's yes, no and delivery words as check() reads them."""
    from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
    key = generate_private_key(SECP256R1()).private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
    for name, value in (("IAP", "1"), ("TESTERS", "1"), ("IAP_KEY", key), ("IAP_KEY_ID", "keyname"), ("IAP_ISSUER_ID", "issuername")):
        monkeypatch.setenv("SCOUT_APPLE_" + name, value)
    monkeypatch.setattr(whop, "enabled", lambda: True)
    monkeypatch.setattr(ap, "_proof", {"Production": {}, "Sandbox": {}})
    monkeypatch.setattr(ap, "_main", ap._live())
    monkeypatch.setattr(ap, "_tests", ap._small())
    ap._services.cache_clear()
    out, answers = [], [(200, {"testNotificationToken": TOKEN}), (200, {"signedPayload": "secret.pay.load", "sendAttempts": [
        {"attemptDate": 1700000000000, "sendAttemptResult": "SUCCESS"}, {"attemptDate": 1700000000000, "sendAttemptResult": "NEW_WORD"}]}),
        (404, {"errorCode": 4040007, "errorMessage": "Apple said"})]

    def request(method, url, **more):
        out.append((method, url, more["timeout"], more["allow_redirects"]))
        status, doc = answers.pop(0)
        r = requests.Response()
        r.status_code, r._content, r.headers["Content-Type"] = status, json.dumps(doc).encode(), "application/json"
        return r
    monkeypatch.setattr(requests, "request", request)
    try:
        docs = [ap.check("Sandbox")[1], ap.check(None, "Sandbox")[1], ap.check("Production")[1]]
    finally:
        ap._services.cache_clear()
    assert [(m, u.split("/inApps")[1], t, r) for m, u, t, r in out] == [
        ("POST", "/v1/notifications/test", (3, 6), False), ("GET", "/v1/notifications/test/" + TOKEN, (3, 6), False), ("POST", "/v1/notifications/test", (3, 6), False)]
    assert ["sandbox" in u for _, u, _, _ in out] == [True, True, False]
    assert docs[0]["stores"]["Sandbox"]["request"] == {"accepted": True}
    assert [a["result"] for a in docs[1]["stores"]["Sandbox"]["delivery"]["attempts"]] == ["SUCCESS", "unknown"]
    assert docs[2]["stores"]["Production"]["request"] == {"accepted": False, "http_status": 404, "apple_error": 4040007}
    assert not any(w in str(docs) for w in (TOKEN, "secret", "keyname", "issuername", "Apple said", "PRIVATE"))
