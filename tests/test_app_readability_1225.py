"""Check text and touch targets inside each view, including the smallest iPhone."""
import json

import pytest

from tests.test_app_tour_1223 import choose_path, clean, env, kit, phone, site  # noqa: F401


def start(phone, size):
    make, show = phone
    return show(make(size, shell="lab"))


def reachable(target):
    """Check a whole target in the current viewport before a tap can move it."""
    assert target.evaluate("""el => {
        const pane = el.closest('.tour-scroll,.inspect,.path-menu');
        const sticky = pane.querySelector('.sports,.return');
        const r = el.getBoundingClientRect(), v = pane.getBoundingClientRect();
        return r.top >= (sticky ? sticky.getBoundingClientRect().bottom : v.top) - 1 && r.bottom <= v.bottom + 1 &&
          r.left >= v.left - 1 && r.right <= v.right + 1 && r.width > 0 && r.height > 0 &&
          (!el.matches('button') || r.height >= 44 && r.width >= 44) &&
          el.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2));
    }"""), target.inner_text()


def fixed_actions(p):
    """The same controls must be on screen and tappable throughout a scroll."""
    controls = p.locator("#top .ask-open:visible, #dock .cta:visible, #dock .continue-study:visible")
    assert controls.count() == 2
    assert controls.evaluate_all("""buttons => buttons.every(b => {
        const r = b.getBoundingClientRect();
        return r.height >= 44 && r.top >= 0 && r.bottom <= innerHeight &&
          b.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2));
    })""")
    return [el.bounding_box() for el in controls.all()]


def scroll_to_end(p, selector, *, must_scroll=True):
    before = fixed_actions(p)
    assert p.locator(selector).evaluate("""(e, mustScroll) => {
        e.scrollTop = e.scrollHeight;
        const r = e.getBoundingClientRect();
        return /auto|scroll/.test(getComputedStyle(e).overflowY) && (!mustScroll || e.scrollTop > 0) &&
          e.scrollHeight - e.clientHeight - e.scrollTop <= 1 && e.scrollWidth <= e.clientWidth + 1 &&
          !scrollY && !scrollX && r.bottom <= document.querySelector('#dock').getBoundingClientRect().top + 1;
    }""", must_scroll)
    assert fixed_actions(p) == before


def test_start_choices_scroll_between_the_title_and_full_tour(phone):
    p = start(phone, (320, 568))
    assert p.locator("#dock .tools").is_hidden()
    p.get_by_role("button", name="Get started", exact=True).tap()
    menu = p.get_by_role("dialog", name="Where do you want to start?")
    options = menu.locator(".path-menu button")
    assert options.evaluate_all("bs => bs.map(b => b.dataset.go)") == ["inspect", "compare", "auto", "question", "board"]
    assert "Kyrie Irving" in options.first.inner_text()
    title = menu.get_by_role("heading")
    full = menu.get_by_role("button", name="Take the full tour")
    pinned = title.bounding_box(), full.bounding_box()
    for button in options.all():
        button.scroll_into_view_if_needed()
        reachable(button)
        assert button.evaluate("""e => {
            const b = e.getBoundingClientRect();
            return [...e.querySelectorAll('b,small,:scope > svg')].filter(c => {
                const r = c.getBoundingClientRect();
                return r.left < b.left - 1 || r.right > b.right + 1 || c.scrollWidth > c.clientWidth + 1;
            }).map(c => [c.tagName, c.textContent, c.getBoundingClientRect().right - b.right]);
        }""") == [], button.get_attribute("data-go")
    assert menu.locator(".path-menu").evaluate("e => e.scrollTop > 0 && e.scrollWidth <= e.clientWidth + 1")
    assert (title.bounding_box(), full.bounding_box()) == pinned
    assert full.evaluate("""e => {
        const r = e.getBoundingClientRect();
        return r.bottom <= innerHeight && r.height >= 44 && e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }""")
    menu.locator("[data-go=question]").tap()
    p.locator("dialog.ask-replay[open]").get_by_role("heading", name="Ask Genie", exact=True).wait_for()
    p.keyboard.press("Escape")
    p.wait_for_selector("#dock [data-act=start]:focus")
    choose_path(p, "inspect")
    assert "Kyrie Irving" in p.locator("#cover .dossier").inner_text()
    assert p.locator("#dock .tools").is_hidden()
    assert not p.context.away


@pytest.mark.parametrize("size", [(320, 568), (375, 647), (390, 763), (402, 778)])
def test_more_keeps_full_names_beside_the_next_arrow(phone, size):
    p = start(phone, size)
    players = json.loads(p.locator("#pg-tour-data").text_content())["door"]
    p.locator("#cover .more-players").tap()
    assert p.locator("#dock .tools [data-act=auto]").is_visible()
    assert p.locator("#dock .tools [data-act=compare]").is_visible()
    name = p.locator("#who .who-t b")
    arrow = p.locator("#who .advance")
    for player in players:
        assert name.text_content() == player["name"]
        assert name.evaluate("""el => el.scrollWidth <= el.clientWidth + 1 &&
            el.scrollHeight <= el.clientHeight + 1"""), player["name"]
        assert arrow.bounding_box()["width"] >= 44
        arrow.tap()


