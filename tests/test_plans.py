"""Membership plans (owner 2026-11-30: "Also add more subscription options to the site", then the same day: "7 subscription plans
are not needed 3 tops" - Weekly, Monthly, Yearly; the free trial, 3 months, 6 months and Lifetime are offered nowhere). plans.py is the
one registry of the seven Whop checkouts read from Whop's own checkout pages on Nov 30 (all seven stay for the admin comparison); it is
display only (whop_auth's access rule is unchanged). Covered here: the registry values, the price wording and per-month figures, the
default offered set and PLANS_SHOW / PLANS_HIDE, the LANDING_MONTHLY_URL / LANDING_WEEKLY_URL overrides (LANDING_TRIAL_URL drives no
button), the plan cards on the landing pages (plain links, escaped, joined to the cache keys), the 'plans' list in /auth/me and the
members-only 401 answers (no Whop call), the gates that draw it, and the admin-only /admin/plans.json Whop comparison (stubbed).

Updated 2026-11-30 for the owner's "3 tops" decision: tests that pinned the seven-plan list and the trial wording now pin the three.
Updated 2026-12-23 (owner: "Make our life easier"): the plan BUTTONS lead to our pay page, /pay?plan=<key>; plans.checkout() stays Whop's own link.
The links themselves, the switches and what must stay direct are covered in test_pay_links_1223.py."""
import json
import re
import threading
from pathlib import Path

import pytest

import landing_v3
import plans
import server
import whop_auth
from tests.test_landing import srv, get, cookie, landing, LOAD  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent

VERIFIED = [  # key, plan id, cents, Whop's own words on the checkout page (2026-11-30)
    ("trial", "plan_llXQ8ebwMzfRd", 2499, "1 day free, then $24.99 a month"),
    ("weekly", "plan_4zOzRl7roBDFf", 999, "$9.99 a week"),
    ("monthly", "plan_8d2GVuU7671mD", 2499, "$24.99 a month"),
    ("3months", "plan_fuM25oisxzQEH", 6999, "$69.99 every 3 months"),
    ("6months", "plan_0n9qau7Yt9G5r", 13999, "$139.99 every 6 months"),
    ("yearly", "plan_G9ohvBxAxCheT", 24999, "$249.99 a year"),
    ("lifetime", "plan_ZSpLGB3mTmagK", 50000, "$500.00 one-time payment"),
]
ENVS = ("PLANS_HIDE", "PLANS_SHOW", "LANDING_TRIAL_URL", "LANDING_WEEKLY_URL", "LANDING_MONTHLY_URL", "LANDING_JOIN_URL", "SCOUT_PAY", "SCOUT_PAY_LINKS")
THREE = [("weekly", "plan_4zOzRl7roBDFf"), ("monthly", "plan_8d2GVuU7671mD"), ("yearly", "plan_G9ohvBxAxCheT")]
PAY = ["/pay?plan=" + k for k, _i in THREE]
NOT_OFFERED = ("plan_llXQ8ebwMzfRd", "plan_fuM25oisxzQEH", "plan_0n9qau7Yt9G5r", "plan_ZSpLGB3mTmagK")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)


# ------------------------------------------------------------------------------------------------------------------ registry
def test_registry_is_the_seven_verified_plans_in_order():
    assert [(p.key, p.plan_id, p.price_cents, plans.price_text(p)) for p in plans.PLANS] == VERIFIED
    for p in plans.PLANS:
        assert p.verified_on == "2026-11-30" and plans.checkout(p.key) == "https://whop.com/checkout/" + p.plan_id
    assert plans.get("trial").trial_days == 1 and all(p.trial_days == 0 for p in plans.PLANS[1:])
    assert [p.renews for p in plans.PLANS] == [True] * 6 + [False]


def test_access_rule_is_unchanged():
    """Display only: the paid plans that unlock the site are whop_auth's (the trial gets in through the product rule)."""
    assert whop_auth.PAID_PLANS == {"plan_4zOzRl7roBDFf", "plan_8d2GVuU7671mD", "plan_fuM25oisxzQEH", "plan_0n9qau7Yt9G5r",
                                    "plan_G9ohvBxAxCheT", "plan_ZSpLGB3mTmagK"}
    assert whop_auth.PAID_PRODUCTS == {"prod_lrOIT837iGaIE"} == {plans.PRODUCT}
    assert {p.plan_id for p in plans.PLANS} - whop_auth.PAID_PLANS == {"plan_llXQ8ebwMzfRd"}


