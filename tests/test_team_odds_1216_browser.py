"""to-1: the match banner prints each team's odds beside its own name, in the member's Odds format, inside the card on every width; with no
current price the banner is exactly the one before. Every check is the drawn page."""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tests.test_bugfix_1216_browser import open_card, open_page
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_upgrade_browser import browser, context, env  # noqa: F401

SHOTS = os.environ.get("TEAM_ODDS_SHOTS")
ROUTE = "**/api/upgrade/team-odds?*"


def serve(p, events):
    p.unroute(ROUTE)
    p.route(ROUTE, lambda r: r.fulfill(status=200, json={"sport": "cs2", "events": events}))


@pytest.mark.parametrize("width", [320, 390, 768, 1440])
def test_each_team_has_its_own_price(browser, env, expansion, monkeypatch, width):  # noqa: F811
    c, p = open_page(browser, env, monkeypatch, width)
    try:
        serve(p, {})
        open_card(p)
        p.wait_for_selector("#hub-detail .v3p-match")
        p.wait_for_timeout(600)
        assert p.locator("#hub-detail .v3p-odds, #hub-detail .v3p-odds-src").count() == 0
        names = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-match .sc-matchup__team b')].map(b => b.textContent)")
        eid = p.evaluate("""async () => { const k = document.getElementById('hub-detail').dataset.id, d = await (await fetch('/api/upgrade/board')).json();
          const r = d.records.find(r => [r.sport, r.offer.platform, r.offer.offer_id].join('|') === k); return r.event.id; }""")
        if SHOTS:
            p.screenshot(path=str(Path(SHOTS) / f"before_{width}.png"))
        now = datetime.now(timezone.utc)
        serve(p, {eid: {"teams": names[::-1], "prices": [2.6, 1.5], "kind": "decimal", "source": "Thunderpick",
                        "seen_at": (now - timedelta(minutes=4)).isoformat(), "expires_at": (now + timedelta(minutes=60)).isoformat()}})
        p.reload()
        if not p.locator("#hub-detail .v3p-match").count():
            open_card(p)
        p.wait_for_selector("#hub-detail .v3p-odds")
        p.wait_for_timeout(500)
        got = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-match .sc-matchup__team')].map(t => [t.querySelector('b').textContent, t.querySelector('.v3p-odds').textContent])")
        assert got == [[names[0], "\u2212200"], [names[1], "+160"]], got
        assert p.locator("#hub-detail .v3p-odds-src").inner_text().split() == "Thunderpick 4 min ago".split()
        out = p.evaluate("""() => { const m = document.querySelector('#hub-detail .v3p-match').getBoundingClientRect();
          return [...document.querySelectorAll('#hub-detail .v3p-odds, #hub-detail .v3p-odds-src')].every(e => { const r = e.getBoundingClientRect();
            return r.width > 0 && r.left >= m.left && r.right <= m.right + .5 && r.top >= m.top && r.bottom <= m.bottom + .5 && e.scrollWidth <= e.clientWidth + 1; }); }""")
        assert out
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if SHOTS:
            p.screenshot(path=str(Path(SHOTS) / f"after_{width}.png"))
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("width,prices,expected", [
    (320, [.595, .405], ["40.5%", "59.5%"]),
    (390, [.385, .615], ["61.5%", "38.5%"]),
    (768, [.505, .495], ["49.5%", "50.5%"]),
    (1440, [.49, .55], ["55%", "49%"]),  # separate contracts must not be normalized
])
def test_half_percent_match_prices_keep_their_precision(browser, env, expansion, monkeypatch, width, prices, expected):
    """Independent rounding put both halves of a two-outcome Polymarket contract up to 101%."""
    c, p = open_page(browser, env, monkeypatch, width)
    try:
        serve(p, {})
        open_card(p)
        p.wait_for_selector("#hub-detail .v3p-match")
        names = p.locator("#hub-detail .v3p-match .sc-matchup__team b").all_text_contents()
        eid = p.evaluate("""async () => { const k = document.getElementById('hub-detail').dataset.id, d = await (await fetch('/api/upgrade/board')).json();
          const r = d.records.find(r => [r.sport, r.offer.platform, r.offer.offer_id].join('|') === k); return r.event.id; }""")
        now = datetime.now(timezone.utc)
        serve(p, {eid: {"teams": names[::-1], "prices": prices, "kind": "chance",
                        "source": "Kalshi" if width == 1440 else "Polymarket", "seen_at": now.isoformat(),
                        "expires_at": (now + timedelta(minutes=30)).isoformat()}})
        p.reload()
        if not p.locator("#hub-detail .v3p-match").count():
            open_card(p)
        p.wait_for_selector("#hub-detail .v3p-odds")
        p.wait_for_timeout(350)
        odds = p.locator("#hub-detail .v3p-match .v3p-odds")
        assert odds.all_text_contents() == expected
        assert odds.evaluate_all("els => els.every(e => e.getAttribute('aria-label').endsWith(e.textContent) && e.scrollWidth <= e.clientWidth+1)")
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if SHOTS:
            p.screenshot(path=str(Path(SHOTS) / f"chance_{width}.png"))
        assert not p.errors
    finally:
        c.close()
