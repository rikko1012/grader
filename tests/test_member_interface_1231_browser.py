"""Member interactions on the real scaled phone shell, with local products and scores."""
import pytest

from tests.test_genie_dialog_browser import (  # noqa: F401
    ROW, engines, env, expansion, page_env, site,
)
from tests.test_upgrade_browser import no_h_scroll
from tests.test_app_speed_1222_open_browser import _press
from tests.test_ui_qol_1216_browser import member_flags  # noqa: F401

PHONE = pytest.mark.parametrize("engine,theme,width", [
    ("webkit", "dark", 320),
    ("webkit", "light", 390),
    ("chromium", "dark", 402),
])
ASK = "#hub-ask .h-ask-sugg [data-hub=genie-ask]"
ASK_TAB = '#hub-detail .v3p-tabs3 [data-v3p-tab="ask"]'
BAR = ".sc-tabbar.sc-v3-tabs"


def page(site, engine, theme, width, height=None):
    p = site("/#/board?sport=nba", engine, theme, width)
    p.phone = True
    p.set_default_timeout(11500)
    if height is not None:
        p.set_viewport_size({"width": width, "height": height})
    p.wait_for_selector(ROW)
    p.wait_for_function("document.querySelector('#hub-rows').innerText.includes('Hou PlayerB')")
    # The shell paints an initial row, then replaces it with the finished
    # live board. Acquire the tap coordinates only once that row is stable.
    p.wait_for_function("""selector => {
        const row = document.querySelector(selector), last = window.__uiFirstRow;
        if (!row) return false;
        const rect = row.getBoundingClientRect();
        const bounds = [rect.left, rect.top, rect.width, rect.height].join(',');
        if (!last || last.row !== row || last.bounds !== bounds) {
            window.__uiFirstRow = {row, bounds, at: performance.now()};
            return false;
        }
        if (performance.now() - last.at < 280) return false;
        delete window.__uiFirstRow;
        return true;
    }""", arg=ROW)
    return p


def visible_controls(p, selector, n):
    # The app miniaturizes its CSS viewport. Check visible sizes and the
    # actual tap at the centre, rather than only checking the CSS dimensions.
    dims = p.locator(selector).evaluate_all("""buttons => buttons.map(b => {
      const r = b.getBoundingClientRect(), v = window.visualViewport,
            at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return [b.innerText, r.left >= -1 && r.right <= innerWidth + 1, r.top >= 0 && r.bottom <= innerHeight + 1,
              b.scrollWidth <= b.clientWidth + 1, b.scrollHeight <= b.clientHeight + 1,
              (r.height * v.scale) >= 43.9, b.contains(at)];
    })""")
    assert len(dims) == n, dims
    assert all(all(item[1:]) for item in dims), dims
    no_h_scroll(p)


@PHONE
def test_ask_opens_with_the_line_and_complete_prompts(site, engine, theme, width):  # noqa: F811
    p = page(site, engine, theme, width)
    _press(p, p.locator(ROW).first.locator(".h-player"))
    p.wait_for_selector(ASK_TAB)
    p.wait_for_timeout(360)  # allow the opening card and secondary lines to settle
    _press(p, p.locator(ASK_TAB))
    p.wait_for_selector(ASK)
    p.wait_for_timeout(340)
    context = p.locator("#hub-ask .h-ask-title").inner_text()
    assert "Hou PlayerB" in context and "20.5 Points" in context and "Full game" in context, context
    assert "Underdog" in context or "PrizePicks" in context, context
    visible_controls(p, ASK, 7)
    visible_controls(p, "#hub-ask + .h-guide>summary", 1)
    assert p.locator(ASK+" svg[aria-hidden=true]").count() == 7
    q = p.locator(ASK+'[data-id="Should I take it?"]')
    with p.expect_response("**/api/upgrade/genie") as incoming:
        _press(p, q)
    assert incoming.value.ok
    p.wait_for_selector("#hub-ask-out .h-talk-a")
    p.wait_for_function("document.querySelector('#hub-ask .h-ask-next')")
    assert q.get_attribute("aria-pressed") == "true"
    assert p.locator(".h-ask-next").first.evaluate("e=>e.clientWidth > e.parentNode.clientWidth * .95")
    _press(p, p.locator("[data-hub=genie-clear]"))
    p.wait_for_selector("#hub-ask-out .h-talk-a", state="detached")
    assert not p.locator("#hub-ask-out .h-talk-a").count()
    assert not p.built


@PHONE
def test_direct_genie_entry_and_evidence_guide(site, engine, theme, width):  # noqa: F811
    p = page(site, engine, theme, width)
    _press(p, p.locator(ROW).first.locator(".h-ask-btn"))
    p.wait_for_selector(ASK)
    p.wait_for_timeout(530)
    visible_controls(p, ASK, 7)
    guide = p.locator("#hub-ask + .h-guide")
    _press(p, guide.locator("summary"))
    p.wait_for_selector("#hub-ask + .h-guide[open]")
    assert "How often did this line hit?" in guide.inner_text()
    _press(p, guide.locator("summary"))
    p.wait_for_selector("#hub-ask + .h-guide[open]", state="detached")
    assert not p.sent and not p.built