def test_price_words_and_per_month_are_exact_arithmetic():
    assert plans.money(999) == "$9.99" and plans.money(50000) == "$500.00" and plans.money(123456) == "$1,234.56"
    pm = {p.key: plans.per_month_text(p) for p in plans.PLANS}
    assert set(pm.values()) == {""}            # only prices read from Whop's checkout pages are printed (no derived per-month)
    assert "About $" not in json.dumps(plans.public_list()) and "About $" not in plans.grid_html()
    assert plans.per_month_cents(plans.get("3months")) == 2333          # 6999 / 3 = 2333.0
    assert plans.per_month_cents(plans.get("6months")) == 2333          # 13999 / 6 = 2333.17
    assert plans.per_month_cents(plans.get("yearly")) == 2083           # 24999 / 12 = 2083.25
    assert [plans.terms(p) for p in plans.PLANS] == [
        "Then $24.99 a month until you cancel.", "Renews weekly until you cancel.", "Renews monthly until you cancel.",
        "Renews every 3 months until you cancel.", "Renews every 6 months until you cancel.", "Renews yearly until you cancel.",
        "Pay once. No renewal."]


def test_plan_copy_follows_the_landing_rules():
    """No savings or result claims, no record / stake / units wording, no hedge words in anything a plan list prints."""
    words = " ".join([plans.grid_html(), plans.words()] + [json.dumps(plans.public_list())])
    low = words.lower()
    for bad in (r"record", r"\bsave", r"%", r"\bstake", r"\+ev", r"\bunits?\b", r"\bodds\b", r"profit", r"guarantee", r"\bbest\b",
                r"\bmay\b", r"\bmight\b", r"likely", r"probably", r"perhaps", r"possibly", r"could be", r"cheapest", r"discount"):
        assert not re.search(bad, low), bad


# -------------------------------------------------------------------------------------------------------- switches (env)
def test_default_offer_is_the_owners_three_plans():
    """Owner 2026-11-30: "7 subscription plans are not needed 3 tops" - Weekly, Monthly, Yearly, in that (registry) order."""
    assert plans.DEFAULT_SHOWN == ("weekly", "monthly", "yearly") and plans.FEATURED == "monthly"
    assert [(p.key, p.plan_id) for p in plans.visible()] == THREE
    assert [(p["key"], p["checkout"].rsplit("/", 1)[1]) for p in plans.public_list()] == THREE
    assert plans.hidden() == {"trial", "3months", "6months", "lifetime"}
    g = plans.grid_html()
    assert re.findall(r'<a class="pk-c[^"]*" href="([^"]+)">', g) == PAY
    assert not any(x in g for x in NOT_OFFERED) and "free" not in g.lower() and "trial" not in g.lower()
    assert plans.words() == "Weekly ($9.99 a week), Monthly ($24.99 a month) or Yearly ($249.99 a year)"
    assert plans.join_url() == "https://whop.com/checkout/plan_8d2GVuU7671mD"


def test_plans_show_restores_others_without_code_and_hide_applies_on_top(monkeypatch):
    monkeypatch.setenv("PLANS_SHOW", " Lifetime, weekly ,nonsense,")
    assert [p.key for p in plans.visible()] == ["weekly", "lifetime"]                 # registry order, unknown words ignored
    monkeypatch.setenv("PLANS_SHOW", ",".join(plans.KEYS))
    assert [p.key for p in plans.visible()] == list(plans.KEYS)
    monkeypatch.setenv("PLANS_HIDE", " Weekly, lifetime ,nonsense,")
    assert plans.hidden() == {"weekly", "lifetime"}
    assert [p["key"] for p in plans.public_list()] == ["trial", "monthly", "3months", "6months", "yearly"]
    for v in ("", " , nonsense", "TRIALX"):                                          # nothing known -> the owner's three, never empty
        monkeypatch.setenv("PLANS_SHOW", v)
        monkeypatch.delenv("PLANS_HIDE", raising=False)
        assert [p.key for p in plans.visible()] == ["weekly", "monthly", "yearly"]


