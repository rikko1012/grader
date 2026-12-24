"""The pay page: /pay holds Whop's own checkout form inside our look, /pay/done is where Whop sends people back (Dec 23, 2026).

    GET /pay?plan=weekly|monthly|yearly[&from=app|site][&utm_...]      the plan on top, Whop's form under it
    GET /pay/done?plan=&from=&status=&payment=                         what happened, in words

Nobody gets in here. Whoever paid signs in with Whop (/auth/login), and whop_auth asks Whop itself, as before. The words name the email
they paid with: the form asks for nothing else, and Whop finds or makes the buyer's account by it. The address of
/pay/done only picks the words: nothing in it is trusted, stored or printed back. Card details go to Whop's own frames and never reach
this server. The pages are the same bytes for everybody, built once: no account or price API is read. One thing is asked before the form
goes out: a visitor who is signed in and whose plan runs gets the way to the board instead, so nobody pays for a second plan by mistake.
Nor does somebody whose renewal failed: Whop keeps trying their plan for days, and they get the way to their card there.
That can only be asked where the sign-in cookie is sent, so /pay on any other address of ours goes to the same page on PUBLIC_URL first.

Every Weekly, Monthly and Yearly button of the site leads here since Dec 23, 2026 (plans.button_url), and it is the main button of the app's
plan step. Whop's own page of the same plan stays under the form, and in the app right under the main button.

The switches, all read per request (no deploy needed):
  SCOUT_PAY_LINKS=0   the site's plan buttons lead straight to Whop's checkout again; this page stays.
  SCOUT_PAY=0         no form anywhere: the buttons lead to Whop again, and whoever still opens /pay (a tab from before) is handed on to the same
                      plan on Whop. /pay/done keeps answering, because somebody may be at their bank with a payment running at that moment.
  SCOUT_PAY_WHY=0     the page without its reasons (owner 2026-12-24, a paywall guide: say what it does, who says so, and the way out beside
                      the price): "Join Prop Grader." and the plans alone, as before.
  SCOUT_PAY_APP=0     no form inside the iPhone app; the browser keeps it. SET THIS WHILE APPLE REVIEWS THE APP: Apple's rules do not clearly
                      allow another company's payment form there. The app's plan step then offers Whop's page in the phone's browser alone, and
                      /pay opened inside the app is handed on to it. On by default since Dec 23, 2026 (owner: they can pay through the app, but
                      we suggest paying on the site).

Whop Pay (a buyer who paid with Whop before finds email, address and card filled in) is part of the form and needs nothing from us. Whop's docs
name one condition for knowing a buyer before the email is typed: "if the browser permits cross-site cookies". Safari and the iPhone app do not
permit them by default, so expect the ordinary form there. Nobody here has seen a recognised buyer: it takes one, and this page was checked signed out.

The Whop Pixel (an ad on Whop is credited with the sale by it) runs on the home page and links its visitor to whop.com by itself, but not to a page
of ours. So our own button hands the visitor's id over (?wuid=, landing_v3.PIXEL_PAY), web/pay/pay.js puts it where the pixel looks for it and takes
it out of the address, and the form loads the pixel (its default). Never in the app, and never with Global Privacy Control or Do Not Track.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import threading
from contextlib import contextmanager
from functools import lru_cache
from urllib.parse import parse_qs, urlencode, urlsplit

import iphone_welcome
import plans
import whop_auth

PATHS = ("/pay", "/pay/done")
TAGS = ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content")      # the ad's own, the only ones web/pay/pay.js hands on
LOGIN, BOARD = "/auth/login?next=%2F%23%2Fboard", "/#/board"
MEMBERSHIPS = "https://whop.com/@me/settings/memberships"        # the buyer's own page, as Whop's docs give it
SHORT = {"week": "/wk", "month": "/mo", "year": "/yr"}
ELSEWHERE = {"app": "Finish in your browser"}                     # the app hands every other site to the phone's own browser, Safari or not
OVER = {"app": "Start again in your browser"}                     # under a form that is open: the link leads to a new checkout, not to a bank's question
SELLER = "Billed by Whop as 1Time Esports."                       # the store's name on Whop's own form; Whop's docs: most card statements show it after "WHOP*"
WHY = ("Grade, projection and chance on player props", "Lines compared across apps and sportsbooks",
       "Slips built for you, or build your own")
INLINE = {"__FONT_HEAD__": ("tour/font-head.woff2", "font/woff2"), "__FONT_BODY__": ("tour/font-body.woff2", "font/woff2"),
          "__GRAIN__": ("tour/grain.png", "image/png"), "__MARK__": ("tour/mark.webp", "image/webp")}
FILES = {"/pay": ("pay/pay.html", "pay/pay.css", "pay/pay.js"), "/pay/done": ("pay/done.html", "pay/pay.css")}

# What the form needs from our page: the production column of Whop's own table ("Content security policy",
# docs.whop.com/elements/latest/getting-started, read Dec 23, 2026 at package 1.10.0). Its two pixel rows (PIXEL) are added only where the
# page asks for the pixel. The table names no form-action, so none is set on that page. The docs add that the
# wallets' own scripts can ask for more: on a desktop browser Apple's asks for its own font, so that host is in font-src as well.
WHOP_CSP = {
    "script-src": "https://cdn.whop.com https://pay.google.com https://applepay.cdn-apple.com https://js.braintreegateway.com "
                  "https://assets.braintreegateway.com https://www.paypal.com https://c.paypal.com https://cdn.plaid.com",
    "frame-src": "https://cdn.whop.com https://checkout.paypal.com https://assets.braintreegateway.com https://www.paypal.com "
                 "https://cdn.plaid.com",
    "connect-src": "https://api.whop.com https://pay.google.com https://google.com https://account.google.com https://www.google.com "
                   "https://api.basistheory.com https://payments.braintree-api.com https://api.braintreegateway.com "
                   "https://api-m.paypal.com https://www.paypal.com https://production.plaid.com",
    "img-src": "https://www.paypalobjects.com",
    "font-src": "https://applepay.cdn-apple.com",
}
PIXEL = {"script-src": "https://t.whop.tw", "connect-src": "https://t.whop.tw"}
# Whop's docs name no Permissions-Policy. (Left to the browser's default on purpose: storage-access and publickey-credentials-get, with which the
# form recognises a buyer and offers a passkey.) Every other page of ours answers payment=(); here the page and the frames in that table
# may ask for a payment sheet, and nothing else is let in.
PERMISSIONS = ('geolocation=(), microphone=(), camera=(), payment=(self "https://cdn.whop.com" "https://pay.google.com" '
               '"https://www.paypal.com" "https://checkout.paypal.com")')

_LOCK = threading.Lock()
_PAYMENT = re.compile(r"pay_[A-Za-z0-9]{6,64}\Z")
_VISITOR = re.compile(r"wuid_[A-Za-z0-9_-]{1,128}\Z")              # the Whop Pixel's own form of a visitor id
_ICONS = {"succeeded": '<path d="m5 12.500 4.500 4.500L19 7.500"/>', "ready": '<path d="m5 12.500 4.500 4.500L19 7.500"/>', "member": '<path d="m5 12.500 4.500 4.500L19 7.500"/>', "pending": '<path d="M12 6.500V12l3.500 2.500"/><circle cx="12" cy="12" r="8.500"/>',
          "failed": '<path d="M12 6.500v6.500M12 17v.1"/>', "due": '<path d="M12 6.500v6.500M12 17v.1"/>', "canceled": '<path d="m7 7 10 10M17 7 7 17"/>',
          "confirm": '<rect x="6" y="11" width="12" height="8.500" rx="2.500"/><path d="M8.500 11V8.300a3.500 3.500 0 0 1 7 0V11"/>',
          "unknown": '<path d="M9.200 9.300a2.900 2.900 0 1 1 4 2.700c-.8.4-1.200.9-1.200 1.800M12 17.200v.1"/>'}
OUT = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7.500 16.500 16.500 7.500M9 7.500h7.500V15"/></svg>'


def on() -> bool:
    """Is there a form? SCOUT_PAY=0: /pay hands on to Whop's own page. /pay/done does not ask this. plans.pay_links_on() reads the same switch."""
    return os.environ.get("SCOUT_PAY", "1") != "0"


