"""apple_purchase.py - subscriptions bought in the iPhone app with Apple (StoreKit 2).

The app posts Apple's signed transaction (POST /auth/apple/purchase). We check the signature, ask Apple for the state of that very
subscription, and hand out our normal sign-in cookie ("cs2s", value "apple.<signed>"). Nothing is stored here: the cookie carries the
subscription's number, the time of Apple's last answer and the day it is paid until, so a restart asks Apple nothing.

Switched OFF until SCOUT_APPLE_IAP=1 and the three keys exist (names only, the values live in Render):
  SCOUT_APPLE_IAP_KEY        text of the In-App Purchase key (.p8)
  SCOUT_APPLE_IAP_KEY_ID     its key ID
  SCOUT_APPLE_IAP_ISSUER_ID  the issuer ID shown above the key
SCOUT_APPLE_OFFER=0 keeps everyone who subscribed but stops offering it on our pages (default on). A test instance uses
SCOUT_APPLE_IAP=sandbox with its own SCOUT_APPLE_SANDBOX_HOST, PUBLIC_URL and SESSION_SECRET; receipts of Apple's test store never
unlock the live product. Apple's library is imported on first use only, so without it (or without keys) the server is as before.

How often Apple is asked: once per subscription and RECHECK_S, in the background, WORKERS at a time, however many members are on. While
Apple gives no clear answer a member keeps what Apple last said, at most KEEP_S past the day it is paid until. Apple's own notifications
(POST /auth/apple/notify) make the next request ask at once, so a refund or an ended plan closes access within seconds.
No receipt, key or subscription number is ever written to a log.
"""
from collections import OrderedDict
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

import whop_auth

BUNDLE = "com.propsgrader.ios"
APPLE_ID = 6849933534
PRODUCTS = frozenset((BUNDLE + ".pro.monthly", BUNDLE + ".pro.yearly"))
HOSTS = frozenset(("propsgrader.com", "www.propsgrader.com", "cs2-scout.onrender.com"))
PREFIX = "apple."
SESSION_S = 180 * 86400     # the cookie's life, started again with every answer from Apple; Apple alone decides about access
RECHECK_S = 3600            # a yes is good for this long, then it is asked again behind the member's back
NO_RECHECK_S = 30           # a no, for people who are renewing right now
KEEP_S = 6 * 3600           # Apple does not answer: how long past the paid day the last yes still counts
DOWN_S = 20                 # after no clear answer the same subscription is not asked again for this long
WORKERS = 4                 # background questions to Apple at once
TRIES = 20                  # purchase, restore and app start of one subscription a minute
MAX_BODY = 32768
MAX_NOTICE = 262144
KEPT = 20000                # answers held (about 200 bytes each)
# Public Apple Root CA G3 from https://www.apple.com/certificateauthority/
ROOT_SHA = "63343abfb89a6a03ebb57e9b3f5fa7be7c4f5c756f3017b3a8c488c3653e9179"
_guard = threading.Lock()
_reading = threading.BoundedSemaphore(8)     # signatures being checked at once
_buying = threading.BoundedSemaphore(6)      # purchases, restores and app starts that wait for Apple at once
_asking = threading.BoundedSemaphore(8)      # questions inside a request at once
_told = threading.BoundedSemaphore(4)        # notifications at once
_known = OrderedDict()                       # subscription -> (time of Apple's answer, "yes" / "ended" / "due", paid until)
_stale = {}                                  # subscription -> when Apple said that something changed: ask before the next answer
_quiet = {}                                  # subscription -> no new question before this time
_flights = {}                                # subscription -> Event of the question under way
_tries = {}                                  # subscription -> [minute, how often it was sent in that minute]
_queue = OrderedDict()                       # subscriptions waiting for a background question
_workers = [0]
_broken = [0.0, None]                        # a key or library that does not work is not tried again by every request


class Denied(Exception):
    """Invalid proof, or Apple says the subscription is not running. args[0]: "ended" or "due" (Apple could not charge)."""


class Busy(Exception):
    """Too many purchases at this moment."""


# ---------------------------------------------------------------- setup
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
    """Everything is there to sell and to check: the switch, the three keys, Apple's library."""
    config = _config()
    if not config:
        return False
    if _broken[1] == config and time.time() < _broken[0]:
        return False
    try:
        return bool(_services(*config))
    except Exception:
        _broken[:] = [time.time() + 60, config]
        return False


def offered():
    """Our pages may offer it (SCOUT_APPLE_OFFER=0: no new subscriptions, everybody who has one keeps it)."""
    return os.getenv("SCOUT_APPLE_OFFER", "1") != "0" and enabled()


def _hosts():
    return {os.getenv("SCOUT_APPLE_SANDBOX_HOST", "").strip().lower()} if _environment() == "Sandbox" else HOSTS


