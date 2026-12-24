"""Owner 2026-11-30: "7 subscription plans are not needed 3 tops" - the site offers Weekly ($9.99/week), Monthly ($24.99/month) and
Yearly ($249.99/year) only. The free trial (plan_llXQ8ebwMzfRd), 3 months, 6 months and Lifetime are offered nowhere.

Every page a visitor can be served is rendered through the real server.Handler (no shortcut through a builder) and checked two ways:
- negative: no free-trial wording in the visible text and no trial word anywhere in the bytes, no checkout or price of a plan that is
  not offered;
- positive: the plan links on the page (our pay page since 2026-12-23) are exactly the three offered plans (Monthly = every Join button), and where the page
  lists plans they are Weekly, Monthly, Yearly in that order.
Variants: the story landing (feature sections + interactive hero, features without the hero, the tabbed block), the
SCOUT_LANDING_STORY=0 rollback, the ad page (SCOUT_LANDING_AD=1), the classic page (SCOUT_UI_V3=0) and its UI_NEXT restyle, plus
/auth/me and a members-only 401 answer (the member gates draw their plan list from these) and the gate sources themselves.
Root tests never import sports or lol (the sports gate is checked as its served source file)."""
import gzip
import json
import re
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import landing_v3
import plans
import server
from tests.test_landing import cookie
from tests.test_landing_v3 import srv, seed, board, get  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
THREE = ["plan_4zOzRl7roBDFf", "plan_8d2GVuU7671mD", "plan_G9ohvBxAxCheT"]          # Weekly, Monthly, Yearly (registry order)
MONTHLY = "https://whop.com/checkout/plan_8d2GVuU7671mD"
PAY = ["/pay?plan=weekly", "/pay?plan=monthly", "/pay?plan=yearly"]                 # where a plan button leads (plans.button_url)
NOT_OFFERED = ["plan_llXQ8ebwMzfRd", "plan_fuM25oisxzQEH", "plan_0n9qau7Yt9G5r", "plan_ZSpLGB3mTmagK"]
GONE_PRICES = ["$69.99", "$139.99", "$500"]
TRIAL_WORDS = re.compile(r"\btrial\b|\bday free\b|\bdays free\b|\bfree day\b|\bfree for \d|\btry (it |prop grader )?free\b|"
                         r"\bfirst day is free\b|\bstart free\b", re.I)
VARIANTS = {
    "story-hero": {"SCOUT_LANDING_STORY": "1", "SCOUT_LANDING_FEATURES": "1", "SCOUT_LANDING_HERO": "1"},
    "story-features": {"SCOUT_LANDING_STORY": "1", "SCOUT_LANDING_FEATURES": "1", "SCOUT_LANDING_HERO": "0"},
    "story-tabs": {"SCOUT_LANDING_STORY": "1", "SCOUT_LANDING_FEATURES": "0"},
    "rollback": {"SCOUT_LANDING_STORY": "0"},
    "ad": {"SCOUT_LANDING_AD": "1"},
    "classic": {"SCOUT_UI_V3": "0"},
    "classic-next": {"SCOUT_UI_V3": "0", "UI_NEXT": "1"},
}


@pytest.fixture
def live(srv, monkeypatch):
    """The real handler on a free port, with the registry's own checkouts (no test overrides) and a seeded board + reviews."""
    for k in ("LANDING_MONTHLY_URL", "LANDING_WEEKLY_URL", "LANDING_JOIN_URL", "PLANS_SHOW", "PLANS_HIDE", "SCOUT_LANDING_AD", "SCOUT_PAY", "SCOUT_PAY_LINKS",
              "UI_NEXT", "SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LANDING_TRIAL_URL", "https://whop.com/checkout/plan_llXQ8ebwMzfRd")   # a stale setting drives nothing
    monkeypatch.setattr(landing_v3, "_kick", lambda *a: None)          # the first build is the served one (no background rebuild)
    monkeypatch.setattr(server, "_LANDING", {"raw": None, "url": None, "data": b""})
    monkeypatch.setattr(server, "_LANDING_RV", {"body": None, "has": False})
    seed(srv, monkeypatch, board())
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    landing_v3.reset()


def fetch(port, path, headers=None):
    st, h, body = get(port, path, headers)
    if h.get("content-encoding") == "gzip":
        body = gzip.decompress(body)
    return st, h, body.decode("utf-8")


