"""Phone tour. Scroll long chapters at their intended size with working actions."""
import json

import pytest

from tests.test_app_plan_trials_1226 import open_trial, plan_state
from tests.test_app_tour_1223 import bought, env, kit, phone, sells, site  # noqa: F401


@pytest.mark.parametrize("size", [(320, 568), (390, 790)])
def test_start_menu_scrolls_between_fixed_controls_and_opens_board(phone, size):
    make, show = phone
    p = show(make(size, shell="apple", direct=True))
    start = p.locator("#dock [data-act=start]")
    start.tap()
    menu = p.locator("dialog.tour-path[open]")
    assert menu.get_attribute("aria-labelledby") == "tour-path-title"
    assert menu.locator("[data-go]").evaluate_all("bs => bs.map(b => b.dataset.go)") == [
        "inspect", "compare", "auto", "question", "board", "full"]
    assert menu.locator(".path-menu").evaluate("""(el, narrow) => {
        const sheet = el.parentElement;
        const head = sheet.querySelector('header'), foot = sheet.querySelector('.path-bottom');
        const y = node => node.getBoundingClientRect().top;
        const a = y(head), b = y(foot);
        if (narrow && el.scrollHeight <= el.clientHeight) return false;
        if (el.scrollWidth > el.clientWidth + 1 || sheet.scrollHeight > sheet.clientHeight + 1) return false;
        for (const btn of el.children) {
            btn.scrollIntoView({block:'center',behavior:'instant'});
            const r = btn.getBoundingClientRect();
            if (r.height < 44 || r.top < head.getBoundingClientRect().bottom - 1 ||
                r.bottom > b+1 || !btn.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2))) return false;
            if (y(head) !== a || y(foot) !== b) return false;
        }
        return true;
    }""", size[0] == 320)
    menu.locator("[data-go=board]").tap()
    p.wait_for_selector("#tour[data-stage=board]")
    area = p.locator(".tour-scroll")
    assert area.evaluate("""el => parseFloat(getComputedStyle(el).scrollPaddingTop)
        >= el.querySelector('.sports').offsetHeight""")
    cta = p.locator("#dock .cta")
    pos = cta.bounding_box()
    area.evaluate("e => e.scrollTop=e.scrollHeight")
    last = area.locator(".row .rmain").last
    last.scroll_into_view_if_needed()
    assert last.evaluate("""b => {
        const r = b.getBoundingClientRect();
        return r.top >= document.querySelector('.sports').getBoundingClientRect().bottom-1 &&
            r.bottom <= document.querySelector('#dock').getBoundingClientRect().top+1 &&
            b.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));
    }""")
    assert cta.bounding_box() == pos
    assert not p.context.away and not bought(p)


@pytest.mark.parametrize("size", [(320, 568), (375, 647), (430, 839)])
def test_coverage_drawer_uses_only_catalog_and_never_changes_checkout(phone, sells, size):
    make, show = phone
    p = show(make(size, shell="apple", direct=True))
    data = json.loads(p.locator("#pg-tour-data").text_content())
    p.locator("#skip").tap()
    p.locator("#tour[data-neat] #rails [data-id=yearly]").tap()
    frame = p.locator("#tour[data-neat] .frame")
    before = plan_state(p)
    d, position = open_trial(p, "coverage", "tour-coverage")
    assert d.locator("[data-list=sports][aria-pressed=true]").is_visible()
    assert d.locator(".catalog li").count() == len(data["sports"])
    assert d.locator(".catalog li svg").count() == len(data["sports"])
    assert set(d.locator(".catalog li").all_text_contents()) >= {"NBA", "NHL", "Soccer", "CS2", "Valorant"}
    for tab in ["apps", "sports", "apps"]:
        d.locator(f"[data-list={tab}]").tap()
        assert d.locator("[data-list][aria-pressed=true]").get_attribute("data-list") == tab
        assert d.locator(".catalog").evaluate("""list => {
            if (list.scrollTop || list.scrollWidth > list.clientWidth + 1) return false;
            const b = list.getBoundingClientRect();
            list.scrollTop = list.scrollHeight;
            const end = list.querySelector('li:last-child').getBoundingClientRect();
            return end.bottom <= b.bottom + 1 && end.top >= b.top && end.bottom <= innerHeight + 1;
        }""")
    assert d.locator(".catalog li").all_text_contents() == [name for key, name in data["apps"]]
    assert d.locator(".catalog li .lg:not(.none)").evaluate_all(
        "logos => logos.map(l => +l.style.getPropertyValue('--n'))"
    ) == [data["logos"].index(key) for key, name in data["apps"]]
    d.locator("[data-sheet-close]").tap()
    p.wait_for_selector("#more [data-act=coverage]:focus")
    assert frame.evaluate("e => e.scrollTop") == position
    assert plan_state(p) == before
    assert not p.context.away and not bought(p)
    assert p.locator("#dock .acts").evaluate("""e => {
        const a=e.querySelector('[data-act=apple]'), legal=e.querySelector('.fine'), whop=e.querySelector('.plus');
        return a.nextElementSibling === legal && legal.nextElementSibling === whop &&
            a.getBoundingClientRect().bottom <= legal.getBoundingClientRect().top &&
            legal.getBoundingClientRect().bottom <= whop.getBoundingClientRect().top;
    }""")



