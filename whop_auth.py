#!/usr/bin/env python3
"""
whop_auth.py - "Sign in with Whop": only members of the PAID product(s) can grade.

Flow (Whop OAuth 2.0 + PKCE, docs.whop.com/developer/guides/oauth):
  /auth/login    -> https://api.whop.com/oauth/authorize (code + PKCE)
  /auth/callback -> POST https://api.whop.com/oauth/token -> GET /oauth/userinfo (user_...)
                 -> GET https://api.whop.com/api/v1/users/{user}/access/{prod_...}
                    (has_access + access_level: customer/admin; the FREE product is never listed)
  -> signed session cookie. Access is re-checked with Whop on the first request after PAID_RECHECK_S (5 minutes) per member, so an
     ended membership stops working within minutes. Whop is only called at sign-in and at that check - never per grade (700 members
     at once stays cheap).

How long a sign-in lasts (signin-1223, owner 2026-12-23: "make sure the app stays logged in so people don't have to keep logging into
their account"): STAY_DAYS from the last time Whop said yes. The cookie used to end 7 days after the sign-in however often the member came
back: the renewal below signed it again with the old end. Only a yes moves the end. A "no", or an account without a membership, keeps the
end it had, and the access check itself is the same as before. SCOUT_STAY_SIGNED_IN=0 = the 7 days of before.

Switched OFF until these Railway variables exist (so deploying this can't lock anyone out):
  WHOP_CLIENT_ID       app_...   (the app's ID)
  WHOP_CLIENT_SECRET   from the app's OAuth settings (sent if set)
  WHOP_API_KEY         API key allowed to check access
  WHOP_PRODUCT_IDS     optional: prod_/exp_ IDs that grant access (default: the Plays experience)
Optional: SESSION_SECRET (signs cookies; else derived from the client secret / API key),
          PUBLIC_URL (default https://cs2-scout-production.up.railway.app), WHOP_UPGRADE_URL.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from urllib.parse import urlencode, urlsplit

import requests

import scout_flags

AUTHORIZE = "https://api.whop.com/oauth/authorize"
TOKEN = "https://api.whop.com/oauth/token"
USERINFO = "https://api.whop.com/oauth/userinfo"
ACCESS = "https://api.whop.com/api/v1/users/{user}/access/{resource}"
SESSION_DAYS = 7         # a sign-in without a membership, and everybody while SCOUT_STAY_SIGNED_IN=0
STAY_DAYS = 180          # a member: this long after Whop's last yes
GRACE_DAYS = 2           # a member whose sign-in would end while Whop gives no answer
PAID_RECHECK_S = 300     # next protected request after five minutes
COOKIE = "cs2s"
PKCE_COOKIE = "cs2s_pkce"
_ACCESS_CACHE, _LOCK = {}, threading.Lock()


def _env(k, default=None):
    return (os.environ.get(k) or default or "").strip()


def enabled():
    return bool(_env("WHOP_CLIENT_ID") and _env("WHOP_API_KEY") and products())


# 1timeesports "Plays" (owner, 2026-09-29): the paid experience. Only memberships on the paid plans
# (Weekly plan_4zOzRl7roBDFf, Monthly plan_8d2GVuU7671mD, Quarterly plan_fuM25oisxzQEH, 6-month
# plan_0n9qau7Yt9G5r, Annual plan_G9ohvBxAxCheT, Lifetime plan_ZSpLGB3mTmagK) unlock it; the free
# product does not. Whop checks access per product/experience, so we check this experience.
PAID_RESOURCES = "exp_W6a3m1Ps4dxbCG"
PAID_PLANS = {"plan_4zOzRl7roBDFf", "plan_8d2GVuU7671mD", "plan_fuM25oisxzQEH", "plan_0n9qau7Yt9G5r",
              "plan_G9ohvBxAxCheT", "plan_ZSpLGB3mTmagK"}          # Weekly .. Lifetime
LIVE_STATUSES = {"active", "trialing", "canceling"}
# owner 2026-11-20: "add free trial members to grader access" - the Plays product (prod_lrOIT837iGaIE) has 13 pricing
# options (free trial, $25/month, hidden weekly, yearly, split-pay lifetime, comp ...) but only the six plans above were let in.
# Any LIVE membership on the paid Plays product now counts, whatever its plan (WHOP_PAID_PRODUCT_IDS adds more products).
PAID_PRODUCTS = {"prod_lrOIT837iGaIE"}
LIFETIME_PLAN = "plan_ZSpLGB3mTmagK"                         # lifetime memberships show "completed"          # canceling = paid until the period ends
MEMBERSHIPS = "https://api.whop.com/api/v1/memberships"
NO_RECHECK_S = 30        # short negative cache for people returning from checkout
UNCLEAR_KEEP_S = 180     # Whop gave no clear answer (5xx / timeout): the last known answer is kept this long before asking again
WHOP_DOWN_S = 30         # after an unclear answer, routine re-checks of OTHER members ask Whop one at a time for this long
WHOP_PARALLEL = 8        # routine re-checks sent to Whop at once (a restart puts every member signed in 5+ minutes ago due together)
JOIN_URL = "https://whop.com/1timeesports/exp_W6a3m1Ps4dxbCG/app/"


def products():
    return [p.strip() for p in _env("WHOP_PRODUCT_IDS", PAID_RESOURCES).split(",") if p.strip()]


def public_url():
    return _env("PUBLIC_URL", "https://cs2-scout-production.up.railway.app").rstrip("/")


def member_origin(host):
    """The address the sign-in cookie lives on (PUBLIC_URL), for a request that came in on another one. None on that address itself, and
    while PUBLIC_URL is not set. The cookie is host-only: on any other address of ours a member looks like a stranger."""
    configured = _env("PUBLIC_URL")
    if not configured:
        return None
    origin = urlsplit(configured)
    if origin.scheme not in ("http", "https") or not origin.netloc or origin.username or origin.password:
        raise ValueError("PUBLIC_URL must be an HTTP(S) origin")
    return None if (host or "").lower() == origin.netloc.lower() else f"{origin.scheme}://{origin.netloc}"


def login_origin_redirect(host):
    """Issue PKCE only on the configured callback host (cookies are host-only)."""
    origin = member_origin(host)
    return origin + "/auth/login" if origin else None


def upgrade_url():
    return _env("WHOP_UPGRADE_URL", JOIN_URL)


def _secret():
    s = _env("SESSION_SECRET") or _env("WHOP_CLIENT_SECRET") or _env("WHOP_API_KEY")
    return hashlib.sha256(("cs2scout-session|" + s).encode()).digest()


# ---------------------------------------------------------------- signed values
def _sign(obj):
    raw = base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).decode().rstrip("=")
    mac = hmac.new(_secret(), raw.encode(), hashlib.sha256).hexdigest()[:40]
    return f"{raw}.{mac}"


def _unsign(value):
    try:
        raw, mac = (value or "").rsplit(".", 1)
        good = hmac.new(_secret(), raw.encode(), hashlib.sha256).hexdigest()[:40]
        if not hmac.compare_digest(mac, good):
            return None
        return json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    except Exception:
        return None


# ---------------------------------------------------------------- how long a sign-in lasts
def stay_on():
    return _env("SCOUT_STAY_SIGNED_IN", "1").lower() not in ("0", "false", "no", "off")


def member_days():
    """How many days after Whop's last yes a member's sign-in lasts (the privacy page prints it)."""
    return STAY_DAYS if stay_on() else SESSION_DAYS


def set_cookie(value, max_age):
    """The Set-Cookie value of the sign-in cookie, for the sign-in, every renewal and the sign-out alike. Max-Age from the server, so a
    browser keeps it over a restart. No Domain: the iPhone app takes the cookie only when it belongs to the member host exactly
    (Member.swift memberCookie), with this path, HttpOnly and Secure."""
    return f"{COOKIE}={value}; Max-Age={int(max_age)}; Path=/; HttpOnly; Secure; SameSite=Lax"


def sign_in_age(cookie_value):
    """Max-Age for a session cookie finish_login() just signed."""
    s = _unsign(cookie_value) or {}
    return max(0, int(s["exp"] - time.time())) if s.get("exp") else SESSION_DAYS * 86400


# signin-1223: our two addresses. The sign-in cookie lives on PUBLIC_URL only, so propsgrader.com showed a member its page for strangers every
# time, also in the iPhone app, which opens there when it finds no sign-in. Now that address remembers in a note of its own that a sign-in
# was started from it, and its first page asks the member address once: signed in there = the board, else back here to the page as it was,
# and it does not ask again for HOME_REST_S. The note holds "1", "2" (being asked) or "0", never who. SCOUT_FIND_SIGNIN=0 = off.
HOME_NOTE = "cs2s_home"
HOME_PATH = "/auth/home"
HOME_REST_S = 600
HOME_REST_APP_S = 15           # the iPhone app: it signs in through the phone's own window, so this address never hears of it, and a member who
                               # opened the app again within ten minutes of that sign-in stood before the page for strangers (owner, Dec 24)
HOME_ASKED = "home=asked"      # on the way back for a browser that keeps no cookies


def find_on():
    return _env("SCOUT_FIND_SIGNIN", "1").lower() not in ("0", "false", "no", "off")


# back-1227: the app was signed out while it held an Apple subscription (owner, Dec 26: signed out, then the sales screens and Restore). That
# plan belongs to the phone's Apple ID, so the next first page says "Welcome back" with one button to the board. Kept on the member
# address only, holds "1", never who; a Whop sign-out takes it away. SCOUT_APPLE_BACK=0 = the opening screen, as before.
APPLE_NOTE = "cs2s_apple"


def apple_back_on():
    return scout_flags.unless_off("SCOUT_APPLE_BACK")


def apple_note(session_cookie, had):
    """The Set-Cookie of a sign-out. A sign-out without any sign-in (asked twice) says nothing about how that person comes in."""
    if not session_cookie:
        return []
    if apple_back_on() and str(session_cookie).startswith("apple."):
        return [f"{APPLE_NOTE}=1; Max-Age={STAY_DAYS * 86400}; Path=/; HttpOnly; Secure; SameSite=Lax"]
    return [f"{APPLE_NOTE}=; Max-Age=0; Path=/"] if had else []


def home_note(value, app=False):
    age = STAY_DAYS * 86400 if value == "1" else HOME_REST_APP_S if app and value == "0" else HOME_REST_S
    return f"{HOME_NOTE}={value}; Max-Age={age}; Path=/; HttpOnly; Secure; SameSite=Lax"


# Sign-outs of this process. An answer that was already under way when a member signs out can still carry the renewed cookie and would sign
# them in again, for months now. So a sign-in has an id, and one that was signed out is neither renewed nor accepted.
_ENDED_LIMIT = 16384
_ENDED = {}


def _demo(cookie_value):
    """Select the independent review provider. A prefix never authorizes a request."""
    if isinstance(cookie_value, str) and cookie_value.startswith("demo."):
        import reviewer_account
        return reviewer_account
    return None


def _content(cookie_value):
    """What a signed cookie holds. Only to name the sign-in: it never says that somebody may come in."""
    if (demo := _demo(cookie_value)):
        return demo.content(cookie_value)
    return _unsign(cookie_value[6:] if isinstance(cookie_value, str) and cookie_value.startswith("apple.") else cookie_value)


def _sid(s):
    """The id of one sign-in, the same through all its renewals. A cookie from before 2026-12-23 has none: user and end name it (the end never
    moved then), so parallel first renewals of it agree."""
    return s.get("i") or hashlib.sha256(f"{s.get('u')}|{s.get('exp')}".encode()).hexdigest()[:16]


def end_session(cookie_value):
    """Sign-out: this sign-in is over, also for a copy of its cookie that arrives late. Other devices keep theirs."""
    if (demo := _demo(cookie_value)):
        return demo.revoke(cookie_value)
    s = _content(cookie_value)
    if not isinstance(s, dict) or not stay_on():
        return
    with _LOCK:
        _ENDED[_sid(s)] = True
        while len(_ENDED) > _ENDED_LIMIT:
            del _ENDED[next(iter(_ENDED))]


def session_ended(cookie_value):
    """True for a cookie whose sign-in was signed out."""
    if (demo := _demo(cookie_value)):
        return not demo.user_of(cookie_value)
    s = _content(cookie_value) if _ENDED else None
    return isinstance(s, dict) and _sid(s) in _ENDED


# delacct-1224 (account_delete.py; ON, SCOUT_DELETE_ACCOUNT=0 is the undo): a member who deletes the account data is signed out everywhere. No list of
# sign-ins exists, so a cookie says since when it is one ("at", kept through every renewal), and every one from before the deletion is refused.
def delete_on():
    return scout_flags.unless_off("SCOUT_DELETE_ACCOUNT")


def signed_in_now():
    """What a new sign-in writes into its cookie. Nothing while the switch is off: the cookie is the one of before."""
    return {"at": int(time.time())} if delete_on() else {}


def signed_in_at(cookie_value):
    """When this sign-in was made (0 = a cookie that does not say). Only for a cookie somebody else has checked."""
    s = _content(cookie_value)
    at = s.get("at") if isinstance(s, dict) else 0
    return at if isinstance(at, int) else 0


def account_gone(user, s):
    """This sign-in is from before its member deleted the account data."""
    if not user or not delete_on():
        return False
    import account_delete
    return account_delete.refused(user, s.get("at") or 0)


def _open(cookie_value):
    """The content of a signed cookie that has not run out and was not signed out, else None."""
    s = _unsign(cookie_value)
    if isinstance(s, dict) and str(s.get("u") or "").startswith("demo_"):
        return None
    return s if isinstance(s, dict) and time.time() <= s.get("exp", 0) and _sid(s) not in _ENDED and not account_gone(s.get("u"), s) else None


# ---------------------------------------------------------------- OAuth
LAST_ERRORS = []          # admin/health: Whop's own error text (never tokens or secrets)


def _why(resp):
    """Whop's error message, without echoing anything secret."""
    try:
        d = resp.json()
        return str(d.get("error_description") or d.get("error") or d.get("message") or d)[:160]
    except Exception:
        return (resp.text or "")[:160]


