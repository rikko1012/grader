"""The app's replay sheets drag by the header without moving the board below."""
import pytest

from tests.test_app_tour_1223 import bought, env, kit, phone, sells, site  # noqa: F401


def pull(p, distance=158, *, dx=0, cancel=None, moving=False):
    d = p.locator("dialog[open]")
    d.evaluate("el=>Promise.all(el.getAnimations().map(a=>a.finished))")
    bar = d.locator(":scope > header")
    assert bar.evaluate("el=>getComputedStyle(el).touchAction") == "none"
    rect = d.bounding_box()
    origin = rect["y"]
    x, y = rect["x"] + rect["width"] / 2, origin + 9
    assert bar.evaluate("(el,[x,y])=>el.contains(document.elementFromPoint(x,y))", [x, y])
    p.mouse.move(x, y)
    p.mouse.down()
    p.mouse.move(x + dx, y + distance, steps=4)
    assert d.bounding_box()["y"] == pytest.approx(origin + (distance if moving and not dx else 0), abs=1)
    if cancel:
        bar.evaluate("""(el,type) => el.dispatchEvent(new PointerEvent(type, {
            pointerId:+el.dataset.id, bubbles:true, isPrimary:true
        }))""", cancel)
    p.mouse.up()


@pytest.mark.parametrize("moving", [False, True])
@pytest.mark.parametrize("size", [(320, 568), (390, 790)])
def test_menu_short_or_sideways_gestures_stay_open_full_pull_returns_to_start(phone, size, moving):
    make, show = phone
    p = show(make(size, shell="apple", direct=True, moving=moving))
    start = p.locator("#dock [data-act=start]")
    start.tap()
    d = p.locator("dialog.tour-path[open]")
    area = d.locator(".path-menu")
    before = area.evaluate("el=>el.scrollTop = Math.min(44,el.scrollHeight-el.clientHeight)")
    for distance, dx in [(27, 0), (80, 117)]:
        pull(p, distance, dx=dx, moving=moving)
        p.wait_for_function("!document.querySelector('dialog[open]').getAnimations().some(a=>a.playState==='running')")
        assert d.is_visible() and area.evaluate("el=>el.scrollTop") == before
    pull(p, moving=moving)
    d.wait_for(state="detached")
    p.wait_for_selector("#dock [data-act=start]:focus")
    assert p.locator("#tour").get_attribute("data-stage") == "door"
    assert not bought(p) and not p.context.away


@pytest.mark.parametrize("cancel", ["pointercancel", "lostpointercapture"])
def test_interrupted_pull_preserves_the_typed_question_and_selected_game(phone, cancel):
    make, show = phone
    p = show(make((390, 790), shell="lab", moving=True))
    p.locator("#cover .sample").tap()
    chart = p.locator("#cover .histogram")
    chart.press("End")
    last = chart.get_attribute("aria-valuetext")
    p.locator("#top .ask-open").tap()
    p.locator("#ask-query").fill("Last three?")
    bar = p.locator("dialog[open] header")
    bar.evaluate("el=>el.addEventListener('pointerdown',e=>el.dataset.id=e.pointerId,{once:true})")
    pull(p, cancel=cancel, moving=True)
    p.wait_for_function("!document.querySelector('dialog[open]').style.transform")
    p.wait_for_function("!document.querySelector('dialog[open]').getAnimations().some(a=>a.playState==='running')")
    assert p.locator("#ask-query").input_value() == "Last three?"
    assert p.locator("#ask-query:focus").count()
    pull(p, moving=True)
    p.wait_for_selector("#top .ask-open:focus")
    assert chart.get_attribute("aria-valuetext") == last
    assert not p.context.away


def test_sheet_drag_never_changes_selected_price_starts_purchase_or_changes_scroll(phone, sells):
    make, show = phone
    p = show(make((375, 667), shell="apple", direct=True))
    for trigger in ["#top [data-act=tourInfo]", "#dock [data-act=reviews]"]:
        p.locator(trigger).tap()
        pull(p)
        p.wait_for_selector(trigger + ":focus")
        assert not bought(p) and not p.context.away
    p.locator("#skip").tap()
    p.locator("#rails [data-id=yearly]").tap()
    frame = p.locator("#tour[data-neat] .frame")
    for kind in ["coverage", "planBuild", "question"]:
        trigger = f".plan-try[data-act={kind}]"
        p.locator(trigger).tap()
        before = frame.evaluate("f=>f.scrollTop")
        pull(p)
        p.wait_for_selector(trigger + ":focus")
        assert frame.evaluate("f=>f.scrollTop") == before
        assert p.locator("#rails [data-id=yearly]").get_attribute("aria-checked") == "true"
        assert not bought(p) and not p.context.away


@pytest.mark.parametrize("size", [(320, 568), (390, 790)])
def test_pull_does_not_apply_an_alternate_build(phone, size):
    make, show = phone
    p = show(make(size, shell="lab"))
    p.locator("#dock [data-act=start]").tap()
    p.locator("[data-go=auto]").tap()
    before = p.locator("#slip .rn b").all_text_contents()
    p.locator(".compare-builds").tap()
    p.locator("[data-act=previewBuild][data-id=around]").tap()
    pull(p)
    p.wait_for_selector(".compare-builds:focus")
    assert p.locator("#slip .rn b").all_text_contents() == before and before
    assert not p.context.away
