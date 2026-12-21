"""Browser-only checks with local sports snapshots and controlled discovery timing."""
import pytest

import server
from tests.test_upgrade_browser import DESK, PHONE, browser, context, env  # noqa: F401
from tests.test_workspace_newsports_1211 import SW, ns, offer, publish  # noqa: F401
from tests.test_workspace_newsports_1211_browser import fixture_board, open_board


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desktop"])
def test_cold_all_recovers_college_inventory_after_interrupted_retry(browser, env, ns, monkeypatch, tmp_path, size):
    fixture_board(ns, monkeypatch, tmp_path)
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    for sport, stat, role, player in [
        ("cbb", "points", "G", "Test Guard"), ("cfb", "pass_yds", "QB", "Test Quarterback"),
    ]:
        publish(ns, monkeypatch, sport, [offer(sport, sport+"-1", stat=stat, role=role, player=player)])
        monkeypatch.setenv(SW[sport], "1")
    c = context(browser, env, size)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    calls, errors, outages = [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        # The first retry expires while the phone is locked / browser tab hidden.
        # Advance only the discovery clock. Do not wait for the 60s periodic poll.
        page.add_init_script("""
            const realTimer = window.setTimeout;
            window.setTimeout = (fn,ms,...args)=>{
              if(ms===4100 && !window.discoveryDue){
                window.discoveryDue = fn;
                return -501;
              }
              return realTimer(fn,ms,...args);
            };
        """)
        def delayed(route):
            calls.append(1)
            me = route.fetch().json()
            if len(calls) == 1:
                for sport in ("cbb", "cfb"):
                    del me["sports"][sport]
                    del me["features"]["new_sports"][sport]
                me["features"]["discovery_pending"] = True
            route.fulfill(json=me)

        page.route("**/api/upgrade/me", delayed)
        def outage(route):
            outages.append(1)
            route.fulfill(status=503, json={"error": "unavailable"})

        page.route("**/api/upgrade/book-lines*", outage)
        page.goto(env.url + "/#/board")
        page.locator('#hub-sports [data-id="wnba"]').wait_for(timeout=20000)
        page.wait_for_function("typeof window.discoveryDue === 'function'")
        assert not page.locator('#hub-sports [data-id="cbb"], #hub-sports [data-id="cfb"]').count()
        page.evaluate("""() => {
            const now = Date.now;
            Date.now = () => now() + 6000;
            Object.defineProperty(document, "hidden", {configurable:true,value:true});
            window.discoveryDue();
            delete document.hidden;
            document.dispatchEvent(new Event("visibilitychange"));
            document.dispatchEvent(new Event("visibilitychange"));
            window.dispatchEvent(new Event("online"));
        }""")
        for sport, player in (("cbb", "Test Guard"), ("cfb", "Test Quarterback")):
            page.locator(f'#hub-sports [data-id="{sport}"]').wait_for(timeout=8000)
            page.locator("#hub-table tr[data-record]").filter(has_text=player).first.wait_for(timeout=5000)
        assert page.locator('#hub-sports [data-id="all"]').get_attribute('aria-pressed') == 'true'
        assert outages and len(calls) == 2 and not errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desktop"])
def test_only_source_unavailability_falls_back_not_search(browser, env, ns, monkeypatch, tmp_path, size):
    fixture_board(ns, monkeypatch, tmp_path)
    c, page = open_board(browser, env, size, "wnba")
    try:
        tab = page.locator('#hub-sports [data-id="wnba"]')
        # A search can mask the loaded lines. This is never a reason to leave the selected tab.
        page.locator("#hub-q").evaluate("""e=>{
            e.value="Kaito"; e.dispatchEvent(new Event("input", {bubbles:true}));
        }""")
        page.wait_for_timeout(300)
        assert tab.get_attribute("aria-pressed") == "true"

        def unavailable(route):
            board = route.fetch(headers={"if-none-match": ""}).json()
            assert board["records"]
            board["feeds"] = {"prizepicks": {"state": "stale"}}
            route.fulfill(json=board)

        page.route("**/api/upgrade/board?sport=wnba*", unavailable)
        page.locator('#hub-board-section [data-hub="refresh"]').first.evaluate("b=>b.click()")
        tab.wait_for(state="detached", timeout=12000)
        page.locator('#hub-sports [data-id="all"][aria-pressed=true]').wait_for(timeout=5000)
        assert page.locator("#hub-q").input_value() == "Kaito"
        page.locator("#hub-table tr[data-record]").filter(has_text="Kaito").first.wait_for(timeout=10000)
        assert not page.errors
    finally:
        c.close()