def _log_fail(step, resp):
    import sys
    msg = f"{time.strftime('%H:%M:%S')} {step} HTTP {resp.status_code}: {_why(resp)}"
    LAST_ERRORS.append(msg)
    del LAST_ERRORS[:-10]
    sys.stderr.write("  whop sign-in " + msg + "\n")


SIGNIN_ERROR_CODES = ("expired", "whop", "no_account", "failed")


def error_code(msg):
    """The fixed code a failed sign-in sends back in /?signin_error=<code> (finish_login's message -> code). The pages show their own
    fixed text for a code, never text from the URL, so a crafted link cannot put words on the site. The message itself (status codes,
    Whop's reason) stays in the server log only (_log_fail and the line below)."""
    m = str(msg or "")
    code = ("expired" if m.startswith("Sign-in expired") else "no_account" if m.startswith("Whop didn't return")
            else "whop" if m.startswith("Whop sign-in failed") else "failed")
    if code != "expired":
        import sys
        sys.stderr.write(f"  whop sign-in failed ({code}): {m[:300]}\n")
    return code


def start_login():
    """-> (redirect URL, value for the short-lived PKCE cookie)."""
    verifier = secrets.token_urlsafe(48)[:64]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(12)[:16]
    url = AUTHORIZE + "?" + urlencode({
        "response_type": "code", "client_id": _env("WHOP_CLIENT_ID"),
        "redirect_uri": public_url() + "/auth/callback", "scope": "openid profile",
        "state": state, "nonce": secrets.token_urlsafe(12)[:16],
        "code_challenge": challenge, "code_challenge_method": "S256"})
    return url, _sign({"s": state, "v": verifier, "t": int(time.time())})


