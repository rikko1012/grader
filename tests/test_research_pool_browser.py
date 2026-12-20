"""End-to-end filtered builds through the actual member gate and builder."""
import json

import pytest

from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_ui_v3_board_browser import open_board
from tests.test_research_views_browser import capture, select_view


def identity(leg):
    return (leg["sport"], leg["row_id"], leg.get("rev",leg.get("revision")), leg["read_rev"], leg["side"], leg["line"])


@pytest.mark.parametrize("width,theme", [(390, "dark"), (1280, "light")])
def test_build_view(browser, env, monkeypatch, width, theme):
    monkeypatch.setenv("SCOUT_WB_PRESET_BUILD", "1")
    c, page = open_board(browser, env, monkeypatch, "/#all-sports", {"width":width,"height":844}, theme)
    try:
        page.set_default_timeout(5500)
        page.locator('#hub-sports [data-id=cs2]').click()
        select_view(page, "form")
        page.get_by_role("button",name="Build from this view").click()
        dlg = page.locator('.rx-sheet[open]')
        assert dlg.count() == 1
        node = dlg.locator('[data-rx=pool-app][data-rid=prizepicks]')
        assert node.count(), dlg.inner_text()
        node.click()
        assert dlg.locator('[data-pool=type]').input_value() == "power"
        assert dlg.locator('[data-pool=type] option').count() == 1
        dlg.locator('[data-pool=size]').select_option("3")
        assert dlg.locator('[data-pool=type] option').count() == 2
        dlg.locator('[data-pool=size]').select_option("2")
        no_h_scroll(page)
        tag=f"build-{width}-{theme}"
        capture(page,tag+"-sheet")
        with page.expect_response(lambda r: "/generate-view?" in r.url, timeout=13000) as event:
            dlg.locator("[data-rx=pool-run]").click()
        res = event.value
        assert res.status == 200, res.text()[:390]
        request = res.request.post_data_json
        assert set(request) == {"rows"}
        selected = {tuple(v) for v in request["rows"]}
        assert len(selected) == len(request["rows"]) >= 2 and all(v[0]=="cs2" for v in selected)
        payload = res.json()
        assert payload["view"]["requested"] == len(selected)
        assert payload["slips"], (payload["shortage"],payload.get("pool"),request)
        assert all(identity(l) in selected for s in payload["slips"] for l in s["legs"])
        page.wait_for_function("!document.querySelector('.rx-sheet[open]')",timeout=18000)
        assert "Built from Form" in page.locator("#hub-generation-status").inner_text()
        assert page.locator("#hub-generated").is_visible()
        capture(page,tag+"-complete")
        no_h_scroll(page)
        # A move on every row, an unknown app view, or a manipulated price cannot fall back to the global Top picks.
        moved = [v[:2]+["old-revision"]+v[3:] for v in request["rows"]]
        response = c.request.post(res.url,data={"rows":moved})
        assert response.status == 200
        assert response.json()["slips"] == []
        assert response.json()["pool"]["legs"] == 0
        response = c.request.post(res.url,data={"rows":request["rows"],"grade":"A+"})
        assert response.status == 400
        monkeypatch.setenv("SCOUT_WB_PRESET_BUILD", "0")
        assert c.request.post(res.url,data=request).status == 403
        assert not page.errors
    finally:
        c.close()