def test_plans_hide_leaves_plans_out_of_every_list(monkeypatch):
    monkeypatch.setenv("PLANS_HIDE", " Weekly, lifetime ,nonsense,")
    assert plans.hidden() == {"weekly", "lifetime", "trial", "3months", "6months"}
    assert [p.key for p in plans.visible()] == ["monthly", "yearly"]
    assert [p["key"] for p in plans.public_list()] == ["monthly", "yearly"]
    g = plans.grid_html()
    assert "plan_4zOzRl7roBDFf" not in g and "plan_ZSpLGB3mTmagK" not in g and g.count('class="pk-c') == 2
    monkeypatch.setenv("PLANS_HIDE", ",".join(plans.KEYS))
    assert plans.grid_html() == "" and plans.public_list() == [] and plans.words() == ""


def test_monthly_and_weekly_overrides_keep_working_and_the_trial_url_drives_nothing(monkeypatch):
    """Review 2026-11-30: an override is accepted only as a whop.com link to that same plan (its own plan id in the path), e.g. the
    checkout with tracking parameters. Updated from 'any whop.com link' (which let LANDING_MONTHLY_URL open the trial) to the
    owner's 3-plan decision; the override itself keeps working."""
    monkeypatch.setenv("LANDING_MONTHLY_URL", "https://whop.com/checkout/plan_8d2GVuU7671mD/?x=1")
    monkeypatch.setenv("LANDING_WEEKLY_URL", "https://evil.example/checkout/plan_4zOzRl7roBDFf")   # not a whop.com link: ignored
    monkeypatch.setenv("LANDING_TRIAL_URL", "https://whop.com/checkout/plan_llXQ8ebwMzfRd")
    assert server.landing_monthly_url() == plans.join_url() == plans.checkout("monthly") == "https://whop.com/checkout/plan_8d2GVuU7671mD/?x=1"
    assert plans.checkout("weekly") == "https://whop.com/checkout/plan_4zOzRl7roBDFf" and server.landing_weekly_url() == "/pay?plan=weekly"
    assert [p["checkout"] for p in plans.public_list()] == ["https://whop.com/checkout/plan_4zOzRl7roBDFf",
                                                             "https://whop.com/checkout/plan_8d2GVuU7671mD/?x=1",
                                                             "https://whop.com/checkout/plan_G9ohvBxAxCheT"]
    assert not hasattr(server, "landing_trial_url")                                    # no landing button reads LANDING_TRIAL_URL
    # the old constant names stay as read-only aliases of the registry defaults; the Join default is Monthly now
    assert server.LANDING_TRIAL_URL == "https://whop.com/checkout/plan_llXQ8ebwMzfRd"
    assert server.LANDING_MONTHLY_URL == "https://whop.com/checkout/plan_8d2GVuU7671mD" == server.LANDING_CHECKOUT_URL
    assert server.LANDING_WEEKLY_URL == landing_v3.WEEKLY_URL == "https://whop.com/checkout/plan_4zOzRl7roBDFf"
    assert (landing_v3.PRICE_M, landing_v3.PRICE_W) == ("$24.99", "$9.99")


MONTHLY = "https://whop.com/checkout/plan_8d2GVuU7671mD"
WEEKLY = "https://whop.com/checkout/plan_4zOzRl7roBDFf"
# review 2026-11-30: links an override must never put on a button (a plan that is not offered, an unknown Whop pricing option, the
# member app page, another host, a plan id only in the query or a look-alike host)
BAD_OVERRIDES = ["https://whop.com/checkout/plan_llXQ8ebwMzfRd", "https://whop.com/checkout/plan_llXQ8ebwMzfRd/?d2c=true",
                 "https://whop.com/checkout/plan_ZSpLGB3mTmagK", "https://whop.com/checkout/plan_fuM25oisxzQEH",
                 "https://whop.com/checkout/plan_0n9qau7Yt9G5r", "https://whop.com/checkout/plan_unknownOption1",
                 "https://whop.com/1timeesports/exp_W6a3m1Ps4dxbCG/app/", "https://whop.com/other/",
                 "https://whop.com/checkout/plan_llXQ8ebwMzfRd?x=plan_8d2GVuU7671mD",
                 "https://whop.com.evil.example/checkout/plan_8d2GVuU7671mD", "https://evil.example/whop.com/checkout/plan_8d2GVuU7671mD",
                 "http://whop.com/checkout/plan_8d2GVuU7671mD", "https://user@whop.com/checkout/plan_8d2GVuU7671mD",
                 "https://whop.com/checkout/plan_8d2GVuU7671mDX", "https://whop.com/checkout/xplan_8d2GVuU7671mD", "javascript:alert(1)", ""]