# One claim per signed, validated state, before contacting the provider.
# Only digests stay in memory, never cookies or codes. The one session value kept is a finished sign-in's own, for TWICE_S (finish_login).
_STATE_LIMIT = 16384
_USED_LOGIN = {}
_STATE_LOCK = threading.Lock()
_ANSWERS_LOCK = threading.Lock()


def _claim_state(state):
    digest = hashlib.sha256(state.encode("utf-8")).digest()
    with _STATE_LOCK:
        now = time.monotonic()
        while _USED_LOGIN:
            oldest = next(iter(_USED_LOGIN))
            if now - _USED_LOGIN[oldest] <= 900:
                break
            del _USED_LOGIN[oldest]
        if digest in _USED_LOGIN or len(_USED_LOGIN) >= _STATE_LIMIT:
            return False
        _USED_LOGIN[digest] = now
        return True


def _first_word(info):
    """The first word of the real name in the Whop profile, for the member who chooses to show it on a shared slip (community_slips);
    "" = none. Never the username: Whop can give it as the name too, so a name of one word counts only beside a username with other letters."""
    name, user = info.get("name"), str(info.get("preferred_username") or "").strip().lstrip("@").casefold()
    words = name.split() if isinstance(name, str) else []
    if not words or len(words[0]) > 40 or _env("SCOUT_COMMUNITY_SLIPS", "1") == "0" or _env("SCOUT_RESEARCH_1220") == "0":
        return ""
    first, letters = words[0].casefold(), lambda s: [c for c in s if c.isalpha()]
    return "" if first == user or (len(words) == 1 and (not user or letters(first) == letters(user))) else words[0]


