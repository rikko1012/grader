"""The active player and board share one cold team-price read."""
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from tests.test_bugfix_1216_browser import open_card, open_page
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_upgrade_browser import browser, env  # noqa: F401


def test_team_odds_wait_once_and_leave_the_visible_phone_card_at_expiry(browser, env, expansion, monkeypatch):
    c, p = open_page(browser, env, monkeypatch, 390)
    p.route("**/*", lambda route: route.fallback() if route.request.url.startswith(env.url + "/") else route.abort())
    seen, rows = [], {}

    def serve(route):
        sport = parse_qs(urlsplit(route.request.url).query)["sport"][0]
        if sport != "cs2":
            return route.fulfill(json={"sport": sport, "events": {}})
        seen.append(time.monotonic())
        if len(seen) == 1:
            return route.fulfill(status=503, headers={"Retry-After": "7"}, json={"error": "temporarily_busy"})
        now = datetime.now(timezone.utc)
        doc = {key: {"teams": teams, "prices": [-140, 120], "kind": "american", "source": "Book",
                     "seen_at": now.isoformat(), "expires_at": (now + timedelta(seconds=3)).isoformat()}
               for key, teams in rows.items()}
        return route.fulfill(json={"sport": sport, "events": doc}, headers={"X-Served-At": now.isoformat()})
    try:
        # Install the route before a new page gets a chance to prefetch.
        rows.update(p.evaluate("""async () => {
          const d = await (await fetch('/api/upgrade/board')).json();
          return Object.fromEntries(d.records.map(r=>[r.event.id, r.event.teams || [r.player.team,r.player.opponent]]));
        }"""))
        p.route("**/api/upgrade/team-odds?*", serve)
        p.reload()
        open_card(p)
        p.wait_for_selector("#hub-detail .v3p-match")
        p.evaluate("() => { document.dispatchEvent(new Event('visibilitychange')); window.dispatchEvent(new Event('online')); }")
        p.wait_for_timeout(1400)
        assert len(seen) == 1 and not p.locator("#hub-detail .v3p-odds").count()
        p.wait_for_selector("#hub-detail .v3p-odds", timeout=13000)
        assert len(seen) == 2 and seen[1] - seen[0] >= 6.99
        assert p.locator("#hub-detail .v3p-odds").count() == 2
        p.wait_for_function("!document.querySelector('#hub-detail .v3p-odds, #hub-detail .v3p-odds-src')", timeout=5500)
        assert len(seen) == 2
        assert not p.errors
    finally:
        c.close()