def on_in_app() -> bool:
    """Is there a form inside the iPhone app? Yes, unless SCOUT_PAY_APP=0: needed while Apple reviews the app. Then the app's plan step offers
    Whop's page alone, in the phone's own browser."""
    return on() and os.environ.get("SCOUT_PAY_APP", "1").strip() != "0"


def why_on() -> bool:
    return os.environ.get("SCOUT_PAY_WHY", "1").strip() != "0"


def _why() -> dict:
    """What the page says beside the plans. Words the app does today, no result and no promise; the rating is the whole store's, with its day
    (seo.WHOP_RATING, as on the home page); the difference between Yearly and Monthly is counted from the prices the page prints."""
    if not why_on():
        return {"__HEAD__": "Join Prop Grader.", "__WHY__": "", "__LESS__": "", "__ANYTIME__": "", "__SOURCE__": ""}
    import landing_multi3
    proof = landing_multi3.whop_proof()
    rate = source = ""
    if proof:
        average, reviews, day = (html.escape(x) for x in proof)
        rate = f'    <p class="rate"><b>{average}</b> out of 5 from <b>{reviews}</b> reviews on Whop</p>\n'
        source = f"  <p>{landing_multi3.PROOF_FOR} Read {day}.</p>\n"
    points = "".join(f"<li>{x}</li>" for x in WHY)
    less = 12 * plans.get("monthly").price_cents - plans.get("yearly").price_cents
    return {"__HEAD__": "<span>See the grade before you pick.</span>", "__WHY__": f'{rate}    <ul class="why">{points}</ul>\n',
            "__LESS__": f' <span class="less">Yearly is {plans.money(less)} less than 12 months of Monthly.</span>' if less > 0 else "",
            "__ANYTIME__": " · cancel any time", "__SOURCE__": source}