# Whop's page can send the browser back twice for one sign-in, within a second and each time with a code of its own; iPhones do it often.
# The browser drops the first answer, and the second was refused because its state had been used: the member read "expired" and signed in a
# second time (Dec 23, 2026: about every third sign-in on an iPhone). Now the second one gets the result of the first. Only the browser that
# started the sign-in can ask for it: it has to hold the signed PKCE cookie with this state. Kept for TWICE_S in memory.
TWICE_S = 120
_ANSWERS = {}                  # digest of the state -> {"at", "done", "code" (its digest), "value", "msg"}


def finish_login(code, state, pkce_cookie):
    """-> (session cookie value or None, message)."""
    expired = None, "Sign-in expired - please try again"
    p = _unsign(pkce_cookie)
    if not code or not state or not p or p.get("s") != state or time.time() - p.get("t", 0) > 900:
        return expired
    key, now = hashlib.sha256(state.encode("utf-8")).digest(), time.monotonic()
    with _ANSWERS_LOCK:
        for old in [k for k, a in _ANSWERS.items() if now - a["at"] > TWICE_S]:
            del _ANSWERS[old]
        first = _claim_state(state)
        mine = {"at": now, "done": threading.Event(), "code": hashlib.sha256(code.encode("utf-8")).digest(), "value": None, "msg": None}
        if first:
            _ANSWERS[key] = mine
        else:
            before = _ANSWERS.get(key)
    if not first:
        if not before:
            return expired
        before["done"].wait(40)
        if before["value"]:
            return before["value"], before["msg"]
        if before["code"] == mine["code"] or not before["done"].is_set() or not _claim_state(state + "|" + code):
            return None, before["msg"] or expired[1]
        return _exchange(code, p)                # the first code did not work: this one still can
    try:
        mine["value"], mine["msg"] = _exchange(code, p)
        return mine["value"], mine["msg"]
    finally:
        mine["done"].set()