@pytest.mark.parametrize("size", [(320, 568), (390, 790)])
def test_back_from_plans_restores_the_exact_board_row_and_offset(phone, sells, size):
    make, show = phone
    p = show(make(size, shell="apple", direct=True))
    p.locator("#dock [data-act=start]").tap()
    p.locator("dialog.tour-path [data-go=board]").tap()
    area = p.locator(".tour-scroll")
    area.evaluate("e => e.scrollTop=e.scrollHeight")
    target = area.locator(".row [data-act=open]").last
    target.tap()
    p.wait_for_function("document.querySelector('.row.open .fold').clientHeight > 0")
    area.evaluate("e => e.scrollTop=e.scrollHeight")
    y = area.evaluate("e=>e.scrollTop")
    name = target.inner_text()
    assert y > size[1]
    p.locator("#dock .cta").tap()
    p.locator("#tour[data-neat] .frame").evaluate("f=>f.scrollTop=f.scrollHeight")
    p.locator("#top .back").tap()
    p.wait_for_selector("#tour[data-stage=board] .row.open")
    assert target.get_attribute("aria-expanded") == "true" and target.inner_text() == name
    assert abs(area.evaluate("e=>e.scrollTop") - y) <= 1
    assert not p.context.away and not bought(p)


def test_rebuild_reveals_the_changed_picks_above_the_mode_controls(phone):
    make, show = phone
    p = show(make((320, 568), direct=True, shell="apple"))
    p.locator("#dock [data-act=start]").tap()
    p.locator("dialog.tour-path [data-go=auto]").tap()
    area = p.locator(".tour-scroll")
    area.evaluate("e=>e.scrollTop=e.scrollHeight")
    assert area.evaluate("e=>e.scrollTop") > 100
    before = p.locator("#slip").inner_text()
    p.locator(".modes [data-id=soon]").tap()
    assert p.locator("#slip").inner_text() != before
    assert area.evaluate("""e => {
        const r=e.getBoundingClientRect();
        return [...e.querySelectorAll('#slip [data-act=leg]')].every(b => {
          const box=b.getBoundingClientRect();
          return box.top>=r.top && box.bottom<=r.bottom+1;
        });
    }""")
    assert not p.context.away and not bought(p)


@pytest.mark.parametrize("size", [(320, 568), (375, 667), (390, 790), (430, 839)])
def test_first_card_leaves_room_at_native_phone_scale(phone, size):
    make, show = phone
    p = show(make(size, shell="apple", direct=True))
    p.evaluate("document.fonts.ready")
    dimensions = p.evaluate("""() => {
        const box = selector => document.querySelector(selector).getBoundingClientRect();
        const arena = box('#cover .arena'), text = box('#cover .hook');
        const action = box('#dock [data-act=start]'), choices = box('#cover .editions');
        return [visualViewport.scale, arena.width, arena.height,
          parseFloat(getComputedStyle(document.querySelector('#cover .hook')).fontSize),
          text.top - choices.bottom, action.top - text.bottom, action.height];
    }""")
    scale, width, height, title, above, below, tap = dimensions
    assert scale == pytest.approx(1, abs=0.01)
    assert 0.70 * size[0] <= width <= 0.84 * size[0]
    assert height <= 0.46 * size[1]
    assert 24 <= title <= 32
    assert min(above, below) >= 12 and tap >= 44
    p.locator(".ask-open").tap()
    field = p.locator("#ask-query")
    field.focus()
    assert field.evaluate("el=>parseFloat(getComputedStyle(el).fontSize)") >= 16
    assert p.evaluate("visualViewport.scale") == pytest.approx(scale, abs=0.01)
    assert not p.context.away and not bought(p)



def test_checkout_keyboard_order_and_visibility_above_and_below_prices(phone, sells):
    make, show = phone
    p = show(make((320, 568), direct=True, shell="apple"))
    p.locator("#skip").tap()
    frame = p.locator("#tour[data-neat] .frame")
    trial = frame.locator(".plan-try").last
    trial.focus()
    p.keyboard.press("Tab")
    selected = frame.locator("#rails [role=radio][aria-checked=true]")
    assert selected.evaluate("el => el === document.activeElement")
    for pos, key, plan in [("0", "End", "yearly"), ("f.scrollHeight", "Home", "monthly")]:
        frame.evaluate("f => f.scrollTop=" + pos)
        p.keyboard.press(key)
        assert selected.get_attribute("data-id") == plan
        assert selected.evaluate("""el => {
            const r = el.getBoundingClientRect();
            return el === document.activeElement && r.top >= document.querySelector('#top').getBoundingClientRect().bottom
                && r.bottom <= innerHeight && el.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));
        }""")
    p.keyboard.press("Tab")
    assert p.locator("#dock [data-act=apple]").evaluate("el => el === document.activeElement")
    assert not p.context.away and not bought(p)
