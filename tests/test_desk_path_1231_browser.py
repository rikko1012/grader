"""Phone interaction regressions for fallback schedules, active search and line navigation."""
from tests.test_desk_sports_1231_browser import ROW, browser, env, member, ready  # noqa: F401


def test_team_price_outage_keeps_player_schedule_and_rejoins_on_retry(member):
    p, url, *_ = member
    p.route("**/api/upgrade/game-books*", lambda r: r.fulfill(status=503, json={"pending": True}))
    p.goto(url+"/#/tools?v3=markets&lg=nba&scope=games")
    retry = p.locator(".pgd-game-status [data-desk=retry-games]")
    retry.wait_for(timeout=24000)
    link = p.locator(".pgd-match-link")
    assert "ATL @ BOS" in link.inner_text()
    assert "1 player" in link.inner_text()
    href = link.get_attribute("href")
    assert not p.locator(".pgd-game .pgd-prices").count()
    p.unroute("**/api/upgrade/game-books*")
    retry.click()
    actual = p.locator(".pgd-game a[href*='event=']")
    assert actual.get_attribute("href") == href
    assert not p.locator(".pgd-match-link").count()
    assert "+112" in p.locator(".pgd-prices").first.inner_text()
    p.goto(url + href)
    ready(p, "nba")


def test_full_text_search_does_not_replace_the_phone_field(member):
    p, url, *_ = member
    p.goto(url+"/#/tools?v3=markets&lg=nba")
    ready(p, "nba")
    for panel, key, value in (("odds", "q", "Player NBA"), ("dfs", "find", "ATL")):
        if panel != "odds":
            p.locator(".pgd-nav [data-tab=dfs]").click()
        field = p.locator("[data-field="+key+"]")
        field.focus()
        field.evaluate("""el=>{window._typed=el;window._blurred=0;el.onblur=()=>window._blurred++;}""")
        p.keyboard.type(value)
        assert field.input_value() == value
        assert p.evaluate("window._typed===document.activeElement&&window._blurred===0")
        p.keyboard.type("extra")
        if panel == "odds":
            assert not p.locator(ROW).count()
        field.fill("")
        assert p.evaluate("window._typed===document.activeElement&&window._blurred===0")
        if panel == "odds":
            ready(p, "nba")



def test_line_differences_direction_history_and_payout_stay_separate(member):
    import time
    from tests.test_board_first_1222 import board_of, line, stamp

    p, url, *_ = member
    now = int(time.time())
    rows = [line(1, now, player="Player", game="nba:espn:71", event__teams=["ATL", "BOS"],
                 event__label="ATL @ BOS", event__id_kind="canonical", player__team="ATL",
                 player__id="nba:player:espn:555", player__opponent="BOS", period="full_game",
                 book=book, ln=value, offer__revision="a", offer__platform_label=label,
                 scout__units=0, scout__units_model=0, scout__projection=21, scout__p_push=0)
            for book, value, label in [("prizepicks", 20.5, "PrizePicks"), ("underdog", 22.5, "Underdog")]]
    rows[0]["history"].update(scope="full_game", l10={"over": 6, "under": 4, "push": 0, "n": 10})
    rows[1]["history"].update(scope="full_game", l10={"over": 3, "under": 7, "push": 0, "n": 10})
    rows[1]["offer"]["over"]["payout"] = 1.05
    data = board_of(rows, sport="nba", board_at=stamp(now))
    p.route("**/api/upgrade/board?*", lambda r: r.fulfill(body=data, content_type="application/json"))
    p.goto(url+"/#/tools?v3=markets&panel=outliers&lg=nba")
    p.locator("[data-field=basis]").select_option("lines")
    p.locator(ROW).wait_for()
    assert p.locator(ROW).count() == 1
    p.locator(ROW).click()
    test = p.locator(".pgd-gap-cards")
    assert test.locator("strong").all_text_contents() == ["Clears", "Misses"]
    assert "6/10" in test.inner_text() and "3/10" in test.inner_text()
    assert "1.05×" in test.inner_text() and "0U" in test.inner_text()
    assert p.locator("[data-desk=gap-card]").count() == 2
    assert not p.locator("[data-desk=add]").count()
    p.locator("[data-desk=comparison-side][data-key=under]").click()
    assert test.locator("strong").all_text_contents() == ["Misses", "Clears"]
    assert "4/10" in test.inner_text() and "7/10" in test.inner_text()
    assert "1.05×" not in test.inner_text()
    for _ in range(2):
        p.locator('[data-desk=try-result][data-key="1"]').click()
    assert test.locator("strong").all_text_contents() == ["Misses", "Misses"]
    p.locator(".pgd-sheet-top [data-desk=hide]").click()
    p.locator(".pgd-nav [data-tab=odds]").click()
    p.locator(ROW).first.click()
    assert "Over" in p.locator(".pgd-history").inner_text()
    p.locator("[data-desk=price-side][data-key=under]").click()
    assert "Under" in p.locator(".pgd-history").inner_text()
    assert "Under" in p.locator(".pgd-ladder").inner_text()
    p.locator(".pgd-sheet-top [data-desk=hide]").click()
    p.locator("[data-desk=settings]").first.click()
    p.locator(".pgd-sources summary").click()
    assert p.locator(".pgd-audit-line").count() == 3