def _exchange(code, p):
    """Whop's code for a session. -> (session cookie value or None, message)."""
    body = {"grant_type": "authorization_code", "code": code, "client_id": _env("WHOP_CLIENT_ID"),
            "redirect_uri": public_url() + "/auth/callback", "code_verifier": p["v"]}
    if _env("WHOP_CLIENT_SECRET"):
        body["client_secret"] = _env("WHOP_CLIENT_SECRET")
    step = "token"
    try:
        tok = requests.post(TOKEN, json=body, timeout=15)
        if tok.status_code >= 400 and "client_secret" in body:
            # PKCE works without a secret; a key lacking oauth:token_exchange is refused, so retry bare
            bare = {k: v for k, v in body.items() if k != "client_secret"}
            tok2 = requests.post(TOKEN, json=bare, timeout=15)
            if tok2.status_code < 400:
                tok = tok2
        if tok.status_code >= 400:                       # some OAuth servers want a form body
            tok2 = requests.post(TOKEN, data=body, timeout=15)
            if tok2.status_code < 400:
                tok = tok2
        if tok.status_code >= 400:
            _log_fail("token", tok)
            return None, f"Whop sign-in failed at the token step ({tok.status_code}: {_why(tok)})"
        access_token = tok.json()["access_token"]
        step = "userinfo"
        info = requests.get(USERINFO, headers={"Authorization": f"Bearer {access_token}"}, timeout=15)
        if info.status_code >= 400:
            _log_fail("userinfo", info)
            return None, f"Whop sign-in failed at the profile step ({info.status_code}: {_why(info)})"
        info = info.json()
    except Exception as e:
        return None, f"Whop sign-in failed at the {step} step ({type(e).__name__}) - please try again"
    uid = info.get("sub")
    if not uid or str(uid).startswith("demo_"):
        return None, "Whop didn't return your account - please try again"
    ok = has_access(uid, force=True)
    now = int(time.time())
    first = _first_word(info)
    return _sign({"u": uid, "n": info.get("preferred_username") or info.get("name") or "", **({"f": first} if first else {}),
                  **({"i": secrets.token_hex(8)} if stay_on() else {}), **signed_in_now(),
                  "exp": now + (member_days() if ok else SESSION_DAYS) * 86400, "chk": now, "ok": bool(ok)}), ("ok" if ok else "no_access")


# ---------------------------------------------------------------- membership
def paid_plans():
    extra = {p.strip() for p in _env("WHOP_PLAN_IDS").split(",") if p.strip()}
    return PAID_PLANS | extra


def paid_products():
    extra = {p.strip() for p in _env("WHOP_PAID_PRODUCT_IDS").split(",") if p.strip()}
    return PAID_PRODUCTS | extra


def _row_product(m):
    """The product a membership row belongs to (Whop gives product_id; some shapes nest it under product)."""
    p = m.get("product_id") or m.get("product")
    return p.get("id") if isinstance(p, dict) else p


def _row_paid(m):
    """A live membership on a paid plan, or any live membership on a paid product (free trials included), or a paid
    one-time lifetime."""
    plan = m.get("plan_id") or m.get("variant_id") or m.get("plan")
    if isinstance(plan, dict):
        plan = plan.get("id")
    if plan == LIFETIME_PLAN and m.get("status") == "completed":
        return True
    return m.get("status") in LIVE_STATUSES and (plan in paid_plans() or _row_product(m) in paid_products())


