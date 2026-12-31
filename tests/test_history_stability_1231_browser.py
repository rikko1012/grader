"""A short or loading history should not scroll the phone back to the prop."""
import pytest
from tests.test_player_phone_fit_1231_browser import (  # noqa: F401
    APP, SAFARI, INSTALL, FIXTURE, ROW, app, env, switches, webkit,
)


@pytest.mark.parametrize("native,width,height", [(True, 390, 844), (True, 320, 568), (False, 375, 812)])
def test_switch_to_line_history_keeps_tabs_in_place(webkit, app, monkeypatch, native, width, height):
    monkeypatch.setenv("SCOUT_CARDS_READY", "0")
    if native:
        create = webkit.new_context
        monkeypatch.setattr(webkit, "new_context", lambda **kw: create(is_mobile=True, device_scale_factor=2, **kw))
    p = app(ua=APP if native else SAFARI, w=width, h=height, theme="dark" if native else "light",
            setup=lambda page: page.add_init_script("window.qaCase='ok';" + FIXTURE), path="/#/board?sport=cs2")
    # History panels first mount empty. Keep them empty until we have measured
    # the trusted tap, then let the delayed content take up its full height.
    p.evaluate("""() => {
        const V = window.ScoutV3, original = V.playerExtras;
        V.playerExtras = ctx => ({...original(ctx), history:'<section class="rt-panel" id="test-tape"></section>'});
    }""")
    p.locator(ROW + " .h-player").first.evaluate("b=>b.click()")
    box = p.locator('#hub-detail')
    box.locator('.v3s-tools .v3s-step').first.wait_for()
    if native:
        p.evaluate(INSTALL)
    rail = box.locator('.v3p-tabs3')
    rail.locator('select').select_option('maps')
    box.locator('.v3p-maps').wait_for()
    # The fixture has fewer maps than a full match history.
    p.add_style_tag(content='#hub-detail[data-v3tab="maps"] > .v3p-maps {min-height:1400px}')
    target = rail.locator('[data-v3p-tab="history"]')
    target.evaluate("""b => {
        const strip=b.parentNode, tabs=strip.parentNode, wrap=b.closest('#hub-detail');
        wrap.scrollTop+=tabs.getBoundingClientRect().top-wrap.getBoundingClientRect().top-60;
        strip.scrollLeft+=b.getBoundingClientRect().left-strip.getBoundingClientRect().left-(strip.clientWidth-b.clientWidth)/2;
    }""")
    p.evaluate('() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done())))')
    y = rail.bounding_box()['y']
    assert y < height / 2
    x, cy = target.evaluate("""b => {
        const r=b.getBoundingClientRect(), z=visualViewport.scale;
        return [(r.left+r.width/2)*z, (r.top+r.height/2)*z];
    }""")
    p.touchscreen.tap(x, cy)
    tape = box.locator('.v3p-extra[data-panel=history] #test-tape')
    tape.wait_for(state='attached', timeout=4000)
    assert abs(rail.bounding_box()['y'] - y) < 4
    tape.evaluate("el=>el.style.height='1300px'")
    assert abs(rail.bounding_box()['y'] - y) < 4
    assert box.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    # Test the native picker too. A single offer or a short Ask panel should
    # keep the same header, even on narrow screens.
    for view in ("ask", "lines"):
        rail.locator('select').select_option(view)
        p.wait_for_function("t => document.querySelector('#hub-detail').dataset.v3tab === t", arg=view)
        assert abs(rail.bounding_box()['y'] - y) < 4, view
