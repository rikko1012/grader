"""Read and operate the CS2 head-to-head card at the phone's actual scale."""
import os

import pytest

from tests.test_app_frame_1222_browser import APP, SAFARI, app, env, webkit  # noqa: F401
from tests.test_cs2_matchups_browser import comparison
from tests.test_ui_v3_player_browser import setup


def check_layout(box):
    # Measure the displayed sizes, including the two different SVG viewBoxes.
    issues = box.evaluate("""root => {
        const scale=visualViewport.scale, problems=[];
        const id=e=>e.getAttribute('class') || e.localName;
        for (const el of root.querySelectorAll('*')) {
            if (el.matches('.d-sr,option') || getComputedStyle(el).visibility==='hidden') continue;
            const rect=el.getBoundingClientRect();
            if (!rect.width || !rect.height) continue;
            if (el.matches('summary,button,select,input[type=range]') && Math.min(rect.width,rect.height)*scale<44)
                problems.push([id(el),'touch',rect.width*scale,rect.height*scale]);
            if (!el.closest('svg') && el.clientWidth && el.scrollWidth>el.clientWidth+1)
                problems.push([id(el),'overflow',el.clientWidth,el.scrollWidth]);
            if (![...el.childNodes].some(t=>t.nodeType===3 && t.textContent.trim())) continue;
            // WebKit includes the page zoom in getScreenCTM. Use the rendered
            // box and viewBox so the phone scale is counted exactly once.
            const svg=el.ownerSVGElement;
            const k=svg ? svg.getBoundingClientRect().width/svg.viewBox.baseVal.width : 1;
            const font=parseFloat(getComputedStyle(el).fontSize)*k*scale;
            if (font<11) problems.push([id(el),el.textContent.slice(0,24),font]);
            if (el instanceof SVGTextElement) {
                const card=el.closest('section').getBoundingClientRect();
                if (rect.left<card.left || rect.right>card.right)
                    problems.push(['chart edge',el.textContent,rect.left,rect.right]);
            }
        }
        const bounds=q=>root.querySelector(q).getBoundingClientRect();
        const tag=bounds('.d-tag'), score=bounds('.d-score > span');
        if (tag.bottom>score.top-2) problems.push(['tag',tag.bottom,score.top]);
        for (const face of root.querySelectorAll('.d-portrait')) {
            const r=face.getBoundingClientRect();
            if (tag.right>r.left && tag.left<r.right && tag.bottom>r.top)
                problems.push(['portrait',tag.left,tag.right,r.left,r.right]);
        }
        if (bounds('.d-roster + .d-note').top-bounds('.d-roster').bottom<9) problems.push(['note gap']);
        return problems;
    }""")
    assert not issues, issues[:12]


@pytest.mark.parametrize("native,width,theme", [
    (True, 320, "light"), (True, 320, "dark"), (True, 402, "light"), (True, 390, "dark"),
    (False, 320, "light"), (False, 1280, "dark"),
])
def test_duo_readability(webkit, app, env, monkeypatch, tmp_path, native, width, theme):
    setup(env, monkeypatch, theme)
    monkeypatch.setenv("SCOUT_APP_SCALE", "0.75")
    if width < 768:
        create = webkit.new_context
        monkeypatch.setattr(webkit, "new_context", lambda **kw: create(is_mobile=True, device_scale_factor=2, **kw))
    data = comparison()
    data["players"][1]["name"] = "wanderfox"
    data["players"][3].update(name="cptkurtka023", role="")

    def routes(p):
        p.route("**/*", lambda route: route.continue_() if route.request.url.startswith(env.url + "/") else route.abort())
        p.route("**/api/upgrade/player-compare?*", lambda route: route.fulfill(json=data))

    p = app(ua=APP if native else SAFARI, w=width, h=568 if width == 320 else 844,
            path="/#/board?sport=cs2", theme=theme, setup=routes)
    assert abs(p.evaluate("visualViewport.scale") - (.75 if native else 1)) < .01
    p.locator("#hub-rows tr[data-record]").filter(has_text="vargo").first.locator(".h-player").evaluate("e=>e.click()")
    p.locator("#hub-detail .v3p-picker3 select").select_option("duo")
    box = p.locator("#hub-detail > .v3p-duo")
    box.locator(".d-score").wait_for()
    p.evaluate("document.fonts.ready.then(()=>true)")
    opponent = box.locator('.d-roster button[data-value="103"]')
    assert opponent.locator("b").evaluate("n=>n.offsetHeight<1.5*parseFloat(getComputedStyle(n).lineHeight)")
    if os.getenv("DUO_FIT_PREVIEW"):
        print("Preview", tmp_path)
        p.screenshot(path=str(tmp_path/"chooser.png"))
    check_layout(box)
    opponent.press("Enter")
    box.locator(".d-link").wait_for()
    box.locator('[data-duo=view][data-value=style]').press("Enter")
    box.locator(".d-radar text").first.wait_for()
    box.locator("summary").evaluate_all("items=>items.forEach(el=>el.parentElement.open=true)")
    if os.getenv("DUO_FIT_PREVIEW"):
        for image, selector in [("controls", ".d-controls"), ("radar", ".d-radar"), ("trend", ".d-chart")]:
            box.locator(selector).evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
            p.screenshot(path=str(tmp_path/f"{image}.png"))
    check_layout(box)
    assert box.locator(".d-select").first.evaluate("""el=>{
        function luminance(color) {
            const [r,g,b]=color.match(/[0-9.]+/g).slice(0,3).map(x=>x/255)
                .map(x=>x<=.04045?x/12.92:Math.pow((x+.055)/1.055,2.4));
            return .2126*r+.7152*g+.0722*b;
        }
        const arrow=luminance(getComputedStyle(el,'::after').borderBottomColor);
        const bg=luminance(getComputedStyle(el.querySelector('select')).backgroundColor);
        return (Math.max(arrow,bg)+.05)/(Math.min(arrow,bg)+.05)>=3;
    }""")
    assert not p.errors, p.errors
