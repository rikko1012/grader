"""The signed-in page must remain usable in the shipping iPhone app.
Leave these dimensions at 1.0 values even after its successor is released.
"""
import pytest

from tests.test_app_frame_1222_browser import app, env, webkit  # noqa: F401
from tests.test_ui_v3_board_browser import ROW


# Build 11 inserts this action when a player opens. Keep the selector
# weights and minimum height of the shipping app, including a late insert.
INSTALL = """() => {
    const s=document.createElement('style');
    s.textContent='#u-hub #hub-detail>.v3p-tabs3{display:grid;grid-template-columns:minmax(0,1fr) 88px;align-items:center}'
      +'#u-hub #hub-detail>.v3p-tabs3>.v3p-tabs3__in{min-width:0}'
      +'html[data-ui-v3] #u-hub #hub-detail.v3p-l3>.v3p-tabs3>button[data-pg-ios]{position:relative;display:flex;align-items:center;justify-content:center;min-height:48px;padding:0;border:0;background:none;font:600 13px/1 var(--c-body)}';
    document.head.appendChild(s);
    const lab=document.createElement('button');
    lab.dataset.pgIos='1';
    lab.textContent='Line Lab';
    lab.onclick=e=>{if(e.isTrusted)window.labTapped=true};
    document.querySelector('#hub-detail>.v3p-tabs3').append(lab);
}"""

MEASURE = """() => {
    const q=s=>document.querySelector(s), fit=visualViewport.scale,
        lab=q('#hub-detail>.v3p-tabs3>button[data-pg-ios]'), box=lab.getBoundingClientRect(),
        fold=q('#hub-card>.v3p-foldbar').getBoundingClientRect(),
        tabs=q('#hub-detail>.v3p-tabs3').getBoundingClientRect();
    const sizes=[...document.querySelectorAll('#hub-detail>.v3p-tabs3 button, #hub-detail .v3p-c2__seg button, #hub-detail>.v3p-dock button, #hub-card>.v3p-foldbar>:is(.h-back,.h-share,.h-star)')]
        .filter(n=>n.getClientRects().length)
        .map(n=>{let r=n.getBoundingClientRect();return Math.min(r.width,r.height)*fit});
    return {sizes, x:fit*(box.left+box.width/2), y:fit*(box.top+box.height/2),
            end:fit*box.right, overlap:fit*(fold.bottom-tabs.top),
            overflow:document.documentElement.scrollWidth>innerWidth+1};
}"""


@pytest.mark.parametrize("w,h,theme", [(320, 568, "light"), (390, 844, "dark"), (440, 932, "light")])
def test_player_and_lab_touch_areas_on_store_1_0(webkit, app, monkeypatch, w, h, theme):  # noqa: F811
    # WebKit only honours the app viewport scale in mobile contexts.
    new = webkit.new_context
    monkeypatch.setattr(webkit, "new_context", lambda **kw: new(is_mobile=True, device_scale_factor=2, **kw))
    p = app(w=w, h=h, theme=theme)
    zoom = p.evaluate("visualViewport.scale")
    assert abs(zoom - .75) < .01
    x, y = p.locator(ROW + " .h-player").first.evaluate(
        "e=>{const r=e.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]}"
    )
    p.touchscreen.tap(x*zoom, y*zoom)
    p.wait_for_selector("#hub-detail.v3p-l3>.v3p-tabs3")
    p.wait_for_function("!!document.querySelector('#hub-detail>.h-card-head')?.__v3Card?.doc?.record")
    p.evaluate(INSTALL)
    p.wait_for_function("""() => {
        const detail=document.querySelector('#hub-detail');
        detail.scrollTop=detail.scrollHeight;
        const tab=detail.querySelector(':scope>.v3p-tabs3');
        return detail.classList.contains('is-folded') && tab.getBoundingClientRect().top < 200;
    }""")
    p.wait_for_selector("#hub-detail>.v3p-dock .v3p-dock-add")
    m = p.evaluate(MEASURE)
    assert len(m["sizes"]) >= 4 and min(m["sizes"]) >= 44, m
    assert abs(m["overlap"]) <= 2 and m["end"] <= w+1 and not m["overflow"], m
    # Hit the lower part of Line Lab that used to fall outside the control.
    p.touchscreen.tap(m["x"], m["y"]+20)
    p.wait_for_function("window.labTapped === true")

    def touch(selector):
        x, y = p.locator(selector).first.evaluate(
            "e=>{const r=e.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]}"
        )
        p.touchscreen.tap(x*zoom, y*zoom)

    touch("#hub-detail>.v3p-dock [data-v3p=add]")
    p.wait_for_selector("#hub-detail>.v3p-dock .v3p-dock-add.is-on")
    p.wait_for_selector("#u-toast.on .u-toast-undo")
    p.wait_for_timeout(290)
    gap, height = p.evaluate("""() => {
        const box=s=>document.querySelector(s).getBoundingClientRect();
        return [box('#hub-detail>.v3p-dock').top-box('#u-toast').bottom, box('#u-toast .u-toast-undo').height];
    }""")
    assert gap >= 0 and height*zoom >= 44
    touch("#u-toast .u-toast-undo")
    p.wait_for_function("!document.querySelector('#hub-detail>.v3p-dock .v3p-dock-add').classList.contains('is-on')")
    assert not p.errors
