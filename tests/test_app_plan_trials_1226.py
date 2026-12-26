"""Try the archived slip builder and Genie from plans on the local mock phone."""
import json

import pytest

from tests.test_app_ask_replay_1226 import ask, check_layout
from tests.test_app_tour_1223 import bought, env, kit, phone, sells, site  # noqa: F401


def plan_state(p):
    return p.evaluate("""() => [
        location.href, history.length, history.state, {...localStorage}, {...sessionStorage},
        document.querySelector('#rails [aria-checked=true]').dataset.id,
        document.querySelector('#dock').innerText,
        document.querySelector('#more .plan-proof').innerText
    ]""")


def open_trial(p, action, kind):
    trigger = p.locator(f"#more [data-act={action}]")
    assert trigger.get_attribute("aria-haspopup") == "dialog"
    assert trigger.evaluate("""b => {
        b.scrollIntoView({block:'center', behavior:'instant'});
        const r = b.getBoundingClientRect();
        return r.height >= 43.5 && r.top >= 0 && r.bottom <= innerHeight &&
            b.contains(document.elementFromPoint(r.left + r.width/2, r.top + r.height/2));
    }""")
    position = p.locator("#tour[data-neat] .frame").evaluate("f => f.scrollTop")
    trigger.tap()
    dialog = p.locator(f"dialog.{kind}[open]")
    assert dialog.is_visible() and p.locator("dialog[open]").count() == 1
    assert not dialog.locator("a, [data-out], [data-act=apple], [data-act=restore]").count()
    return dialog, position


def check_build(dialog, mode):
    assert dialog.locator("[data-try][aria-pressed=true]").get_attribute("data-try") == mode["id"]
    result = dialog.locator(".trial-result")
    assert result.locator(".ticket-build").inner_text() == mode["name"]
    assert result.locator(".ticket-lines").is_visible()
    legs = mode["legs"]
    assert result.locator(".ticket-who b").all_inner_texts() == [leg["name"] for leg in legs]
    assert result.locator(".ticket-side").all_inner_texts() == [
        f"{leg['side'].title()} {leg['line']:.1f}" for leg in legs
    ]
    assert result.locator(".ticket-chance").all_inner_texts() == [f"{leg['p']:.1f}%" for leg in legs]
    assert result.locator(".ticket-lines .g").all_inner_texts() == [leg["g"] for leg in legs]
    assert f"{mode['seen']:,} lines checked. {mode['fit']:,} fit this build." in result.inner_text()
    assert dialog.evaluate("""d => {
        const r = d.getBoundingClientRect(), area = d.querySelector('.build-scroll');
        return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight &&
            area.scrollTop === 0 && area.scrollWidth <= area.clientWidth + 1;
    }""")


@pytest.mark.parametrize("size", [(320, 568), (393, 790)])
def test_plan_trials_keep_the_order_and_tour_unchanged(phone, site, sells, size):
    make, show = phone
    p = show(make(size, shell="apple", direct=True))
    data = json.loads(p.locator("#pg-tour-data").text_content())
    modes = {mode["id"]: mode for mode in data["modes"] if mode["legs"]}
    p.locator("#dock [data-act=start]").tap()
    p.locator("dialog.tour-path [data-go=auto]").tap()
    p.locator(".modes [data-id=mixed]").tap()
    p.locator("#skip").tap()
    frame = p.locator("#tour[data-neat] .frame")
    frame.locator("#dock [data-act=apple]").wait_for()
    frame.locator("#rails [data-id=yearly]").tap()
    assert frame.locator("#rails [aria-checked=true]").get_attribute("data-id") == "yearly"
    assert frame.locator(".plan-proof .ticket-build").inner_text() == modes["mixed"]["name"]
    assert frame.evaluate("""f => {
        f.scrollTop = f.scrollHeight;
        const footer = f.querySelector('.plan-footer [data-act=reviews]').getBoundingClientRect();
        return f.scrollTop > 0 && !window.scrollY && f.scrollWidth <= f.clientWidth + 1 &&
            footer.top >= f.querySelector('#top').getBoundingClientRect().bottom && footer.bottom <= innerHeight;
    }""")
    p.wait_for_load_state("networkidle")
    # Other modes can load their two bundled player portraits on first use.
    portraits = {("GET", "image", site.base + path) for path in data["replay_faces"].values()}
    requests = []
    p.on("request", lambda r: requests.append((r.method, r.resource_type, r.url)))
    before = plan_state(p)
    build, position = open_trial(p, "planBuild", "trial-build")
    check_build(build, modes["mixed"])
    assert set(build.locator("[data-try]").evaluate_all("bs => bs.map(b => b.dataset.try)")) == set(modes)
    for key in ("top", "around", "mixed", "soon"):
        build.locator(f"[data-try={key}]").tap()
        check_build(build, modes[key])
        assert plan_state(p) == before
    p.keyboard.press("Escape")
    p.wait_for_selector("#more [data-act=planBuild]:focus")
    assert not build.is_visible() and plan_state(p) == before
    assert frame.evaluate("f => f.scrollTop") == position

    genie, position = open_trial(p, "question", "ask-replay")
    check_layout(genie)
    assert "VJ Edgecombe" in ask(genie, "Show NBA A grades")
    genie.locator("[data-ask-row]").last.tap()
    assert "Joel Embiid" in ask(genie, "What's his projection?")
    assert plan_state(p) == before
    genie.locator("[data-ask-close]").tap()
    p.wait_for_selector("#more [data-act=question]:focus")
    assert not genie.is_visible() and plan_state(p) == before
    assert frame.evaluate("f => f.scrollTop") == position
    assert set(requests) <= portraits
    assert not site.asked and not p.context.away and not bought(p)
    assert p.evaluate("__sent.every(([,m]) => ['prices', 'haptic'].includes(m.action))")
    assert not p.context.cookies()
