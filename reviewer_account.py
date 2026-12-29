"""A separately provisioned, non-admin demo membership, one private workspace per installation.

No self-registration. An operator provisions the verifier, never a password, in reviewer_account.json.
Removing/rotating it or setting SCOUT_REVIEWER_ACCOUNT=0 denies access. The server runs a single
ThreadingHTTPServer. A restart ends pending forms and active grants, not the installation's workspace.
"""
from __future__ import annotations

from collections import OrderedDict, deque
from hashlib import pbkdf2_hmac, sha256
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
import hmac
import html
import json
import os
import re
import secrets
import threading
import time

import whop_auth as auth

PATH = "/account/demo"
REAUTH = PATH + "?reauth=delete"
INSTALL = "pg_demo_install"
CONFIG = Path(__file__).with_name("reviewer_account.json")
INSTALL_S = 30 * 86400
SESSION_S = 2 * 3600
MAX_S = 12 * 3600
FORM_S = 900
MAX_BODY = 1024
_LOCK = threading.Lock()
_CPU = threading.BoundedSemaphore(1)
_REVISION = None
_GRANTS = {}              # installation -> (sign-in id, verifier revision, absolute deadline)
_FORMS = OrderedDict()    # one-use anti-CSRF values, never passwords or session cookies
_TRIES = deque()          # at most 40 entries, only a digest of the client address


def is_user(user):
    return isinstance(user, str) and re.fullmatch(r"demo_[a-f0-9]{32}", user) is not None


def is_cookie(value):
    """Routing only. Authentication always requires the signed value AND a live grant."""
    return isinstance(value, str) and value.startswith("demo.")


def _load_settings():
    if not auth.enabled() or os.getenv("SCOUT_REVIEWER_ACCOUNT", "1").strip().lower() not in ("1", "true", "on", "yes"):
        return None
    try:
        with CONFIG.open("rb") as f:
            raw = f.read(1025)
        if len(raw) > 1024:
            return None
        doc = json.loads(raw.decode("utf-8-sig"))
        if (not isinstance(doc, dict) or set(doc) != {"version", "username", "salt", "verifier"}
                or type(doc["version"]) is not int or doc["version"] != 1 or doc["username"] != "play-review"
                or not re.fullmatch(r"[a-fA-F0-9]{32}", doc["salt"])
                or not re.fullmatch(r"[a-fA-F0-9]{64}", doc["verifier"])):
            return None
        return bytes.fromhex(doc["salt"]), bytes.fromhex(doc["verifier"]), sha256(raw).digest()
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def _settings():
    global _REVISION
    settings = _load_settings()
    revision = settings[2] if settings else None
    with _LOCK:
        if _REVISION != revision:
            # Rolling back a verifier must not restore the grants it previously issued.
            _GRANTS.clear()
            _FORMS.clear()
            _REVISION = revision
    return settings


def enabled():
    return _settings() is not None


def _payload(value, field):
    if not isinstance(value, str) or len(value) > 1024:
        return None
    raw = auth._unsign(value)
    if not isinstance(raw, dict) or set(raw) != {field}:
        return None
    data = raw[field]
    return data if isinstance(data, dict) and is_user(data.get("u")) else None


def content(value):
    """Signed identity only for logout and account deletion. No authorization decision here."""
    data = _payload(value[5:], "review_session") if is_cookie(value) else None
    if (data and set(data) == {"u", "i", "at", "exp"} and isinstance(data["i"], str)
            and re.fullmatch(r"[a-f0-9]{48}", data["i"])
            and type(data["at"]) is int and type(data["exp"]) is int):
        return data
    return None


def _install(user):
    stamp = auth._sign({"review_install": {"u": user, "until": int(time.time()) + INSTALL_S}})
    return f"{INSTALL}={stamp}; Max-Age={INSTALL_S}; Path=/; Secure; HttpOnly; SameSite=Lax"


def forget_install():
    return f"{INSTALL}=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Lax"


def _device(value):
    data = _payload(value, "review_install")
    if data and type(data.get("until")) is int and time.time() < data["until"]:
        return data["u"]
    return None


