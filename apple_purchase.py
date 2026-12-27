"""apple_purchase.py - subscriptions bought in the iPhone app with Apple (StoreKit 2).

The app posts Apple's signed transaction (POST /auth/apple/purchase). We check the signature, ask Apple for the state of that very
subscription, and hand out our normal sign-in cookie ("cs2s", value "apple.<signed>"). Nothing is stored here: the cookie carries the
subscription's number, the time of Apple's last answer and the day it is paid until, so a restart asks Apple nothing.

Switched OFF until SCOUT_APPLE_IAP=1 and the three keys exist (names only, the values live in Render):
  SCOUT_APPLE_IAP_KEY        text of the In-App Purchase key (.p8)
  SCOUT_APPLE_IAP_KEY_ID     its key ID
  SCOUT_APPLE_IAP_ISSUER_ID  the issuer ID shown above the key
SCOUT_APPLE_OFFER=0 keeps everyone who subscribed but stops offering it on our pages (default on). Apple's library is imported on first use
only, so without it (or without keys) the server is as before.

Apple's test store (Sandbox). App Review and every TestFlight install buy there, always, with the same app that is sold later, and nobody
pays for such a purchase. Apple therefore tells developers to let the live server take both. Here that is one switch, the owner's alone:
  SCOUT_APPLE_TESTERS=1      beside SCOUT_APPLE_IAP=1 only: purchases of the test store open the live product as well
Default off: then the test store never opens the live product. Who can make such a purchase: App Review, a Sandbox Apple Account of our own
developer team, and whoever has our app from TestFlight or from Xcode, signed by our team. A public TestFlight link is open to everybody who
has it, so while the switch is on such a link is a free pass for up to SEATS people. (A purchase in Xcode's own local test file is not signed
by Apple and never counts.) What keeps the two apart:
- Apple's signature decides. The record names its store; that picks which of the two verifiers reads it, and the verifier of one store refuses
  every record of the other. A subscription of the test store is asked about at the test store only, a real one at the live store only.
- Each store has a memory and limits of its own (_Lane), so numbers never meet and test purchases cannot hold up a member's.
- At most SEATS test subscriptions are open at once; the next one is told "busy" until one has ended.
- A test period lasts minutes and its renewal can come late. So for TEST_LATE_S after the paid time a subscription of the test store that
  Apple calls ended, or still shows with the old period, stays open with its seat, and Apple is asked again at the next requests. Every
  test plan that is not renewed therefore ends that much later. Refunded, revoked and "could not charge" close at once, as for a member.
- Their sessions are ordinary member sessions marked "tester": never the owner, and no public review as a "paying member".
- Switch off: every cookie of the test store is worth nothing from that moment; members who paid notice nothing. (A pass for the sports
  service that was already handed out runs out by itself, sports/authtoken.py: ten minutes, as after any membership that ends.)
Apple sends the notifications of the test store to an address of its own in App Store Connect ("Sandbox Server URL"): the same
/auth/apple/notify. Without it a test subscription is asked about when its paid time is over, or after RECHECK_S.
A separate test server is still possible: SCOUT_APPLE_IAP=sandbox with its own SCOUT_APPLE_SANDBOX_HOST, PUBLIC_URL and SESSION_SECRET. It
knows the test store alone, and SCOUT_APPLE_TESTERS does nothing there.

How often Apple is asked: once per subscription and RECHECK_S, in the background, WORKERS at a time, however many members are on. While
Apple gives no clear answer a member keeps what Apple last said, at most KEEP_S past the day it is paid until. Apple's own notifications
(POST /auth/apple/notify) make the next request ask at once, so a refund or an ended plan closes access within seconds.
No receipt, key or subscription number is ever written to a log.

A job of ours that has something for a member who is not here (notify.py, only with SCOUT_NOTIFY_APPLE=1) asks standing() with the Ticket it kept
from that member's own sign-in. It shares the answers, the notices and the background questions above, and adds rules of its own: at most one
question of the job per subscription and RECHECK_S, also when Apple stays silent, but for a notice; nobody waits; no sign-in, no cookie, no seat.

Proof without a purchase: Apple can be asked to send one signed TEST notification to our own address. If it arrives and passes the check above,
key, bundle, root certificate and address are right. Only the owner's GET /admin/apple_check.json does that (check()), never by itself.
What it does not say:
- Until the app's first release in the App Store only ask=Sandbox proves anything (it needs SCOUT_APPLE_TESTERS=1, which also opens the product
  to test purchases). Developers report that until then the live store answers 401 to every call, whatever the key. So a 401 for Production
  beside an accepted Sandbox is no reason to replace the key.
- Apple sends TEST in the version 2 format whatever is chosen in App Store Connect. Real notices come in it only if "Version 2" is chosen
  there, for the Production and for the Sandbox address: look at it by eye. Notices in the old format are refused here (400).
"""
import base64
from collections import OrderedDict
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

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
# The test store beside the live one (SCOUT_APPLE_TESTERS): a few people at most, so all of it is small.
SEATS = 25                  # test subscriptions open at once
TEST_KEPT = 200             # answers held
TEST_KEEP_S = 1800          # KEEP_S of the test store: a month there lasts minutes or a day, and a seat is free again this long after the paid time
TEST_LATE_S = 300           # Apple does answer, but with the period that is just over: how long past it a test plan waits for its renewal
CHECK_S = 300               # one test notification per store in this time
CHECK_STATUS_S = 10         # and one question about its delivery