def test_short_screen_keeps_last_question_clear_of_the_slip(site):  # noqa: F811
    p = page(site, "webkit", "dark", 320, 568)
    _press(p, p.locator(ROW).first.locator(".h-ask-btn"))
    p.wait_for_selector(ASK)
    p.wait_for_timeout(480)
    visible_controls(p, ASK, 7)
    last = p.locator(ASK).last
    assert last.evaluate("""question => {
        const dock = document.querySelector('#hub-detail .v3p-dock');
        return dock && question.getBoundingClientRect().bottom <= dock.getBoundingClientRect().top;
    }""")
    assert p.locator(ASK_TAB).evaluate("""tab => {
        const r = tab.getBoundingClientRect(), view = tab.parentElement.getBoundingClientRect();
        return r.left >= view.left - 1 && r.right <= view.right + 1;
    }""")
    _press(p, last)
    p.wait_for_selector("#hub-ask-out .h-talk-a")
    assert not p.built


@PHONE
def test_ask_does_not_carry_the_add_confirmation_over_questions(site, engine, theme, width):  # noqa: F811
    p = page(site, engine, theme, width)
    row = p.locator(ROW).first
    _press(p, row.locator(".h-add"))
    p.wait_for_selector("#u-toast.on.sc-added .u-toast-undo")
    _press(p, row.locator(".h-ask-btn"))
    p.wait_for_selector(ASK)
    p.wait_for_timeout(345)
    assert not p.locator("#u-toast.on.sc-added").count()
    visible_controls(p, ASK, 7)
    assert p.evaluate("window.GraderDistinct.legs().length") == 1
    _press(p, p.locator(ASK+'[data-id="How often did this line hit?"]'))
    p.wait_for_selector("#hub-ask-out .h-talk-a")
    assert p.evaluate("window.GraderDistinct.legs().length") == 1
    p.locator("#u-toast").evaluate("""t=>{
        t.textContent='The price changed. Check this line.';
        t.classList.add('on');
    }""")
    _press(p, p.locator("#hub-ask-q"))
    assert p.locator("#u-toast.on").count() == 1
    assert not p.built


@PHONE
def test_build_examples_are_whole_and_actionable(site, engine, theme, width):  # noqa: F811
    p = site("/#/slips?tab=build", engine, theme, width)
    p.phone = True
    p.set_default_timeout(11500)
    ex = "#gb-out [data-gb]"
    p.wait_for_selector(ex)
    p.wait_for_timeout(360)
    visible_controls(p, ex, 3)
    assert p.locator("#gb-out .gb-chips").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    button = p.locator(ex).last
    words = button.inner_text()
    with p.expect_response("**/api/upgrade/genie-ask") as incoming:
        _press(p, button)
    assert incoming.value.ok
    assert p.locator("#gb-q").input_value() == words
    assert len([t for t, _ in p.sent if t == "genie-ask"]) == 1
    assert p.evaluate("window.GraderDistinct.legs().length") == 0


