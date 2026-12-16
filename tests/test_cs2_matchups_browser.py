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


@pytest.mark.parametrize("width,theme", [(320, "light"), (390, "dark"), (1440, "dark")])
def test_compare_is_lazy_role_paired_and_map_picker_is_independent(browser, env, monkeypatch, width, theme):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")
    setup(env, monkeypatch, theme)
    ctx, p = l3_page(browser, env, {"width": width, "height": 844}, theme)
    requests = []

    def serve(route):
        requests.append(route.request.url)
        if len(requests) == 1:
            return route.fulfill(status=503, json={"error":"hltv_unavailable"})
        return route.fulfill(json=comparison())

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
        p.locator('[data-duo="retry"]').click()
        box = p.locator("#hub-detail > .v3p-duo")
        box.locator(".d-score").wait_for()
        assert len(requests) == 2 and "sport=cs2" in requests[-1]
        assert "IGL matchup" in box.locator(".d-tag").text_content()
        assert box.locator(".d-roster button").count() == 5
        assert box.locator(".d-person.d-away .d-bio").bounding_box()["width"] > 42
        assert "14 maps" in box.locator(".d-meets").inner_text()
        assert p.locator("#hub-decision").inner_text() == decision
        assert not p.locator("#hub-card-body").is_visible()
        no_h_scroll(p)
        box.locator('[data-fold="games"] summary').click()
        assert box.locator(".d-hrow").count() == 14
        assert "7 under" in box.locator(".d-replay").inner_text()
        box.locator('[data-fold="games"] summary').click()
        box.locator(".d-roster button").last.press("Enter")
        assert "No opposing maps" in box.inner_text()
        assert p.evaluate("document.activeElement.dataset.value") == "105"
        box.locator('.d-roster button').first.click()
        box.locator('[data-duo="days"][data-value="365"]').click()
        box.locator('[data-duo="view"][data-value="style"]').click()
        assert box.locator(".d-radar polygon.d-polygon").count() == 2
        box.locator('[data-duo="timeline"]').press("ArrowLeft")
        assert "1 map ago" in box.locator('[data-duo="timeline"]').get_attribute("aria-valuetext")
        box.locator('select[data-duo="scope"]').select_option("top")
        assert "No maps match" in box.inner_text()
        box.locator('[data-duo="reset"]').click()
        box.locator('.d-pool button[data-value="Mirage"]').click()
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