class _Lane:
    """What we remember about the subscriptions of one store, and how much may go on for them at once."""

    def __init__(self, reading, buying, asking, told, workers, kept, keep, wait, seats=0, late=0):
        self.guard = threading.Lock()
        self.reading = threading.BoundedSemaphore(reading)     # signatures being checked at once
        self.buying = threading.BoundedSemaphore(buying)       # purchases, restores and app starts that wait for Apple at once
        self.asking = threading.BoundedSemaphore(asking)       # questions inside a request at once
        self.told = threading.BoundedSemaphore(told)           # notifications at once
        self.known = OrderedDict()           # subscription -> (time of Apple's answer, "yes" / "ended" / "due", paid until)
        self.stale = {}                      # subscription -> when Apple said that something changed: ask before the next answer
        self.quiet = {}                      # subscription -> no new question before this time
        self.flights = {}                    # subscription -> Event of the question under way
        self.tries = {}                      # subscription -> [minute, how often it was sent in that minute]
        self.queue = OrderedDict()           # subscriptions waiting for a background question -> (config, the job asked it)
        self.asked = {}                      # subscription -> (when the job last asked, is that question still open): standing()
        self.apart = {}                      # with seats: subscription -> Apple's answer to the job, which takes no seat
        self.workers, self.most = 0, workers # background threads now / at most
        self.broken = (0.0, None)            # a key or library that does not work is not tried again by every request
        self.kept, self.keep, self.wait, self.seats, self.late = kept, keep, wait, seats, late

    # The next three are called with the guard held.
    def open(self, hit, now):
        keep = self.late if self.late and hit[0] > hit[2] else self.keep     # Apple answered after the paid time: a late renewal, not silence
        return hit[1] == "yes" and hit[2] + keep > now

    def seat(self, original):
        """May this subscription be open? Always, except in the test store beside the live one once SEATS others are."""
        if not self.seats:
            return True
        now = time.time()
        taken = [k for k, hit in self.known.items() if self.open(hit, now)]
        return original in taken or len(taken) < self.seats

    def remember(self, original, hit):
        self.known[original] = hit
        self.known.move_to_end(original)
        while len(self.known) > self.kept:
            now = time.time()                # with seats, an open subscription is never the one that is forgotten
            first = next((k for k, old in self.known.items() if not self.open(old, now)), None) if self.seats else None
            self.known.pop(first) if first else self.known.popitem(last=False)


def _live():
    return _Lane(reading=8, buying=6, asking=8, told=4, workers=WORKERS, kept=KEPT, keep=KEEP_S, wait=3)


def _small():
    return _Lane(reading=2, buying=3, asking=2, told=2, workers=1, kept=TEST_KEPT, keep=TEST_KEEP_S, wait=1, seats=SEATS, late=TEST_LATE_S)


_main = _live()             # the store this server is for: the live one, or the test store on a separate test server
_tests = _small()           # the test store beside the live one
_proof = {"Production": {}, "Sandbox": {}}       # store -> what we know of its test notification (memory only)
_checking = threading.Lock()                     # one question of check() at a time; purchases and notices never take it


class Denied(Exception):
    """Invalid proof, or Apple says the subscription is not running. args[0]: "ended" or "due" (Apple could not charge)."""


class SessionChanged(Exception):
    """The open Apple session does not own this background renewal."""


class Busy(Exception):
    """Too many purchases at this moment, or no seat left for a test subscription."""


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


@lru_cache(maxsize=2)        # the live store and the test store beside it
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