def matches_install(value, install):
    s = content(value)
    return bool(s and s["u"] == _device(install))


def _ticket(user, grant, now):
    sid, _, deadline = grant
    end = min(now + SESSION_S, deadline)
    # The signed envelope is deliberately not a Whop claim, even if the prefix is removed.
    s = {"u": user, "i": sid, "at": deadline - MAX_S, "exp": end}
    return "demo." + auth._sign({"review_session": s}), end - now


def _available(user):
    # A deleted workspace is never reused, even if a copy of an old install marker survives.
    import account_delete
    return account_delete.was_deleted(user) is False


def revoke(value):
    s = content(value)
    if s:
        with _LOCK:
            old = _GRANTS.get(s["u"])
            if old and old[0] == s["i"]:
                del _GRANTS[s["u"]]


def session(value):
    s = content(value)
    now = int(time.time())
    if not s or not s["at"] <= now < s["exp"] <= s["at"] + MAX_S:
        return None
    settings = _settings()
    if not settings or not _available(s["u"]):
        revoke(value)
        return None
    with _LOCK:
        grant = _GRANTS.get(s["u"])
        if not grant or grant[0] != s["i"]:
            return None
        if grant[1] != settings[2] or grant[2] != s["at"] + MAX_S:
            del _GRANTS[s["u"]]
            return None
    result = {"user": s["u"], "ok": True, "name": "Prop Grader Demo",
              "billing_provider": "demo", "reviewer": True}
    if auth.stay_on() and s["exp"] - now < SESSION_S // 2 and s["exp"] < grant[2]:
        result["renew"] = _ticket(s["u"], grant, now)
    return result


def user_of(value):
    return (session(value) or {}).get("user")


def _reserve(ip):
    # Invalid usernames and valid usernames cost the same work. Concurrent PBKDF2 is bounded
    # separately so it cannot monopolize the server at the expense of ordinary members.
    key, now = sha256(ip.encode()).digest(), time.monotonic()
    with _LOCK:
        while _TRIES and _TRIES[0][0] <= now - 60:
            _TRIES.popleft()
        if len(_TRIES) >= 40 or sum(k == key for _, k in _TRIES) >= 6:
            return None
        attempt = [now, key]
        _TRIES.append(attempt)
        return attempt


def _check(name, password, settings):
    digest = pbkdf2_hmac("sha256", password.encode("utf-8"), settings[0], 600000)
    return hmac.compare_digest(digest, settings[1]) and hmac.compare_digest(name.encode("utf-8"), b"play-review")


def _scope(user, raw, path, settings):
    return user, sha256((raw or "").encode()).digest(), path, settings[2]


def _new_form(scope):
    nonce = secrets.token_urlsafe(32)
    with _LOCK:
        if len(_FORMS) >= 1024:
            _FORMS.popitem(last=False)
        _FORMS[nonce] = (scope, time.monotonic() + FORM_S)
    return nonce


def _consume(nonce, scope):
    with _LOCK:
        old = _FORMS.pop(nonce, None)
    return bool(old and old[0] == scope and time.monotonic() < old[1])