def readiness(host):
    """GET /auth/apple/status: the app asks this right before Apple's payment sheet opens."""
    if (host or "").lower() not in _hosts() or not offered():
        return {"ready": False}
    return {"ready": True, "environment": _environment()}


# ---------------------------------------------------------------- Apple's answers
def _decoded(verify, jws):
    """A signature that is wrong is a refusal; a certificate check that could not be made is no answer."""
    from appstoreserverlibrary.signed_data_verifier import VerificationException, VerificationStatus
    try:
        return verify(jws)
    except VerificationException as exc:
        if exc.status == VerificationStatus.RETRYABLE_VERIFICATION_FAILURE:
            raise
        raise Denied("ended") from None


def _transaction(verifier, jws, env):
    tx = _decoded(verifier.verify_and_decode_transaction, jws)
    now = time.time() * 1000
    if (tx.bundleId != BUNDLE or tx.environment != env or tx.productId not in PRODUCTS
            or tx.type != "Auto-Renewable Subscription" or tx.inAppOwnershipType != "PURCHASED"
            or tx.revocationDate is not None or tx.isUpgraded or not tx.expiresDate
            or not tx.purchaseDate or tx.purchaseDate > now + 60000
            or not tx.signedDate or tx.signedDate > now + 60000
            or not re.fullmatch(r"[0-9]{1,32}", tx.originalTransactionId or "")
            or not re.fullmatch(r"[0-9]{1,32}", tx.transactionId or "")):
        raise Denied("ended")
    return tx


def _active_until(config, original):
    """Apple's word of this moment. The phone's own record only proves whose subscription it is: it may be a renewal or a plan change old."""
    from appstoreserverlibrary.models.Status import Status
    client, verifier = _services(*config)
    env = config[0]
    status = client.get_all_subscription_statuses(original)
    if (status.environment != env or status.bundleId != BUNDLE or
            (status.appAppleId != APPLE_ID and not (env == "Sandbox" and status.appAppleId is None))):
        raise Denied("ended")
    rows = [r for g in status.data or [] for r in g.lastTransactions or []
            if r.originalTransactionId == original]
    if len(rows) != 1:
        raise Denied("ended")
    row = rows[0]
    if row.status == Status.BILLING_RETRY:
        raise Denied("due")
    if row.status not in (Status.ACTIVE, Status.BILLING_GRACE_PERIOD):
        raise Denied("ended")
    tx = _transaction(verifier, row.signedTransactionInfo, env)
    if tx.originalTransactionId != original:
        raise Denied("ended")
    until = tx.expiresDate
    if row.status == Status.BILLING_GRACE_PERIOD:
        renewal = _decoded(verifier.verify_and_decode_renewal_info, row.signedRenewalInfo)
        if (renewal.originalTransactionId != original or renewal.productId != tx.productId
                or renewal.environment != env or not renewal.gracePeriodExpiresDate):
            raise Denied("due")
        until = renewal.gracePeriodExpiresDate
    if until <= time.time() * 1000:
        raise Denied("ended")
    return until / 1000


def _ask(config, original, fresh=False):
    """One question to Apple per subscription at a time; whoever comes meanwhile waits for the same answer (fresh: asks after it).
    -> (time, "yes" / "ended" / "due", paid until). Raises when Apple gave no clear answer."""
    while True:
        with _guard:
            flight, hit = _flights.get(original), _known.get(original)
            if not fresh and flight is None and hit and time.time() - hit[0] < 20 and _stale.get(original, 0) < hit[0]:
                return hit                       # answered while this one was on its way here
            if flight is None:
                flight = _flights[original] = threading.Event()
                break
        flight.wait(20)
        if not fresh:
            with _guard:
                hit = _known.get(original)
            if hit and time.time() - hit[0] < 20:
                return hit
            raise Busy
    try:
        began = time.time()
        try:
            hit = (began, "yes", _active_until(config, original))
        except Denied as no:
            hit = (began, no.args[0] if no.args else "ended", 0)
        with _guard:
            _known[original] = hit
            _known.move_to_end(original)
            _quiet.pop(original, None)
            if _stale.get(original, 0) <= began:
                _stale.pop(original, None)
            while len(_known) > KEPT:
                _known.popitem(last=False)
        return hit
    except Exception:
        with _guard:
            if len(_quiet) > KEPT:
                _quiet.clear()
            _quiet[original] = time.time() + DOWN_S
        raise
    finally:
        with _guard:
            _flights.pop(original, None)
        flight.set()


def _later(config, original):
    """Ask in the background: the member who came by does not wait for Apple."""
    with _guard:
        if original in _queue or original in _flights or time.time() < _quiet.get(original, 0) or len(_queue) > KEPT:
            return
        _queue[original] = config
        start = _workers[0] < WORKERS
        _workers[0] += start
    if start:
        threading.Thread(target=_work, name="apple-recheck", daemon=True).start()


