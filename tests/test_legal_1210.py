"""legal-1210 (launch blocker: no Privacy Policy or Terms of Service on the public site): legal.py + its route in server.py.

- /terms, /privacy and /contact answer 200 with server-rendered HTML on both hosts (propsgrader.com and the Render host), signed
  out, with SCOUT_SEO on or off; indexable on the canonical host only (noindex on the Render host), listed in the sitemap;
- the pages state the facts the code shows (Whop sign-in scope, cookies, no analytics, Whop billing) and the required terms
  (information only, 18+ / 21+, not affiliated, auto-renew + cancel in Whop, refunds per Whop checkout, acceptable use, public
  reviews, as-is, limitation of liability, changes, 1-800-GAMBLER), dated December 10, 2026;
- every public footer (landing templates, sport pages, /reviews, /record) and the member app's More sheet link them; /reviews and
  /record carry the landing's 18+ / 1-800-GAMBLER line."""
import re

import pytest

import legal
import seo
import whop_auth
from tests.test_seo_1210 import BRAND, RENDER, live, req, site  # noqa: F401
from tests.test_landing_v3 import srv  # noqa: F401

ROOT = seo.ROOT
PAGES = ("/terms", "/privacy", "/contact")
LINKS = ('href="/terms"', 'href="/privacy"', 'href="/contact"')


def _text(b):
    s = b.decode("utf-8") if isinstance(b, bytes) else b
    s = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", s)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))


@pytest.mark.parametrize("host", [BRAND, RENDER])
@pytest.mark.parametrize("path", PAGES)
def test_pages_answer_on_both_hosts_signed_out(live, host, path):
    st, h, body = req(live, path, host=host)
    assert st == 200 and h["content-type"].startswith("text/html")
    assert b'<link rel="canonical" href="https://propsgrader.com' + path.encode() + b'"' in body
    assert h.get("x-robots-tag") == (None if host == BRAND else "noindex")
    assert all(x.encode() in body for x in LINKS)                       # each page links the other two
    st, h, body = req(live, path, host=host, method="HEAD")
    assert st == 200 and body == b""


def test_support_leads_to_the_contact_page_which_names_our_site(live):
    st, h, _b = req(live, "/support", host=BRAND)
    assert st == 302 and h["location"] == "/contact"
    st, _h, body = req(live, "/contact", host=BRAND)
    assert b'href="https://1timeesports.com/"' in body and b"mailto:" not in body.replace(b"mailto:" + legal.SUPPORT_EMAIL.encode() if legal.SUPPORT_EMAIL else b"~", b"")
    assert "We do not read or keep your email address." in _text(legal.page("/privacy"))


def test_pages_do_not_depend_on_the_seo_flag(live, monkeypatch):
    monkeypatch.setenv("SCOUT_SEO", "0")
    for p in PAGES:
        st, _h, body = req(live, p)
        assert st == 200 and b"Prop Grader" in body


def test_sitemap_lists_terms_and_privacy(live):
    st, _h, body = req(live, "/sitemap.xml")
    locs = re.findall(r"<loc>([^<]+)</loc>", body.decode("utf-8"))
    assert st == 200 and locs[-2:] == ["https://propsgrader.com/terms", "https://propsgrader.com/privacy"]
    assert {"/terms", "/privacy", "/contact"} <= seo.public_paths()


def test_terms_cover_the_required_points():
    t = _text(legal.page("/terms"))
    assert "Last updated December 26, 2026" in t                              # the Apple plan's paragraph and the new ways to reach us
    for need in ("Nothing on Prop Grader is betting, financial or professional advice", "promise of any outcome", "at least 18 years old",
                 "21 where local law requires", "laws where you live", "not affiliated with or endorsed by PrizePicks, Underdog",
                 "sold and billed by Whop", "renew automatically", "cancel at any time from your Whop account",
                 "Refunds follow the terms shown at Whop checkout", "Do not share your account", "Do not scrape",
                 "resell", "shown publicly", '"as is"', "Limitation of liability", "not liable", "Changes to these terms",
                 "1-800-GAMBLER", "Contact"):
        assert need in t, need


