"""Membership plans shown on the site: one ordered registry of the Whop checkouts the owner sells (owner Nov 30 2026: "Also add
more subscription options to the site").

Every id, price and period below was read from Whop's own checkout page for each plan on 2026-11-30 (product prod_lrOIT837iGaIE,
"Prop Grader + 1Time Esports Plays · One Membership"). Owner 2026-11-30, later the same day: "7 subscription plans are not needed
3 tops" - the site offers Weekly, Monthly and Yearly only (DEFAULT_SHOWN); the free trial, 3 months, 6 months and Lifetime stay in
the registry for the admin Whop comparison but are offered nowhere. This module is DISPLAY ONLY: who gets in is whop_auth's rule
(PAID_PLANS / PAID_PRODUCTS), which this file never changes. It imports nothing from the repo, so server.py, landing_v3.py and
reviews.py can all read it; the sports pages read the same list through the esports server's /auth/me ("plans").

Switches, read per call (no deploy needed):
  PLANS_SHOW=weekly,monthly,yearly   comma list of the plan keys offered (registry order whatever the order typed; unknown words
                               ignored; unset, empty or no known key -> DEFAULT_SHOWN). The owner restores another plan without code.
  PLANS_HIDE=weekly            comma list of plan keys left out on top of PLANS_SHOW (landing plan cards, /auth/me 'plans').
  LANDING_WEEKLY_URL / LANDING_MONTHLY_URL   a https://whop.com/ link to THAT plan (its own plan id is one of the link's path
                               segments, e.g. https://whop.com/checkout/plan_8d2GVuU7671mD?d2c=true) replaces that plan's checkout.
                               Anything else - another host, or a link to the trial, 3 months, 6 months, Lifetime or any other
                               Whop pricing option - is ignored (review 2026-11-30: an override must not undo the 3-plan decision).
  SCOUT_PAY_LINKS=0            every plan button leads straight to Whop's own checkout again (owner 2026-12-23, "Make our life easier": unset, the
                               Weekly, Monthly and Yearly buttons lead to our pay page, /pay?plan=<key>, which holds Whop's form and keeps the
                               Whop link under it). SCOUT_PAY=0 (no pay page) does the same. A plan with an override above keeps that very link:
                               it can carry an affiliate or promo code, which only Whop's own page reads. Whoever an affiliate or whop.com itself sent to us
                               goes through /pay to Whop's page as well (referral.py).
  LANDING_TRIAL_URL            kept as config but unused while the trial is not offered: it changes the trial card's link only,
                               and that card shows only when PLANS_SHOW names 'trial'. No landing button reads it.

No visitor request ever calls Whop for a price: the numbers here are the verified defaults. /admin/plans.json?check=1 (admin
token) compares them with Whop's plan API so the owner sees when a price on Whop changed.
"""
import html
import os
from collections import namedtuple
from urllib.parse import urlsplit

VERIFIED_ON = "2026-11-30"
CHECKOUT = "https://whop.com/checkout/"
PRODUCT = "prod_lrOIT837iGaIE"

# period: the billing period in words ('week', 'month', '3 months', '6 months', 'year'), None for a one-time payment.
# months: that period in months (for the per-month figure); days: Whop's billing_period for the period (the admin check).
Plan = namedtuple("Plan", "key plan_id label price_cents period months days renews trial_days verified_on")

