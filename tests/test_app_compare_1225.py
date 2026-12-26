"""The phone replay compares exact offers. The ten game results never change."""
import json

import pytest

from tests.test_app_tour_1223 import SIZES, choose_path, clean, env, kit, phone, site  # noqa: F401


def offer(page, app):
    return page.locator(f"#rails [data-act='app'][data-id='{app}']")


def replay(page):
    data = json.loads(page.locator("#pg-tour-data").text_content())
    return data["props"]["nfl"], dict(data["apps"])


def check_offer(page, app):
    prop, apps = replay(page)
    line = next(o for o in prop["lines"] if o["app"] == app)
    value, games = line["line"], prop["vals"]
    assert page.locator("#rails [aria-pressed=true]").count() == 1
    assert offer(page, app).get_attribute("aria-pressed") == "true"
    assert offer(page, app).get_attribute("aria-label") == f"{apps[app]} {value:.1f}"
    assert float(page.get_by_role("slider").get_attribute("aria-valuenow")) == value
    assert page.locator("#knob").inner_text() == f"{value:.1f}"
    assert page.locator(".who-r small").inner_text() == apps[app]
    assert [float(v) for v in page.locator(".bead").all_text_contents()] == games
    for cls, label, count in [
        ("under", "Under", sum(v < value for v in games)),
        ("push", "ties", games.count(value)),
        ("over", "Over", sum(v > value for v in games)),
    ]:
        assert page.locator(".bead." + cls).count() == count
        assert f"{count} {label}" in page.locator("#legend").inner_text()
    result = page.locator("#slip .big")
    if line.get("g"):
        assert result.locator(".g").inner_text() == line["g"]
        assert result.locator(".pc").inner_text() == f"{line['p']:.1f}%"
        assert f"Under {value:.1f}" in result.inner_text()
    else:
        assert "No grade" in result.inner_text() and "%" not in result.inner_text()
        assert "Lean" not in result.inner_text() and not result.locator(".meter").count()
    if "from" in line:
        assert f"{line['from']:.1f} → {value:.1f}" in result.inner_text()


# A visible game must be clear of the tag, the other results and all tap targets.
CHART = """() => {
  const box = e => e.getBoundingClientRect(), field = box(document.querySelector('#field'));
  const items = [...document.querySelectorAll('.bead, #knob span, .rail:not([data-current]) > span, .rail button, .cmp-note, #legend')];
  const hits = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
  const visible = items.filter(e => box(e).width && box(e).height), bad = [];
  for (const [i, el] of visible.entries()) {
    const r = box(el);
    if (r.left < 0 || r.right > innerWidth || r.top < field.top - 1 || r.bottom > field.bottom + 1) bad.push(el.outerHTML);
    for (const other of visible.slice(i+1)) if (hits(r, box(other))) bad.push([el.outerHTML,other.outerHTML]);
    if (el.matches('button') && !el.contains(document.elementFromPoint(r.left+r.width/2, r.top+r.height/2))) bad.push(el.outerHTML);
  }
  return bad;
}"""


@pytest.mark.parametrize("size", [*SIZES, (360, 720)])
def test_replay_every_book_keeps_its_own_numbers_and_clear_targets(phone, size):
    make, show = phone
    p = show(make(size, state={"step": 1}, shell="lab"))
    prop, _ = replay(p)
    assert len(prop["lines"]) == p.locator(".rail button").count() == 5
    for line in prop["lines"]:
        offer(p, line["app"]).tap()
        clean(p)
        check_offer(p, line["app"])
        assert p.evaluate(CHART) == [], (size, line)


def test_drag_and_tap_change_the_same_two_games_without_calling_a_side(phone):
    make, show = phone
    p = show(make((375, 647), state={"step": 1}, shell="lab"))
    check_offer(p, "underdog")
    knob = p.locator("#knob span").bounding_box()
    x, y = knob["x"] + knob["width"] / 2, knob["y"] + knob["height"] / 2
    centers = p.locator(".rail").evaluate_all("rows => rows.map(r => r.getBoundingClientRect().top + r.offsetHeight / 2)")
    p.mouse.move(x, y)
    p.mouse.down()
    p.mouse.move(x, centers[1], steps=8)
    check_offer(p, "prizepicks")
    assert "The A is gone." in p.locator("h1").inner_text()
    assert p.locator(".bead.push").all_inner_texts() == ["5", "5"]
    p.mouse.move(x, centers[2], steps=8)
    p.mouse.up()
    check_offer(p, "betrivers")
    p.touchscreen.tap(x, centers[0])
    check_offer(p, "underdog")
    p.get_by_role("slider").press("ArrowDown")
    check_offer(p, "prizepicks")
    assert p.evaluate("history.state.pgTour.calls") == {}
    p.reload()
    check_offer(p, "prizepicks")
    p.locator("#dock [data-act=next]").tap()
    p.wait_for_selector("#tour[data-scene='2']")
    assert p.get_by_role("slider").count() == 0
    p.locator("#top [data-act=back]").tap()
    p.wait_for_selector("#tour[data-scene='1']")
    check_offer(p, "prizepicks")