@pytest.mark.parametrize("bad", BAD_OVERRIDES)
def test_monthly_and_weekly_overrides_never_open_another_plan(monkeypatch, bad):
    """Reproduced 2026-11-30: LANDING_MONTHLY_URL set to the trial checkout made every Join button and the 'Monthly $24.99' card open
    the trial. Now anything but a whop.com link to that plan itself falls back to the registry checkout."""
    monkeypatch.setenv("LANDING_MONTHLY_URL", bad)
    monkeypatch.setenv("LANDING_WEEKLY_URL", bad)
    assert plans.join_url() == plans.checkout("monthly") == MONTHLY and server.landing_monthly_url() == "/pay?plan=monthly"
    assert plans.checkout("weekly") == WEEKLY and server.landing_weekly_url() == "/pay?plan=weekly"
    assert [p["checkout"] for p in plans.public_list()] == [WEEKLY, MONTHLY, "https://whop.com/checkout/plan_G9ohvBxAxCheT"]
    assert plans.offered_link(bad) == ""
    monkeypatch.setenv("LANDING_JOIN_URL", bad)
    assert server.landing_join_url() == "/pay?plan=monthly"
    # a Monthly link is not accepted as the Weekly override (and the reverse): each plan's link carries its own id
    monkeypatch.setenv("LANDING_MONTHLY_URL", WEEKLY)
    monkeypatch.setenv("LANDING_WEEKLY_URL", MONTHLY)
    assert plans.checkout("monthly") == MONTHLY and plans.checkout("weekly") == WEEKLY


def test_classic_join_override_never_opens_the_trial(monkeypatch):
    monkeypatch.setenv("LANDING_JOIN_URL", "https://whop.com/checkout/plan_llXQ8ebwMzfRd")
    assert server.landing_join_url() == "/pay?plan=monthly"
    monkeypatch.setenv("LANDING_JOIN_URL", "https://whop.com/checkout/plan_ZSpLGB3mTmagK")       # Lifetime: reproduced, now ignored
    assert server.landing_join_url() == "/pay?plan=monthly"
    monkeypatch.setenv("LANDING_JOIN_URL", "https://whop.com/checkout/plan_G9ohvBxAxCheT/?y=1")  # an offered plan (Yearly) is accepted
    assert server.landing_join_url() == "https://whop.com/checkout/plan_G9ohvBxAxCheT/?y=1"
    monkeypatch.setenv("PLANS_HIDE", "yearly")                                                   # ... only while it is offered
    assert server.landing_join_url() == "/pay?plan=monthly"
    monkeypatch.delenv("PLANS_HIDE")
    monkeypatch.setenv("LANDING_JOIN_URL", "https://whop.com/checkout/plan_8d2GVuU7671mD?d=2")
    assert server.landing_join_url() == "https://whop.com/checkout/plan_8d2GVuU7671mD?d=2"
    monkeypatch.delenv("LANDING_JOIN_URL")
    assert server.landing_join_url() == "/pay?plan=monthly"


def test_cards_are_escaped_plain_links(monkeypatch):
    # an accepted override (the Weekly plan's own checkout, review 2026-11-30) whose query tries to break out of the attribute
    monkeypatch.setenv("LANDING_WEEKLY_URL", 'https://whop.com/checkout/plan_4zOzRl7roBDFf?a=1&b="><script>x</script>')
    g = plans.grid_html()
    assert "<script" not in g
    assert 'href="https://whop.com/checkout/plan_4zOzRl7roBDFf?a=1&amp;b=&quot;&gt;&lt;script&gt;x&lt;/script&gt;"' in g
    hrefs = re.findall(r'<a class="pk-c[^"]*" href="([^"]+)">', g)
    assert len(hrefs) == 3 and hrefs[0].startswith("https://whop.com/") and hrefs[1:] == PAY[1:]       # only the plan with a link of its own keeps it
    assert re.findall(r'<a class="pk-c( ft)?"', g) == ["", " ft", ""]               # Monthly (the Join buttons' plan) is marked
    assert "onclick" not in g and "javascript:" not in g


