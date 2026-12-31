"""The member comparison lives on the card. All data here is a local fixture."""
from datetime import date, timedelta

import pytest

import cs2_matchups
from tests.test_card_factors_browser import FLAGS
from tests.test_ui_v3_card_layout3_browser import l3_page, open3, tab3
from tests.test_ui_v3_player_browser import setup
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401


def comparison():
    today = date.today()
    people = []
    for i, name in enumerate(["vargo", "lead", "angle", "late", "wing", "spare"]):
        rows = []
        for j in range(14):
            a = i > 0
            game = 110 + j//2 + (60 if i == 5 else 0)
            m = dict(date=(today-timedelta(days=1+j//2)).isoformat(), match=game,
                     mapId=j%2+1, map=["Mirage", "Inferno"][j%2], team=2 if a else 1,
                     opponent=1 if a else 2, opponentName="Halcyon" if a else "Norrland",
                     score=10 if a else 13, against=13 if a else 10, k=18+i+j%2, d=15, hs=8+i,
                     rating=1.03+i*.065, number=j%2+1, statsId=3214+j, bo3=True, adr=78.6, kast=71,
                     lan=True, rank=33, ok=4, od=3, assists=6, clutches=0, multi=2, flash=1)
            rows.append([m.get(k) for k in cs2_matchups.FIELDS])
        people.append(dict(id=sum(map(ord, "vargo")) if not i else 100+i, team="Norrland" if i else "Halcyon",
                           name=name, role=["IGL · Support","IGL","AWPer","Lurker","Entry",""][i],
                           source="board" if i < 5 else "recent", seen=today.isoformat(), maps=rows))
    return dict(event="hltv:900", fields=cs2_matchups.FIELDS, asOf=today.isoformat(), players=people, maxMaps=400)


@pytest.mark.parametrize("width,theme", [(320, "light"), (390, "dark"), (520, "dark"), (1440, "dark")])
def test_compare_is_lazy_role_paired_and_map_picker_is_independent(browser, env, monkeypatch, width, theme):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")
    setup(env, monkeypatch, theme)
    ctx, p = l3_page(browser, env, {"width": width, "height": 844}, theme)
    requests = []

    def serve(route):
        requests.append(route.request.url)
        if len(requests) == 1:
            headers = {"Retry-After": "1"} if width == 390 else {}
            return route.fulfill(status=503, headers=headers, json={"error":"hltv_unavailable"})
        doc = comparison()
        doc["players"][3].update(name="cptkurtka023", role="")
        return route.fulfill(json=doc)

    p.route("**/api/upgrade/player-compare?*", serve)
    try:
        open3(p, "cs2", "vargo")
        decision = p.locator("#hub-decision").inner_text()
        tab3(p, "maps")
        tiles = p.locator('.v3p-t3[aria-pressed="true"]')
        for _ in range(tiles.count()):
            tiles.first.click()
        for _ in range(2):
            p.locator('.v3p-t3:not([disabled]):not(.is-empty)[aria-pressed="false"]').first.click()
        selected = tiles.evaluate_all("els => els.map(t => t.dataset.v3pMap)")
        assert p.locator('.v3p-t3[aria-pressed="true"]').count() == 2
        assert not requests
        tab3(p, "duo")
        if width != 390:  # explicit short server delay on the 390px case recovers by itself
            p.locator('[data-duo="retry"]').click()
        box = p.locator("#hub-detail > .v3p-duo")
        box.locator(".d-score").wait_for()
        assert len(requests) == 2 and "sport=cs2" in requests[-1]
        assert "IGL matchup" in box.locator(".d-tag").text_content()
        assert box.locator(".d-roster button").count() == 5
        long = box.locator('.d-roster button[data-value="103"]')
        assert long.locator("b").text_content() == "cptkurtka023"
        assert long.locator("b").evaluate("n => n.offsetHeight < 1.5*parseFloat(getComputedStyle(n).lineHeight)")
        assert long.locator("small").text_content() == "14 H2H maps"
        assert box.locator('.d-roster button[data-value="105"] small').text_content() == "No H2H maps"
        assert box.locator(".d-person.d-away .d-bio").bounding_box()["width"] > 42
        assert "14 maps" in box.locator(".d-meets").inner_text()
        # Form and filters share the same reading edge as the surrounding sections.
        edge = box.locator(".d-meets h4").bounding_box()["x"]
        assert edge > box.bounding_box()["x"]
        for selector in (".d-controls h4", ".d-filter", ".d-legend"):
            assert abs(box.locator(selector).first.bounding_box()["x"] - edge) <= 1
        assert box.locator(".d-source").evaluate("el => parseFloat(getComputedStyle(el).paddingLeft)") > 0
        assert p.locator("#hub-decision").inner_text() == decision
        assert not p.locator("#hub-card-body").is_visible()
        no_h_scroll(p)
        box.locator('[data-fold="games"] summary').click()
        assert box.locator(".d-hrow").count() == 14
        assert "7 under" in box.locator(".d-replay").inner_text()
        box.locator('[data-fold="games"] summary').click()
        roster = box.locator(".d-roster").element_handle()
        box.locator(".d-roster button").last.press("Enter")
        assert box.locator(".d-person.d-away .d-role").text_content() == "14 maps · 1 yr"
        assert "No opposing maps" in box.inner_text()
        assert roster.evaluate("n => n.isConnected")
        assert p.evaluate("document.activeElement.dataset.value") == "105"
        box.locator('.d-roster button').first.click()
        map_picker = box.locator('select[data-duo="map"]').element_handle()
        box.locator('[data-duo="days"][data-value="365"]').click()
        box.locator('[data-duo="view"][data-value="style"]').click()
        assert box.locator(".d-radar polygon.d-polygon").count() == 2
        box.locator('[data-duo="timeline"]').press("ArrowLeft")
        assert "1 map ago" in box.locator('[data-duo="timeline"]').get_attribute("aria-valuetext")
        box.locator('select[data-duo="scope"]').select_option("top")
        assert "No maps match" in box.inner_text()
        box.locator('[data-duo="reset"]').click()
        tile = box.locator('.d-pool button[data-value="Mirage"]')
        tile.evaluate("n => n.scrollIntoView({block:'center'})")
        anchor = tile.element_handle()
        y = tile.bounding_box()["y"]
        tile.click()
        assert anchor.evaluate("n => n.isConnected")
        assert abs(y - tile.bounding_box()["y"]) < 3
        assert map_picker.evaluate("n => n.isConnected")
        assert box.locator('select[data-duo="map"]').input_value() == "Mirage"
        assert "7 maps" in box.locator(".d-research .d-legend").inner_text()
        assert "14 maps" in box.locator(".d-meets").inner_text()
        no_h_scroll(p)
        tab3(p, "maps")
        assert not box.count() and p.locator('.v3p-t3[aria-pressed="true"]').count() == 2
        assert tiles.evaluate_all("els => els.map(t => t.dataset.v3pMap)") == selected
        tab3(p, "duo")
        assert box.locator('select[data-duo="map"]').input_value() == "Mirage"
        assert len(requests) == 2
        assert p.locator("#hub-decision").inner_text() == decision
        assert not p.errors
    finally:
        ctx.close()


def test_compare_retries_only_once_and_never_after_leaving(browser, env, monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")
    setup(env, monkeypatch, "dark")
    ctx, p = l3_page(browser, env, {"width": 390, "height": 844})
    calls = []

    def unavailable(route):
        calls.append(route.request.url)
        return route.fulfill(status=503, headers={"Retry-After":"1"}, json={"error":"hltv_unavailable"})

    p.route("**/api/upgrade/player-compare?*", unavailable)
    try:
        open3(p, "cs2", "vargo")
        initial = p.locator("#hub-decision").inner_text()
        with p.expect_response("**/api/upgrade/player-compare?*"):
            tab3(p, "duo")
        tab3(p, "maps")
        p.wait_for_timeout(1100)
        assert len(calls) == 1 and not p.locator(".v3p-duo").count()
        tab3(p, "duo")
        p.locator('.v3p-duo [data-duo="retry"]').wait_for(timeout=8000)
        p.wait_for_timeout(1100)
        assert len(calls) == 3 and len(set(calls)) == 1
        assert p.locator("#hub-decision").inner_text() == initial and not p.errors
    finally:
        ctx.close()


def test_logo_only_then_real_portrait_without_reopening_phone_card(browser, env, monkeypatch, tmp_path):
    # A real local index and a synthetic image from the existing same-origin fixture.
    import json
    import img_index
    import server
    from tests.test_ui_v3_faces_browser import seed_cs2_hltv
    for k in FLAGS:
        monkeypatch.setenv(k, "1")
    setup(env, monkeypatch, "dark")
    player = seed_cs2_hltv(monkeypatch, tmp_path, "vargo")
    data = json.loads(img_index.build(server, "cs2")[1])
    target = str(player["id"])
    assert data["p"][target][0] and data["p"][target][1]
    partial = json.loads(json.dumps(data))
    partial["p"][target][0] = ""
    calls = []
    ctx, p = l3_page(browser, env, {"width": 390, "height": 844})

    def index(route):
        calls.append(1)
        route.fulfill(json=partial if len(calls) == 1 else data)

    p.route("**/img/index/cs2.json", index)
    p.route("**/api/upgrade/player-compare?*", lambda r: r.fulfill(json=comparison()))
    try:
        p.clock.install()
        p.reload()
        open3(p, "cs2", "vargo")
        assert len(calls) == 1
        tab3(p, "duo")
        box = p.locator("#hub-detail .d-person").first
        box.locator(".d-logo.d-ready").wait_for()
        box.scroll_into_view_if_needed()
        assert not box.locator(".d-portrait img").count()
        p.clock.fast_forward(23500)
        shot = box.locator(".d-portrait.d-ready img")
        shot.wait_for(timeout=7000)
        assert shot.evaluate("el=>el.naturalWidth>0 && el.getBoundingClientRect().width>40")
        assert shot.get_attribute("src").startswith(f"/img/p/cs2/{target}.webp")
        assert len(calls) == 2 and not p.errors
        # A later index can withdraw a portrait. A failed version cannot
        # prevent the new verified picture appearing on this same open tab.
        p.evaluate("""() => {
          const v = window.ScoutV3;
          window.originalPhoto = v.duoPhoto;
          v.duoPhoto = () => ({portrait: "", logo: ""});
          v.duos.photosReady();
        }""")
        assert not box.locator(".d-portrait img, .d-ready").count()
        p.route(f"**/img/p/cs2/{target}.webp?v=bad", lambda r: r.abort())
        p.evaluate("""url => {
          const v = window.ScoutV3;
          v.duoPhoto = () => ({portrait: url, logo: ""});
          v.duos.photosReady();
        }""", f"/img/p/cs2/{target}.webp?v=bad")
        box.locator(".d-portrait[data-missing]").wait_for()
        p.evaluate("""() => {
          const v = window.ScoutV3;
          v.duoPhoto = window.originalPhoto;
          v.duos.photosReady();
        }""")
        shot.wait_for(timeout=7000)
        assert shot.get_attribute("src") == data["p"][target][0]
        assert not p.errors
        no_h_scroll(p)
    finally:
        ctx.close()
