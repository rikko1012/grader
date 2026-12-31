"""An undated FanDuel list cannot broaden the set of games automatically."""
import time
from urllib.parse import urlsplit

import pytest

import workspace_api
import workspace_desk
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_upgrade_browser import context, env, sync_api  # noqa: F401


@pytest.mark.parametrize("engine,width", [("webkit", 320), ("chromium", 1260)])
def test_date_confirmation_and_revocation_in_imported_pool(env, monkeypatch, engine, width):
    # Each browser fixture has its own server but uses the same synthetic member.
    monkeypatch.setattr(workspace_desk, "_UPLOADS", {})
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    now = int(time.time()) // 60 * 60
    games = [["BAL", "CIN"], ["BUF", "NYJ"], ["WAS", "JAX"]]
    rows = ["Id,Position,Nickname,Salary,Game,Team,Opponent,Roster Position"]
    data = []
    for i, (team, opp) in enumerate(games, 1):
        rows.append(f"66777-{i},QB,Player {i},6500,{team}@{opp},{team},{opp},QB")
        for stat, mean in (("pass_yds", 240), ("pass_td", 2), ("pass_int", 1),
                           ("rush_yds", 24), ("rush_td", .35)):
            data.append(line(i, now, sport="nfl", game=f"nfl:espn:{100+i}",
                             event__id_kind="canonical", event__teams=[team, opp],
                             event__label=f"{team} @ {opp}", start=7200+(i-1)*86400,
                             player__team=team, player__opponent=opp, player__role="QB",
                             player__name=f"Player {i}", player__id=f"nfl:player:espn:{200+i}",
                             stat=stat, period="full_game", ln=mean+.5, scout__projection=mean,
                             offer__offer_id=f"game{i}-{stat}"))
    body = board_of(data, sport="nfl", board_at=stamp(now))
    original = workspace_api.GET["board"]

    def board(h, srv, q, *args):
        if q.get("sport") == "nfl":
            return h.send(200, body, headers={"Cache-Control": "private, no-store"})
        return original(h, srv, q, *args)

    def local(r):
        if not r.request.url.startswith(env.url + "/"):
            return r.abort()
        path = urlsplit(r.request.url).path
        if path == "/api/upgrade/game-books":
            return r.fulfill(json={"sport": "nfl", "games": []})
        if path == "/api/upgrade/desk-prices":
            return r.fulfill(json={"sport": "nfl", "v": 1, "groups": []})
        return r.continue_()

    monkeypatch.setitem(workspace_api.GET, "board", board)
    with sync_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except sync_api.Error as exc:
            pytest.skip(f"{engine} missing: {exc}")
        c = context(browser, env, {"width": width, "height": 844})
        try:
            c.route("**/*", local)
            p = c.new_page()
            p.set_default_timeout(12000)
            errors = []
            p.on("pageerror", lambda ex: errors.append(str(ex)))
            p.goto(env.url + "/#/tools?v3=dfs&lg=nfl")
            get = p.locator
            get("[data-desk=site][data-key=fanduel]").click()

            def upload(*, opened=False):
                if not opened:
                    get(".pgd-dfs-head [data-desk=import]").click()
                get("[data-field=fdTime]").wait_for()
                dt = p.evaluate("""ms=>{const d=new Date(ms);
                    return new Date(ms-d.getTimezoneOffset()*60000).toISOString().slice(0,16)}""", (now+7200)*1000)
                get("[data-field=fdTime]").fill(dt)
                with p.expect_response(lambda r: "/api/upgrade/desk?" in r.url and r.request.method == "POST") as res:
                    get("[data-field=file]").set_input_files({
                        "name": "Players.csv", "mimeType": "text/csv", "buffer": ("\n".join(rows)+"\n").encode()
                    })
                assert res.value.status == 200
                get("[data-desk=kickoffs]").wait_for()

            def count(n):
                assert f"{n} of 3" in get(".pgd-pool-games summary").inner_text()
                assert get(".pgd-dfs-overview .pgd-mini strong").first.inner_text() == str(n)
                assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1")

            upload()
            count(1)
            review = get("[data-desk=kickoffs]")
            one = get("[data-desk=kickoff]").first
            all_dates = get("[data-desk=kickoffs-all]")
            review.click()
            assert get("[data-desk=kickoff]").count() == 2
            assert one.get_attribute("aria-pressed") == "false"
            assert one.bounding_box()["height"] >= 44
            one.click()
            assert one.get_attribute("aria-pressed") == "true"
            assert one.evaluate("el => el === document.activeElement")
            count(2)
            all_dates.click()
            count(3)
            assert review.get_attribute("aria-expanded") == "false"
            # The long list collapses. Return to the summary instead of
            # stranding a touch or keyboard user halfway down the player pool.
            assert review.evaluate("""el => {
              const b=el.getBoundingClientRect()
              return el===document.activeElement && el.contains(
                document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))
            }""")
            review.click()
            assert all_dates.inner_text() == "Clear confirmed dates"
            all_dates.click()
            count(1)
            review.click()
            all_dates.click()
            count(3)
            get("[data-desk=forget]").click()
            assert not review.count()
            # Forget already reopens the picker. Choosing "Import" here closes it.
            upload(opened=True)
            count(1)
            assert not errors, errors
        finally:
            c.close()
            browser.close()