def visible(s):
    s = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", s)
    s = re.sub(r"<[^>]+>", " ", s).replace("&nbsp;", " ").replace(" ", " ")
    return re.sub(r"\s+", " ", s)


def offers_only_the_three(s, where):
    assert not TRIAL_WORDS.search(visible(s)), (where, TRIAL_WORDS.search(visible(s)).group(0))
    assert not re.search(r"\btrial\b", s, re.I), (where, "the word 'trial' in the bytes (script, attribute or meta)")
    for x in NOT_OFFERED + GONE_PRICES:
        assert x not in s, (where, x)
    ids, ours = re.findall(r"https://whop\.com/checkout/(plan_[A-Za-z0-9]+)", s), re.findall(r"/pay\?plan=[^\"&<]*", s)
    assert ids or ours, where
    assert set(ids) <= set(THREE) and set(ours) <= set(PAY), (where, sorted(set(ids)), sorted(set(ours)))


@pytest.mark.parametrize("variant", sorted(VARIANTS))
def test_every_landing_variant_offers_exactly_the_three_plans(live, monkeypatch, variant):
    for k, v in VARIANTS[variant].items():
        monkeypatch.setenv(k, v)
    landing_v3.reset()
    st, _h, s = fetch(live, "/")
    assert st == 200 and "<html" in s
    offers_only_the_three(s, variant)
    grid = s[s.index('<ul class="pk"'):]
    grid = grid[:grid.index("</ul>")]
    assert re.findall(r'<a class="pk-c(?: ft)?" href="([^"]+)"', grid) == PAY, variant
    assert re.findall(r'<a class="pk-c ft" href="([^"]+)"', grid) == [PAY[1]], variant              # Monthly marked
    for price in ("$9.99", "$24.99", "$249.99"):
        assert price in grid, (variant, price)
    if variant.startswith("classic"):
        joins = re.findall(r'<a class="btn primary[^"]*" href="([^"]+)">Join', s)
    else:
        joins = re.findall(r'<a class="(?:btn|lad-btn)[^"]*"[^>]*href="([^"]+)"[^>]*>\s*Join', s)
    assert joins and set(joins) == {PAY[1]}, (variant, set(joins))                                   # every Join opens Monthly


def test_auth_me_and_members_only_answers_list_the_three(live):
    for headers in ({}, cookie(ok=False)):
        st, _h, s = fetch(live, "/auth/me", headers)
        assert st == 200
        offers_only_the_three(s, "/auth/me")
        d = json.loads(s)
        assert [p["checkout"].rsplit("/", 1)[1] for p in d["plans"]] == THREE
        assert [p["name"] for p in d["plans"]] == ["Weekly", "Monthly", "Yearly"]
        assert [p["featured"] for p in d["plans"]] == [False, True, False]
    st, _h, s = fetch(live, "/api/board", cookie(ok=False))
    assert st == 401
    offers_only_the_three(s, "/api/board 401")
    assert [p["key"] for p in json.loads(s)["plans"]] == ["weekly", "monthly", "yearly"]


@pytest.mark.parametrize("path", ["/", "/lol", "/reviews"])
def test_member_pages_print_no_trial_for_a_signed_in_non_member(live, monkeypatch, path):
    """The gate pages themselves (served HTML): no trial wording and no plan of their own - their plan list is /auth/me's."""
    monkeypatch.setattr(server, "lol_public", lambda: True)
    st, _h, s = fetch(live, path, cookie(ok=False))
    assert st == 200
    assert not TRIAL_WORDS.search(visible(s)), (path, TRIAL_WORDS.search(visible(s)).group(0))
    for x in NOT_OFFERED + GONE_PRICES:
        assert x not in s, (path, x)


@pytest.mark.parametrize("rel", ["web/index.html", "web/lol.html", "web/sports/shell.js", "web/v3/views.js", "web/reviews.js",
                                 "web/reviews.html", "web/landing.html", "web/v3/landing-story.html", "web/v3/landing.html",
                                 "web/v3/landing-demo.html", "web/v3/landing-features.js", "web/v3/landing-hero.js",
                                 "web/v3/landing-story.js", "web/v3/landing-page.js", "web/v3/landing-demo.js"])