_STYLE = """
@font-face{font-family:Inter;font-weight:400 700;font-display:swap;src:url(/v3/font/inter-latin.woff2) format("woff2")}
@font-face{font-family:Manrope;font-weight:500 800;font-display:swap;src:url(/v3/font/manrope-latin.woff2) format("woff2")}
:root{color-scheme:dark;--bg:#0c0e11;--pane:#15181d;--ink:#f3f5f7;--mut:#b2bdca;--line:#3e4754;--blue:#8bceff;--err:#ffb8b6}
@media(prefers-color-scheme:light){:root{color-scheme:light;--bg:#f6f7f9;--pane:white;--ink:#0e1320;--mut:#485260;--line:#929daa;--blue:#0667a9;--err:#ac2524}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:400 15px/1.5 Inter,system-ui,sans-serif}
main{max-width:470px;margin:auto;padding:clamp(16px,9vh,92px) 16px 36px;overflow-wrap:anywhere}
.brand{display:flex;align-items:center;gap:10px;font:800 19px Manrope,system-ui,sans-serif}
img{border-radius:9px}h1{font:800 clamp(26px,6vw,34px)/1.2 Manrope,system-ui,sans-serif;letter-spacing:-.03em;margin:24px 0 8px}
p{margin:0 0 16px;color:var(--mut)}form{background:var(--pane);padding:20px;border-radius:18px;border:1px solid var(--line)}
label{display:block;font-weight:600}input,button{display:block;width:100%;min-height:48px;font:inherit;font-size:16px;border-radius:11px}
input:not([type=hidden]){margin:6px 0 17px;border:1px solid var(--line);background:var(--bg);color:var(--ink);padding:9px 12px}
input[type=hidden]{display:none}button{border:0;background:#69bdff;color:#071621;font-weight:700;cursor:pointer;padding:10px}
a{color:var(--blue);display:inline-flex;align-items:center;margin-top:8px;min-height:48px;text-underline-offset:3px;font-weight:600}
[role=alert]{color:var(--err)}:focus-visible{outline:3px solid var(--blue);outline-offset:3px}
"""