def test_public_list_is_one_object_per_switch_state(monkeypatch):
    a = plans.public_list()
    assert plans.public_list() is a and a == [
        {"key": "weekly", "name": "Weekly", "price": "$9.99", "per": "/week", "note": "", "text": "$9.99 a week",
         "checkout": "https://whop.com/checkout/plan_4zOzRl7roBDFf", "pay": "/pay?plan=weekly", "featured": False},
        {"key": "monthly", "name": "Monthly", "price": "$24.99", "per": "/month", "note": "", "text": "$24.99 a month",
         "checkout": "https://whop.com/checkout/plan_8d2GVuU7671mD", "pay": "/pay?plan=monthly", "featured": True},
        {"key": "yearly", "name": "Yearly", "price": "$249.99", "per": "/year", "note": "", "text": "$249.99 a year",
         "checkout": "https://whop.com/checkout/plan_G9ohvBxAxCheT", "pay": "/pay?plan=yearly", "featured": False}]
    monkeypatch.setenv("PLANS_HIDE", "weekly")
    assert plans.public_list() is not a and plans.public_list()[0]["key"] == "monthly"
    monkeypatch.delenv("PLANS_HIDE")
    monkeypatch.setenv("PLANS_SHOW", "3months,monthly")
    assert [p["key"] for p in plans.public_list()] == ["monthly", "3months"]


# ------------------------------------------------------------------------------------------------------------ landing pages
def test_classic_landing_lists_the_three_plans_and_rebuilds_on_a_switch(srv, monkeypatch):
    a = landing()
    s = a.decode("utf-8")
    block = s[s.index('<div class="plans" id="plans">'):]
    block = block[:block.index("</div>") + 6]
    assert re.findall(r'<a class="pk-c[^"]*" href="([^"]+)">', block) == PAY
    assert not any(x.encode() in a for x in NOT_OFFERED)
    assert landing() is a                                                       # one bytes object per version
    monkeypatch.setenv("PLANS_HIDE", "yearly")
    b = landing()
    assert b is not a and b"/pay?plan=yearly" not in b and b.count(b'class="pk-c') == 2
    monkeypatch.setenv("PLANS_SHOW", "weekly,monthly,yearly,lifetime")
    monkeypatch.delenv("PLANS_HIDE")
    c = landing()
    assert c is not b and b"plan_ZSpLGB3mTmagK" in c and c.count(b'class="pk-c') == 4    # restored by the owner's switch, no code
    monkeypatch.setenv("PLANS_HIDE", ",".join(plans.KEYS))
    assert b'id="plans"' not in landing() and b"{{PLAN_GRID}}" not in landing()


def test_v3_landing_hiding_a_plan_never_moves_a_join_button(srv, monkeypatch):
    """PLANS_HIDE only changes plan cards: every Join button keeps Monthly; the page is rebuilt (cache key)."""
    landing_v3.reset()
    join = server.landing_monthly_url()
    a = landing_v3.page(server, join)
    assert join == "/pay?plan=monthly" and not any(x.encode() in a for x in NOT_OFFERED)
    monkeypatch.setenv("PLANS_HIDE", "weekly")
    b = landing_v3.page(server, join)
    assert b is not a and b"/pay?plan=weekly" in a and b"/pay?plan=weekly" not in b
    btn = lambda body: re.findall(r'<a class="btn[^"]*"[^>]*href="([^"]+)"', body.decode("utf-8"))
    assert btn(a) == btn(b) and set(btn(b)) == {join} and len(btn(b)) >= 4
    monkeypatch.setenv("PLANS_HIDE", ",".join(plans.KEYS))
    c = landing_v3.page(server, join).decode("utf-8")
    assert 'id="plans"' not in c and 'href="#plans"' not in c and set(btn(c.encode())) == {join}
    assert "Which plans are there?" not in c                                          # the FAQ's plan answer goes with the cards
    landing_v3.reset()