def _membership_pages(user_id):
    """Stream this account's rows. An unfinished list never proves loss of access."""
    if str(user_id).startswith("demo_"):
        return
    params = {"user_id": user_id, "first": 50}
    headers = {"Authorization": f"Bearer {_env('WHOP_API_KEY')}"}
    seen = set()
    deadline = time.monotonic() + 15
    for _ in range(10):
        for _attempt in range(2):  # One retry on a provider error, with the same cursor.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("memberships time limit")
            r = requests.get(MEMBERSHIPS, params=params, timeout=min(15, remaining), headers=headers)
            if r.status_code < 500:
                break
        if r.status_code != 200:
            _log_fail("memberships", r)
            raise RuntimeError(f"memberships HTTP {r.status_code}")
        result = r.json()
        rows = result.get("data")
        if not isinstance(rows, list):
            raise RuntimeError("incomplete memberships reply")
        for row in rows:
            # Never trust filtering alone, including on pages after the first.
            if not isinstance(row, dict) or not _row_user(row):
                raise RuntimeError("missing membership owner")
            if _row_user(row) != user_id:
                continue
            if not isinstance(row.get("status"), str) or not row["status"].strip():
                raise RuntimeError("missing membership status")
            yield row
        if "page_info" not in result and len(rows) < params["first"]:
            return  # Legacy short replies have no cursor metadata.
        info = result.get("page_info")
        if not isinstance(info, dict) or not isinstance(info.get("has_next_page"), bool):
            raise RuntimeError("incomplete memberships page")
        if not info["has_next_page"]:
            return
        cursor = info.get("end_cursor")
        if not isinstance(cursor, str) or not cursor.strip() or cursor in seen:
            raise RuntimeError("invalid memberships cursor")
        seen.add(cursor)
        params = dict(params, after=cursor)
    raise RuntimeError("memberships page limit")


def plan_access(user_id):
    """Only a verified plan grants access. Check every page before returning a negative."""
    ok = due = False
    for row in _membership_pages(user_id):
        if _row_paid(row):
            ok, due = True, False
            break
        if row.get("status") == "past_due" and _row_paid({**row, "status": "active"}):
            due = True
    with _LOCK:
        if due and len(_DUE) < 10000:
            _DUE.add(user_id)
        else:
            _DUE.discard(user_id)
    return ok


def past_due(user_id):
    """The last payment for this member's paid plan failed and Whop is still trying to collect it. From the answer has_access just read, so
    Whop is not asked twice. It picks words (buy nothing new, update the card); it never opens or closes anything."""
    return user_id in _DUE


def _row_user(m):
    """The member a membership row belongs to (Whop gives user_id; some shapes nest it under user)."""
    u = m.get("user_id") or m.get("user")
    return u.get("id") if isinstance(u, dict) else u