def _screen(h, status, message="", *, scope=None, marker=None):
    reauth = h.path == REAUTH
    android = "PropGraderAndroid/" in (h.headers.get("User-Agent") or "")
    back = "/?account=delete" if reauth else "/__pg_android/return" if android else "/"
    action = REAUTH if reauth else PATH
    label = "Confirm demo sign-in" if reauth else "Demo sign-in"
    note = ("Sign in again to return to the deletion page for this demo workspace." if reauth else
            "Use your demo credentials to explore the full research board. Picks and settings stay separate from other accounts.")
    error = f'<p role="alert">{html.escape(message)}</p>' if message else ""
    form = ""
    if scope is not None:
        form = f"""<form method="post" action="{action}" autocomplete="off">
<input type="hidden" name="csrf" value="{_new_form(scope)}">
<label for="user">Demo username</label>
<input id="user" name="username" required maxlength="64" autocapitalize="none" spellcheck="false" autocomplete="username">
<label for="pass">Password</label>
<input id="pass" name="password" required type="password" maxlength="192" autocomplete="current-password">
<button type="submit">{'Confirm sign-in' if reauth else 'Open demo board'}</button>
</form>"""
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{label} · Prop Grader</title>
<style>{_STYLE}</style></head><body><main id="pg-demo">
<div class="brand"><img alt="" width="34" height="34" src="/favicon-96.png">Prop Grader</div>
<h1>{label}</h1><p>{note}</p>{error}{form}
<a href="{back}">{'Back to account deletion' if reauth else 'Back to Prop Grader'}</a>
</main></body></html>"""
    headers = {"Cache-Control": "private, no-store", "Referrer-Policy": "same-origin",
               "X-Robots-Tag": "noindex, nofollow", "X-Frame-Options": "DENY",
               "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; font-src 'self'; "
                                          "img-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"}
    if marker:
        headers["Set-Cookie"] = marker
    if status == 429:
        headers["Retry-After"] = "60"
    return h.send(status, body.encode(), "text/html; charset=utf-8", headers)


def _safe(h, post):
    import smoke_ns
    if (h.path not in (PATH, REAUTH) or h.authed(None) or h.load_test() or smoke_ns.active()
            or h.headers.get("Authorization") or h.headers.get("X-Admin-Token")):
        return False
    expected = urlsplit(auth.public_url())
    if (expected.scheme != "https" or not expected.hostname or expected.username or expected.password
            or len(h.headers.get_all("Host", [])) != 1 or h.headers.get("Host", "").lower() != expected.netloc.lower()
            or h.headers.get("X-Forwarded-Proto", "https").lower() != "https"):
        return False
    if post:
        return (h.headers.get_all("Origin", []) == ["https://" + expected.netloc]
                and h.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin")
    return not h.headers.get_all("Origin") or h.headers.get_all("Origin") in (
        ["https://" + expected.netloc], ["https://appassets.androidplatform.net"])


def _read(h, n):
    if (not 0 < n <= MAX_BODY or h.headers.get_all("Transfer-Encoding") or
            h.headers.get_all("Content-Length", []) != [str(n)] or
            (h.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded"):
        return None
    try:
        raw = h.rfile.read(n)
        if len(raw) != n:
            return None
        pairs = parse_qsl(raw.decode("utf-8"), strict_parsing=True, keep_blank_values=True, errors="strict", max_num_fields=3)
    except (UnicodeError, ValueError, OSError):
        return None
    data = dict(pairs)
    if (set(data) != {"username", "password", "csrf"} or len(data["username"]) > 64
            or len(data["password"]) > 192 or not re.fullmatch(r"[A-Za-z0-9_-]{43}", data["csrf"])):
        return None
    return data


def _handle(h, n):
    post = n is not None
    close = getattr(h, "close_connection", False)
    if post:
        h.close_connection = True                 # early denials never pass an unread body to another request
    if not _safe(h, post):
        return _screen(h, 403, "Open demo sign-in from Prop Grader and try again.")
    settings = _settings()
    if not settings:
        return _screen(h, 503, "Demo sign-in is unavailable. Try again later.")
    raw = h.cookie(auth.COOKIE)
    user = _device(h.cookie(INSTALL))
    reauth = h.path == REAUTH
    current = user_of(raw) if is_cookie(raw) else None
    if (raw and not is_cookie(raw)) or (current and not reauth):
        return _screen(h, 409, "An account is already signed in. Sign out before using a different account.")
    if reauth and (not current or user != current):
        return _screen(h, 409, "The demo account changed. Return to the app and sign in again.")
    if user and not _available(user):
        user = None
    if not user and reauth:
        return _screen(h, 409, "This demo workspace is no longer available.")
    if not user:
        user = "demo_" + secrets.token_hex(16)
        return _screen(h, 403 if post else 200, "Your form expired. Try again." if post else "",
                       scope=_scope(user, raw, h.path, settings), marker=_install(user))
    scope = _scope(user, raw, h.path, settings)
    if not post:
        return _screen(h, 200, scope=scope)
    data = _read(h, n)
    if data is None:
        return _screen(h, 400, "Please fill in both fields and try again.", scope=scope)
    h.close_connection = close
    if not _consume(data["csrf"], scope):
        return _screen(h, 403, "Your form expired. Try again.", scope=scope)
    if not _CPU.acquire(blocking=False):
        return _screen(h, 429, "Too many sign-in attempts. Wait a minute and try again.", scope=scope)
    try:
        attempt = _reserve(h.client_ip())
        if not attempt:
            return _screen(h, 429, "Too many sign-in attempts. Wait a minute and try again.", scope=scope)
        accepted = _check(data["username"], data["password"], settings)
        if accepted:
            with _LOCK:
                attempt[1] = None            # counts against CPU budget, not failures on a shared network
    finally:
        _CPU.release()
    if not accepted:
        return _screen(h, 401, "Check your demo username and password and try again.", scope=scope)
    if settings != _settings() or not _available(user):
        return _screen(h, 409, "This sign-in changed. Open the demo again.")
    now = int(time.time())
    previous = content(raw) if reauth else None
    grant = (secrets.token_hex(24), settings[2], now + MAX_S)
    with _LOCK:
        for uid in list(_GRANTS):
            if _GRANTS[uid][2] <= now:
                del _GRANTS[uid]
        if settings[2] != _REVISION:
            grant = None
        elif reauth and (not previous or user not in _GRANTS or _GRANTS[user][0] != previous["i"] or previous["exp"] <= now):
            grant = None
        elif user not in _GRANTS and len(_GRANTS) >= 256:
            grant = None
        else:
            _GRANTS[user] = grant
    if not grant:
        return _screen(h, 409, "Please return to the app and try again.")
    value, ttl = _ticket(user, grant, now)
    return h.redirect("/?account=delete" if reauth else "/#/board", [auth.set_cookie(value, ttl), _install(user)])


def handle_get(h):
    return _handle(h, None)


def handle_post(h, n):
    return _handle(h, n)