@pytest.mark.parametrize("size", [(320, 568), (375, 647), (393, 790)])
def test_auto_build_choices_remain_reachable_while_inspecting_every_pick(phone, size):
    p = start(phone, size)
    choose_path(p, "auto")
    pinned = fixed_actions(p)
    choices = p.locator(".modes")
    modes = choices.locator("[data-act=generate]")
    assert modes.count() == 4
    for mode in modes.all():
        scroll_to_end(p, ".tour-scroll", must_scroll=size[1] < 700)
        reachable(mode)
        mode.tap()
        assert mode.get_attribute("aria-pressed") == "true"
        picks = p.locator("#slip [data-act=leg]")
        assert picks.count() == 3
        for pick in picks.all():
            pick.tap()
            assert pick.get_attribute("aria-expanded") == "true"
            note = p.locator("#leg-note")
            reachable(note)
            assert pick.locator(".rn b").inner_text() in note.inner_text()
            assert fixed_actions(p) == pinned
            assert p.locator("#more").evaluate("el => !el.scrollTop && el.scrollHeight <= el.clientHeight + 1")
        picks.last.tap()
        assert p.locator("#slip [data-act=leg][aria-expanded=true]").count() == 0
        scroll_to_end(p, ".tour-scroll", must_scroll=size[1] < 700)
        for button in modes.all():
            reachable(button)
        assert fixed_actions(p) == pinned


def test_board_scrolls_to_the_final_player_and_reveals_the_correct_evidence(phone):
    p = start(phone, (320, 568))
    board = json.loads(p.locator("#pg-tour-data").text_content())["board"]
    choose_path(p, "board")
    pinned = fixed_actions(p)
    rows = p.locator("#slip .rows .row")
    assert rows.locator(".rn b").all_text_contents() == [q["name"] for q in board]
    assert p.locator(".sports [aria-pressed=true]").get_attribute("data-id") == "all"
    scroll_to_end(p, ".tour-scroll")
    assert p.locator("#slip .scroll").evaluate("e => !e.scrollTop && e.scrollHeight <= e.clientHeight + 1")
    last = rows.last.locator("[data-act=open]")
    reachable(last)
    last.tap()
    assert last.get_attribute("aria-expanded") == "true"
    p.wait_for_function("""() => {
        const row = document.querySelector('#slip .row.open'), view = document.querySelector('.tour-scroll');
        return row && row.querySelector('.fold').offsetHeight && row.getBoundingClientRect().bottom <= view.getBoundingClientRect().bottom + 1;
    }""")
    reachable(rows.last.locator(".said"))
    assert f"Projection {board[-1]['proj']:.1f}" in rows.last.locator(".said").inner_text()
    assert rows.last.locator(".apps span").all_text_contents() == [f"{line['line']:.1f}" for line in board[-1]["lines"][:5]]
    assert fixed_actions(p) == pinned
    p.locator(".sports [data-id=nba]").tap()
    assert rows.locator(".rn b").all_text_contents() == [q["name"] for q in board if q["sport"] == "nba"]
    assert not p.locator("#slip .row.open").count()
    p.wait_for_function("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))")
    reachable(rows.first.locator("[data-act=open]"))
    assert fixed_actions(p) == pinned and not p.context.away


def test_smallest_matchup_rows_and_labels_fit(phone):
    p = start(phone, (320, 568))
    p.locator("#cover [data-act=edition][data-id=cs2]").tap()
    p.locator("#cover .sample").tap()
    rows = p.locator("#cover .versus > div")
    assert rows.count() == 6
    assert rows.evaluate_all("rows => rows.every(row => row.getBoundingClientRect().height >= 44)")
    scroll_to_end(p, "#cover .inspect")
    reachable(rows.last.get_by_role("button", name="Compare nilo with salazar"))
    assert rows.last.locator("b").inner_text() == "5.3"
    clean(p)  # All five opponent buttons are at least 44px tall and all labels are at least 11px.


def test_short_phone_has_room_for_the_chart_hint(phone):
    p = start(phone, (375, 647))
    for sport in ("nba", "nfl"):
        p.locator(f"#cover [data-act=edition][data-id={sport}]").tap()
        p.locator("#cover .sample").tap()
        hint = p.locator("#cover .hint")
        assert hint.is_visible() and "Slide across the bars" in hint.inner_text()
        reachable(hint)
        scroll_to_end(p, "#cover .inspect")
        reachable(p.locator("#cover .verdict"))
        assert p.locator("#cover .model .g").inner_text() == ("B" if sport == "nba" else "A")
        p.locator("#cover .return").tap()