def test_genie_and_line_lab_follow_the_selected_app_including_ungraded_lines(phone):
    make, show = phone
    p = show(make((320, 568), state={"step": 1, "calls": {"nfl": "over"}}, shell="lab"))
    prop, apps = replay(p)
    for line in prop["lines"]:
        app, v = line["app"], line["line"]
        name = f"{apps[app]} {v:.1f}"
        offer(p, app).tap()
        p.locator("#dock [data-act=lab]").tap()
        study = p.evaluate("__sent.filter(([,m]) => m.action === 'lab').at(-1)[1].study")
        assert study["target"] == v and study["subtitle"].startswith(name)
        assert [s["value"] for s in study["samples"]] == prop["vals"]
        p.locator("#dock [data-act=why]").tap()
        assert name in p.locator("#sheet h2").inner_text()
        answer = p.locator("#sheet .it").inner_text()
        assert f"{sum(g < v for g in prop['vals'])} of the last 10" in answer
        if app == "prizepicks":
            assert "50.9%" in answer and "Lean" in answer and "60.4%" not in answer
        if not line.get("g"):
            assert "%" not in answer
        assert p.locator("#sheet .asks").get_by_text("Did this line move?").count() == int("from" in line)
        for question in p.locator("#sheet .asks button").all():
            question.tap()
            assert question.get_attribute("aria-pressed") == "true"
            assert p.locator("#sheet").bounding_box()["y"] >= 0
            if "projection" in question.inner_text():
                assert f"{prop['proj']:.1f}" in p.locator("#sheet .it").inner_text()
                assert f"{v:.1f}" in p.locator("#sheet .it").inner_text()
            if "move" in question.inner_text():
                assert f"{line['from']:.1f} to {v:.1f}" in p.locator("#sheet .it").inner_text()
        p.keyboard.press("Escape")


def test_after_a_call_the_comparison_waits_for_the_player(phone):
    make, show = phone
    p = show(make(state={"step": 0}, moving=True))
    p.locator(".half.under").tap()
    p.locator("#dock .acts:not(.hide) [data-act=next]").tap()
    p.wait_for_selector("#tour[data-scene='1']")
    p.wait_for_timeout(3700)  # The old scene silently changed the selected app after 3.4 seconds.
    check_offer(p, "underdog")
    tag = p.locator("#knob span").bounding_box()
    x, y = tag["x"] + tag["width"] / 2, tag["y"] + tag["height"] / 2
    target = offer(p, "prizepicks").bounding_box()
    p.mouse.move(x, y)
    p.mouse.down()
    p.mouse.move(x, y + 20, steps=4)
    check_offer(p, "underdog")
    p.mouse.move(x, target["y"] + target["height"] / 2, steps=8)
    p.mouse.up()
    check_offer(p, "prizepicks")
    assert p.evaluate("history.state.pgTour.calls") == {"nfl": "under"}


def test_compare_from_get_started_and_back(phone):
    make, show = phone
    p = show(make((320, 568), shell="lab"))
    assert p.locator("#dock [data-act=compare]").is_hidden()
    choose_path(p, "compare")
    p.wait_for_selector("#tour[data-scene='1']")
    check_offer(p, "underdog")
    assert p.evaluate("history.state.pgTour.calls") == {}
    offer(p, "prizepicks").tap()
    check_offer(p, "prizepicks")
    clean(p)
    p.locator("#top [data-act=back]").tap()
    p.wait_for_selector("#tour[data-scene='door']")
    assert p.locator("#dock .tools").is_hidden()
    assert not p.locator("dialog.tour-path[open]").count()
    p.locator("#dock [data-act=start]").press("Enter")
    menu = p.get_by_role("dialog", name="Where do you want to start?")
    assert menu.get_by_role("button", name="Compare two lines").is_visible()
    p.keyboard.press("Escape")
    p.wait_for_selector("#dock [data-act=start]:focus")
    assert not p.context.away


@pytest.mark.parametrize("from_compare", [True, False])
def test_agreement_uses_only_the_lines_the_visitor_called(phone, from_compare):
    make, show = phone
    p = show(make((320, 568), shell="lab"))
    if from_compare:
        choose_path(p, "compare")
    else:
        choose_path(p, "full")
        p.locator(".half.under").tap()
        p.locator("#dock [data-act=next]").tap()
    p.locator("#dock [data-act=next]").tap()
    assert ("Call two props." if from_compare else "Two more calls.") in p.locator("h1").inner_text()
    for side in ("under", "over"):
        p.locator(".half." + side).tap()
        p.locator("#dock [data-act=turn]").tap()
    count = 2 if from_compare else 3
    assert len(p.evaluate("history.state.pgTour.calls")) == count
    assert f"agreed on {count} of {count}." in p.locator("#head p").inner_text()
    assert p.locator("#slip .row").count() == 3


def test_genie_keeps_keyboard_focus_on_the_open_question_sheet(phone):
    make, show = phone
    p = show(make((320, 568), shell="lab", state={"step": 1}))
    why = p.locator("#dock [data-act=why]")
    why.press("Enter")
    assert p.locator(".frame").evaluate("el => el.inert")
    assert p.locator("#sheet .asks button[aria-pressed=true]:focus").count() == 1
    close = p.get_by_role("button", name="Close Ask Genie", exact=True)
    assert close.is_visible()
    assert p.locator("#sheet").bounding_box()["y"] >= 0
    close.press("Shift+Tab")
    assert p.locator("#sheet .asks button:last-child:focus").count() == 1
    p.keyboard.press("Tab")
    assert close.evaluate("el => el === document.activeElement")
    p.keyboard.press("Enter")
    assert why.evaluate("el => el === document.activeElement")
    assert not p.locator(".frame").evaluate("el => el.inert")
    why.tap()
    p.keyboard.press("Escape")
    assert why.evaluate("el => el === document.activeElement")
