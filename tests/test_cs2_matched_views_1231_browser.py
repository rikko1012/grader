"""Real touch targets on the player card. A saved price is separate from a performance."""
from urllib.parse import urlsplit, parse_qs

import pytest

import research_focus as focus
from tests.test_player_splits_browser import fit, open_fixture, switches, tab3  # noqa: F401
from tests.test_upgrade_browser import browser, env  # noqa: F401


def check_filter_contrast(panel):
    colors = panel.locator(".rfo-filters select").evaluate_all("""fields => fields.map(el => {
        const s = getComputedStyle(el);
        return [s.color, s.backgroundColor].map(x => x.match(/[0-9.]+/g).map(Number));
    })""")
    assert len(colors) == 3

    def luminance(rgb):
        def linear(v):
            x = v / 255
            return x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4
        return sum(weight * linear(v) for weight, v in zip((.2126, .7152, .0722), rgb))

    for fg, bg in colors:
        assert len(bg) == 3 or bg[3] == 1
        low, high = sorted(map(luminance, (fg, bg)))
        assert (high + .05) / (low + .05) >= 4.5, (fg, bg)


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_matched_filter_and_slow_first_odds_leave_card_in_place(browser, env, monkeypatch, width):
    monkeypatch.setattr(focus, "enabled", lambda: True)
    ctx, page = open_fixture(browser, env, monkeypatch, {"width": width, "height": 836},
                             "light" if width == 320 else "dark")
    try:
        card = "document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record"
        record = page.evaluate(card)
        o = record["offer"]
        q = dict(sport="cs2", book=o["platform"], id=str(o["offer_id"]), revision=o["revision"])
        anchor = focus._tag(record, q)
        assert anchor
        requests = []
        sample = [
            dict(date="2026-12-20", player="P"+str(i), team="Five", series_group=1+i//5,
                 maps=["Dust 2", "Mirage"], role="IGL" if i%5==4 else "Entry",
                 result="W", spot=1+i%5, value=i, win_p=None, line=None, projection=None)
            for i in range(40)]

        def serve(req):
            requests.append(parse_qs(urlsplit(req.request.url).query)["tab"][0])
            if len(requests) == 1:
                data = dict(rows=sample, days=120, archive_pending=True)
            else:
                rows = [dict(row, win_p=.6 if i<20 else .4) for i, row in enumerate(sample)]
                for i, row in enumerate(rows):
                    if i%5<3:
                        row.update(line=i if i<2 else 15.5, projection=i+1, book="underdog")
                data = dict(rows=rows, days=120)
            req.fulfill(json=dict(anchor=anchor, tab="similar", data=data))

        page.route("**/research-focus?*", serve)
        tab3(page, "matchup")
        panel = page.locator(".rf-panel")
        role = panel.locator('[data-rf-opt="role"]')
        role.wait_for()
        role.evaluate("e=>{window.savedRole=e;e.focus({preventScroll:true})}")
        toggle = panel.get_by_role("button", name="With lines only")
        toggle.wait_for()
        assert role.evaluate("e=>window.savedRole===e && document.activeElement===e")
        assert panel.locator('[data-rf-opt="odds"]').count() == 1
        summary = panel.locator(".rfo-summary")
        assert "Avg. of 40" in summary.inner_text() and "24 saved lines" in summary.text_content()
        assert "2 pushes" in summary.inner_text()
        assert panel.locator(".rfo-heading.has-lines, .rfo-summary.has-three").count() == 2
        assert panel.locator(".rfo-control.is-set").count() == 0
        check_filter_contrast(panel)
        assert toggle.evaluate("b=>b.getBoundingClientRect().height>=44")
        toggle.click()
        assert toggle.get_attribute("aria-pressed") == "true" and "Avg. of 24" in summary.inner_text()
        assert panel.locator("tbody tr").count() == 15
        panel.locator('[data-rf="more"]').click()
        assert panel.locator("tbody tr").count() == panel.locator(".rfo-line").count() == 24
        assert "Push 0" in panel.locator("tbody").inner_text()
        panel.locator('[data-rf-opt="odds"]').select_option("fav")
        assert panel.locator(".rfo-control.is-set [data-rf-opt=odds]").count() == 1
        check_filter_contrast(panel)
        assert panel.locator("tbody tr").count() == 12
        toggle.click()
        assert "Avg. of 20" in summary.inner_text()
        role.select_option("IGL")
        toggle.click()
        assert "No saved lines match" in panel.inner_text()
        panel.locator('[data-rf="reset"]').click()
        assert panel.locator(".rfo-control.is-set").count() == 0
        assert "Avg. of 40" in summary.inner_text()
        assert toggle.get_attribute("aria-pressed") == "false"
        assert page.evaluate(card) == record and requests == ["similar", "similar"]
        fit(page)
    finally:
        ctx.close()