def open_to(user_agent) -> bool:
    """Is there a form for this visitor?"""
    return on_in_app() if iphone_welcome.APP_UA.search(user_agent or "") else on()


REF_COOKIE, REF_DAYS = "pg_from", 60                             # as long as Whop itself remembers an affiliate
_CODE = re.compile(r"[A-Za-z0-9_.\-]{1,64}")
_WHOP = re.compile(r"https://(?:[a-z0-9\-]+\.)*whop\.com(?:[/:?#]|$)", re.I)


def referral(handler, q=None):
    """Who sent this visitor: an affiliate's code (?a=, now or on an earlier page), "" = Whop, None = nobody we know of. An affiliate's link
    leaves its code in a cookie of whop.com that the form on our page cannot send, so the affiliate would get nothing for the sale (found
    Dec 24, 2026). Whoever comes that way pays on Whop's own page, which reads it."""
    q = q or {}
    if _CODE.fullmatch(q.get("a") or ""):
        return q["a"]
    if q.get("via") == "whop":
        return ""
    kept = handler.cookie(REF_COOKIE) or ""
    if kept.startswith("a:") and _CODE.fullmatch(kept[2:]):
        return kept[2:]
    return "" if kept == "whop" or _from_whop(handler, q) else None


def _from_whop(handler, q) -> bool:
    """Does this request come from a page on whop.com? Coming back from Whop's sign-in does too, and is not being sent by Whop: then the sign-in
    cookie is there, or the address says why it failed."""
    return bool(_WHOP.match(handler.headers.get("Referer") or "")) and not handler.cookie(whop_auth.COOKIE) and "signin_error" not in q


def _along(ref) -> list:
    """Who sent them, for our other address: a cookie stays on its own."""
    return [] if ref is None else [("a", ref)] if ref else [("via", "whop")]


def referral_login(handler, q):
    """(what the way to the member address's sign-in carries, the cookies it writes there): the buttons a visitor sees after signing in are on that address."""
    ref = referral(handler, q) if on() else None
    value = None if ref is None else "a:" + ref if ref else "whop"
    return urlencode(_along(ref)), [_cookie(value)] if value and handler.cookie(REF_COOKIE) != value else []


def _cookie(value) -> str:
    return f"{REF_COOKIE}={value}; Path=/; Max-Age={REF_DAYS * 86400}; HttpOnly; SameSite=Lax" + ("; Secure" if os.environ.get("PUBLIC_URL", "").startswith("https://") else "")


def referral_cookie(handler):
    """The Set-Cookie that remembers it, or None when there is nothing new."""
    if not on():
        return None
    u = urlsplit(handler.path)
    if u.path.startswith(("/api/", "/admin", "/auth/", "/pay")):
        return None
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    code = q.get("a") or ""
    if _CODE.fullmatch(code):
        value = "a:" + code
    elif _from_whop(handler, q) and not (handler.cookie(REF_COOKIE) or "").startswith("a:"):      # a name says more
        value = "whop"
    else:
        return None
    if handler.cookie(REF_COOKIE) == value:
        return None
    return _cookie(value)