PLANS = (
    Plan("trial", "plan_llXQ8ebwMzfRd", "Free trial", 2499, "month", 1, 30, True, 1, VERIFIED_ON),
    Plan("weekly", "plan_4zOzRl7roBDFf", "Weekly", 999, "week", None, 7, True, 0, VERIFIED_ON),
    Plan("monthly", "plan_8d2GVuU7671mD", "Monthly", 2499, "month", 1, 30, True, 0, VERIFIED_ON),
    Plan("3months", "plan_fuM25oisxzQEH", "3 months", 6999, "3 months", 3, 90, True, 0, VERIFIED_ON),
    Plan("6months", "plan_0n9qau7Yt9G5r", "6 months", 13999, "6 months", 6, 180, True, 0, VERIFIED_ON),
    Plan("yearly", "plan_G9ohvBxAxCheT", "Yearly", 24999, "year", 12, 365, True, 0, VERIFIED_ON),
    Plan("lifetime", "plan_ZSpLGB3mTmagK", "Lifetime", 50000, None, None, None, False, 0, VERIFIED_ON),
)
KEYS = tuple(p.key for p in PLANS)
_BY_KEY = {p.key: p for p in PLANS}
PERIOD_DAYS = {"week": (7, 7), "month": (28, 31), "3 months": (89, 92), "6 months": (180, 184), "year": (365, 366)}
URL_ENV = {"trial": "LANDING_TRIAL_URL", "weekly": "LANDING_WEEKLY_URL", "monthly": "LANDING_MONTHLY_URL"}
# owner 2026-11-30 ("7 subscription plans are not needed 3 tops"; chose Weekly $9.99/week, Monthly $24.99/month, Yearly $249.99/year)
DEFAULT_SHOWN = ("weekly", "monthly", "yearly")
FEATURED = "monthly"            # the plan the landing's Join buttons open and the member gates highlight


def get(key):
    return _BY_KEY[key]


def money(cents):
    """2499 -> '$24.99' (always two decimals: '$500.00')."""
    return f"${cents // 100:,}.{cents % 100:02d}"


def default_checkout(p):
    return CHECKOUT + p.plan_id


def links_to(url, plan_id):
    """True when url is a https://whop.com link whose path has plan_id as one of its segments (the checkout of that very plan, with
    any query). Parsed, never a substring test: '?x=plan_...' or 'https://whop.com.evil/plan_...' does not count."""
    try:
        u = urlsplit(url or "")
    except ValueError:
        return False
    return (u.scheme == "https" and u.netloc.lower() == "whop.com" and bool(plan_id)
            and plan_id in [seg for seg in u.path.split("/") if seg])


def checkout(key):
    """The plan's checkout link: the registry's https://whop.com/checkout/<plan_id>, or the link in that plan's URL_ENV variable
    when it is a whop.com link to that same plan (links_to); any other value is ignored."""
    p = _BY_KEY[key]
    env = URL_ENV.get(key)
    if env:
        v = (os.environ.get(env) or "").strip()
        if links_to(v, p.plan_id):
            return v
    return default_checkout(p)


def pay_links_on():
    """Do the plan buttons lead to our pay page? SCOUT_PAY_LINKS=0 or no pay page (SCOUT_PAY=0, the rule of pay.on()): straight to Whop."""
    return os.environ.get("SCOUT_PAY_LINKS", "1").strip() != "0" and os.environ.get("SCOUT_PAY", "1") != "0"


def pay_url(key):
    """/pay?plan=<key>, or "" when this plan's button goes to Whop: the links are off, pay.py does not sell the plan, or the owner put
    another link there."""
    if pay_links_on() and key in DEFAULT_SHOWN and checkout(key) == default_checkout(_BY_KEY[key]):
        return "/pay?plan=" + key
    return ""


def button_url(key):
    """Where a plan button on the site leads: our pay page, else the plan's checkout link on Whop. checkout() itself stays Whop's own page:
    the way out under our form, the price data for search engines and the app's "in your browser" need exactly that."""
    return pay_url(key) or checkout(key)


def offered_link(url):
    """url when it is a whop.com link to one of the offered plans (visible()), else '' (a link to a plan that is not offered, or
    to anything else, never reaches a button)."""
    return url if any(links_to(url, p.plan_id) for p in visible()) else ""


def _keys(name):
    raw = (os.environ.get(name) or "").lower()
    return frozenset(k.strip() for k in raw.split(",") if k.strip() in _BY_KEY)


def shown():
    """The keys offered before PLANS_HIDE: PLANS_SHOW's known keys, else DEFAULT_SHOWN (never an empty set by accident)."""
    return _keys("PLANS_SHOW") or frozenset(DEFAULT_SHOWN)


def hidden():
    """The registry keys not offered: everything outside shown(), plus what PLANS_HIDE leaves out (unknown words ignored)."""
    s = shown() - _keys("PLANS_HIDE")
    return frozenset(k for k in KEYS if k not in s)


