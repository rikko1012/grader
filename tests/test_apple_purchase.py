"""Subscriptions bought in the iPhone app (apple_purchase.py). No network, receipts or keys: the real Handler and Apple's library with a store
of our own behind them."""
import subprocess
import sys
import threading
import time
from collections import OrderedDict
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
    for name in ("_known", "_queue"):
        monkeypatch.setattr(ap, name, OrderedDict())
    for name in ("_stale", "_quiet", "_flights", "_tries"):
        monkeypatch.setattr(ap, name, {})
    monkeypatch.setattr(ap, "_workers", [0])
    monkeypatch.setattr(ap, "_broken", [0.0, None])
    monkeypatch.delenv("SCOUT_APPLE_OFFER", raising=False)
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


@pytest.fixture
def http(apple):
    with ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as httpd:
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
        with ap._guard:
            if not ap._queue and not ap._flights and not ap._workers[0]:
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
    ap._stale["12345"] = time.time()                        # Apple's notice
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
    assert apple.calls == 0 and not ap._queue


def test_seven_hundred_due_checks_run_behind_the_members_back(apple, monkeypatch):
    running, most, asked = [0], [0], []

    def until(config, original):
        with ap._guard:
            running[0] += 1
            most[0] = max(most[0], running[0])
            asked.append(original)
        threading.Event().wait(.004)
        with ap._guard:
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
    ap._stale["12345"] = time.time() + 1                    # a notice from Apple in between: asked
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
    ap._known.clear()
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
    ap._known.clear(); apple.down = True                    # a notice while Apple itself does not answer: what we knew stays
    ap._stale["12345"] = time.time()
    assert whop.session(cookie)["ok"] is True


def test_concurrent_requests_share_one_question(apple, monkeypatch):
    cookie, _ = ap.exchange("a.b.c")
    later(monkeypatch, 700)                                 # the paid day has passed: now Apple is asked inside the request
    apple.latest.expiresDate = int((time.time() + 900) * 1000)
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(s["ok"] for s in pool.map(whop.session, [cookie] * 30))
    assert apple.calls == 2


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
    ap._known.update({str(90000 + i): (time.time(), "yes", time.time() + 900) for i in range(60)})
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
        ap._known.clear()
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
    """A server of its own, without the switch, a key or Apple's library: it starts, imports nothing of Apple's and sells nothing."""
    code = """
import os, sys
os.environ.update(WHOP_CLIENT_ID='t', WHOP_API_KEY='t', SESSION_SECRET='t', SCOUT_APPLE_IAP='1', SCOUT_APPLE_IAP_KEY='k', SCOUT_APPLE_IAP_KEY_ID='k', SCOUT_APPLE_IAP_ISSUER_ID='k')
off = sys.argv[1]
if off == 'switch': del os.environ['SCOUT_APPLE_IAP']
if off == 'key': os.environ['SCOUT_APPLE_IAP_KEY'] = ''
if off == 'library': sys.modules['appstoreserverlibrary'] = None
import apple_purchase as ap, iphone_welcome, tour_v2, whop_auth
assert not ap.enabled() and not ap.offered() and not tour_v2.apple_on() and not iphone_welcome.purchases_ready()
assert ap.readiness('propsgrader.com') == {'ready': False}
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
        ap._known.clear()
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
    assert ap.enabled()
    with pytest.raises(ap.Denied):
        ap.exchange("abc.def.ghi")
    ap._services.cache_clear()