def asked_in_app(handler, path, q):
    """'/pay' or '/pay/done' when the iPhone app asks for its own front address with ?pay=, else None. The app draws a bar of its own ("Back"
    and a menu with "Sign out and clear website data") over every address but "/": the owner saw it over the payment form (Dec 24). So in the app
    this page lives at /?pay=<plan>, and the page brings its own Back."""
    if path != "/" or not q.get("pay") or not iphone_welcome.APP_UA.search(handler.headers.get("User-Agent") or ""):
        return None
    if q["pay"] == "done":
        return "/pay/done"
    q.setdefault("plan", q["pay"])                                  # a plan picked on the page is in the address too, and counts more
    return "/pay"


def _app_address(path, q) -> str:
    done, plan = path == "/pay/done", plan_key(q.get("plan"))
    rest = [(k, v) for k, v in q.items() if k not in ("pay", "plan")]
    return "/?" + urlencode([("pay", "done"), ("plan", plan), *rest] if done else [("pay", plan), *rest])


def plan_key(raw) -> str:
    """One of the three plans on sale. Anything else in the address is monthly."""
    key = str(raw or "").strip().lower()
    return key if key in plans.DEFAULT_SHOWN else plans.FEATURED


def place(user_agent, came_from) -> str:
    """'app' inside our iPhone app, 'away' in a browser on the way back to the app, 'site' anywhere else."""
    if iphone_welcome.APP_UA.search(user_agent or ""):
        return "app"
    return "away" if came_from == "app" else "site"


def outcome(status, payment) -> str:
    """Which words /pay/done shows. Whop appends succeeded, failed or canceled; any other status with a payment is still pending."""
    s = str(status or "").strip().lower()
    if s in ("succeeded", "failed", "canceled"):
        return s
    if s == "cancelled":
        return "canceled"
    if s in ("pending", "processing") or (re.fullmatch(r"[a-z_]{3,40}", s) and _PAYMENT.match(str(payment or ""))):
        return "pending"
    return "unknown"


def _plan_rows():
    rows = []
    for key in plans.DEFAULT_SHOWN:
        p = plans.get(key)
        rows.append({"key": key, "label": p.label, "plan": p.plan_id, "url": plans.checkout(key), "tag": plans.money(p.price_cents) + SHORT[p.period],
                     "price": plans.price_text(p), "renews": plans.terms(p)})
    return rows


def _own(plan, where) -> str:
    """This page again with the same plan. A browser that came from the app keeps knowing that."""
    return "/pay?plan=" + plan + ("&amp;from=app" if where != "site" else "")


def panel(state, plan, where, form=True) -> str:
    """The words for one outcome, the same on /pay (the form just finished) and on /pay/done. Without a form to go back to, the way on is
    the same plan on Whop's own page."""
    url, elsewhere = plans.checkout(plan).replace("&", "&amp;"), ELSEWHERE.get(where, "Finish on Whop")
    signin = ("Sign in with Whop", LOGIN, "")
    there = (elsewhere, url, OUT)
    back = _own(plan, where) + "#form"                             # they were just told how it ended: web/pay/pay.js opens the form without asking
    tries = [("Try again", back, ""), there] if form else [there]
    if state == "succeeded" and where == "away":
        title, text, links = "You're in.", "Go back to the Prop Grader app and sign in with the email you paid with.", [("Open it in this browser", LOGIN, "")]
    else:
        title, text, links = {
            "succeeded": ("You're in.", "Sign in with the email you paid with to open your board.", [signin]),
            "ready": ("You're in.", "You are signed in already, so your board is one tap away.", [("Open your board", BOARD, "")]),
            "pending": ("Your payment is still going through.", "No need to pay again. Once Whop shows it as paid, sign in with the email you used.",
                        [("See it on Whop", MEMBERSHIPS, OUT), signin]),
            "failed": ("That payment did not go through.", "Try again with the same plan, or use another card.", tries),
            "canceled": ("You left before paying.", "Your plan is still here when you want it.", tries),
            "confirm": ("Your bank wants to confirm it.", "Do that in your browser. Then come back here and sign in with the email you used.",
                        [(ELSEWHERE["app"], url, OUT), signin]),
            "unknown": ("Did you finish paying?", "If you did, sign in with the email you paid with. If not, " + ("go back to the form." if form else "the same plan is on Whop's own page."),
                        [signin, ("Back to the form", back, "") if form else there]),
            "member": ("You already have Prop Grader.", "Your plan is running, so there is nothing to pay here.",
                       [("Open your board", BOARD, ""), ("See your plan on Whop", MEMBERSHIPS, OUT)]),
            "due": ("Your last payment did not go through.", "Update your card on Whop. Your board opens again once the payment is through.",
                    [("Update your card on Whop", MEMBERSHIPS, OUT), ("Open your board", BOARD, "")]),
        }[state]
    title, text = title.replace("'", "’"), text.replace("'", "’")
    # In a browser Whop signs the account in again that it knows there, without a question: it takes a sign-out at Whop to use another.
    first = ('<p class="more">Signed in to Whop with another email? Sign out at <a href="https://whop.com/" target="_blank" rel="noopener">whop.com</a>, '
             'then sign in here with the one you paid with.</p>') if (state, where) == ("succeeded", "site") else ""
    last = f'<p class="more">{SELLER}</p>' if state in ("succeeded", "ready") else ""
    acts = "".join(f'<a class="{"cta" if i == 0 else "alt"}" href="{href}">{label}{icon}</a>' for i, (label, href, icon) in enumerate(links))
    return (f'<div class="end" data-end="{state}"><div class="tag" aria-hidden="true"><span><svg viewBox="0 0 24 24">{_ICONS[state]}</svg></span></div>'
            f'<h1 tabindex="-1">{title}</h1><p>{text}</p>{first}<div class="acts">{acts}</div>{last}</div>')


