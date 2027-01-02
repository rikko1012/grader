"""A warming response on the actual member page leaves the match visible and rechecks itself."""
from datetime import datetime, timedelta, timezone

from tests.test_bugfix_1216_browser import open_card, open_page
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_upgrade_browser import browser, env  # noqa: F401


def test_delayed_team_quotes_arrive_without_reopening_card(browser, env, expansion, monkeypatch):
    c, p = open_page(browser, env, monkeypatch, 390)
    calls, events = [], {}
    def serve(route):
        calls.append(route.request.headers.get("prefer"))
        if len(calls) == 1:
            route.fulfill(status=202, headers={"Retry-After":"2"}, json={"sport":"cs2","warming":True})
        else:
            route.fulfill(status=200, json={"sport":"cs2","events":events})
    try:
        p.route("**/api/upgrade/team-odds?sport=cs2", serve)
        open_card(p)
        p.wait_for_selector("#hub-detail .v3p-match")
        p.wait_for_function("window.ScoutV3.teamPrices.get('cs2')?.error?.status === 202", timeout=5000)
        assert calls == ["respond-async"]
        assert p.locator("#hub-detail .v3p-odds").count() == 0
        names = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-match .sc-matchup__team b')].map(b => b.textContent)")
        eid = p.evaluate("""async () => { const k = document.getElementById('hub-detail').dataset.id, d = await (await fetch('/api/upgrade/board')).json();
          return d.records.find(r => [r.sport, r.offer.platform, r.offer.offer_id].join('|') === k).event.id; }""")
        now = datetime.now(timezone.utc)
        events[eid] = {"teams":names,"prices":[1.5,2.6],"kind":"decimal","source":"Thunderpick",
                       "seen_at":now.isoformat(),"expires_at":(now+timedelta(minutes=30)).isoformat()}
        p.wait_for_selector("#hub-detail .v3p-odds", timeout=8000)
        assert len(calls) == 2
        assert p.evaluate("window.ScoutV3.teamPrices.get('cs2').pendingReads") == 0
    finally:
        c.close()