@pytest.mark.parametrize("story", ["1", "0"])
def test_v3_landing_templates_type_no_price(story):
    """Template rule: prices only through fills (plans.py), never a '$' typed in a landing template."""
    for f in (landing_v3.STORY_TEMPLATE if story == "1" else landing_v3.TEMPLATE, ROOT / "web" / "landing.html"):
        raw = re.sub(r"(?s)<(style|script)\b.*?</\1>", "", f.read_text(encoding="utf-8"))
        assert "$" not in re.sub(r"<[^>]+>", "", raw), f
        assert "{{PLAN_GRID}}" in raw


def test_ad_page_prints_the_registry_plan_cards_only(srv, monkeypatch):
    """landing-r3 (2026-11-30 brief, section 11: the actual price from the verified registry): the ad page carries plans.grid_html -
    since the owner's "3 tops" the three plans, no trial card - and every price on it is an offered plan's registry price."""
    monkeypatch.setenv("SCOUT_LANDING_AD", "1")
    landing_v3.reset()
    s = landing_v3.build(server, server.landing_monthly_url(), fetch=False).decode("utf-8")
    assert 'class="pk"' in s and "/pay?plan=monthly" in s and "day free" not in s and not any(x in s for x in NOT_OFFERED)
    allowed = {plans.money(p.price_cents) for p in plans.visible()}
    assert set(re.findall(r"\$[\d,]+\.\d\d", s)) <= allowed
    landing_v3.reset()


