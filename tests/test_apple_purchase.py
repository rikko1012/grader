"""No network, production receipts or keys. Drive the real Handler and the Apple SDK's failure path."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from types import SimpleNamespace as Record

import pytest
import requests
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
    monkeypatch.setattr(server, "_APPLE_PURCHASE_HITS", {})
    monkeypatch.setattr(ap, "_recent", {})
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
    assert "a.b.c" not in cookie and "Max-Age=604800" in cookie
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
    ("latest","revocationDate",100), ("latest","transactionId","56789"),
    ("latest","originalTransactionId","56789"), ("latest","isUpgraded",True),
    ("latest","productId",ap.BUNDLE+".pro.yearly"), ("result","appAppleId",1),
    ("result","environment","Sandbox"), ("result","bundleId","other"),
    ("row","status",Status.EXPIRED), ("row","status",Status.REVOKED),
    ("row","status",Status.BILLING_RETRY), ("row","originalTransactionId","22222"),
])
def test_reject_stale_or_unrelated_server_result(apple, target, field, wrong):
    setattr(getattr(apple,target), field, wrong)
    with pytest.raises(ap.Denied):
        ap.exchange("a.b.c")


def test_expired_grace_and_renewal(apple, monkeypatch):
    now = time.time()
    apple.tx.expiresDate = apple.latest.expiresDate = int((now - 5)*1000)
    with pytest.raises(ap.Denied):
        ap.exchange("a.b.c")
    apple.row.status = Status.BILLING_GRACE_PERIOD
    cookie, _ = ap.exchange("a.b.c")
    assert whop.session(cookie)["ok"]
    apple.row.status = Status.ACTIVE
    apple.latest.transactionId = "12347"
    apple.latest.productId = ap.BUNDLE+".pro.yearly"
    apple.latest.expiresDate = int((now+500)*1000)
    monkeypatch.setattr(time, "time", lambda:now+220)
    assert whop.session(cookie)["ok"] and apple.calls == 3


def test_new_proof_rechecks_immediately_and_session_cannot_cross_flows(apple, monkeypatch):
    cookie, _ = ap.exchange("a.b.c")
    assert whop.cookie_valid(cookie) and whop.cookie_user(cookie).startswith("apple_")
    assert whop.session(cookie)["billing_provider"] == "apple"
    for bad in (cookie.removeprefix("apple."), cookie+"bad", "apple."+whop._sign({"u":"user_x","exp":time.time()+50})):
        assert not whop.session(bad) and not whop.cookie_valid(bad) and not whop.cookie_user(bad)
    apple.row.status = Status.REVOKED
    with pytest.raises(ap.Denied):
        ap.exchange("a.b.c")
    assert not whop.session(cookie)
    assert apple.calls == 2
    monkeypatch.setenv("SCOUT_APPLE_IAP","sandbox")
    assert not ap.enabled()
    monkeypatch.setenv("SCOUT_APPLE_SANDBOX_HOST","sandbox.propsgrader.com")
    monkeypatch.setenv("PUBLIC_URL","https://sandbox.propsgrader.com")
    assert ap.readiness("sandbox.propsgrader.com") == {"ready":True, "environment":"Sandbox"}
    assert not ap.readiness("cs2-scout.onrender.com")["ready"]
    with pytest.raises(ap.Denied):
        ap.exchange("a.b.c")
    monkeypatch.setenv("SCOUT_APPLE_SANDBOX_HOST","local.test")
    monkeypatch.setenv("PUBLIC_URL","https://local.test")
    assert ap.enabled() and not ap.readiness("propsgrader.com")["ready"] and not whop.session(cookie)


@pytest.mark.parametrize("unavailable", [True, False])
def test_session_refresh_fails_closed_at_deadline(apple, monkeypatch, unavailable):
    now = time.time()
    apple.latest.expiresDate = apple.tx.expiresDate = int((now+10)*1000)
    cookie, _ = ap.exchange("a.b.c")
    apple.down = unavailable
    monkeypatch.setattr(time, "time", lambda:now+11)
    assert not whop.session(cookie)
    assert apple.calls == 2


def test_concurrent_rechecks_share_one_lookup(apple, monkeypatch):
    now = time.time()
    cookie, _ = ap.exchange("a.b.c")
    monkeypatch.setattr(time,"time",lambda:now+190)
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(s["ok"] for s in pool.map(whop.session, [cookie]*30))
    assert apple.calls == 2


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
