"""Real member shell, pricing and lineup worker. Only the feed is synthetic."""
import time
from urllib.parse import urlsplit

import pytest

import workspace_api
import workspace_desk
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_upgrade_browser import context, env, sync_api  # noqa: F401


def sample(now):
    teams = ["ATL", "BOS", "DET", "LAC"]
    records = []
    rows = ["Id,Position,Nickname,Salary,Game,Team,Opponent,Roster Position"]
    for i, role in enumerate(["PG", "SG", "SF", "PF", "C"] * 2, 1):
        team, opp = teams[i % 4], teams[(i % 4) ^ 1]
        game = i % 4 // 2
        pair = teams[2 * game:2 * game + 2]
        rows.append(f"123456-{100+i},{role},Player {i},5600,{'@'.join(pair)},{team},{opp},{role}")
        for stat, mean in [("points", 22), ("rebounds", 5), ("assists", 4),
                           ("steals", 1), ("blocks", 1), ("turnovers", 2)]:
            for book, over, under in [("fanduel", 2.03, 1.78), ("betrivers", 1.78, 2.03)]:
                records.append(line(
                    i, now, game=f"game{game}", event__id_kind="canonical", event__label=" @ ".join(pair),
                    player__team=team, player__opponent=opp, player__role=role, player__id=f"nba:player:espn:{100+i}",
                    stat=stat, period="full_game", ln=mean-.5, scout__projection=mean,
                    book=book, offer__offer_id=f"{book}-{i}-{stat}", offer__revision="1",
                    offer__over={"offered": True, "price": over}, offer__under={"offered": True, "price": under},
                ))
    return board_of(records, board_at=stamp(now)), "\n".join(rows).encode()


@pytest.mark.parametrize("engine,width", [("chromium", 1440), ("webkit", 390)])
def test_market_detail_to_fanduel_lineup(env, monkeypatch, engine, width):  # noqa: F811
    # Each browser fixture has its own server but uses the same synthetic member.
    monkeypatch.setattr(workspace_desk, "_UPLOADS", {})
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    now = int(time.time()) // 60 * 60
    board, salary = sample(now)
    lock_ms = (now + 7200) * 1000
    # A complete, newer price check keeps one line and withdraws the others.
    kept = ["nba:player:espn:101", "p1", "points", "full_game", 21.5, 1.78, 2.03, "main", lock_ms, lock_ms]
    receipts = [{"book": "betrivers", "event": f"game{i}", "label": "BetRivers",
                 "seen": now * 1000, "rows": [] if i else [kept]} for i in range(2)]
    original = workspace_api.GET["board"]

    def answer(h, srv, q, *rest):
        if q.get("sport") == "nba":
            return h.send(200, board, headers={"Cache-Control": "private, no-store"})
        return original(h, srv, q, *rest)

    def local(r):
        if not r.request.url.startswith(env.url + "/"):
            return r.abort()
        path = urlsplit(r.request.url).path
        if path == "/api/upgrade/game-books":
            return r.fulfill(json={"sport": "nba", "games": []})
        if path == "/api/upgrade/desk-prices":
            return r.fulfill(json={"sport": "nba", "v": 1, "groups": receipts})
        return r.continue_()

    monkeypatch.setitem(workspace_api.GET, "board", answer)
    with sync_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except sync_api.Error as exc:
            pytest.skip(f"{engine} missing: {exc}")
        c = context(browser, env, {"width": width, "height": 844})
        try:
            c.route("**/*", local)
            c.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
            p = c.new_page()
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.set_default_timeout(15000)
            p.goto(env.url + "/#/tools?v3=markets&lg=nba")
            row = p.locator(".pgd-market-row [data-desk=row]").nth(12)
            row.wait_for()
            assert p.locator(".sc-brand:visible").first.inner_text().strip() == "Prop Grader"
            assert p.locator(".pgd h1").inner_text() == "Market Desk"
            assert row.evaluate("el=>getComputedStyle(el).display") == "grid"
            row.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
            top = row.bounding_box()["y"]
            assert 0 < top < 844
            row.press("Enter")
            title = p.locator(".pgd-focus h2").inner_text()
            assert title and row.get_attribute("aria-label").startswith(f"Compare {title} ")
            if width < 900:
                p.locator(".pgd-overlay").wait_for()
                for key in ("Shift+Tab", "Tab"):
                    p.keyboard.press(key)
                    assert p.evaluate("!!document.activeElement.closest('.pgd-overlay')")
                p.keyboard.press("Escape")
                p.locator(".pgd-overlay").wait_for(state="detached")
                assert row.evaluate("el=>el===document.activeElement")
            assert abs(row.bounding_box()["y"] - top) < 3
            p.locator(".pgd-nav [data-tab=arbs]").click()
            pair = p.locator(".pgd-arbs [data-desk=row]")
            pair.click()
            assert "Player 1 21.5" in pair.get_attribute("aria-label")
            if width < 900:
                p.locator(".pgd-sheet-top [data-desk=hide]").click()
            p.locator(".pgd-nav [data-tab=dfs]").click()
            p.locator("[data-desk=site][data-key=fanduel]").click()
            p.locator(".pgd-dfs-head [data-desk=import]").click()
            lock = p.evaluate("""ms=>{const d=new Date(ms);
                return new Date(ms-d.getTimezoneOffset()*60000).toISOString().slice(0,16)}""", lock_ms)
            # WebKit may deliver input before the date field has blurred.
            # Selecting a file immediately must still use the visible lock.
            p.locator("[data-field=fdTime]").fill(lock)
            with p.expect_response(lambda r: "/api/upgrade/desk?" in r.url and r.request.method == "POST") as reply:
                p.locator("[data-field=file]").set_input_files(
                    {"name": "test.csv", "mimeType": "text/csv", "buffer": salary})
            assert reply.value.status == 200
            p.locator("[data-desk=forget]").wait_for()
            if not p.locator("[data-desk=solve]:visible").count():
                p.locator("[data-desk=right-pane][data-key=lineup]:visible").first.click()
            p.locator("[data-desk=solve]:visible").first.click()
            slots = p.locator("[data-desk=slot]")
            slots.first.wait_for()
            ids = slots.evaluate_all("rows=>rows.map(r=>r.dataset.key)")
            assert len(set(ids)) == len(ids) == 9
            if p.locator(".pgd-sheet-top [data-desk=hide]").is_visible():
                p.keyboard.press("Escape")
            p.locator("[data-desk=forget]").click()
            assert not slots.count()
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
            assert not errors
        finally:
            c.close()
            browser.close()
