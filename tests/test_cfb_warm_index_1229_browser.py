"""A cold list keeps one bounded, visible retry chain on the member board."""
from pathlib import Path

import pytest

from tests.test_img_cache import png
from tests.test_upgrade_browser import browser  # noqa: F401


@pytest.mark.parametrize("mode", ["quick", "cold", "early", "hidden", "away", "still_building"])
@pytest.mark.parametrize("sport", ["cfb", "nba", "nfl"])
def test_only_visible_missing_faces_follow_cold_build(browser, mode, sport):
    assets = Path(__file__).resolve().parents[1] / "web" / "v3"
    ctx = browser.new_context(viewport={"width": 320, "height": 710})
    app = "http://127.0.0.1:8123"
    url = f"{app}/img/index/{sport}.json"
    portrait = f"/img/p/{sport}/espn501.webp"
    p = ctx.new_page()
    errors, calls, files = [], [], []
    p.on("pageerror", lambda err: errors.append(str(err)))
    ready_after = {"cold": 3, "quick": 1, "early": 0}.get(mode, 100)

    def serve(route):
        req = route.request.url
        if req == app + "/":
            route.fulfill(content_type="text/html", body=f"""
              <html data-ui-v3="1" data-v3-page="member"><body><main id="u-hub"><table><tbody id="hub-rows">
              <tr data-record="{sport}|underdog|1" data-face-id="{sport}:espn:501"><td class="h-c-player">
              <span class="u-face">SN</span><button class="h-player"><b>Same Name</b></button></td></tr>
              </tbody></table><div class="rx-body">
              <span class="u-face" data-rx-portrait="{sport}" data-face-id="{sport}:espn:501">SN</span>
              </div></main></body></html>""")
        elif req == url:
            calls.append(req)
            if len(calls) <= ready_after:
                route.fulfill(json={"p": {}, "n": {}, "tn": {}, "warming": True})
            else:
                route.fulfill(json={"p": {f"{sport}:espn:501": [portrait, "", "AAA"]}, "n": {}, "tn": {}})
        elif req.startswith(app + "/img/"):
            files.append(req)
            route.fulfill(content_type="image/png", body=png(40, 40))
        else:
            route.abort()

    try:
        p.route("**/*", serve)
        p.clock.install()
        p.goto(app)
        p.evaluate("window.ScoutV3={}")
        p.add_style_tag(path=str(assets / "faces.css"))
        p.add_style_tag(content=".u-face{display:inline-block;width:36px;height:36px}")
        if mode == "early":
            p.evaluate("sport => {window.scoutEarlyImg={[sport]:Promise.resolve({n:{},p:{},tn:{},warming:true})}}", sport)
            p.add_script_tag(path=str(assets / "faces.js"))
        else:
            with p.expect_response(url) as first:
                p.add_script_tag(path=str(assets / "faces.js"))
            assert first.value.json()["warming"]
        p.wait_for_timeout(100)
        if mode == "hidden":
            p.evaluate("Object.defineProperty(document, 'hidden', {value:true, configurable:true})")
        if mode == "away":
            p.evaluate("document.querySelector('main').style.display='none'")
        if mode in ("hidden", "away"):
            p.clock.fast_forward(25000)
            assert len(calls) == 1 and not files and not errors
            return
        n = {"quick": 1, "early": 1, "cold": 3, "still_building": 4}[mode]
        for i, ms in enumerate([3000, 5800, 9500, 22800][:n]):
            with p.expect_response(url, timeout=3000):
                p.clock.fast_forward(ms)
            p.wait_for_timeout(100)
            assert len(calls) == i + 1 + (mode != "early")
        if mode == "still_building":
            assert not files
        else:
            for parent in ("#hub-rows", ".rx-body"):
                p.locator(parent + " .v3f-img.is-in").wait_for(timeout=3000)
            assert set(files) == {app + portrait}
        p.clock.fast_forward(25500)
        p.wait_for_timeout(100)
        assert len(calls) == n + (mode != "early")
        assert not errors
    finally:
        ctx.close()
