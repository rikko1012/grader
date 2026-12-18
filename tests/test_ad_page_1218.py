"""ad-page-1218 (owner 2026-12-18): Whop Ads held every ad pointed at the home page, so the ads get their own plain page, /research.
It describes the product as a player-stat research tool in the site's look, carries the Whop Pixel once, keeps Join a plain checkout
link, is never indexed and leaves every other page alone. SCOUT_AD_PAGE=0 = unknown route."""
import re

import landing_v3
import seo

JOIN = "https://whop.com/checkout/plan_x"
WORDS = re.compile(r"\b(picks?|slips?|bets?|betting|wager\w*|sportsbooks?|pick.?em|gambl\w*|parlay\w*|payouts?|prizepicks|underdog|"
                   r"hit rate|win rate|profit\w*|guarantee\w*|lock\w*)\b", re.I)


def text(body):
    s = body.decode("utf-8")
    s = re.sub(r"(?s)<(script|style)[^>]*>.*?</\\1>", " ", s)
    return re.sub(r"<[^>]+>", " ", s)


def test_page_is_plain_research_copy_with_no_unfilled_marks(monkeypatch):
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    body = seo._build_ad_page(JOIN)
    t = text(body)
    assert "{{" not in body.decode() and "research tool for player stat lines" in t and "A chance, not a promise." in t
    assert not WORDS.search(t), WORDS.search(t)
    assert body.count(b'href="' + JOIN.encode() + b'"') == 3                 # Join stays a plain checkout link, three times
    assert b'<meta name="robots" content="noindex">' in body and landing_v3.PRICE_M.encode() in body
    import landing_multi2 as m2
    sp = m2.sports(landing_v3.sports_on())                                   # every sport the landing names, not only the six with a page
    assert len(sp) >= len(seo.sports()) and f"{len(sp)} sports and esports on one board" in t
    for x in sp:
        assert m2._name(x) in t
    assert "Letter grades are on " + m2._list([m2._name(x) for x in sp if m2.props(x)["graded"]]) in t


def test_route_switch_pixel_and_sitemap(monkeypatch):
    monkeypatch.delenv("SCOUT_AD_PAGE", raising=False)
    assert seo.handles("/research") and "/research" not in seo.public_paths() and "/research" not in seo.sitemap_xml().decode()
    monkeypatch.setenv("SCOUT_AD_PAGE", "0")
    assert not seo.handles("/research")
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    off = seo.ad_page(JOIN)
    monkeypatch.delenv("SCOUT_WHOP_PIXEL", raising=False)
    on = seo.ad_page(JOIN)
    assert b"whop.tw" not in off and on.count(landing_v3.WHOP_PIXEL.encode()) == 1 and on.replace(landing_v3.WHOP_PIXEL.encode(), b"") == off
    assert seo.ad_page(JOIN) is on                                             # one bytes object (ETag / gzip keyed on it)