@pytest.mark.parametrize("motion", ["reduce", "no-preference"])
def test_actions_confirm_once_and_marker_follows_real_links(site, motion):  # noqa: F811
    p = page(site, "chromium", "dark", 402)
    p.emulate_media(reduced_motion=motion)
    p.evaluate("""() => {
      const real = Element.prototype.animate;
      window.confirmations = [];
      window.shrunkControls = [];
      Element.prototype.animate = function(...args) {
        const animation = real.apply(this,args);
        if (this.matches('#hub-rows .h-star,#hub-rows .h-add')) {
          window.confirmations.push([this.dataset.hub, this.getAttribute('aria-pressed'), this.classList.contains('is-on')]);
          if (!animation.effect.pseudoElement && animation.effect.getKeyframes().some(frame => frame.transform || frame.scale))
            window.shrunkControls.push(this.dataset.hub);
        }
        return animation;
      };
    }""")
    row = p.locator(ROW).first
    _press(p, row.locator(".h-star"))
    p.wait_for_selector(ROW+" .h-star[aria-pressed=true]")
    _press(p, row.locator(".h-star"))
    p.wait_for_selector(ROW+" .h-star[aria-pressed=false]")
    _press(p, row.locator(".h-add"))
    p.wait_for_selector(ROW+" .h-add.is-on")
    assert p.evaluate("window.confirmations") == (
        [] if motion == "reduce" else [["watch", "true", False], ["add", None, True]])
    assert p.evaluate("window.shrunkControls") == []
    assert p.evaluate("window.GraderDistinct.legs().length") == 1
    for target in ("board", "slips", "picks", "board"):
        bar = p.locator(BAR)
        a = bar.locator('[data-v3-nav="'+target+'"]')
        if a.get_attribute("aria-current") != "page":
            _press(p, a)
        p.wait_for_selector(BAR+' [data-v3-nav="'+target+'"][aria-current=page]')
        p.wait_for_timeout(360)
        state = bar.evaluate("""bar => {
          const now = bar.querySelector('[aria-current=page]'), css = getComputedStyle(bar, '::before');
          const shift = css.transform === 'none' ? 0 : new DOMMatrix(css.transform).m41;
          return [bar.querySelectorAll('[aria-current=page]').length, css.pointerEvents,
                  Math.round(shift - now.offsetLeft), css.transitionDuration];
        }""")
        assert state[:2] == [1, "none"] and abs(state[2]) <= 1, (target, state)
        assert (float(state[3].replace('s','')) == 0) == (motion == "reduce"), state
    assert p.evaluate("window.GraderDistinct.legs().length") == 1


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
@pytest.mark.parametrize("surface", ["build", "ask"])
def test_genie_press_preserves_hit_area(site, engine, surface):  # noqa: F811
    """Even during press and release, controls must retain their full area."""
    if surface == "build":
        p = site("/#/slips?tab=build", engine, "light", 440)
        targets = ["#gb-go", "#gb-out [data-gb]"]
    else:
        p = page(site, engine, "dark", 440)
        _press(p, p.locator(ROW).first.locator(".h-ask-btn"))
        p.wait_for_selector(ASK)
        targets = ["#hub-ask [type=submit]", ASK]
    p.wait_for_selector(targets[-1])
    p.wait_for_timeout(480)
    for target in targets:
        button = p.locator(target).first
        button.scroll_into_view_if_needed()
        button.hover()
        p.wait_for_timeout(250)
        bounds = """e => {
            const r = e.getBoundingClientRect();
            return [r.width, r.height];
        }"""
        idle = button.evaluate(bounds)
        assert idle[1] >= 59, (target, idle)
        p.mouse.down()
        try:
            p.wait_for_timeout(240)
            assert button.evaluate("e => e.matches(':active')"), target
            assert button.evaluate(bounds) == idle, (target, idle, button.evaluate(bounds))
        finally:
            p.mouse.move(2, 2)
            p.mouse.up()
        assert button.evaluate(bounds) == idle, target
    assert not p.errors


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_browser_prompts_fit(site, monkeypatch, engine):  # noqa: F811
    # Ordinary phone browsers have a different CSS viewport from the app.
    from tests import test_genie_everywhere_browser as member
    monkeypatch.setattr(member, "APP", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
                        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
    for route, field, buttons, count in [
        ("/#/board?sport=nba", "#hub-ask-q", ASK, 7),
        ("/#/slips?tab=build", "#gb-q", "#gb-out [data-gb]", 3),
    ]:
        p = site(route, engine, "dark", 402)
        if field == "#hub-ask-q":
            p.wait_for_selector(ROW)
            p.locator(ROW).first.locator(".h-ask-btn").click()
        p.wait_for_selector(buttons)
        p.wait_for_function("document.fonts.status==='loaded'")
        for width in (402, 320, 360, 375, 390, 430):
            p.set_viewport_size({"width": width, "height": 778})
            p.wait_for_timeout(170)
            assert p.evaluate("innerWidth") == width
            sizes = p.locator(buttons).evaluate_all("""all => all.map(b => [
                parseFloat(getComputedStyle(b).fontSize), b.getBoundingClientRect().height,
                b.scrollWidth-b.clientWidth, b.scrollHeight-b.clientHeight])""")
            assert len(sizes) == count and all(f >= 15 and h >= 59 and x <= 1 and y <= 1
                                               for f,h,x,y in sizes), (width, field, sizes)
            hint = p.locator(field).evaluate("""el => {
              const st = getComputedStyle(el);
              const c = document.createElement('canvas').getContext('2d');
              c.font = [st.fontWeight,st.fontSize,st.fontFamily].join(' ');
              return [el.placeholder, Math.ceil(c.measureText(el.placeholder).width),
                el.clientWidth - parseFloat(st.paddingLeft) - parseFloat(st.paddingRight)];
            }""")
            assert hint[0] and hint[1] <= hint[2]+1, (engine,width,field,hint)
            no_h_scroll(p)
        assert not p.errors


def test_desktop_ask_preserves_the_card_above_the_tabs(site):  # noqa: F811
    p = site("/#/board?sport=nba", "chromium", "dark", 1280)
    p.wait_for_selector(ROW)
    p.locator(ROW).first.locator(".h-player").click()
    p.wait_for_selector(ASK_TAB)
    p.wait_for_timeout(480)
    card = p.locator("#hub-detail")
    top = card.evaluate("x=>x.scrollTop")
    p.locator(ASK_TAB).first.click()
    p.wait_for_selector(ASK)
    p.wait_for_timeout(450)
    assert abs(card.evaluate("x=>x.scrollTop") - top) <= 2
    assert not p.errors