def _work():
    while True:
        with _guard:
            if not _queue:
                _workers[0] -= 1
                return
            original, config = _queue.popitem(last=False)
        try:
            _ask(config, original)
        except Exception:
            pass                                 # no clear answer: the last one stays, _quiet spaces the next question


# ---------------------------------------------------------------- the cookie
def _cookie(config, original, hit, sid, since=None):
    now = int(time.time())
    # A separate shape prevents the signed suffix from becoming a Whop session.
    # chk is cut, never rounded up: the answer kept here must stay at least as new as the cookie made from it. paid 0 = Apple said no.
    return PREFIX + whop_auth._sign({"apple": original, "i": sid, "env": config[0], "until": now + SESSION_S, "chk": int(hit[0] * 1000) / 1000, "paid": int(hit[2]), **(since or {})})


def _read(value):
    """-> (config, what the cookie says) for one of ours that is signed, of this store and not run out. Asks nobody."""
    if not isinstance(value, str) or not value.startswith(PREFIX):
        return None
    config = _config()
    s = whop_auth._unsign(value[len(PREFIX):]) if config else None
    if not s or s.get("env") != config[0] or s.get("until", 0) <= time.time() or not s.get("apple") or whop_auth.session_ended(value) or not enabled() \
            or whop_auth.account_gone(_user(s), s):
        return None
    return config, s


def _newest(s):
    """The latest answer from Apple this process or the cookie knows of."""
    mine = (s.get("chk", 0), "yes", s.get("paid", 0))
    with _guard:
        hit = _known.get(s["apple"])
    return hit if hit and hit[0] >= mine[0] else mine


def user_of(value):
    """Who a cookie of ours names, or None. Asks nobody."""
    got = _read(value)
    return _user(got[1]) if got else None


def refused(value):
    """True when Apple's last word on this cookie was no, or it has to be asked first: the caller then asks session()."""
    got = _read(value)
    hit = _newest(got[1]) if got else None
    return bool(hit) and (hit[1] != "yes" or hit[2] <= time.time() or _changed(got[1]["apple"], hit))


def _changed(original, hit):
    with _guard:
        told = _stale.get(original)
    return told is not None and told >= hit[0]         # the same instant counts: a clock can tick coarsely


def _user(s):
    return "apple_" + hashlib.sha256((BUNDLE + "|" + s["env"] + "|" + s["apple"]).encode()).hexdigest()[:32]


def session(value):
    """The member behind a cookie: {'user', 'name', 'ok', 'billing_provider'}; ok False: Apple says it ended, or ('due') it could not
    charge. 'renew' as in whop_auth.session: the cookie with Apple's newer answer in it."""
    got = _read(value)
    if not got:
        return None
    config, s = got
    now, original, hit = time.time(), s["apple"], _newest(s)
    if hit[1] == "yes" and hit[2] > now and not _changed(original, hit):
        if now - hit[0] >= RECHECK_S:
            _later(config, original)
    elif hit[1] == "yes" or _changed(original, hit) or now - hit[0] >= NO_RECHECK_S:
        # The paid day has passed (Apple normally has renewed it by now), it was told to ask again, or a no is old: now it is worth waiting for.
        with _guard:
            wait = time.time() < _quiet.get(original, 0)
        if not wait and _asking.acquire(blocking=False):
            try:
                hit = _ask(config, original)
            except Exception:
                pass                             # no clear answer: decided below by the paid day
            finally:
                _asking.release()
    ok = hit[1] == "yes" and hit[2] + KEEP_S > now
    out = {"user": _user(s), "name": "Apple member", "ok": ok, "billing_provider": "apple"}
    if hit[1] == "due":
        out["due"] = True
    if hit[0] > s.get("chk", 0) + 1:
        out["renew"] = (_cookie(config, original, hit, s.get("i"), {"at": s["at"]} if "at" in s else None), SESSION_S)
    return out


def state_now(value):
    """Apple's own word of this very moment on a cookie of ours: "yes", "ended" or "due"; None without a clear answer (Apple is silent, or too
    many are asking). For the one place where "not known" must never count as "ended": an account deletion on an old sign-in."""
    got = _read(value)
    if not got or not _buying.acquire(timeout=3):          # not _asking: page reads can fill that one
        return None
    try:
        return _ask(got[0], got[1]["apple"], fresh=True)[1]
    except Exception:
        return None
    finally:
        _buying.release()


