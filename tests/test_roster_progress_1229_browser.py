"""A visible list can complete after its partial, local-only portrait preview."""
from pathlib import Path

import pytest

from tests.test_img_cache import png
from tests.test_upgrade_browser import browser  # noqa: F401


@pytest.mark.parametrize("sport", ["nhl", "cbb", "cfb"])
@pytest.mark.parametrize("case", ["complete", "hidden", "offscreen", "all_visible", "capped", "ordinary"])
def test_fast_retry_requires_a_visible_missing_portrait(browser, sport, case):
    assets = Path(__file__).resolve().parents[1] / "web" / "v3"
    ctx = browser.new_context(viewport={"width": 320, "height": 710}, offline=True)
    page = ctx.new_page()
    errors, calls, files = [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    app = "https://portrait.invalid"
    source = "nhl" if sport == "nhl" else "espn"
    keys = [f"{sport}:{source}:{n}" for n in (501, 502)]
    pics = [f"/img/p/{sport}/{source}{n}.webp" for n in (501, 502)]

    def respond(route):
        url = route.request.url
        if url == app + "/":
            lines = "".join(f"""
               <tr data-record="{sport}|underdog|{i}" data-face-id="{pid}">
               <td class="h-c-player"><span class="u-face">SN</span>
               <button class="h-player"><b>Same Name</b></button></td></tr>"""
               for i, pid in enumerate(keys))
            route.fulfill(content_type="text/html", body=f"""
              <html data-ui-v3="1" data-v3-page="member"><body><main id="u-hub">
              <table><tbody id="hub-rows">{lines}</tbody></table></main></body></html>""")
        elif url == f"{app}/img/index/{sport}.json":
            calls.append(url)
            complete = case == "all_visible" or (case == "complete" and len(calls) > 1)
            data = dict(p={keys[0]: [pics[0], "", "A"]}, n={"Same Name": keys[0]}, tn={})
            if complete:
                data["p"][keys[1]] = [pics[1], "", "B"]
            if case != "ordinary" and (not complete or case == "all_visible"):
                data["warming"] = True
            route.fulfill(json=data, headers={"Cache-Control": "private, no-store"})
        elif url in {app + path for path in pics}:
            files.append(url)
            route.fulfill(content_type="image/png", body=png(40, 40))
        else:
            errors.append(url)
            route.abort()

    try:
        page.route("**/*", respond)
        page.clock.install()
        page.goto(app)
        page.evaluate("window.ScoutV3={}")
        page.add_style_tag(path=str(assets / "faces.css"))
        page.add_style_tag(content=".u-face{display:inline-block;width:36px;height:36px}")
        page.add_script_tag(path=str(assets / "faces.js"))
        rows = page.locator("#hub-rows tr")
        rows.nth(0).locator(".v3f-img.is-in").wait_for(timeout=3000)
        if case == "all_visible":
            rows.nth(1).locator(".v3f-img.is-in").wait_for(timeout=3000)
        else:
            assert not rows.nth(1).locator("img").count()
            assert files == [app + pics[0]]
        assert len(calls) == 1
        if case == "hidden":
            page.evaluate("Object.defineProperty(document, 'hidden', {value:true})")
        if case == "offscreen":
            page.evaluate("document.querySelector('main').style.marginTop='900px'")
        for step, ms in enumerate((3000, 5800, 9500, 22800, 24000), 1):
            page.clock.fast_forward(ms)
            page.wait_for_timeout(100)
            if case == "complete":
                rows.nth(1).locator(".v3f-img.is-in").wait_for(timeout=3000)
                assert len(calls) == 2
                assert files == [app + path for path in pics]
            elif case == "capped":
                assert len(calls) == 1 + min(step, 4)
            elif case == "ordinary":
                assert len(calls) == 1  # no accelerated recheck of a normal partial list
                break
            else:
                assert len(calls) == 1
        assert not errors
    finally:
        ctx.close()
