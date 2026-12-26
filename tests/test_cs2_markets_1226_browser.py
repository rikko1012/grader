"""CS2 markets on the real member page, with local fixture boards only."""
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_ui_v3_board_browser import ROW

NAV = ".rx-markets-nav"
HS = '[data-rid="cs2|hs"]'
KILLS = '[data-rid="cs2|kills"]'
ALL = '[data-rid="all"]'


def board(kills=6):
    now = time.time()

    def offer(i, stat, start=7200):
        return line(i + (20 if stat == "hs" else 0), now, "cs2", player=f"p{i}", player__id=str(i),
                    stat=stat, period="maps12", start=start, side="under" if i % 2 else "over",
                    market__stat_label="Headshots" if stat == "hs" else "Kills", market__period_label="Maps 1-2")

    marks = [offer(i, "kills") for i in range(kills)] + [offer(i, "hs") for i in range(3)]
    marks.append(offer(90, "hs", start=-60))
    body = board_of(marks, sport="cs2", board_at=stamp(now))

    def setup(p):
        def serve(route):
            if parse_qs(urlsplit(route.request.url).query).get("sport", ["cs2"]) == ["cs2"]:
                return route.fulfill(status=200, content_type="application/json", body=body)
            route.fallback()

        p.route(re.compile(r"/api/upgrade/board(?:[?]|$)"), serve)

    return setup


@pytest.mark.parametrize("width,theme", [(320, "dark"), (390, "light"), (1280, "dark")])
def test_cs2_market_shortcuts_leave_grouping_and_active_side_intact(phone, width, theme):
    p = phone(path="/#/board?sport=cs2", w=width, theme=theme, setup=board(), wait=NAV + " " + HS)
    nav, field = p.locator(NAV), p.locator("#hub-stat")
    initial = p.locator(ROW).evaluate_all("rows=>rows.map(r=>r.dataset.record)")
    assert field.input_value() == "all" and len(initial) == 6
    assert nav.locator(HS + " b").inner_text() == "3" and nav.locator(KILLS + " b").inner_text() == "6"
    assert nav.locator("button").evaluate_all("""buttons=>buttons.every(b=>{
      const r=b.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&r.height>=44;
    })""")
    nav.locator(HS).click()
    assert field.input_value() == "cs2|hs"
    assert p.locator(ROW).filter(has_text="Headshots").count() == p.locator(ROW).count() == 3
    assert p.locator('#hub-chips [data-id="stat"]').count() == 1
    nav.locator(KILLS).click()
    assert field.input_value() == "cs2|kills"
    assert p.locator(ROW).filter(has_text="Kills").count() == 6
    nav.locator(ALL).click()
    assert p.locator(ROW).evaluate_all("rows=>rows.map(r=>r.dataset.record)") == initial
    p.locator("#hub-side").select_option("under", force=True)
    assert nav.locator(HS + " b").inner_text() == "1" and nav.locator(KILLS + " b").inner_text() == "3"
    nav.locator(HS).click()
    assert p.locator(ROW).count() == 1 and p.locator("#hub-side").input_value() == "under"
    nav.locator(HS).click()
    assert field.input_value() == "all" and p.locator("#hub-side").input_value() == "under"
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not p.errors


def test_cs2_search_aliases_and_saved_view_restore(phone):
    p = phone(path="/#/board?sport=cs2", w=1280, setup=board(), wait=NAV + " " + HS)
    nav = p.locator(NAV)
    for q in ("HS", "head shots", "HEADSHOTS"):
        p.locator("#hub-q").evaluate(" (el,q)=>{el.value=q;el.dispatchEvent(new Event('input',{bubbles:true}))}", q)
        assert p.locator(ROW).filter(has_text="Headshots").count() == p.locator(ROW).count() == 3
        assert not nav.locator(KILLS).count()
    p.locator("#hub-q").evaluate("el=>{el.value='';el.dispatchEvent(new Event('input',{bubbles:true}))}")
    nav.locator(HS).click()
    p.locator("#hub-views-toggle").click()
    p.locator("#hub-views-pop [data-hub=save-view]").click()
    p.locator("#hub-save-name").fill("Only headshots")
    p.locator("#hub-save-confirm").click()
    p.wait_for_function("document.querySelector('#hub-views').textContent.includes('Only headshots')")
    nav.locator(ALL).click()
    p.locator("#hub-views-toggle").click()
    p.locator("#hub-views").select_option(label="Only headshots")
    assert nav.locator(HS).get_attribute("aria-pressed") == "true"
    assert p.locator(ROW).count() == 3
    p.locator('#hub-sports [data-id="nba"]').click()
    p.wait_for_function("location.hash.includes('sport=nba')")
    # The market rail belongs to every sport. No CS2 shortcut or filter may follow us to NBA.
    assert not nav.locator(HS).count() and not nav.locator(KILLS).count()
    assert p.locator("#hub-stat").input_value() == "all"
    assert not p.errors


def test_headshots_only_has_no_invented_kills_button(phone):
    p = phone(path="/#/board?sport=cs2", w=320, setup=board(0), wait=NAV + " " + HS)
    nav = p.locator(NAV)
    assert nav.locator(HS + " b").inner_text() == "3" and not nav.locator(KILLS).count()
    nav.locator(HS).click()
    assert p.locator(ROW).count() == 3 and p.locator("#hub-stat").input_value() == "cs2|hs"
    assert not p.errors
