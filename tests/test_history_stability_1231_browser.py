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
    # The picker re-centers Maps on its next frame. Wait for the sticky rail
    # before moving it horizontally, then hit-test the actual visible button.
    p.evaluate("() => document.fonts.ready.then(() => true)")
    p.wait_for_function("""() => {
        const wrap=document.querySelector('#hub-detail');
        wrap.scrollTop=wrap.scrollHeight;
        return wrap.classList.contains('is-folded') && wrap.dataset.v3tab==='maps';
    }""")
    x, cy, y = p.wait_for_function("""() => {
        const b=document.querySelector('#hub-detail .v3p-tabs3 [data-v3p-tab=history]');
        const strip=b.parentNode, rail=strip.parentNode, bounds=strip.getBoundingClientRect();
        const r=b.getBoundingClientRect(), x=r.left+r.width/2, y=r.top+r.height/2;
        if (x < bounds.left+16 || x > bounds.right-16 || !b.contains(document.elementFromPoint(x,y))) {
            strip.scrollLeft+=x-(bounds.left+bounds.right)/2;
            window.testTabPoint=null;
            return false;
        }
        const point=[x,y,visualViewport.scale,rail.getBoundingClientRect().top];
        const prev=window.testTabPoint;
        window.testTabPoint=point;
        if (!prev || point.some((v,i)=>Math.abs(prev[i]-v)>.2)) return false;
        return [x*point[2],y*point[2],point[3]];
    }""").json_value()
    assert y < height / 2
    p.touchscreen.tap(x, cy)
    tape = box.locator('.v3p-extra[data-panel=history] #test-tape')
    tape.wait_for(state='attached', timeout=8000)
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
        if native:
            assert box.evaluate("el=>el.scrollWidth<=el.clientWidth+1"), view
            if view == "ask":
                guide = box.locator('.h-guide > summary').first
                guide.wait_for(state="attached", timeout=5000)
                assert guide.evaluate("el=>el.getBoundingClientRect().height*visualViewport.scale >= 44")
            else:
                table = box.locator('.h-line-shop:not(.h-compare-sources) table').first
                table.wait_for(state="attached", timeout=5000)
                assert table.evaluate("""el => {
                    const count=el.tBodies[0].rows.length;
                    return count > 0 && el.dataset.books === (count > 2 ? 'many' : String(count)) &&
                        (count > 2 || getComputedStyle(el).display === 'grid') &&
                        el.parentElement.scrollWidth <= el.parentElement.clientWidth + 1;
                }""")
