"""Meet phone text and tap sizes without covering the selected replay readout."""
import pytest
import research_focus
from tests.test_player_phone_fit_1231_browser import (  # noqa: F401
    APP, FIXTURE, INSTALL, ROW, app, env, fake_source, switches, webkit,
)


@pytest.mark.parametrize("width,height,theme", [(320, 568, "dark"), (375, 812, "light"), (390, 844, "dark")])
def test_member_scale(webkit, app, monkeypatch, width, height, theme):
    monkeypatch.setenv("SCOUT_CARDS_READY", "0")
    monkeypatch.setenv("SCOUT_APP_SCALE", "0.75")
    monkeypatch.setattr(research_focus, "enabled", lambda: True)
    new = webkit.new_context
    monkeypatch.setattr(webkit, "new_context", lambda **kw: new(is_mobile=True, device_scale_factor=2, **kw))
    key = "const r = h.doc.record, line = +r.offer.line;"
    tape = """
        const time = m => new Date((h.now?.()||Date.now()) - m*60000).toISOString();
        h.doc.history ||= {};
        h.doc.history.line_history = {apps:[{platform:r.offer.platform,label:r.offer.platform_label,
            points:[{at:time(180),line,kind:'seen'}]}]};
        h.doc.history.line_timeline = {version:'lt-1',chance:[
            {at:time(150),line,side:'over',p:.625,grade:'B'},
            {at:time(90),line,side:'under',p:.516,grade:'C'}]};
        h.features = {...h.features,archive_1220:null};
    """
    script = "window.qaCase='ok';" + FIXTURE.replace(key, key + tape)
    script = script.replace("matchup:{},tonight:", """matchup:{form:[{team:"Team Alpha", games:[
        {date:"2026-09-30", opponent:"Team Bravo", result:"W", score:2, against:1, best_of:3}
    ]}]},tonight:""")
    p = app(ua=APP, w=width, h=height, theme=theme,
            setup=lambda page: page.add_init_script(script), path="/#/board?sport=cs2")
    p.locator(ROW + " .h-player").first.evaluate("e=>e.click()")
    box = p.locator("#hub-detail")
    box.locator(".v3s-tools .v3s-step").first.wait_for()
    p.evaluate(INSTALL)
    assert abs(p.evaluate("visualViewport.scale") - .75) < .01
    p.evaluate("document.fonts.ready.then(()=>true)")

    def check(selector):
        result = box.locator(selector).evaluate_all("""els=>{
            const scale = visualViewport.scale;
            const visible = els.filter(e=>e.clientWidth && e.clientHeight);
            return [visible.length, visible.filter(e=>{
                const r=e.getBoundingClientRect();
                return parseFloat(getComputedStyle(e).fontSize)*scale<11 ||
                    (e.matches("button,select,summary") && Math.min(r.height,r.width)*scale<44) ||
                    (!e.matches("select") && e.scrollWidth>e.clientWidth+2);
            }).map(e=>[e.className,e.textContent.slice(0,32)])];
        }""")
        assert result[0] > 0 and not result[1], (selector, result)
        assert box.evaluate("e=>e.scrollWidth<=e.clientWidth+1")

    picker = box.locator(".v3p-picker3 select")
    picker.select_option("results")
    box.locator("[data-split-chart] .v3p-c2__line em").first.wait_for()
    check(".v3p-top2 .v3s-step label,.v3p-top2 .v3s-row>button,.v3p-top2 .v3p-c2__seg button")
    check("[data-split-chart] .v3p-c2__line em,[data-split-chart] .v3p-c2__proj b")
    assert box.locator(".v3s-step input").first.evaluate(
        "e=>Math.min(e.offsetHeight,e.offsetWidth)*visualViewport.scale>=44")
    picker.select_option("role")
    box.locator(".v3s-facts small").first.wait_for()
    check(".v3s-facts small,.v3s-ranks small,.v3s-meter span")
    r = box.locator(".h-card-head").evaluate("el=>el.__v3Card.doc.record")
    q = dict(sport=r["sport"], book=r["offer"]["platform"], id=str(r["offer"]["offer_id"]),
             revision=r["offer"]["revision"])
    anchor = research_focus._tag(r, q)
    data = dict(anchor=anchor, tab="similar", data=fake_source(anchor, "similar"))
    p.route("**/research-focus?*", lambda req: req.fulfill(json=data))
    picker.select_option("matchup")
    box.locator(".rf-panel [data-rf=more]").wait_for()
    assert box.locator(".rf-panel.rf-show-peers .rfo-heading").count() == 1
    check(".rf-panel .rfo-heading p,.rf-panel .rf-metrics small,.rf-opponent-log small")
    check(".rf-panel button,.rf-panel select")
    form = box.locator(".v3p-extra[data-panel=matchup] .rx-panel .rx-fold").filter(has_text="Team Alpha")
    form.locator("summary").click()
    check(".v3p-extra[data-panel=matchup] .rx-panel .rx-fold[open] thead th")
    picker.select_option("history")
    box.locator(".rt-prices.is-flat").wait_for()
    check(".rt-panel button,.rt-panel .rt-time span,.rt-panel .rt-read small,.rt-panel .rt-selected-value")
    box.locator('.rt-panel [data-rt="list"]').click()
    check(".rt-panel .rt-log time small")
    picker.select_option("evidence")
    check(".v3p-evfull3 header p,.v3p-evfull3 .v3p-ev3__g h5,.h-lh-table summary")
    picker.select_option("maps")
    check(".v3p-m3 header p,.v3p-m3 .v3p-t3__st,.v3p-m3 summary")
    assert not p.errors