def _testers(config):
    """The same keys for the test store beside the live one, or None: only with SCOUT_APPLE_TESTERS=1, and only on the live server."""
    if config and config[0] == "Production" and os.getenv("SCOUT_APPLE_TESTERS") == "1":
        return ("Sandbox", *config[1:])
    return None


def _lane(config):
    return _tests if config[0] == "Sandbox" and os.getenv("SCOUT_APPLE_IAP") != "sandbox" else _main


def _works(config):
    lane = _lane(config)
    until, what = lane.broken
    if what == config and time.time() < until:
        return False
    try:
        return bool(_services(*config))
    except Exception:
        lane.broken = (time.time() + 60, config)
        return False


def enabled():
    """Everything is there to sell and to check: the switch, the three keys, Apple's library."""
    config = _config()
    return bool(config) and _works(config)


def testers_on():
    """Purchases of Apple's test store open this live server too."""
    config = _testers(_config())
    return bool(config) and _works(config)


def offered():
    """Our pages may offer it (SCOUT_APPLE_OFFER=0: no new subscriptions, everybody who has one keeps it)."""
    return os.getenv("SCOUT_APPLE_OFFER", "1") != "0" and enabled()


def _hosts():
    return {os.getenv("SCOUT_APPLE_SANDBOX_HOST", "").strip().lower()} if _environment() == "Sandbox" else HOSTS


def readiness(host, query=""):
    """GET /auth/apple/status: the app asks this right before Apple's payment sheet opens. Without a question the answer is about this
    server's own store. ?environment=Sandbox asks for the test store: ready only where a test purchase opens something, so not while every
    seat is taken. Every other value of "environment" is not ready."""
    asked = parse_qs(query or "", keep_blank_values=True).get("environment")
    if (host or "").lower() not in _hosts() or not offered():
        return {"ready": False}
    env = _environment()
    if asked is not None and (asked != ["Sandbox"] or env != "Sandbox" and not (testers_on() and _seat_free())):
        return {"ready": False}
    return {"ready": True, "environment": asked[0] if asked else env}


def _seat_free():
    with _tests.guard:
        return _tests.seat(None)


def _pick(jws, notice=False):
    """-> the config of the store this record names. The name is read before the signature is checked, so it only picks the verifier: that
    one accepts nothing but records Apple signed for its own store, and a record it refuses is not tried anywhere else."""
    config = _config()
    if not config or not _works(config):
        raise RuntimeError("Disabled")
    tests = _testers(config)
    if not tests or not _says_sandbox(jws, notice):
        return config
    if not _works(tests):
        raise RuntimeError("Disabled")
    return tests


def _says_sandbox(jws, notice):
    try:
        body = jws.split(".")[1]
        said = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, IndexError, RecursionError):
        return False
    if not isinstance(said, dict):
        return False
    places = (said.get("data"), said.get("summary")) if notice else (said,)
    return any(isinstance(p, dict) and p.get("environment") == "Sandbox" for p in places)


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
    """Apple's word of this moment. The phone's own record only proves whose subscription it is: it may be a renewal or a plan change old.
    In the test store beside the live one the time can be up to TEST_LATE_S ago. That rests on Apple's signed record of the period that just
    ended, not on our memory: an app start brings no cookie, and after a restart we remember nothing."""
    from appstoreserverlibrary.models.Status import Status
    client, verifier = _services(*config)
    env, late = config[0], _lane(config).late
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
    if row.status not in (Status.ACTIVE, Status.BILLING_GRACE_PERIOD) and not (late and row.status == Status.EXPIRED):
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
        until, late = renewal.gracePeriodExpiresDate, 0
    over = time.time() * 1000 - until
    if over >= late * 1000 or row.status == Status.EXPIRED and over < -60000:      # called ended long before its time: no late renewal
        raise Denied("ended")
    return until / 1000


def _recent(lane, original, hit):
    """A shared answer is good for twenty seconds at most, never across a paid-period boundary."""
    now = time.time()
    if not hit or now - hit[0] >= 20 or lane.stale.get(original, 0) >= hit[0]:
        return False
    if hit[1] != "yes" or hit[2] > now:
        return True
    # The test store alone can explicitly confirm a late renewal after the paid time.
    return bool(lane.late and hit[0] >= hit[2] and now < hit[2] + lane.late)


