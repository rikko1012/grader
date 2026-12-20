"""Exercise the attached evidence tools on real v3 tabs with local-only provider fixtures."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
import research_focus as focus

from tests.test_player_splits_browser import open_fixture, switches, tab3, fit  # noqa: F401
from tests.test_research_views_browser import capture
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401


def fake_source(tag, tab):
    if tab == "matchup":
        now = datetime.now(timezone.utc)
        return dict(bo=3, price=dict(source="Series fixture", p_team=.5, seen_at=(now-timedelta(seconds=1)).isoformat(),
                                     expires_at=(now+timedelta(seconds=40)).isoformat()),
                    score=dict(bo=3, basis="derived", scores={"2-0": .25, "2-1": .25, "0-2": .25, "1-2": .25},
                               expected_maps=2.5), recent=[dict(win_p=.51, opp="Test", result="W", date="2026-01-05")],
                    n=1, won=1, band=.1)
    if tab == "role":
        return dict(maps=32, role="Entry", kill_share=.23, spot=2, of=5,
                    wins_losses=dict(line=tag["line"], win=dict(n=15, avg=32, over=9, under=6, push=0),
                                     loss=dict(n=17, avg=22, over=6, under=11, push=0)))
    return dict(rows=[dict(date="2026-01-05", player="P"+str(i), team="Home", role="Rifler" if i%2 else "Entry",
                           value=23+i, projection=21+i, line=22.5+i, spot=i%5+1, win_p=.35+i*.02)
                      for i in range(18)], days=120)


@pytest.mark.parametrize("width", [390, 1280, 320])
def test_tools_on_demand(browser, env, monkeypatch, width):
    monkeypatch.setattr(focus,"enabled",lambda: True)
    ctx, p = open_fixture(browser, env, monkeypatch, {"width":width, "height":850}, "light" if width==320 else "dark")
    try:
        r = p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record")
        q = dict(sport=r["sport"], book=r["offer"]["platform"], id=str(r["offer"]["offer_id"]), revision=r["offer"]["revision"])
        anchor = focus._tag(r, q)
        assert anchor
        requests = []

        def route(req):
            data = parse_qs(urlsplit(req.request.url).query)
            tab = data["tab"][0]
            requests.append(tab)
            assert all(data.get(k) == [v] for k,v in q.items())
            req.fulfill(json=dict(anchor=anchor, tab=tab, data=fake_source(anchor, tab)))
        p.route("**/research-focus?*", route)
        assert not requests
        tab3(p,"matchup")
        el = p.locator(".rf-panel")
        el.locator("[data-rf-opt=role]").wait_for()
        assert requests == ["similar"]
        assert "above" in el.inner_text()
        el.locator("[data-rf-opt=role]").select_option("Entry")
        assert el.locator("tbody tr").count()==9
        fit(p)
        el.locator("button[value=matchup]").click()
        el.locator(".rf-paths").wait_for()
        assert "50.0%" in el.inner_text()
        el.evaluate("e=>e.scrollIntoView({block:'center'})")
        capture(p, f"length-{width}", el)
        el.locator("button[value=role]").click()
        slider = el.locator("input[type=range]")
        slider.wait_for()
        assert el.locator(".rf-test b").inner_text() == "27"
        slider.press("End")
        assert el.locator(".rf-test b").inner_text() == "32"
        assert p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record") == r
        capture(p, f"scenario-{width}", el)
        el.locator("button[value=similar]").click()
        assert el.locator("[data-rf-opt=role]").input_value()=="Entry"
        assert requests == ["similar","matchup","role"]
        no_h_scroll(p)
        assert not p.errors
    finally:
        ctx.close()
