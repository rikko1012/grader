"""The team warning remains visible outside the folded explanation on saved batches."""

import pytest
from tests.test_autobuild_saved_status_browser import generate, reopen, shot
from tests.test_ui_v3_browser import DESK, PHONE, v3_page
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401


@pytest.mark.parametrize("size,theme", [({"width":320, "height":688}, "dark"), (PHONE, "light"), (DESK, "dark")])
def test_saved_team_exposure_has_a_visible_count_and_exact_indices(browser,env,monkeypatch,size,theme):
    context, page = v3_page(browser,env,monkeypatch,"slips",size,theme)
    try:
        generate(page,env,slips=4)
        split = [False]

        def recorded(route):
            resp = route.fetch()
            if route.request.method != "GET":
                route.fulfill(response=resp)
                return
            val = resp.json()
            for i, s in enumerate((val.get("studio") or {}).get("slips") or []):
                for j, leg in enumerate(s["legs"]):
                    leg.update(team=f"Other {i} {j}",stat="hs", stat_label="Headshots",period="maps12",
                               period_label="Maps 1–2",event_id=f"fixture-{i}-{j}",
                               player_key=f"fixture-player-{i}-{j}",side="under")
                    if j == 0:
                        # Three distinct players, two source event aliases, one exact group.
                        leg.update(team="Team <North> & Co",side="over" if i==2 else "under")
                        leg.setdefault("gen",{})["group_event"]=f"unique-{i}" if split[0] else "same"
            route.fulfill(response=resp,json=val)

        page.route("**/api/upgrade/state*",recorded)
        reopen(page,env)
        area=page.locator("#hub-generated")
        note=area.locator(".h-team-exposure")
        note.wait_for(state="visible",timeout=7000)
        assert note.count()==1
        assert not area.locator(".h-batch-about").evaluate("node=>node.open")
        t=note.inner_text()
        assert all(s in t for s in ("3/4","Team <North> & Co","Headshots","Under","Maps 1–2")),t
        assert not note.locator("north").count()
        note.evaluate("node=>node.scrollIntoView({block:'center'})")
        no_h_scroll(page)
        shot(page,"team-exposure-"+theme)
        area.locator(".h-batch-about > summary").click()
        area.locator(".h-batch-coverage > summary").click()
        row=area.locator(".h-batch-coverage section").filter(has=page.get_by_text("Same team and market",exact=True))
        assert "Slips 1, 2, 4" in row.inner_text()
        assert row.locator("i.on").count()==3
        no_h_scroll(page)
        split[0]=True
        reopen(page,env)
        assert area.locator(".h-team-exposure").count()==0
        assert not page.errors
    finally:
        context.close()