def test_privacy_states_the_checked_facts():
    t = _text(legal.page("/privacy"))
    assert "Last updated " + legal.PRIVACY_UPDATED in t
    assert whop_auth.member_days() == 180 and "each visit renews it for up to 180 days" in t           # the session cookie's real lifetime
    assert "one on propsgrader.com that remembers for up to 180 days that a sign-in was started there, without your name" in t
    for need in ("Whop user id", "username or display name", "membership is active", "never receive or store your card",
                 "Picks and slips you track", "Reviews, ratings and photos", "metadata", "no advertising or analytics cookies of our own",
                 "no third-party analytics scripts", "anonymous daily totals: no IP address, cookie or per-visit record is saved", "Whop Pixel", "Global Privacy Control", "never load it", "the sport pages, Reviews, Terms, Privacy and Contact", "site-verification", "Google Fonts", "a.espncdn.com", "15 minutes", "90 days", "the sign-in was used there and on which day, without a name or an email address",
                 "never a phone number or email address", "do not sell your personal information",
                 "How long we keep it", "delete your account data yourself", "under 18", "Changes to this policy"):
        assert need in t, need


def test_privacy_claims_match_the_served_code():
    """No analytics / ad script in any public template, and sign-in asks Whop for the basic profile only."""
    src = (ROOT / "whop_auth.py").read_text(encoding="utf-8")
    assert '"scope": "openid profile"' in src
    srv_src = (ROOT / "server.py").read_text(encoding="utf-8")                # the cookies the policy lists, with their lifetimes
    assert "Max-Age=900" in srv_src and "Max-Age=7776000" in srv_src and "UI_NEXT_COOKIE" in srv_src
    # every external host a page asks the browser to load is named in the policy (Google Fonts, ESPN's image host, Whop's form on /pay)
    hosts = set()
    for f in (ROOT / "web").rglob("*"):
        if f.suffix in (".html", ".js", ".css") and f.is_file():
            page = f.read_text(encoding="utf-8", errors="ignore")
            if f == ROOT / "web/reviews.html":
                # This Open Graph preview is first-party metadata. Keep checking every actual page load.
                page = page.replace('<meta property="og:image" content="https://propsgrader.com/icon-512.png">', '', 1)
            if f.suffix == ".js":                        # a file's opening comment names the rules it follows; a browser never asks for those
                page = re.sub(r"(?s)\A\s*/\*.*?\*/", "", page, count=1)
            hosts |= set(re.findall(r"https://([a-z0-9.-]+\.[a-z]{2,})", page))
    loaded = hosts - {"app.underdogsports.com", "app.prizepicks.com", "www.prizepicks.com", "underdogfantasy.onelink.me", "discord.gg", "whop.com"}   # links (discord.gg: the free Discord invite, owner 2026-12-19; whop.com: the buyer's own card and account there)
    assert "fonts.googleapis.com" in loaded and loaded <= {"fonts.googleapis.com", "fonts.gstatic.com", "a.espncdn.com", "cdn.whop.com", "apps.apple.com"}, loaded      # Apple: a link an Apple subscriber taps, nothing is loaded from there
    policy = _text(legal.page("/privacy"))
    assert "Our pay page loads Whop's payment form from Whop (cdn.whop.com)" in policy and "not through our servers" in policy
    assert "we tell Whop whether you came from our site or our app, and the ad tags in the page's address if there are any" in policy     # `from` in pay.js
    asks = {f.relative_to(ROOT).as_posix() for f in (ROOT / "web").rglob("*") if f.suffix in (".html", ".js", ".css") and f.is_file()
            and "cdn.whop.com" in f.read_text(encoding="utf-8", errors="ignore")}
    assert asks == {"web/pay/pay.html", "web/pay/pay.js"}                  # "No other page of ours loads this form"
    script = (ROOT / "web/pay/pay.js").read_text(encoding="utf-8")       # "in a browser the pay page also loads the Whop Pixel ... inside our app, or with a signal, it does not"
    assert "skipPixel: !pixel" in script and "pixel = D.pixel === true && !quiet" in script
    assert "In a browser the pay page also loads the Whop Pixel described above; inside our iPhone app, or with a Global Privacy Control or Do Not Track signal, it does not." in policy
    assert "to the Join links that open Whop's checkout or our pay page." in policy
    trackers = re.compile(r"googletagmanager|google-analytics|gtag\(|plausible|posthog|hotjar|clarity\.ms|fbq\(|mixpanel|umami", re.I)
    for rel in ("web/landing.html", "web/v3/landing-story.html", "web/v3/landing.html", "web/v3/landing-demo.html",
                "web/v3/landing-multi.html", "web/seo/sport.html", "web/reviews.html", "web/record.html"):
        assert not trackers.search((ROOT / rel).read_text(encoding="utf-8")), rel