def visible():
    """The plans offered, in registry order."""
    h = hidden()
    return tuple(p for p in PLANS if p.key not in h)


def join_url():
    """The featured plan's checkout on Whop (Monthly; LANDING_MONTHLY_URL overrides it). Never the trial. The members-only answers carry it
    beside pay_url(FEATURED); a page's own Join button is button_url(FEATURED)."""
    return checkout(FEATURED)


def per_word(p):
    """'/week', '/month', '/3 months', '/year'; lifetime: 'one payment'."""
    return "/" + p.period if p.period else "one payment"


def price_text(p):
    """The price in words: '$9.99 a week', '$69.99 every 3 months', '$249.99 a year', '$500.00 one-time payment';
    the trial: '1 day free, then $24.99 a month'."""
    if not p.renews:
        return f"{money(p.price_cents)} one-time payment"
    every = f"every {p.period}" if p.period[0].isdigit() else f"a {p.period}"
    base = f"{money(p.price_cents)} {every}"
    if p.trial_days:
        return f"{p.trial_days} day{'s' if p.trial_days != 1 else ''} free, then {base}"
    return base


def per_month_cents(p):
    """The same price spread over its months (rounded to the cent) for plans longer than a month; None otherwise."""
    if not p.renews or not p.months or p.months <= 1:
        return None
    return (p.price_cents * 2 + p.months) // (2 * p.months)        # round half up, integer cents


def per_month_text(p):
    """Always '' (2026-11-30 owner: plan changes stay within the exact Whop prices already authorised). A spread-out
    per-month figure is not a price Whop shows on its checkout pages, so no page prints one; per_month_cents stays for
    the admin check only."""
    return ""


def terms(p):
    """One short line under a plan's price."""
    if p.trial_days:
        return f"Then {money(p.price_cents)} a {p.period} until you cancel."
    if not p.renews:
        return "Pay once. No renewal."
    word = {"week": "weekly", "month": "monthly", "year": "yearly"}.get(p.period, f"every {p.period}")
    return f"Renews {word} until you cancel."


def cache_key():
    """Everything a plan list depends on: joins the cache key of every cached body that prints one."""
    return (tuple(sorted(hidden())), pay_links_on()) + tuple(checkout(k) for k in sorted(URL_ENV))


_PUBLIC = {"key": None, "list": None}


def public_list():
    """The plan list for /auth/me and members-only 401 answers (the member gates draw it): plain strings only, no Whop call.
    One list object per cache_key()."""
    k = cache_key()
    if _PUBLIC["key"] != k:
        out = []
        for p in visible():
            trial = bool(p.trial_days)
            out.append({"key": p.key, "name": p.label,
                        "price": f"{p.trial_days} day{'s' if p.trial_days != 1 else ''} free" if trial else money(p.price_cents),
                        "per": "" if trial else per_word(p), "note": terms(p) if trial else per_month_text(p),
                        "text": price_text(p), "checkout": checkout(p.key), "pay": pay_url(p.key), "featured": trial or p.key == FEATURED})
        _PUBLIC.update(key=k, list=out)
    return _PUBLIC["list"]


def _esc(v):
    return html.escape(str(v), quote=True)


def card_html(p, url=None, button=False):
    """One plan as a plain link card (works with scripts off): name, price, period, a per-month line where useful, terms.
    button: the card also shows the words a tap on it means, drawn as a button (the card stays one link)."""
    url = url or button_url(p.key)
    pm = per_month_text(p)
    if p.trial_days:                                   # the featured free trial: the free days are the headline, the price follows
        head = f'<span class="pk-p"><b>{p.trial_days}&nbsp;day{"s" if p.trial_days != 1 else ""} free</b></span>'
    else:
        head = f'<span class="pk-p"><b>{_esc(money(p.price_cents))}</b><span>{_esc(per_word(p))}</span></span>'
    ft = bool(p.trial_days) or p.key == FEATURED       # the plan the Join buttons open is marked (a restored trial would be too)
    return (f'<li><a class="pk-c{" ft" if ft else ""}" href="{_esc(url)}"><span class="pk-n">{_esc(p.label)}</span>' + head
            + (f'<span class="pk-m">{_esc(pm)}</span>' if pm else "")
            + f'<span class="pk-t">{_esc(terms(p))}</span>'
            + (f'<span class="pk-go">Join for {_esc(price_text(p))}</span>' if button else "") + "</a></li>")