# ------------------------------------------------------------------------------------------------- /auth/me and 401 answers
def test_auth_me_and_401_answers_carry_the_plan_list_without_a_whop_call(srv, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("no Whop call on a visitor request")
    monkeypatch.setattr(server.whop_auth.requests, "get", boom)
    for headers in ({}, cookie(ok=False)):
        st, _h, body = get(srv, "/auth/me", headers)
        d = json.loads(body)
        assert st == 200 and d["plans"] == plans.public_list() and [p["key"] for p in d["plans"]] == [k for k, _i in THREE]
    st, _h, body = get(srv, "/api/board", cookie(ok=False))
    d = json.loads(body)
    assert st == 401 and d["error"] == "members_only" and d["signed_in"] is True and len(d["plans"]) == 3
    assert not any(x in body.decode("utf-8") for x in NOT_OFFERED)
    monkeypatch.setenv("PLANS_HIDE", "yearly")
    assert [p["key"] for p in json.loads(get(srv, "/auth/me")[2])["plans"]][-1] == "monthly"


def test_700_members_at_once_read_auth_me_with_plans(srv, monkeypatch):
    """/auth/me with the plan list stays a constant-time answer: 700 at once, all 200, one plan list object."""
    from concurrent.futures import ThreadPoolExecutor
    monkeypatch.setattr(server.whop_auth.requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no Whop call")))
    ids = set()
    orig = plans.public_list

    def spy():
        out = orig()
        ids.add(id(out))
        return out
    monkeypatch.setattr(plans, "public_list", spy)

    def one(_):
        for attempt in range(3):
            try:
                return get(srv, "/auth/me")
            except OSError:
                pass
        return get(srv, "/auth/me")
    with ThreadPoolExecutor(max_workers=200) as pool:
        out = list(pool.map(one, range(700)))
    assert all(st == 200 and len(json.loads(b)["plans"]) == 3 for st, _h, b in out) and len(ids) == 1


# ------------------------------------------------------------------------------------------------------------------ gates
GATES = {"web/index.html": "planOpts(state.plans)", "web/lol.html": "planOpts(s.plans)", "web/sports/shell.js": "planOpts(info.plans)",
         "web/v3/views.js": "planOpts(AUTH.plans)", "web/reviews.js": "planOpts(body, me.plans)"}


@pytest.mark.parametrize("rel", sorted(GATES))
def test_gates_draw_the_plan_list_and_keep_their_links(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert GATES[rel] in src
    assert re.search(r"/\^https:\\/\\/whop\\\.com\\/", src), "only whop.com checkout links are drawn"
    for bad in ("fetch(\"https://api.whop", "localStorage", "sessionStorage", "innerHTML = p."):
        assert bad not in src.split("function planOpts", 1)[1][:900], bad
    if rel == "web/index.html":
        # Release 2's web/v3/account.js renewLine anchors on '#gate a.go' and the logout link: both stay, plan links never use .go
        assert 'class="go"' in src and 'href="/auth/logout">Sign out</a>' in src and 'class="plan-o' in src
        assert '<a class="go" style="display:inline-block;text-decoration:none;padding:10px 18px" href="${esc(up)}">Join Monthly on Whop</a>` : ""}${planOpts(state.plans)}' in src
    assert "/v3/" not in src or rel.startswith("web/v3/")
    # review 2026-11-30: the join link reads 'join' (the Monthly checkout), never 'upgrade' (the Whop app page, Renew only)
    assert not re.search(r"\b(state|s|info|AUTH|me|x\.doc)\.upgrade\b", src), rel
    assert re.search(r"\b(state|s|info|AUTH|me)\.join\b", src), rel


def test_only_the_renew_link_reads_the_whop_app_page_field():
    """Review 2026-11-30: across every served script and page, the 'upgrade' field (whop_auth.upgrade_url, the Whop app page) feeds
    one link only: 'Renew on Whop' for a member whose membership ended (web/upgrade.js)."""
    hits = []
    for f in sorted((ROOT / "web").rglob("*")):
        if f.suffix in (".js", ".html") and f.is_file():
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"\.upgrade\b", line) and "dataset.upgrade" not in line and "scout.upgrade." not in line:
                    hits.append((f.relative_to(ROOT).as_posix(), n, line.strip()))
    assert [h[0] for h in hits] == ["web/upgrade.js", "web/upgrade.js"], hits
    assert "me.upgrade" in hits[0][2] and "Renew on Whop" in hits[1][2]


# -------------------------------------------------------------------------------------------------------- admin comparison
class R:
    def __init__(self, status, doc):
        self.status_code, self._doc = status, doc

    def json(self):
        return self._doc


def whop_doc(p, **over):
    d = {"id": p.plan_id, "currency": "usd", "plan_type": "renewal" if p.renews else "one_time",
         "initial_price": (0 if p.trial_days else p.price_cents / 100) if p.renews else p.price_cents / 100,
         "renewal_price": p.price_cents / 100 if p.renews else 0, "billing_period": p.days, "trial_period_days": p.trial_days}
    d.update(over)
    return d


def test_admin_plans_needs_the_token_and_never_calls_whop_without_check(srv, monkeypatch):
    calls = []
    monkeypatch.setattr("requests.get", lambda *a, **k: calls.append(a) or R(500, {}))
    assert get(srv, "/admin/plans.json")[0] != 200 and get(srv, "/admin/plans.json?check=1")[0] != 200
    st, _h, body = get(srv, "/admin/plans.json", {"X-Admin-Token": LOAD})
    d = json.loads(body)
    assert st == 200 and calls == [] and [p["plan_id"] for p in d["plans"]] == [v[1] for v in VERIFIED]
    assert d["verified_on"] == "2026-11-30" and d["last_check"] is None


def test_admin_plans_check_reports_match_mismatch_and_unreadable(srv, monkeypatch):
    monkeypatch.setenv("WHOP_API_KEY", "sk_test_secret_value_123")
    seen = []

    def fake(url, headers=None, timeout=None, **k):
        seen.append((url, headers, timeout, k))
        pid = url.rsplit("/", 1)[1]
        p = next(x for x in plans.PLANS if x.plan_id == pid)
        if p.key == "weekly":
            return R(200, whop_doc(p, renewal_price=10.99))                        # Whop's price changed
        if p.key == "6months":
            return R(403, {"error": "no plan read permission"})
        if p.key == "yearly":
            return R(200, {"id": p.plan_id})                                         # fields this check needs are missing
        if p.key == "monthly":
            return R(200, whop_doc(p, billing_period=31))                            # a 31-day month still matches
        if p.key == "lifetime":
            raise TimeoutError()
        return R(200, whop_doc(p))
    monkeypatch.setattr("requests.get", fake)
    monkeypatch.setattr(server, "_PLAN_CHECK", {"at": None, "result": None})
    st, _h, body = get(srv, "/admin/plans.json?check=1", {"X-Admin-Token": LOAD})
    assert st == 200 and b"sk_test_secret_value_123" not in body
    res = json.loads(body)["last_check"]["plans"]
    assert {k: v["status"] for k, v in res.items()} == {"trial": "match", "weekly": "mismatch", "monthly": "match",
                                                         "3months": "match", "6months": "unreadable", "yearly": "unreadable",
                                                         "lifetime": "unreadable"}
    assert res["weekly"]["details"] == {"price_cents": {"whop": 1099, "site": 999}} and res["6months"]["http"] == 403
    assert len(seen) == 7 and all(u == "https://api.whop.com/api/v1/plans/" + p.plan_id for (u, _h, _t, _k), p in zip(seen, plans.PLANS))
    assert all(t == server.PLAN_CHECK_TIMEOUT and t <= 10 and h == {"Authorization": "Bearer sk_test_secret_value_123"}
               for _u, h, t, _k in seen)
    # the next plain read shows the last check without asking Whop again
    seen.clear()
    assert json.loads(get(srv, "/admin/plans.json", {"X-Admin-Token": LOAD})[2])["last_check"]["plans"] == res and seen == []


def test_admin_plans_check_runs_one_at_a_time(monkeypatch):
    monkeypatch.setenv("WHOP_API_KEY", "k")
    gate, started = threading.Event(), threading.Event()

    def slow(url, **k):
        started.set()
        gate.wait(5)
        return R(500, {})
    monkeypatch.setattr("requests.get", slow)
    t = threading.Thread(target=server.plans_admin, args=(True,))
    t.start()
    assert started.wait(5)
    assert server.plans_admin(True)["check"] == {"error": "busy: a check is already running"}
    gate.set()
    t.join(10)
    monkeypatch.delenv("WHOP_API_KEY")
    assert server.plans_admin(True)["check"] == {"error": "WHOP_API_KEY not set"}


def test_compare_never_calls_a_missing_field_a_mismatch():
    p = plans.get("lifetime")
    assert plans.compare(p, whop_doc(p)) == ("match", {})
    assert plans.compare(p, {"id": p.plan_id})[0] == "unreadable"
    assert plans.compare(p, None)[0] == "unreadable"
    assert plans.compare(p, whop_doc(p, id="plan_other"))[0] == "mismatch"
    t = plans.get("trial")
    assert plans.compare(t, whop_doc(t, trial_period_days=3)) == ("mismatch", {"trial_days": {"whop": 3, "site": 1}})
    y = plans.get("yearly")
    assert plans.compare(y, whop_doc(y, billing_period=366))[0] == "match"
    assert plans.compare(y, whop_doc(y, billing_period=30))[0] == "mismatch"


def test_compare_reads_the_first_payment_of_renewal_plans():
    """A first-payment or setup fee on a renewal plan (or the free trial starting to charge) is a mismatch, not a 'match'. A renewal
    plan's first payment may be 0 or the renewal price; the trial's must be 0. A missing initial_price is 'unreadable', never a match."""
    t = plans.get("trial")
    assert plans.compare(t, whop_doc(t)) == ("match", {})
    assert plans.compare(t, whop_doc(t, initial_price=24.99)) == ("mismatch", {"initial_price_cents": {"whop": 2499, "site": 0}})
    assert plans.compare(t, whop_doc(t, initial_price=5)) == ("mismatch", {"initial_price_cents": {"whop": 500, "site": 0}})
    for p in (x for x in plans.PLANS if x.renews and not x.trial_days):
        assert plans.compare(p, whop_doc(p, initial_price=p.price_cents / 100)) == ("match", {}), p.key
        assert plans.compare(p, whop_doc(p, initial_price=0)) == ("match", {}), p.key
        st, d = plans.compare(p, whop_doc(p, initial_price=p.price_cents / 100 + 10))
        assert st == "mismatch" and d["initial_price_cents"]["whop"] == p.price_cents + 1000, (p.key, d)
        doc = whop_doc(p)
        del doc["initial_price"]
        assert plans.compare(p, doc) == ("unreadable", {"missing": ["initial_price_cents"]}), p.key
    assert plans.compare(t, whop_doc(t, initial_price="n/a"))[0] == "unreadable"
