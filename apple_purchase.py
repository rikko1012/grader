"""StoreKit 2 entitlement exchange. No Apple credentials or receipts in logs or storage.

Production requires SCOUT_APPLE_IAP=1 plus the In-App Purchase key, ID and
issuer. A dedicated test instance must use SCOUT_APPLE_IAP=sandbox and its
own PUBLIC_URL and SESSION_SECRET. Test receipts never unlock production.
"""
from collections import OrderedDict
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit

import whop_auth

BUNDLE = "com.propsgrader.ios"
APPLE_ID = 6849933534
PRODUCTS = frozenset((BUNDLE + ".pro.monthly", BUNDLE + ".pro.yearly"))
HOSTS = frozenset(("propsgrader.com", "www.propsgrader.com", "cs2-scout.onrender.com"))
PREFIX = "apple."
RECHECK = 180
MAX_BODY = 32768
# Public Apple Root CA G3 from https://www.apple.com/certificateauthority/
ROOT_SHA = "63343abfb89a6a03ebb57e9b3f5fa7be7c4f5c756f3017b3a8c488c3653e9179"
_guard = threading.Lock()
_slots = threading.BoundedSemaphore(6)
_recent = OrderedDict()
_locks = tuple(threading.Lock() for _ in range(256))
_read_slots = threading.BoundedSemaphore(8)


class Denied(Exception):
    """Invalid proof or inactive subscription."""


class Busy(Exception):
    """Local verification is at capacity."""


def _environment():
    mode = os.getenv("SCOUT_APPLE_IAP")
    if mode == "1":
        return "Production"
    if mode == "sandbox":
        host = os.getenv("SCOUT_APPLE_SANDBOX_HOST", "").strip().lower()
        if (host and host not in HOSTS and (host.endswith(".test") or host == "sandbox.propsgrader.com") and
                os.getenv("PUBLIC_URL") == "https://" + host and os.getenv("SESSION_SECRET")):
            return "Sandbox"
    return None


@lru_cache(maxsize=1)
def _services(env, key_id, issuer, key_fingerprint):
    from appstoreserverlibrary.api_client import AppStoreServerAPIClient
    from appstoreserverlibrary.models.Environment import Environment
    from appstoreserverlibrary.signed_data_verifier import SignedDataVerifier
    from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1
    import requests

    class Client(AppStoreServerAPIClient):
        def _execute_request(self, method, url, params, headers, json, data):
            return requests.request(method, url, params=params, headers=headers, json=json, data=data,
                                    allow_redirects=False, timeout=(3, 6))

    root = Path(__file__).with_name("AppleRootCA-G3.cer").read_bytes()
    if hashlib.sha256(root).hexdigest() != ROOT_SHA:
        raise RuntimeError("Apple root unavailable")
    private = os.environ["SCOUT_APPLE_IAP_KEY"].replace("\\n", "\n").encode()
    client = Client(private, key_id, issuer, BUNDLE, Environment(env))
    if not isinstance(getattr(client._signing_key, "curve", None), SECP256R1):
        raise RuntimeError("Invalid Apple signing key")
    return client, SignedDataVerifier([root], True, Environment(env), BUNDLE, APPLE_ID)


def _config():
    env = _environment()
    if not env or not whop_auth.enabled():
        return None
    key, kid, issuer = [os.getenv("SCOUT_APPLE_IAP_" + suffix, "").strip()
                        for suffix in ("KEY", "KEY_ID", "ISSUER_ID")]
    if not key or not kid or not issuer:
        return None
    return env, kid, issuer, hashlib.sha256(key.encode()).digest()


def enabled():
    try:
        config = _config()
        return bool(config and _services(*config))
    except Exception:
        return False


def readiness(host):
    allowed = {os.getenv("SCOUT_APPLE_SANDBOX_HOST", "")} if _environment() == "Sandbox" else HOSTS
    if (host or "").lower() not in allowed or not enabled():
        return {"ready": False}
    return {"ready": True, "environment": _environment()}


def _transaction(verifier, jws, env):
    from appstoreserverlibrary.signed_data_verifier import VerificationException, VerificationStatus
    try:
        tx = verifier.verify_and_decode_transaction(jws)
    except VerificationException as exc:
        if exc.status == VerificationStatus.RETRYABLE_VERIFICATION_FAILURE:
            raise
        raise Denied from None
    now = time.time() * 1000
    if (tx.bundleId != BUNDLE or tx.environment != env or tx.productId not in PRODUCTS
            or tx.type != "Auto-Renewable Subscription" or tx.inAppOwnershipType != "PURCHASED"
            or tx.revocationDate is not None or tx.isUpgraded or not tx.expiresDate
            or not tx.purchaseDate or tx.purchaseDate > now + 60000
            or not tx.signedDate or tx.signedDate > now + 60000
            or not re.fullmatch(r"[0-9]{1,32}", tx.originalTransactionId or "")
            or not re.fullmatch(r"[0-9]{1,32}", tx.transactionId or "")):
        raise Denied
    return tx