def test_member_wording_rules_on_the_legal_pages():
    for p in PAGES:
        t = _text(legal.page(p)).lower()
        assert "hit rate" not in t and "bo3" not in t
    assert "Lean Over / Lean Under" in _text(legal.page("/terms"))


@pytest.mark.parametrize("rel", ["web/landing.html", "web/v3/landing-story.html", "web/v3/landing.html", "web/v3/landing-demo.html",
                                 "web/v3/landing-multi.html", "web/seo/sport.html"])
def test_public_footers_link_the_legal_pages(rel):
    s = (ROOT / rel).read_text(encoding="utf-8")
    foot = re.search(r'(?s)<footer class="(?:lad-)?foot">(.*?)</footer>', s).group(1)
    assert all(x in foot for x in LINKS), rel
    assert '<nav aria-label="Footer">' in foot                           # seo.landing_extras still finds its anchor


@pytest.mark.parametrize("rel", ["web/reviews.html", "web/record.html"])
def test_reviews_and_record_footers_carry_links_and_the_age_line(rel):
    s = (ROOT / rel).read_text(encoding="utf-8")
    foot = re.search(r"(?s)<footer>(.*?)</footer>", s).group(1)
    assert all(x in foot for x in LINKS)
    assert "18+ only (21+ where local law requires). Gambling problem? Call" in foot and 'href="tel:18004262537"' in foot


def test_member_more_sheet_lists_the_legal_pages():
    s = (ROOT / "web/v3/shell.js").read_text(encoding="utf-8")
    assert "['help', 'Terms of Service', '/terms'], ['help', 'Privacy Policy', '/privacy'], ['help', 'Contact', '/contact']" in s
    assert "groups.push(['Legal', LEGAL_LINKS.map(" in s                  # after both branches (hub list and plain links)


def test_served_landing_footer_has_the_links(live):
    st, _h, body = req(live, "/")
    foot = re.search(r'(?s)<footer class="foot">(.*?)</footer>', body.decode("utf-8")).group(1)
    assert st == 200 and all(x in foot for x in LINKS) and 'aria-label="Sports"' in foot   # the seo sport links still added
    for p in ("/reviews", "/cs2-props"):
        st, _h, body = req(live, p)
        assert st == 200 and all(x.encode() in body for x in LINKS), p


def test_pages_are_built_once():
    assert legal.page("/terms") is legal.page("/terms")


def test_the_policy_prints_the_sign_in_time_in_use(monkeypatch):
    """signin-1223: SCOUT_STAY_SIGNED_IN=0 and SCOUT_FIND_SIGNIN=0 give back the 7 days and one cookie less."""
    monkeypatch.setenv("SCOUT_STAY_SIGNED_IN", "0")
    monkeypatch.setenv("SCOUT_FIND_SIGNIN", "0")
    t = _text(legal.page("/privacy"))
    assert "(each visit renews it for up to 7 days); two short-lived cookies (15 minutes)" in t and "180" not in t and "{days}" not in t


def test_the_policy_names_a_feature_only_while_it_is_switched_on(monkeypatch):
    """SCOUT_PAY=0 and SCOUT_APP_TOUR=0 give back the pages of before, and the policy is one of them: no word about a form or a note that is not there."""
    form = ("Our pay page", "Whop's payment form", "On our pay page you type", "your browser tab remembers for up to an hour when you used it and whether you paid")
    note = ("Our iPhone app also keeps, on that phone only",)
    plain = "<b>Payments.</b> Checkout and billing happen on Whop. We never receive or store your card or bank details.</p>"

    def policy(pay, app):
        monkeypatch.setenv("SCOUT_PAY", pay)
        monkeypatch.setenv("SCOUT_APP_TOUR", app)
        return [legal.page(p).decode("utf-8") for p in ("/privacy", "/terms")]

    for pay_on, app_on in (("1", "1"), ("1", "0"), ("0", "1"), ("0", "0"), ("1", "1")):
        text, terms = policy(pay_on, app_on)
        assert all((w in text) == (pay_on == "1") for w in form) and (plain in text) == (pay_on == "0"), (pay_on, app_on)
        assert all((w in text) == (app_on == "1") for w in note), (pay_on, app_on)
        assert "Last updated " + legal.PRIVACY_UPDATED in text
        day = "December 22, 2026" if (pay_on, app_on) == ("0", "0") else "December 26, 2026"
        assert "Last updated " + day in terms, (pay_on, app_on)
        assert "local storage keeps display choices such as the theme. " in text and text.count("<h2") == 11 and "  " not in re.sub(r"<style>.*?</style>", "", text, flags=re.S)