def _switch(rows, plan, where) -> str:
    """The three plans as three links, so the switch works before (and without) the script."""
    out = []
    for r in rows:
        mine = ' aria-current="true"' if r["key"] == plan else ""
        price, renews = r["price"], "renews " + r["renews"].split()[1]
        out.append(f'<a href="{_own(r["key"], where)}" data-plan="{r["key"]}"{mine}><b>{r["label"]}</b><i></i><small><span>{price}</span><em>{renews}</em></small></a>')
    return "".join(out)


def _policy(script, pixel=False) -> str:
    """The page's own Content-Security-Policy. Our one script is allowed by its hash; without a script there is nothing to allow."""
    rows = {"default-src": "'none'", "base-uri": "'none'", "frame-ancestors": "'none'", "style-src": "'unsafe-inline'",
            "font-src": "data:", "img-src": "'self' data:"}
    if script is None:
        rows["form-action"] = "'none'"
    else:
        digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
        rows["script-src"] = f"'sha256-{digest}'"
        for name, sources in (*WHOP_CSP.items(), *(PIXEL.items() if pixel else ())):
            rows[name] = (rows.get(name, "") + " " + sources).strip()
    return "; ".join(name + " " + sources for name, sources in rows.items())


@lru_cache(maxsize=96)
def _render(path, plan, where, state, form, files, rows_json, pixel=False, why=()):
    """-> (body, headers). Page code first, the data last: nothing inside the data is ever read as a placeholder."""
    files, rows = dict(files), json.loads(rows_json)
    # A browser hashes a script after turning CRLF into LF, so the page is built with LF whatever the checkout has on disk.
    text = {n: files[n].decode("utf-8").replace("\r\n", "\n") for n in FILES[path]}
    page, script = text[FILES[path][0]], text.get("pay/pay.js")
    mine = next(r for r in rows if r["key"] == plan)
    fill = {**dict(why), "/*PAY_CSS*/": text["pay/pay.css"], "/*PAY_JS*/": script or "", "__PLACE__": where, "__PLAN__": plan, "__LOGIN__": LOGIN, "__OUT__": OUT,
            "__SWITCH__": _switch(rows, plan, where), "__TAG__": mine["tag"], "__DUE__": mine["price"], "__WHOP__": mine["url"].replace("&", "&amp;"),
            "__ELSEWHERE__": ELSEWHERE.get(where, "Finish on Whop"), "__OVER__": OVER.get(where, "Finish on Whop"), "__SELLER__": SELLER,
            "__PANEL__": panel(state or "succeeded", plan, where, form), "__ASK__": panel("unknown", plan, where), "__BANK__": panel("confirm", plan, where) if where == "app" else ""}
    for mark, value in fill.items():
        page = page.replace(mark, value)
    for mark, (name, kind) in INLINE.items():
        page = page.replace(mark, "data:" + kind + ";base64," + base64.b64encode(files[name]).decode("ascii"))
    left = re.search(r"__[A-Z][A-Z_]+__|/\*PAY_[A-Z]+\*/", page.replace("__PAY_DATA__", "", 1))
    if left:
        raise ValueError("unfilled pay template: " + left.group(0))
    headers = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "Content-Security-Policy": _policy(script, pixel)}
    if script is not None:
        data = {"place": where, "plan": plan, "plans": rows, "pixel": pixel}
        data = json.dumps(data, ensure_ascii=True, separators=(",", ":"))
        page = page.replace("__PAY_DATA__", data.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e"))
        headers.update({"Permissions-Policy": PERMISSIONS, "Referrer-Policy": "strict-origin-when-cross-origin"})
    return page.encode("utf-8"), headers


@contextmanager
def _only_policy(handler, ours):
    """SCOUT_CSP puts a site-wide policy on every answer. A browser obeys two policies at once and the form would not open, so while
    one of these pages is sent, its own policy is the only one that goes out. No other page's answer passes through here."""
    send = handler.send_header

    def header(name, value):
        if value == ours or not name.lower().startswith("content-security-policy"):
            send(name, value)
    handler.send_header = header
    try:
        yield
    finally:
        del handler.send_header


def _elsewhere(host, plan, q, ref=None):
    """/pay on the address where the sign-in cookie lives, as /auth/login goes there too; None when this is that address, or nobody can
    be signed in. Only what the page itself reads goes along: the plan, that they came from the app, the ad's own tags, the pixel's visitor."""
    try:
        home = whop_auth.member_origin(host) if whop_auth.enabled() else None
    except ValueError:                                            # a PUBLIC_URL nobody can read stops the sign-in, not the pay page
        home = None
    if home:
        return home + "/pay?" + urlencode([("plan", plan), *([("from", "app")] if q.get("from") == "app" else []), *((k, q[k]) for k in TAGS if q.get(k)),
                                          *([("wuid", q["wuid"])] if _VISITOR.match(q.get("wuid") or "") else []),
                                          *_along(ref)])


def _whops_own(plan, q, ref=None):
    """The same plan on Whop's own page, with the ad's tags: where /pay leads while there is no form for this visitor."""
    url = plans.checkout(plan)
    code = [("a", ref)] if ref and "a" not in parse_qs(urlsplit(url).query) else []      # a link the owner put there keeps its own
    tags = urlencode(code + [(k, q[k]) for k in TAGS if q.get(k)])
    return url + ("&" if "?" in url else "?") + tags if tags else url


def _pixel_on():
    import landing_v3                                             # not above: the pay page itself needs nothing of it
    return landing_v3.whop_pixel_on()


def handle_get(handler, srv, path, q, at_front=False):
    where, plan = place(handler.headers.get("User-Agent"), q.get("from")), plan_key(q.get("plan"))
    framed = handler.headers.get("Sec-Fetch-Dest") in ("iframe", "frame")       # our site inside another page: a browser refuses this page there, and Whop's not
    if path == "/pay" and (framed or not open_to(handler.headers.get("User-Agent"))):      # switched off a moment ago, or no form in the app: nobody is left in front of a 404
        return handler.redirect(_whops_own(plan, q, referral(handler, q)))
    ref = referral(handler, q) if path == "/pay" and where != "app" else None
    if path == "/pay" and (home := _elsewhere(handler.headers.get("Host"), plan, q, ref)):
        return handler.redirect(home)
    if where == "app" and not at_front:                           # see asked_in_app; "#form" goes along by itself
        return handler.redirect(_app_address(path, q))
    state = outcome(q.get("status"), q.get("payment")) if path == "/pay/done" else None
    if path == "/pay" and (who := handler.member()):              # the words alone, on the page that has no form and no script
        state = "member" if who.get("ok") else "due" if whop_auth.past_due(who.get("user")) else None
        path = "/pay/done" if state else path
    if path == "/pay" and ref is not None:                        # an affiliate or Whop itself sent them: Whop's page credits the sale
        return handler.redirect(_whops_own(plan, q, ref))
    elif state == "succeeded" and where != "away" and (who := handler.member()) and who.get("ok"):      # signed in here before they paid, and Whop says so too
        state = "ready"
    pixel = path == "/pay" and where == "site" and _pixel_on()
    names, form = (*FILES[path], *(v[0] for v in INLINE.values())), open_to(handler.headers.get("User-Agent"))
    with _LOCK:                                                   # 700 people at once: each page is built once, then only read
        body, headers = _render(path, plan, where, state, form, tuple((n, srv.web_file(n)) for n in names), json.dumps(_plan_rows()), pixel, tuple(_why().items()))
    with _only_policy(handler, headers["Content-Security-Policy"]):
        return handler.send_shared(("page", path, plan, where, state, form, pixel), 200, body, "text/html; charset=utf-8", keep=600, headers=headers)