def _ask(config, original, fresh=False, apart=False):
    """One question to Apple per subscription at a time; whoever comes meanwhile waits for the same answer (fresh: asks after it).
    apart: for the job, in the test store: the answer takes no seat, and a notice stays for the member's own next request.
    -> (time, "yes" / "ended" / "due", paid until). Raises when Apple gave no clear answer."""
    lane = _lane(config)
    while True:
        with lane.guard:
            flight, hit = lane.flights.get(original), lane.known.get(original)
            if not fresh and flight is None and _recent(lane, original, hit):
                return hit                       # answered while this one was on its way here
            if flight is None:
                flight = lane.flights[original] = threading.Event()
                previous_notice = lane.stale.get(original)
                break
        flight.wait(20)
        if not fresh:
            with lane.guard:
                hit = lane.known.get(original)
                if _recent(lane, original, hit):
                    return hit
            raise Busy
    try:
        # All callers share the retry and the original slot. An answer superseded
        # mid-request is never a confirmed status, even for the outage fallback.
        for _ in range(2):
            began = time.time()
            try:
                hit = (began, "yes", _active_until(config, original))
            except Denied as no:
                hit = (began, no.args[0] if no.args else "ended", 0)
            with lane.guard:
                current_notice = lane.stale.get(original)
                if current_notice != previous_notice:
                    previous_notice = current_notice
                    continue
                if apart:
                    if len(lane.apart) > lane.kept:
                        lane.apart.clear()       # the job's own table has them
                    lane.apart[original] = hit
                    lane.quiet.pop(original, None)
                    return hit
                if hit[1] == "yes" and not lane.seat(original):
                    raise Busy
                lane.remember(original, hit)
                lane.quiet.pop(original, None)
                lane.stale.pop(original, None)
                return hit
        raise Busy
    except Exception:
        with lane.guard:
            if len(lane.quiet) > lane.kept:
                lane.quiet.clear()
            lane.quiet[original] = time.time() + DOWN_S
        raise
    finally:
        with lane.guard:
            lane.flights.pop(original, None)
        flight.set()


def _later(config, original, job=False):
    """Ask in the background: the member who came by does not wait for Apple. job: standing() asks, nobody came by."""
    lane = _lane(config)
    with lane.guard:
        if original in lane.queue or original in lane.flights or time.time() < lane.quiet.get(original, 0) or len(lane.queue) > lane.kept:
            return
        lane.queue[original] = config, job
        if job:
            if len(lane.asked) > lane.kept:
                lane.asked.clear()
            lane.asked[original] = time.time(), True
        start = lane.workers < lane.most
        lane.workers += start
    if start:
        threading.Thread(target=_work, args=(lane,), name="apple-recheck", daemon=True).start()


def _work(lane):
    while True:
        with lane.guard:
            if not lane.queue:
                lane.workers -= 1
                return
            original, (config, job) = lane.queue.popitem(last=False)
        try:
            _ask(config, original, apart=job and bool(lane.seats))
        except Exception:
            pass                                 # no clear answer: the last one stays, "quiet" spaces the next question
        if job:
            with lane.guard:
                if original in lane.asked:
                    lane.asked[original] = lane.asked[original][0], False


# ---------------------------------------------------------------- the cookie
def _cookie(config, original, hit, sid, since=None):
    now = int(time.time())
    # A separate shape prevents the signed suffix from becoming a Whop session.
    # chk is cut, never rounded up: the answer kept here must stay at least as new as the cookie made from it. paid 0 = Apple said no.
    reason = {"due": True} if hit[1] == "due" else {}
    return PREFIX + whop_auth._sign({"apple": original, "i": sid, "env": config[0], "until": now + SESSION_S, "chk": int(hit[0] * 1000) / 1000, "paid": int(hit[2]), **reason, **(since or {})})


def _read(value):
    """-> (config, what the cookie says) for one of ours that is signed, of a store that is on and not run out. Asks nobody."""
    if not isinstance(value, str) or not value.startswith(PREFIX):
        return None
    config = _config()
    s = whop_auth._unsign(value[len(PREFIX):]) if config else None
    if not s:
        return None
    if s.get("env") != config[0]:                # a test purchase on the live server: only while the switch is on
        config = _testers(config)
        if not config or s.get("env") != config[0]:
            return None
    if s.get("until", 0) <= time.time() or not s.get("apple") or whop_auth.session_ended(value) or not _works(config) \
            or whop_auth.account_gone(_user(s), s) or not _seated(config, s):      # a deleted account takes no seat
        return None
    return config, s


def _seated(config, s):
    """A cookie of the test store beside the live one needs a seat as its purchase did: after a restart nobody else counts them."""
    lane = _lane(config)
    if not lane.seats:
        return True
    original, mine = s["apple"], _said(s)
    with lane.guard:
        hit = lane.known.get(original)
        if hit and hit[0] >= mine[0] or not lane.open(mine, time.time()):
            return True                          # counted already, or not open: session() asks Apple, and its yes needs a seat there
        if not lane.seat(original):
            return False
        lane.remember(original, mine)
    return True