def has_access(user_id, force=False, last_known=None):
    """True if the user can use the grader: a live membership on any paid plan, OR Whop says they can
    open the paid Plays experience (owner/team 'admin' included). A 'yes' is kept PAID_RECHECK_S seconds,
    a 'no' NO_RECHECK_S seconds. Only a clear answer from Whop counts: if Whop errors, times out or
    rate-limits, the member keeps their last known access (never locked out by a Whop hiccup)."""
    if str(user_id).startswith("demo_"):
        return False
    with _LOCK:
        hit = _ACCESS_CACHE.get(user_id)
        if hit and not force:
            age = time.time() - hit[0]
            if age < (PAID_RECHECK_S if hit[1] else NO_RECHECK_S):
                return hit[1]
        kept = _UNCLEAR.get(user_id)
        if kept and not force and time.time() < kept[0]:
            return kept[1]                    # Whop was unclear moments ago: no new call per request (2026-10-13 audit)
        flight = _CHECKING.get(user_id)
        lead = flight is None
        if lead:
            flight = _CHECKING[user_id] = threading.Event()
    if not lead:                              # same member's other requests wait for the one check
        flight.wait(20)
        with _LOCK:
            h2 = _ACCESS_CACHE.get(user_id)
            k2 = _UNCLEAR.get(user_id)         # set only while the latest check was unclear (a clear answer removes it)
        return k2[1] if k2 else h2[1] if h2 else (hit[1] if hit else bool(last_known))
    probing = slot = False
    try:
        # bounded and shared (2026-10-13 audit: a crowd of members each asked Whop - up to 3 calls x 15 s each, inside the
        # request): at most WHOP_PARALLEL routine re-checks at once - a member arriving while all are busy keeps the last
        # known answer now and is checked on a later request; after an unclear answer only one probe at a time goes to
        # Whop and the rest keep their last known answer. Sign-in (force) always asks.
        if not force:
            if time.time() < _DOWN["until"]:
                probing = _PROBE.acquire(blocking=False)
                if not probing:
                    return _keep_unclear(user_id, hit, last_known)
            slot = _SLOTS.acquire(blocking=False)
            if not slot:
                return hit[1] if hit else bool(last_known)
        ok, sure = False, True
        try:
            ok = plan_access(user_id)
        except Exception as e:
            sure = False
            _note(f"memberships check failed: {type(e).__name__}")
        for prod in ([] if ok else products()):
            try:
                r = requests.get(ACCESS.format(user=user_id, resource=prod), timeout=15,
                                 headers={"Authorization": f"Bearer {_env('WHOP_API_KEY')}"})
                if r.status_code != 200:
                    sure = False
                    _log_fail("access", r)
                    continue
                d = r.json()
                # An incomplete or contradictory decision neither grants access
                # nor clears a member to buy a second subscription.
                access, level = d.get("has_access"), d.get("access_level")
                if not isinstance(access, bool) or level not in ("customer", "admin", "no_access"):
                    raise RuntimeError("incomplete access reply")
                if access != (level in ("customer", "admin")):
                    raise RuntimeError("conflicting access reply")
                if access:
                    ok = True
                    break
            except Exception as e:
                sure = False
                _note(f"access check failed: {type(e).__name__}")
        if not ok and not sure:               # Whop didn't give a clear answer: keep what we knew
            _DOWN["until"] = time.time() + WHOP_DOWN_S
            return _keep_unclear(user_id, hit, last_known)
        _DOWN["until"] = 0.0
        with _LOCK:
            if len(_ACCESS_CACHE) > 100000:
                _ACCESS_CACHE.clear()
            _ACCESS_CACHE[user_id] = (time.time(), ok)
            _UNCLEAR.pop(user_id, None)
        return ok
    finally:
        if slot:
            _SLOTS.release()
        if probing:
            _PROBE.release()
        with _LOCK:
            _CHECKING.pop(user_id, None)
        flight.set()


_NOW = threading.BoundedSemaphore(WHOP_PARALLEL)


def ask_now(user_id, last_known=None):
    """Whop's answer of this very moment: True / False, or None when it gave no clear one (error, time-out, too many at once). For the one
    place where a "no" of a few seconds ago can cost money: before Apple's payment sheet opens for someone who may have just paid on Whop."""
    if not _NOW.acquire(blocking=False):
        return None
    try:
        asked = time.time()
        with _LOCK:
            flight = _CHECKING.get(user_id)
        if flight:
            flight.wait(20)                   # it may have read the memberships before the payment: ask after it
        has_access(user_id, force=True, last_known=last_known)       # its return value can be the last known answer, so the kept one is read with its time
        return checked_since(user_id, asked)
    finally:
        _NOW.release()


def checked_since(user_id, asked):
    """Only Whop's newest clear answer during this check can authorize a second checkout."""
    with _LOCK:
        hit = _ACCESS_CACHE.get(user_id)
        return bool(hit[1]) if hit and hit[0] >= asked and user_id not in _UNCLEAR else None


def _keep_unclear(user_id, hit, last_known):
    """No clear answer from Whop: the member keeps what we knew - for a few minutes (2026-10-13 audit: nothing was kept,
    so while Whop was slow every request of the member asked again, inside the request). A kept "no" is asked again after
    NO_RECHECK_S, as before; a kept "yes" is only ever the member's own last known access - Whop never said no."""
    prev = hit[1] if hit else bool(last_known)
    with _LOCK:
        if len(_UNCLEAR) > 100000:
            _UNCLEAR.clear()
        _UNCLEAR[user_id] = (time.time() + (UNCLEAR_KEEP_S if prev else NO_RECHECK_S), prev)
    return prev


_DUE = set()              # members whose only paid plan here is past_due, as Whop last said (plan_access)
_CHECKING = {}
_UNCLEAR = {}             # user -> (until, last known answer) after an unclear Whop answer
_DOWN = {"until": 0.0}    # Whop's last answer was unclear: until then routine re-checks probe one at a time
_PROBE = threading.Lock()
_SLOTS = threading.BoundedSemaphore(WHOP_PARALLEL)


def _note(msg):
    LAST_ERRORS.append(f"{time.strftime('%H:%M:%S')} {msg}")
    del LAST_ERRORS[:-10]


def _apple(cookie_value):
    """apple_purchase for the cookie of someone who subscribed with Apple, None for every other one (they never import it)."""
    if not isinstance(cookie_value, str) or not cookie_value.startswith("apple."):
        return None
    import apple_purchase
    return apple_purchase