def grid_html(urls=None, button=False):
    """Every offered plan (registry order: PLANS_SHOW / PLANS_HIDE applied; by default Weekly, Monthly, Yearly) as one <ul class="pk">
    of plain link cards, the featured plan (Monthly) marked. urls: {plan key: link} for the links the page's own buttons use (the
    landing passes the resolved ones, so a card and a button never point at different checkouts); '' when no plan is offered."""
    urls = urls or {}
    items = [card_html(p, urls.get(p.key), button) for p in visible()]
    if not items:
        return ""
    return '<ul class="pk" aria-label="Plans">' + "".join(items) + "</ul>"


def words():
    """The offered plans in one phrase for the landing FAQ: 'Weekly ($9.99 a week), Monthly ($24.99 a month) or Yearly
    ($249.99 a year)' - the registry's own price words, nothing derived. '' when no plan is offered."""
    xs = [f"{p.label} ({price_text(p)})" for p in visible()]
    if len(xs) <= 1:
        return "".join(xs)
    return ", ".join(xs[:-1]) + " or " + xs[-1]


def admin_view():
    """The registry as the admin route shows it."""
    h = hidden()
    return [{"key": p.key, "plan_id": p.plan_id, "label": p.label, "price": money(p.price_cents), "price_cents": p.price_cents,
             "period": p.period, "renews": p.renews, "trial_days": p.trial_days, "text": price_text(p),
             "per_month": per_month_text(p), "checkout": checkout(p.key), "default_checkout": default_checkout(p),
             "hidden": p.key in h, "verified_on": p.verified_on} for p in PLANS]


def compare(p, doc):
    """Whop's plan answer (GET /api/v1/plans/<id>) against the registry entry. -> (status, details): 'match', 'mismatch'
    (a field Whop returned differs) or 'unreadable' (a field this check needs is missing: never reported as a mismatch)."""
    if not isinstance(doc, dict):
        return "unreadable", {"why": "not an object"}

    def cents(v):
        try:
            return int(round(float(v) * 100))
        except (TypeError, ValueError):
            return None
    got, want = {}, {}
    if p.renews:
        got["price_cents"] = cents(doc.get("renewal_price"))
        got["billing_period_days"] = doc.get("billing_period")
        want["price_cents"], want["billing_period_days"] = p.price_cents, p.days
        if p.trial_days:
            got["trial_days"] = doc.get("trial_period_days")
            want["trial_days"] = p.trial_days
        got["initial_price_cents"] = cents(doc.get("initial_price"))   # a first-payment / setup fee: trial 0, others 0 or the renewal price
        want["initial_price_cents"] = 0 if p.trial_days else p.price_cents
    else:
        got["price_cents"] = cents(doc.get("initial_price"))
        want["price_cents"] = p.price_cents
    pt = doc.get("plan_type")
    if pt is not None:
        got["plan_type"], want["plan_type"] = pt, ("renewal" if p.renews else "one_time")
    cur = doc.get("currency")
    if cur is not None:
        got["currency"], want["currency"] = str(cur).lower(), "usd"
    if doc.get("id") not in (None, p.plan_id):
        return "mismatch", {"id": doc.get("id"), "want_id": p.plan_id}
    missing = [k for k, v in got.items() if v is None]
    if missing:
        return "unreadable", {"missing": missing}
    def same(k):
        if k == "billing_period_days":                  # Whop counts a month as 28-31 days: a period within its range matches
            lo, hi = PERIOD_DAYS.get(p.period, (p.days, p.days))
            return isinstance(got[k], (int, float)) and lo <= got[k] <= hi
        if k == "initial_price_cents" and not p.trial_days:
            return got[k] in (0, p.price_cents)
        return got[k] == want[k]
    diff = {k: {"whop": got[k], "site": want[k]} for k in got if not same(k)}
    return ("mismatch", diff) if diff else ("match", {})