def _said(s):
    paid = s.get("paid", 0)
    return s.get("chk", 0), "yes" if paid else "due" if s.get("due") else "ended", paid


def _newest(config, s):
    """The latest answer from Apple this process or the cookie knows of."""
    mine, lane = _said(s), _lane(config)
    with lane.guard:
        hit = lane.known.get(s["apple"])
    return hit if hit and hit[0] >= mine[0] else mine


def user_of(value):
    """Who a cookie of ours names, or None. Asks nobody."""
    got = _read(value)
    return _user(got[1]) if got else None


def refused(value):
    """True when Apple's last word on this cookie was no, or it has to be asked first: the caller then asks session()."""
    got = _read(value)
    hit = _newest(*got) if got else None
    return bool(hit) and (hit[1] != "yes" or hit[2] <= time.time() or _changed(got[0], got[1]["apple"], hit))


def _changed(config, original, hit):
    lane = _lane(config)
    with lane.guard:
        told = lane.stale.get(original)
    return told is not None and told >= hit[0]         # the same instant counts: a clock can tick coarsely


def _latest_status(lane, original, hit):
    """A newer answer or notice can arrive while the caller rechecks the session."""
    with lane.guard:
        latest = lane.known.get(original)
        if latest and latest[0] >= hit[0]:
            hit = latest
        changed = lane.stale.get(original)
        return hit, changed is not None and changed >= hit[0]


def _user(s):
    return "apple_" + hashlib.sha256((BUNDLE + "|" + s["env"] + "|" + s["apple"]).encode()).hexdigest()[:32]


def session(value):
    """The member behind a cookie: {'user', 'name', 'ok', 'billing_provider'}; ok False: Apple says it ended, or ('due') it could not
    charge. 'tester': a purchase in Apple's test store, which nobody paid for. 'renew' as in whop_auth.session: the cookie with Apple's
    newer answer in it."""
    got = _read(value)
    if not got:
        return None
    config, s = got
    lane, now, original, hit = _lane(config), time.time(), s["apple"], _newest(config, s)
    told = _changed(config, original, hit)
    if hit[1] == "yes" and hit[2] > now and not told:
        if now - hit[0] >= RECHECK_S:
            _later(config, original)
    else:
        # A denial in this process gets the usual short cooldown. After a restart
        # a cookie alone must still be checked in case the member paid meanwhile.
        with lane.guard:
            recent_no = hit[1] != "yes" and not told and original in lane.known and now - hit[0] < NO_RECHECK_S
            wait = recent_no or time.time() < lane.quiet.get(original, 0)
        if not wait and lane.asking.acquire(blocking=False):
            try:
                hit = _ask(config, original)
            except Exception:
                pass                             # no clear answer: decided below by the paid day
            finally:
                lane.asking.release()
            if not _read(value):
                return None                     # logout or deletion while the request waited
    hit, unresolved = _latest_status(lane, original, hit)
    ok = lane.open(hit, time.time())
    out = {"user": _user(s), "name": "Apple member", "ok": ok, "billing_provider": "apple"}
    if lane is _tests:
        out["tester"] = True
    if hit[1] == "due":
        out["due"] = True
    # A second, different answer in the same clock tick still replaces the cookie.
    # Compare its integer paid time to avoid continually reissuing a fractional result.
    changed = (hit[1], int(hit[2])) != _said(s)[1:]
    if not unresolved and (changed or hit[0] > s.get("chk", 0) + 1):
        out["renew"] = (_cookie(config, original, hit, s.get("i"), {"at": s["at"]} if "at" in s else None), SESSION_S)
    return out


def state_now(value):
    """Apple's own word of this very moment on a cookie of ours: "yes", "ended" or "due"; None without a clear answer (Apple is silent, or too
    many are asking). For the one place where "not known" must never count as "ended": an account deletion on an old sign-in."""
    got = _read(value)
    lane = _lane(got[0]) if got else None
    if not got or not lane.buying.acquire(timeout=3):      # not "asking": page reads can fill that one
        return None
    try:
        original = got[1]["apple"]
        hit = _ask(got[0], original, fresh=True)
        if not _read(value):
            return None
        hit, unresolved = _latest_status(lane, original, hit)
        return None if unresolved else hit[1]
    except Exception:
        return None
    finally:
        lane.buying.release()