def cookie_valid(cookie_value):
    """True for a signed, unexpired session cookie - the same first check session() makes, with no Whop call (the
    server's signed-out landing page uses it)."""
    if (demo := _demo(cookie_value)):
        return bool(demo.user_of(cookie_value))
    if _apple(cookie_value):
        return bool(_apple(cookie_value).user_of(cookie_value))
    return _open(cookie_value) is not None


def cookie_user(cookie_value):
    """The user a signed, unexpired session cookie names, or None. No Whop call: it says who, never whether they have paid."""
    if (demo := _demo(cookie_value)):
        return demo.user_of(cookie_value)
    if _apple(cookie_value):
        return _apple(cookie_value).user_of(cookie_value)
    return (_open(cookie_value) or {}).get("u")


def cookie_refused(cookie_value):
    """True for a signed, unexpired session cookie that carries Whop's own "no membership on this account". No Whop call: whoever
    needs the answer of right now asks session() after it."""
    if (demo := _demo(cookie_value)):
        return not demo.user_of(cookie_value)
    if _apple(cookie_value):
        return _apple(cookie_value).refused(cookie_value)
    s = _open(cookie_value)
    return s is not None and not s.get("ok", False)


def _changed(s):
    # A newer decision from another tab or device must take precedence.
    with _LOCK:
        latest = _ACCESS_CACHE.get(s["u"])
    return latest and latest[0] >= s.get("chk", 0) and latest[1] != s.get("ok", False)


def checkout_status(cookie_value, user_id):
    """Return a current yes, or ask Whop. No signed or cached denial alone can clear checkout."""
    s = _open(cookie_value)
    if not s or s.get("u") != user_id:
        return None
    paid = bool(s.get("ok"))
    if paid and time.time() - s.get("chk", 0) < PAID_RECHECK_S and not _changed(s):
        return True
    began = time.time()
    if ask_now(user_id, last_known=paid) is None:
        return None
    return checked_since(user_id, began)


def session(cookie_value):
    """-> {'user', 'name', 'ok'} for a valid session cookie, else None; 'first' = the first word of the member's real name, there only
    when the sign-in found one ('name' is the username). Re-checks access every PAID_RECHECK_S seconds.
    After a CLEAR answer from Whop newer than the cookie's own check, 'renew' = (new cookie value, max-age s) carrying
    that answer and its time (2026-10-13 audit: 'chk' was never refreshed, so after a restart a member signed in more than
    five minutes ago was re-checked with Whop on every request); the caller re-issues the cookie. A yes also moves the end of the sign-in
    to STAY_DAYS after that answer; a no leaves it where it was."""
    if (demo := _demo(cookie_value)):
        return demo.session(cookie_value)
    if _apple(cookie_value):
        return _apple(cookie_value).session(cookie_value)
    s = _open(cookie_value)
    if s is None:
        return None
    ok = s.get("ok", False)
    out = {"user": s["u"], "name": s.get("n", "")}
    if s.get("f"):
        out["first"] = s["f"]
    changed = _changed(s)
    if changed or time.time() - s.get("chk", 0) >= PAID_RECHECK_S or not ok:
        ok = has_access(s["u"], last_known=s.get("ok"))
        if _open(cookie_value) is None:
            return None                         # logout, deletion or expiry during a slow provider response
        with _LOCK:
            hit = _ACCESS_CACHE.get(s["u"])
            unclear = s["u"] in _UNCLEAR
        if hit and not unclear and hit[0] >= s.get("chk", 0):
            ok = hit[1]                          # a later check may already have superseded our answer
            changed = ok != s.get("ok", False)
        if hit and not unclear and hit[1] == ok and (int(hit[0]) > s.get("chk", 0) or changed):
            new = dict(s, chk=int(hit[0]), ok=bool(ok))
            if stay_on():                     # the end counts from Whop's answer: parallel requests sign the same cookie
                new.update(i=_sid(s), **({"exp": max(s["exp"], int(hit[0]) + STAY_DAYS * 86400)} if ok else {}))
            out["renew"] = (_sign(new), max(0, int(new.get("exp", 0) - time.time())))
        elif unclear and ok and s.get("ok") and stay_on() and s["exp"] - time.time() < 86400:
            # Whop gives no answer and the sign-in is about to run out: an outage signs nobody out. 'chk' stays, so Whop is still asked.
            end = int(time.time()) + GRACE_DAYS * 86400
            out["renew"] = (_sign(dict(s, i=_sid(s), exp=end)), GRACE_DAYS * 86400)
    out["ok"] = ok
    return out