def _active_until(config, original, proof=None):
    """Never accept a locally signed historical purchase as proof of current status."""
    from appstoreserverlibrary.models.Status import Status
    client, verifier = _services(*config)
    env = config[0]
    status = client.get_all_subscription_statuses(original)
    if (status.environment != env or status.bundleId != BUNDLE or
            (status.appAppleId != APPLE_ID and not (env == "Sandbox" and status.appAppleId is None))):
        raise Denied
    rows = [r for g in status.data or [] for r in g.lastTransactions or []
            if r.originalTransactionId == original]
    if len(rows) != 1 or rows[0].status not in (Status.ACTIVE, Status.BILLING_GRACE_PERIOD):
        raise Denied
    row = rows[0]
    tx = _transaction(verifier, row.signedTransactionInfo, env)
    if tx.originalTransactionId != original:
        raise Denied
    if proof and (proof.transactionId != tx.transactionId or proof.productId != tx.productId
                  or proof.expiresDate != tx.expiresDate):
        raise Denied
    until = tx.expiresDate
    if row.status == Status.BILLING_GRACE_PERIOD:
        renewal = verifier.verify_and_decode_renewal_info(row.signedRenewalInfo)
        if (renewal.originalTransactionId != original or renewal.productId != tx.productId
                or renewal.environment != env or not renewal.gracePeriodExpiresDate):
            raise Denied
        until = renewal.gracePeriodExpiresDate
    if until <= time.time() * 1000:
        raise Denied
    return until / 1000


def _check(config, original, proof=None):
    """Coalesce concurrent board reads. A new purchase/restore must always contact Apple."""
    key = (config, original)
    lock = _locks[hash(key) % len(_locks)]
    if not lock.acquire(timeout=10):
        raise Busy
    try:
        with _guard:
            if not proof and key in _recent:
                deadline, allowed = _recent[key]
                if deadline > time.time():
                    if not allowed:
                        raise Denied
                    return
            _recent.pop(key, None)
        if not _read_slots.acquire(blocking=False):
            raise Busy
        allowed = False
        deadline = time.time() + 10
        try:
            expiry = _active_until(config, original, proof)
            allowed = True
            deadline = min(expiry, time.time() + RECHECK)
        finally:
            _read_slots.release()
            # Throttle repeated failed reads. A purchase/restore always bypasses this.
            with _guard:
                _recent[key] = (deadline, allowed)
                if len(_recent) > 10000:
                    _recent.popitem(last=False)
    finally:
        lock.release()


def exchange(jws):
    config = _config()
    if not config:
        raise RuntimeError("Disabled")
    if not _slots.acquire(blocking=False):
        raise Busy
    try:
        _, verifier = _services(*config)
        proof = _transaction(verifier, jws, config[0])
        original = proof.originalTransactionId
        _check(config, original, proof)
        ttl = whop_auth.SESSION_DAYS * 86400
        # A separate shape prevents the signed suffix from becoming a Whop session.
        payload = {"apple": original, "env": config[0], "until": int(time.time()) + ttl}
        return PREFIX + whop_auth._sign(payload), ttl
    finally:
        _slots.release()


def session(value):
    try:
        config = _config()
        if not config or not value.startswith(PREFIX):
            return None
        s = whop_auth._unsign(value[len(PREFIX):])
        if not s or s.get("env") != config[0] or s.get("until", 0) <= time.time() or not s.get("apple"):
            return None
        _check(config, s["apple"])
        uid = hashlib.sha256((BUNDLE + "|" + config[0] + "|" + s["apple"]).encode()).hexdigest()[:32]
        return {"user": "apple_" + uid, "name": "Apple member", "ok": True, "billing_provider": "apple"}
    except Exception:
        # No stale-positive fallback, including on a network error.
        return None


def handle_post(handler, n):
    def refuse(code):
        handler.close_connection = True
        return handler.send(code, {"error": {400: "invalid_request", 403: "not_entitled",
                            429: "busy", 503: "unavailable"}.get(code, "unavailable")}, headers={"Connection": "close"})

    h = handler.headers
    if not 0 < n <= MAX_BODY or h.get("Transfer-Encoding") or len(h.get_all("Content-Length", [])) != 1:
        return refuse(400)
    raw = handler.rfile.read(n)
    host = (h.get("Host") or "").lower()
    hosts = {os.getenv("SCOUT_APPLE_SANDBOX_HOST", "")} if _environment() == "Sandbox" else HOSTS
    if (host not in hosts or h.get("Origin", "https://" + host) != "https://" + host
            or h.get("Sec-Fetch-Site", "none") not in ("none", "same-origin")):
        return refuse(403)
    if len(raw) != n or h.get_content_type() != "application/json" or urlsplit(handler.path).query:
        return refuse(400)
    if not enabled():
        return refuse(503)
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {"transaction"}:
            return refuse(400)
        jws = data["transaction"]
        if not isinstance(jws, str) or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", jws):
            return refuse(400)
    except (ValueError, RecursionError):
        return refuse(400)
    try:
        value, ttl = exchange(jws)
    except Denied:
        return refuse(403)
    except Busy:
        return refuse(429)
    except Exception:
        return refuse(503)
    return handler.send(200, {"ok": True}, headers={
        "Set-Cookie": f"{whop_auth.COOKIE}={value}; Max-Age={ttl}; Path=/; HttpOnly; Secure; SameSite=Lax",
        "Cache-Control": "private, no-store"})