# ---------------------------------------------------------------- a job of ours, while the member is not here
class Ticket(NamedTuple):
    """What notify.py keeps, in its own table alone, to ask about a plan later. Whoever prints it by accident sees no number."""
    number: str                  # the subscription
    store: str                   # "Production" or "Sandbox"
    said: tuple = (0, "", 0)     # Apple's last answer: (when, "yes" / "ended" / "due", paid until)
    asked: float = 0             # when the job last asked, in any process

    def __repr__(self):
        return "Ticket(...)"


def ticket(value, user):
    """The Ticket of the member behind this cookie, None when it is not one of ours or names somebody else than `user`. Asks nobody."""
    got = _read(value)
    return Ticket(got[1]["apple"], got[0][0], _newest(*got)) if got and _user(got[1]) == user else None


def _view(lane, held):
    """What is known of a Ticket now: (the newest answer, the time of a notice that came after it, the job's last question, is an answer on its way,
    did Apple fail to answer a moment ago)."""
    n = held.number
    with lane.guard:
        hit = max((h for h in (lane.known.get(n), lane.apart.get(n), held.said) if h), key=lambda h: h[0])
        notice, (asked, still) = lane.stale.get(n), lane.asked.get(n, (0, None))
        # Asked by another process, or before a restart, and nothing newer is known: what came of it is not known here either.
        lost = still is None and held.asked > hit[0]
        return (hit, notice if notice is not None and notice >= hit[0] else None, max(asked, held.asked),
                bool(still) or lost, n in lane.queue or n in lane.flights, time.time() < lane.quiet.get(n, 0))


def standing(held, claim=lambda before: True):
    """Does the plan behind this Ticket still run? -> ("runs" / "ended" / "unknown", Apple's newest answer, for the caller's table). Never waits: a
    question goes out behind it, as in session(), and the next call has the answer.
      runs     Apple's last word was yes, and the paid day is still to come; or it is over, no question about it is open, and KEEP_S is not over yet
      ended    Apple's last word was no (ended, refunded, revoked, could not charge), or it is a test purchase and SCOUT_APPLE_TESTERS is off
      unknown  nobody can say now: a notice of Apple's or the end of the paid time is not cleared up yet, KEEP_S is over, Apple is switched off here
    claim(before): the caller's word that no other process of ours has asked since `before`; asked right before a question, without a lock."""
    config = _config()
    if config and held.store != config[0]:
        config = _testers(config)
        if not config or held.store != config[0]:
            return "ended", held.said
    if not config or not _works(config):
        return "unknown", held.said
    lane, now = _lane(config), time.time()
    hit, notice, asked, open_, coming, silent = _view(lane, held)
    before = now - RECHECK_S
    if notice is not None:
        before = max(before, notice)             # a question from before the notice does not count
        due = asked <= before
    else:
        # An answer from before the paid day says nothing about the time after it. That question must be free on the paid day itself, so the
        # job asks nothing in the hour before it.
        paid = hit[1] == "yes"
        last = asked if paid and hit[0] < hit[2] <= now else max(asked, hit[0])
        due = last <= before and not (paid and now < hit[2] < now + RECHECK_S)
    if due and not coming and not silent:
        if claim(before):
            _later(config, held.number, job=True)
            hit, notice, asked, open_, coming, silent = _view(lane, held)
        else:
            open_ = True                         # another process asked meanwhile: its answer comes with the caller's table
    if notice is not None or not hit[1]:
        return "unknown", hit
    if hit[1] != "yes":
        return "ended", hit
    if hit[2] > now:
        return "runs", hit
    return "runs" if not open_ and not coming and lane.open(hit, now) else "unknown", hit


# ---------------------------------------------------------------- the two addresses that take something
def _may_open(original, env):
    """Nobody tapped: a deleted account stays closed, and so does one we cannot tell about."""
    import account_delete
    deleted = account_delete.was_deleted(_user({"apple": original, "env": env}))
    if deleted:
        raise Denied("deleted")
    if deleted is None:                        # also with the deletion switched off: an earlier one still counts
        raise Busy


