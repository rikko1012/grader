"""Who sent a buyer, when it was Whop or a partner: then a plan button ends on Whop's own checkout, not on our form (Dec 24, 2026).

An affiliate's link (whop.com/...?a=<their name>) leaves its credit in a cookie that only whop.com itself can read. Whop's form on our /pay page
runs on other hosts and sends no such credit, so a sale made there would be nobody's. Whop's own page does read it. So /pay (pay.py) hands these
visitors on to the same plan there, with the ad's tags and the code if we have one:
  - "a" stands in an address of ours (propsgrader.com/?a=somebody);
  - they came to us from a page on whop.com. A sign-in with Whop comes back from there as well and says nothing about who sent them, so whoever
    is signed in, or has just failed to sign in, is not counted.
Both are true for one page only, so a cookie keeps it until the browser is closed: the code, or COOKIE's other value VIA for "came from Whop". It is written
by the page they arrive on, never on an answer kept for others, and it goes along to PUBLIC_URL, where the form and the sign-in are.

What this cannot see: somebody who opened a partner's link, closed Whop and later comes to our site by themselves. Nothing they send us says so.
SCOUT_PAY_LINKS=0 (plans.py) is the way to let Whop's page decide for everybody. SCOUT_PAY_REFERRAL=0 = nobody is handed on and no cookie is written."""
import os
import re
from urllib.parse import parse_qs, urlsplit

import whop_auth

COOKIE = "pg_ref"
VIA = "~whop"                                           # no user name on Whop: "~" cannot stand in one
_CODE = re.compile(r"[A-Za-z0-9_.-]{1,255}\Z")          # an affiliate's code is their user name on Whop, 255 characters at most (Whop's docs)


def on():
    """Off with SCOUT_PAY=0 as well: without a form every button leads to Whop anyway."""
    return os.environ.get("SCOUT_PAY_REFERRAL", "1").strip() != "0" and os.environ.get("SCOUT_PAY", "1") != "0"


def _asked(q):
    code = q.get("a")
    if code:                                            # something that is no code still says "somebody's link": Whop's page, without repeating it
        return code if _CODE.match(code) else VIA
    return VIA if q.get("via") == "whop" else None


def _from_whop(handler, q):
    try:
        host = urlsplit(handler.headers.get("Referer") or "").hostname or ""
    except ValueError:
        return False
    return (host == "whop.com" or host.endswith(".whop.com")) and "signin_error" not in q and not handler.cookie(whop_auth.COOKIE)


def of(handler, q):
    """A partner's code, VIA for "came from Whop", or None. The address first, then what this browser was given earlier, then the page it comes from."""
    if not on():
        return None
    kept = handler.cookie(COOKIE) or ""
    return _asked(q) or (kept if kept == VIA or _CODE.match(kept) else None) or (VIA if _from_whop(handler, q) else None)


def tags(ref):
    """What goes along to our other address."""
    return [] if not ref else [("via", "whop")] if ref == VIA else [("a", ref)]


def to_whop(ref, url):
    """What goes along to Whop: the code, unless the owner's own link to the plan already names somebody."""
    return [("a", ref)] if ref and ref != VIA and "a" not in parse_qs(urlsplit(url).query) else []


def cookies(handler, q):
    """[the cookie] for a browser that does not hold this yet, else []."""
    ref = of(handler, q)
    return [f"{COOKIE}={ref}; Path=/; HttpOnly; Secure; SameSite=Lax"] if ref and ref != handler.cookie(COOKIE) else []


def on_page(handler, ctype, cache):
    """cookies() for a page that is being sent: only a page, never one that a shared cache keeps, never the owner's. /pay/done is no arrival: a bank's
    step can come back to it by way of Whop."""
    if not str(ctype).startswith("text/html") or not ("no-store" in cache or "no-cache" in cache) or getattr(handler, "command", "GET") == "POST":
        return []
    path, _, query = handler.path.partition("?")
    if path == "/pay/done" or path.startswith(("/admin", "/api/")) or not ("a=" in query or "whop.com" in (handler.headers.get("Referer") or "")):
        return []
    return cookies(handler, {k: v[0] for k, v in parse_qs(query).items()})
