"""A salary winner depends on the entire eligible pool, even the bench."""
import json
import time
from urllib.parse import urlsplit

import pytest

import workspace_api
import workspace_desk
from tests.test_desk_hub_1231_browser import sample
from tests.test_upgrade_browser import context, env, sync_api  # noqa: F401


@pytest.mark.parametrize("engine,width", [("chromium", 1440), ("webkit", 320)])
def test_new_best_center_invalidates_before_copy_or_auto_rebuild(env, monkeypatch, engine, width):
    # Each browser fixture has its own server but uses the same synthetic member.
    monkeypatch.setattr(workspace_desk, "_UPLOADS", {})
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    now = int(time.time()) // 60 * 60
    data, csv = sample(now)
    board = json.loads(data)
    original = workspace_api.GET["board"]

    # Two eligible centers, same salary, one roster slot. The first build
    # must prefer Player 5. Only bench player 10 changes on the next check.
    def contender(points):
        for row in board["records"]:
            if row["player"]["name"] == "Player 10" and row["market"]["stat"] == "points":
                row["scout"]["projection"] = points
                row["offer"]["revision"] = str(points)

    contender(10)
    rows = csv.splitlines()
    salary = b"\n".join([rows[0] + b",Injury Indicator,FPPG",
                         *(r + b",,15" for r in rows[1:]),
                         b"123456-111,C,Unavailable,5600,ATL@BOS,ATL,BOS,C,OUT,99",
                         b"123456-112,C,Reserve,5600,DET@LAC,LAC,DET,C,IR,99"])

    def answer(h, srv, q, *rest):
        if q.get("sport") == "nba":
            return h.send(200, board, headers={"Cache-Control": "private, no-store"})
        return original(h, srv, q, *rest)

    def local(route):
        if not route.request.url.startswith(env.url + "/"):
            return route.abort()
        if urlsplit(route.request.url).path == "/api/upgrade/game-books":
            return route.fulfill(json={"sport": "nba", "games": []})
        return route.continue_()

    monkeypatch.setitem(workspace_api.GET, "board", answer)
    with sync_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except sync_api.Error as exc:
            pytest.skip(f"{engine} missing: {exc}")
        ctx = context(browser, env, {"width": width, "height": 844})
        try:
            ctx.route("**/*", local)
            ctx.add_init_script("""try {
                localStorage.setItem('scout-tour-v1','seen');
                localStorage.setItem('pgdesk.v1.refresh','0');
            } catch {}""")
            p = ctx.new_page()
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.set_default_timeout(10000)
            p.goto(env.url + "/#/tools?v3=dfs&lg=nba")
            p.locator("[data-desk=site][data-key=fanduel]").click()
            p.locator(".pgd-dfs-head [data-desk=import]").click()
            lock = p.evaluate("""ms=>{const d=new Date(ms);
                return new Date(ms-d.getTimezoneOffset()*60000).toISOString().slice(0,16)}""",
                              (now + 7200) * 1000)
            p.locator("[data-field=fdTime]").fill(lock)
            p.locator("[data-field=fdTime]").dispatch_event("change")
            with p.expect_response(lambda r: "/api/upgrade/desk?" in r.url and r.request.method == "POST") as res:
                p.locator("[data-field=file]").set_input_files(
                    {"name": "test.csv", "mimeType": "text/csv", "buffer": salary})
            assert res.value.status == 200
            p.locator("[data-desk=forget]").wait_for()
            for key in ("111", "112"):
                unavailable = p.locator(f'.pgd-pin-actions [data-desk=lock][data-key="123456-{key}"]')
                assert unavailable.is_disabled()

            slots = p.locator("[data-desk=slot]")
            copy = p.locator("[data-desk=copy]")

            def solve():
                if not p.locator("[data-desk=solve]:visible").count():
                    p.locator("[data-desk=right-pane][data-key=lineup]:visible").first.click()
                p.locator("[data-desk=solve]:visible").first.click()

            def winner(center):
                p.locator(f'[data-desk=slot][data-key="123456-{center}"]').wait_for(state="attached")
                ids = slots.evaluate_all("rows=>rows.map(r=>r.dataset.key)")
                assert set(ids) == {f"123456-{i}" for i in (*range(101, 105), *range(106, 110), center)}
                assert len(ids) == 9 and copy.count() == 1

            def dismiss():
                if p.locator(".pgd-sheet-top [data-desk=hide]").is_visible():
                    p.locator(".pgd-sheet-top [data-desk=hide]").click()
                    p.locator(".pgd-overlay").wait_for(state="detached")

            def refresh():
                dismiss()
                button = p.locator(".pgd-header [data-desk=refresh]")
                button.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
                with p.expect_response(lambda r: "/api/upgrade/board?sport=nba" in r.url) as res:
                    button.click()
                assert res.value.status == 200
                p.locator(".pgd-header [data-desk=refresh]:enabled").wait_for()

            # Zero setup is now the default, including a first solution.
            winner(105)
            auto = p.locator("[data-desk=auto-solve]")
            assert auto.get_attribute("aria-pressed") == "true"
            # Members can still pause rebuilds. A stale result must
            # disappear even when the solver is deliberately paused.
            if not auto.is_visible():
                p.locator(".pgd-floating [data-desk=lineup]").click()
            auto.click()
            assert auto.get_attribute("aria-pressed") == "false"
            refresh()
            winner(105)
            contender(34)
            refresh()
            assert not slots.count() and not copy.count()
            solve()
            winner(110)
            auto = p.locator("[data-desk=auto-solve]")
            assert auto.get_attribute("aria-pressed") == "false"
            auto.click()
            assert auto.get_attribute("aria-pressed") == "true"
            contender(10)
            refresh()
            winner(105)

            # Excluding our former winner dirties the lineup. A withdrawal
            # before the next solve must also invalidate the old comparison.
            def toggle_center():
                dismiss()
                btn = p.locator('.pgd-pin-actions [data-desk=omit][data-key="123456-105"]')
                btn.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
                btn.click()

            toggle_center()
            saved = board["records"]
            board["records"] = [r for r in saved if r["player"]["name"] != "Player 5"]
            refresh()
            solve()
            winner(110)
            assert "Previous " not in p.locator(".pgd-focus").inner_text()
            assert not p.locator(".pgd-build-diff").count()

            board["records"] = saved
            refresh()
            toggle_center()
            solve()
            winner(105)

            change = p.locator(".pgd-build-diff")
            change.locator("summary").click()
            assert "+12.00 pts" in change.locator("summary").inner_text()
            assert change.locator("section h4").all_text_contents() == ["In", "Out"]
            assert change.locator("li strong").all_text_contents() == ["Player 5", "Player 10"]
            assert "Same salary" in change.inner_text()
            assert change.evaluate("el => el.scrollWidth <= el.clientWidth + 1 && el.querySelector('li > span').clientWidth >= el.clientWidth * .42")
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            solve()
            p.locator(".pgd-focus [data-desk=solve]:enabled").wait_for(state="attached")
            winner(105)
            assert not change.count()  # A repeated roster is not a change.

            # A newly unavailable lock is not consent to use the substitute.
            dismiss()
            lock = p.locator('.pgd-pin-actions [data-desk=lock][data-key="123456-105"]')
            lock.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
            lock.click()
            assert lock.get_attribute("aria-pressed") == "true"
            solve()
            winner(105)
            board["records"] = [r for r in board["records"] if r["player"]["name"] != "Player 5"]
            refresh()
            assert lock.is_disabled() and lock.get_attribute("aria-pressed") == "false"
            assert not p.locator("[data-desk=solve][disabled]").count()
            assert not slots.count() and not copy.count()
            assert auto.get_attribute("aria-pressed") == "true"
            assert not errors
        finally:
            ctx.close()
            browser.close()