def test_page_sources_carry_no_trial_offer(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert not TRIAL_WORDS.search(src.replace("&nbsp;", " ")), (rel, TRIAL_WORDS.search(src.replace("&nbsp;", " ")).group(0))
    for x in NOT_OFFERED + GONE_PRICES:
        assert x not in src, (rel, x)


def test_the_restore_switch_is_the_owners_and_defaults_back_to_three(live, monkeypatch):
    """PLANS_SHOW restores another plan without code (owner's call); unset, the site is back to the three."""
    monkeypatch.setenv("PLANS_SHOW", "weekly,monthly,yearly,lifetime")
    st, _h, s = fetch(live, "/auth/me")
    assert [p["key"] for p in json.loads(s)["plans"]] == ["weekly", "monthly", "yearly", "lifetime"]
    monkeypatch.delenv("PLANS_SHOW")
    st, _h, s = fetch(live, "/auth/me")
    assert [p["key"] for p in json.loads(s)["plans"]] == ["weekly", "monthly", "yearly"]
    assert plans.visible() == tuple(plans.get(k) for k in ("weekly", "monthly", "yearly"))


# ---------------------------------------------------------------- review 2026-11-30: the join links open the Monthly checkout
APP_PAGE = "https://whop.com/1timeesports/exp_W6a3m1Ps4dxbCG/app/"     # whop_auth.JOIN_URL: the member app page (Renew only)
GATED_401 = ["/api/board", "/api/lol/board", "/api/results", "/api/search?q=x", "/api/slip_studio/history"]


def test_every_join_link_in_the_served_answers_is_the_monthly_checkout(live, monkeypatch):
    """Every gate's join button is fed by 'join' (plans.join_url: the Monthly checkout), never by the Whop app page; 'upgrade' stays
    the app page for the Renew link of a member whose membership ended. Checked through the real Handler: /auth/me signed out and as
    a signed-in non-member, every members-only 401 the gates read, and /api/reviews/me."""
    import whop_auth
    monkeypatch.delenv("WHOP_UPGRADE_URL", raising=False)
    monkeypatch.setattr(server, "lol_public", lambda: True)
    assert whop_auth.upgrade_url() == APP_PAGE
    for headers in ({}, cookie(ok=False)):
        st, _h, s = fetch(live, "/auth/me", headers)
        d = json.loads(s)
        assert st == 200 and d["join"] == MONTHLY and d["upgrade"] == APP_PAGE, headers
    for path in GATED_401:
        for headers in ({}, cookie(ok=False)):
            st, _h, s = fetch(live, path, headers)
            d = json.loads(s)
            assert st == 401 and d["error"] == "members_only" and d["join"] == MONTHLY and d["upgrade"] == APP_PAGE, (path, headers)
            offers_only_the_three(s, path)
    st, _h, s = fetch(live, "/api/reviews/me", cookie(ok=False))
    d = json.loads(s)
    assert st == 200 and d["join"] == MONTHLY and APP_PAGE not in s
    assert [p["checkout"] for p in d["plans"]] == ["https://whop.com/checkout/" + x for x in THREE]


@pytest.mark.parametrize("bad", ["https://whop.com/checkout/plan_llXQ8ebwMzfRd", "https://whop.com/checkout/plan_ZSpLGB3mTmagK",
                                 "https://whop.com/checkout/plan_unknownOption1", APP_PAGE])
def test_a_stale_url_setting_cannot_put_another_plan_on_a_join_button(live, monkeypatch, bad):
    """Reproduced 2026-11-30: LANDING_MONTHLY_URL = the trial checkout made every v3 Join button and the 'Monthly' card open the trial;
    LANDING_JOIN_URL = Lifetime did the same on the classic page. Now such a value is ignored everywhere it could reach a visitor."""
    for k in ("LANDING_MONTHLY_URL", "LANDING_WEEKLY_URL", "LANDING_JOIN_URL"):
        monkeypatch.setenv(k, bad)
    st, _h, s = fetch(live, "/auth/me", cookie(ok=False))
    d = json.loads(s)
    assert d["join"] == MONTHLY and [p["checkout"] for p in d["plans"]] == ["https://whop.com/checkout/" + x for x in THREE]
    st, _h, s = fetch(live, "/api/board", cookie(ok=False))
    assert st == 401 and json.loads(s)["join"] == MONTHLY
    for variant in ("story-hero", "classic"):
        for k, v in VARIANTS[variant].items():
            monkeypatch.setenv(k, v)
        landing_v3.reset()
        st, _h, page = fetch(live, "/")
        assert st == 200 and bad not in page, variant
        offers_only_the_three(page, variant)
        for k in VARIANTS[variant]:
            monkeypatch.delenv(k)
