"""The real player card handles a deferred calls archive without leaking between players."""
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401


def archive(row):
    over = row["side"] == "More"
    side = "over" if over else "under"
    call = dict(start="2023-01-09T18:00:00Z", logged_at="2023-01-09T17:45:00Z",
                match="hltv-7000123", player_source="hltv", player_id=row["player_id"],
                opponent="Against " + row["nick"], book=row["book"], line_type=row.get("odds_type", "standard"),
                stat=row["prop"], scope=row["scope"], line=35.5, actual=37 if over else 34,
                result=side, grader_side_won=True, counted=True, call=dict(side=side, p=0.63))
    return dict(sport="cs2", tab="calls", version="arch-1", player={"id": row["player_id"]}, calls=[call])


@pytest.mark.parametrize("mode", ["complete", "leave", "close", "switch", "late", "long", "manual", "abandon"])
def test_calls_pending_on_history(phone, env, monkeypatch, mode):
    monkeypatch.setenv("SCOUT_ARCHIVE_1220", "1")
    monkeypatch.setenv("SCOUT_WB_CALLS", "1")
    rows = {r["id"]: r for r in env.rows}
    asked, held = [], []

    def handle(route):
        q = parse_qs(urlsplit(route.request.url).query)
        if q.get("tab") != ["calls"]:
            return route.fulfill(json={"available": False})
        row = rows[q["id"][0]]
        asked.append((row["nick"], q))
        if len(asked) == 1 or (mode in ("long", "manual", "abandon") and len(asked) <= 7):
            return route.fulfill(status=202, json={"sport": "cs2", "tab": "calls", "pending": True})
        if mode == "late" and row["nick"] == "vargo":
            held.append((route, row))
            return
        route.fulfill(json=archive(row))

    def setup(page):
        page.route("**/api/upgrade/archive?*", handle)

    p = phone("/#/board?sport=cs2", w=390, h=844, setup=setup)
    panel = p.locator("#hub-detail .rc-panel")
    picker = p.locator("#hub-detail .v3p-picker3 select")

    def history(player):
        p.locator('#hub-rows tr[data-record^="cs2|"]').filter(has_text=player).first.locator(".h-player").first.click()
        picker.select_option("history")
        panel.wait_for()

    if mode in ("long", "manual", "abandon"):
        # Complete the short retry intervals then control only the long pause.
        p.evaluate("""() => {
            const timer = window.setTimeout.bind(window);
            window.setTimeout = (fn,ms,...args) => {
                if (ms===18000) {
                    window.delayedCalls=fn;
                    return timer(fn,60000,...args);
                }
                return timer(fn,[3000,4000,6000,8000,10000,12000].includes(ms)?80:ms,...args);
            };
        }""")
    history("vargo")
    if mode in ("long", "manual", "abandon"):
        check = panel.get_by_role("button", name="Check now")
        check.wait_for()
        assert len(asked) == 7
        assert "No verified calls" not in panel.inner_text() and "unavailable" not in panel.inner_text()
        if mode == "abandon":
            picker.select_option("results")
            p.evaluate("() => window.delayedCalls()")
            p.wait_for_timeout(200)
            assert len(asked) == 7 and not panel.is_visible()
            return
        if mode == "manual":
            check.click()
        p.evaluate("() => window.delayedCalls()")
        panel.get_by_text("vs Against vargo").wait_for()
        assert "37 · Hit" in panel.inner_text()
        assert len(asked) == 8 and asked[-1] == asked[0]
        return
    panel.get_by_text("Checking past calls for this line", exact=False).wait_for()
    assert asked[0][1].get("defer") == ["1"]
    if mode == "complete":
        panel.get_by_text("vs Against vargo").wait_for()
        assert "37 · Hit" in panel.inner_text()
        assert len(asked) == 2 and asked[0] == asked[1]
    elif mode in ("leave", "close"):
        if mode == "leave":
            picker.select_option("results")
        else:
            p.keyboard.press("Escape")
            p.locator("#hub-card").wait_for(state="hidden")
        p.wait_for_timeout(3400)
        assert len(asked) == 1 and not panel.is_visible()
    else:
        if mode == "late":
            p.wait_for_timeout(3400)
            assert len(held) == 1
        p.keyboard.press("Escape")
        p.locator("#hub-card").wait_for(state="hidden")
        # Check even a result immediately replaced during the next card's draw.
        p.evaluate("""() => {
            window.ghostCall = false;
            new MutationObserver(changes => {
                if (changes.some(c => [...c.addedNodes].some(n => n.textContent.includes('Against vargo'))))
                    window.ghostCall = true;
            }).observe(document.getElementById('hub-detail'), {subtree:true, childList:true});
        }""")
        history("orlo")
        panel.get_by_text("vs Against orlo").wait_for()
        if mode == "late":
            route, row = held.pop()
            with p.expect_response(lambda response: response.url == route.request.url):
                route.fulfill(json=archive(row))
            p.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
        else:
            p.wait_for_timeout(3400)
        names = [name for name, _ in asked]
        assert names == (["vargo", "vargo", "orlo"] if mode == "late" else ["vargo", "orlo"])
        assert "Against orlo" in panel.inner_text() and "Against vargo" not in panel.inner_text()
        assert not p.evaluate("window.ghostCall")
    assert not p.errors, p.errors
