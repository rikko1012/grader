"""Verify the research controls in Safari and with the shipping iPhone Line Lab button."""
import pytest
import research_focus

from tests.test_app_frame_1222_browser import APP, SAFARI, app, env, webkit  # noqa: F401
from tests.test_iphone_lab_touch_1227 import INSTALL
from tests.test_player_splits_browser import FIXTURE, switches  # noqa: F401
from tests.test_research_focus_browser import fake_source
from tests.test_ui_v3_board_browser import ROW


@pytest.mark.parametrize("native,width", [(True, 320), (True, 375), (True, 390), (False, 320)])
def test_research_fits_beside_line_lab(webkit, app, monkeypatch, native, width):
    monkeypatch.setenv("SCOUT_CARDS_READY", "0")
    monkeypatch.setattr(research_focus, "enabled", lambda: True)
    if native:
        new_context = webkit.new_context
        monkeypatch.setattr(webkit, "new_context", lambda **kw: new_context(is_mobile=True, device_scale_factor=2, **kw))
    p = app(ua=APP if native else SAFARI, w=width, h=740, theme="dark" if native else "light",
            setup=lambda page: page.add_init_script("window.qaCase='ok';" + FIXTURE), path="/#/board?sport=cs2")
    p.locator(ROW + " .h-player").first.evaluate("b=>b.click()")
    box = p.locator("#hub-detail")
    box.locator(".v3s-tools .v3s-step").first.wait_for()
    if native:
        p.evaluate(INSTALL)
    p.wait_for_function("""() => {
        const tabs=document.querySelector('#hub-detail .v3p-tabs3__in'), b=tabs.getBoundingClientRect();
        return [...tabs.children].slice(0,3).every(x=>x.getBoundingClientRect().right<=b.right+1)
    }""")
    controls = box.locator(".v3s-tools .v3s-row:has(.v3s-step)").first
    dims = controls.evaluate("""e => [...e.children].map(n=>{
      const b=n.getBoundingClientRect(), scale=visualViewport.scale;
      return {y:Math.round(b.y), h:b.height*scale, w:b.width*scale};
    })""")
    assert len(dims) == 3 and all(min(x["h"], x["w"]) >= 44 for x in dims), dims
    if native:
        assert len({x["y"] for x in dims}) == 1, dims
    box.locator(".v3p-picker3 select").select_option("role")
    facts = box.locator('[data-panel="role"] .v3s-facts').first
    facts.wait_for()
    assert facts.evaluate("""e=>[...e.children].every(c=>c.scrollWidth<=c.clientWidth+1)&&
      getComputedStyle(e).gridTemplateColumns.split(' ').length===2""")
    if native:
        def fits(selector):
            return box.locator(selector).evaluate_all("""items=>items.length>0&&items.every(el=>{
              const r=el.getBoundingClientRect();
              return Math.min(r.width,r.height)*visualViewport.scale>=44&&el.scrollWidth<=el.clientWidth+1;
            })""")

        assert fits(".v3p-tabs3 button,.v3p-tabs3 select")
        assert fits(".v3p-rolejump3")
        r = box.locator(".h-card-head").evaluate("el=>el.__v3Card.doc.record")
        q = dict(sport=r["sport"], book=r["offer"]["platform"], id=str(r["offer"]["offer_id"]), revision=r["offer"]["revision"])
        anchor = research_focus._tag(r, q)
        reply = dict(anchor=anchor, tab="similar", data=fake_source(anchor, "similar"))
        p.route("**/research-focus?*", lambda req: req.fulfill(json=reply))
        box.locator(".v3p-picker3 select").select_option("matchup")
        box.locator(".rf-panel [data-rf=more]").wait_for()
        assert fits(".rf-panel button,.rf-panel select")
    assert box.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    assert not p.errors