def exchange(jws, *, renewing=None, opening=False):
    """opening: the app found the plan by itself at its start and nobody tapped (back-1227). Whoever deleted the account data comes back only by
    a tap of their own.
    The phone's signed record -> (cookie value, seconds). The app sends it at every start too, so a yes of the last RECHECK_S is good here as
    in session(); after a no, a notice from Apple or a longer time Apple is asked."""
    # Only the phone's *silent* refresh carries its existing cookie. A deliberate restore
    # on a new phone still needs only Apple's verified proof and current subscription status.
    prior = None
    if renewing is not None:
        prior = _read(renewing)
        if not prior or not prior[1].get("i"):
            raise SessionChanged
    config = _pick(jws)
    lane = _lane(config)
    if not lane.reading.acquire(timeout=lane.wait):          # mostly milliseconds (now and then the library asks whether Apple's certificate still counts): a crowd passes
        raise Busy
    try:
        _, verifier = _services(*config)
        tx = _transaction(verifier, jws, config[0])
    finally:
        lane.reading.release()
    original, now = tx.originalTransactionId, time.time()
    if prior and (config[0] != prior[0][0] or original != prior[1]["apple"]):
        raise SessionChanged
    if opening:
        _may_open(original, config[0])
    with lane.guard:
        if len(lane.tries) > lane.kept:
            lane.tries.clear()
        row = lane.tries.setdefault(original, [0, 0])
        if row[0] != now // 60:
            row[:] = [now // 60, 0]
        row[1] += 1
        often, hit = row[1] > TRIES, lane.known.get(original)
    if often:
        raise Busy
    if not (hit and hit[1] == "yes" and hit[2] > now and now - hit[0] < RECHECK_S) or _changed(config, original, hit):
        if not lane.buying.acquire(blocking=False):
            with lane.guard:
                heard = hit is not None or original in lane.stale
            if lane.seats or heard and (hit is None or hit[1] != "yes" or hit[2] <= now or _changed(config, original, hit)) or not heard and tx.expiresDate <= now * 1000:
                raise Busy
            # A crowd after a restart. Apple's own signature says this one is paid until then, and nobody has said otherwise: the phone gets
            # its cookie now and Apple is asked behind it. "chk" 0 = every request keeps asking until there is an answer, and a no closes it.
            # (Not for test purchases beside the live store: those open only with Apple's own answer.)
            _later(config, original)
            hit = hit or (0, "yes", tx.expiresDate / 1000)
        else:
            try:
                hit = _ask(config, original, fresh=True)
            finally:
                lane.buying.release()
    # As on each app launch a verified StoreKit proof counts as a recent sign-in
    # for account deletion. A passive session() renewal keeps the original time.
    since = whop_auth.signed_in_now()
    if prior and not _read(renewing):
        raise SessionChanged  # signed out or deleted while awaiting status
    hit, unresolved = _latest_status(lane, original, hit)
    if unresolved:
        raise Busy
    if hit[1] != "yes":
        raise Denied("renewal_ended" if prior and hit[1] == "ended" else hit[1])
    if opening:
        _may_open(original, config[0])       # deleted on another device while Apple was asked
    sid = prior[1]["i"] if prior else secrets.token_hex(8)
    return _cookie(config, original, hit, sid, since), SESSION_S


def notified(payload):
    """Apple tells us that something changed (renewed, refunded, ended, could not be charged). We believe only that it is about this
    subscription: the next request of that member asks Apple itself. -> True when it was one of ours."""
    config = _pick(payload, notice=True)
    lane = _lane(config)
    if not lane.told.acquire(blocking=False):
        raise Busy                               # Apple sends it again later
    try:
        _, verifier = _services(*config)
        note = _decoded(verifier.verify_and_decode_notification, payload)
        signed = getattr(note.data, "signedTransactionInfo", None) if note.data else None
        if not signed:                           # a test message or a summary
            if (getattr(note, "notificationType", None) == "TEST" and note.data and note.data.environment == config[0]
                    and note.data.bundleId == BUNDLE):
                _proof[config[0]]["came"] = time.time()
            return False
        tx = _decoded(verifier.verify_and_decode_transaction, signed)
    finally:
        lane.told.release()
    original = tx.originalTransactionId
    if tx.environment != config[0] or not re.fullmatch(r"[0-9]{1,32}", original or ""):
        return False
    with lane.guard:
        if len(lane.stale) > lane.kept:
            lane.stale.clear()                   # every answer is asked again within RECHECK_S anyway
        # Two notices can share a clock tick. Keep the second distinct so an
        # in-flight lookup can only clear a notice it saw before it began.
        previous = lane.stale.get(original, 0)
        lane.stale[original] = max(time.time(), math.nextafter(previous, math.inf))
        lane.quiet.pop(original, None)
    return True


# ---------------------------------------------------------------- the owner's proof that Apple's messages arrive and are read
def check(ask=None, status=None):
    """GET /admin/apple_check.json -> (HTTP status, answer). Without a question: what is remembered, nobody is asked. ask=<store>: Apple sends one
    test notification for it. status=<store>: what Apple says about its delivery. Never Apple's token, a payload or a reason in Apple's words."""
    env, config = ask or status, _config()
    if env is not None and env not in _proof or ask and status:
        return 400, {"error": "invalid_request"}
    stores = {c[0]: c for c in (config, _testers(config)) if c}
    out = {"on": bool(config), "stores": {name: _facts(name) for name in stores}}
    if env is None:
        return 200, out
    out["asked_now"] = False
    if env not in stores:
        return 200, dict(out, why="store_off")
    if not _checking.acquire(blocking=False):
        return 200, dict(out, why="busy")
    try:
        now, row = time.time(), _proof[env]
        wait = row.get("asked", 0) + CHECK_S - now if ask else row.get("status_asked", 0) + CHECK_STATUS_S - now
        if status and not row.get("token"):
            out["why"] = "nothing_to_ask_about"
        elif wait > 0:
            out.update(why="too_soon", again_in_s=int(wait) + 1)
        elif not _works(stores[env]):
            out["why"] = "not_ready"             # the key or Apple's library does not work
        else:
            _call(_services(*stores[env])[0], row, now, bool(ask))
            out["asked_now"] = True
    finally:
        _checking.release()
    out["stores"][env] = _facts(env)
    return 200, out


def _call(client, row, now, ask):
    """One question to Apple; what it said goes into row. The time counts from before the question: a refusal uses it up too."""
    if ask:
        for old in ("token", "answer", "attempts", "status_asked", "status"):
            row.pop(old, None)
        row["asked"] = now
    else:
        for old in ("attempts", "status"):       # an answer that fails never stands beside an older list
            row.pop(old, None)
        row["status_asked"] = now
    try:
        if ask:
            token = client.request_test_notification().testNotificationToken
            row["token"], row["answer"] = token, {"accepted": bool(token)}
        else:
            tries = client.get_test_notification_status(row["token"]).sendAttempts or []
            row["attempts"] = [(getattr(t.sendAttemptResult, "value", None) or "unknown", (t.attemptDate or 0) / 1000) for t in tries]
            row["status"] = {"ok": True}
    except Exception as exc:                     # never its words: they can quote the address with Apple's token in it
        http, code = getattr(exc, "http_status_code", None), getattr(exc, "raw_api_error", None)
        said = {"http_status": http, "apple_error": code if isinstance(code, int) else None} if isinstance(http, int) else {"error": "no_clear_answer"}
        row["answer" if ask else "status"] = {"accepted" if ask else "ok": False, **said}


def _facts(env):
    row = dict(_proof[env])
    when = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else None        # noqa: E731
    asked, came = row.get("asked"), row.get("came")
    return {"asked": when(asked), "request": row.get("answer"), "arrived": bool(asked and came and came >= asked), "last_test_notice": when(came),
            "delivery": {"asked": when(row.get("status_asked")), "answer": row.get("status"),
                         "attempts": [{"result": word, "at": when(at)} for word, at in row.get("attempts", ())]}}


def handle_post(handler, n, notice=False):
    def refuse(code, reason=None):
        handler.close_connection = True
        error = {400: "invalid_request", 403: "not_entitled", 409: "session_changed",
                 429: "busy", 503: "unavailable"}.get(code, "unavailable")
        return handler.send(code, {"error": error, **({"reason": reason} if reason else {})},
                            headers={"Connection": "close", "Cache-Control": "private, no-store"})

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
            notified(jws)
            return handler.send(200, {"ok": True}, headers={"Cache-Control": "private, no-store"})
        refresh = h.get_all("X-PropGrader-Renew", [])
        opening = h.get_all("X-PropGrader-Open", [])
        if refresh and refresh != ["1"] or opening and (opening != ["1"] or refresh):
            return refuse(400)
        if opening:
            value, ttl = exchange(jws, opening=True)
        elif refresh:
            value, ttl = exchange(jws, renewing=handler.cookie(whop_auth.COOKIE) or "")
        else:
            value, ttl = exchange(jws)
    except SessionChanged:
        return refuse(409)
    except Denied as no:
        reason = {("due",): "billing_retry", ("renewal_ended",): "renewal_ended", ("deleted",): "account_deleted"}.get(no.args)
        return refuse(403, reason)
    except Busy:
        return refuse(429)
    except Exception:                            # never the reason: it could quote what was sent
        return refuse(503)
    return handler.send(200, {"ok": True, **({"renewed": True} if refresh else {})}, headers={
        "Set-Cookie": whop_auth.set_cookie(value, ttl),
        "Cache-Control": "private, no-store"})