# ---------------------------------------------------------------- the two addresses that take something
def exchange(jws):
    """The phone's signed record -> (cookie value, seconds). The app sends it at every start too, so a yes of the last RECHECK_S is good here as
    in session(); after a no, a notice from Apple or a longer time Apple is asked."""
    config = _config()
    if not config or not enabled():
        raise RuntimeError("Disabled")
    if not _reading.acquire(timeout=3):          # mostly milliseconds (now and then the library asks whether Apple's certificate still counts): a crowd passes
        raise Busy
    try:
        _, verifier = _services(*config)
        tx = _transaction(verifier, jws, config[0])
    finally:
        _reading.release()
    original, now, sid = tx.originalTransactionId, time.time(), secrets.token_hex(8)
    with _guard:
        if len(_tries) > KEPT:
            _tries.clear()
        row = _tries.setdefault(original, [0, 0])
        if row[0] != now // 60:
            row[:] = [now // 60, 0]
        row[1] += 1
        often, hit = row[1] > TRIES, _known.get(original)
    if often:
        raise Busy
    if not (hit and hit[1] == "yes" and hit[2] > now and now - hit[0] < RECHECK_S) or _changed(original, hit):
        if not _buying.acquire(blocking=False):
            with _guard:
                heard = hit is not None or original in _stale
            if heard and (hit is None or hit[1] != "yes" or hit[2] <= now or _changed(original, hit)) or not heard and tx.expiresDate <= now * 1000:
                raise Busy
            # A crowd after a restart. Apple's own signature says this one is paid until then, and nobody has said otherwise: the phone gets
            # its cookie now and Apple is asked behind it. "chk" 0 = every request keeps asking until there is an answer, and a no closes it.
            _later(config, original)
            return _cookie(config, original, hit or (0, "yes", tx.expiresDate / 1000), sid, whop_auth.signed_in_now()), SESSION_S
        try:
            hit = _ask(config, original, fresh=True)
        finally:
            _buying.release()
    if hit[1] != "yes":
        raise Denied(hit[1])
    return _cookie(config, original, hit, sid, whop_auth.signed_in_now()), SESSION_S


def notified(payload):
    """Apple tells us that something changed (renewed, refunded, ended, could not be charged). We believe only that it is about this
    subscription: the next request of that member asks Apple itself. -> True when it was one of ours."""
    config = _config()
    if not config or not enabled():
        raise RuntimeError("Disabled")
    _, verifier = _services(*config)
    note = _decoded(verifier.verify_and_decode_notification, payload)
    signed = getattr(note.data, "signedTransactionInfo", None) if note.data else None
    if not signed:
        return False                             # a test message or a summary
    tx = _decoded(verifier.verify_and_decode_transaction, signed)
    original = tx.originalTransactionId
    if not re.fullmatch(r"[0-9]{1,32}", original or ""):
        return False
    with _guard:
        if len(_stale) > KEPT:
            _stale.clear()                       # every answer is asked again within RECHECK_S anyway
        _stale[original] = time.time()
        _quiet.pop(original, None)
    return True


def handle_post(handler, n, notice=False):
    def refuse(code):
        handler.close_connection = True
        return handler.send(code, {"error": {400: "invalid_request", 403: "not_entitled",
                            429: "busy", 503: "unavailable"}.get(code, "unavailable")}, headers={"Connection": "close"})

    h = handler.headers
    if not 0 < n <= (MAX_NOTICE if notice else MAX_BODY) or h.get("Transfer-Encoding") or len(h.get_all("Content-Length", [])) != 1:
        return refuse(400)
    if not enabled():                            # off: nothing is read, nothing is imported
        return refuse(503)
    raw = handler.rfile.read(n)
    host = (h.get("Host") or "").lower()
    if (host not in _hosts() or h.get("Origin", "https://" + host) != "https://" + host
            or h.get("Sec-Fetch-Site", "none") not in ("none", "same-origin")):
        return refuse(403)
    if len(raw) != n or h.get_content_type() != "application/json" or urlsplit(handler.path).query:
        return refuse(400)
    field = "signedPayload" if notice else "transaction"
    try:
        data = json.loads(raw)
        jws = data[field] if isinstance(data, dict) and set(data) == {field} else None
        if not isinstance(jws, str) or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", jws):
            return refuse(400)
    except (ValueError, RecursionError):
        return refuse(400)
    try:
        if notice:
            if not _told.acquire(blocking=False):
                return refuse(429)               # Apple sends it again later
            try:
                notified(jws)
            finally:
                _told.release()
            return handler.send(200, {"ok": True}, headers={"Cache-Control": "private, no-store"})
        value, ttl = exchange(jws)
    except Denied:
        return refuse(403)
    except Busy:
        return refuse(429)
    except Exception:                            # never the reason: it could quote what was sent
        return refuse(503)
    return handler.send(200, {"ok": True}, headers={
        "Set-Cookie": whop_auth.set_cookie(value, ttl),
        "Cache-Control": "private, no-store"})
