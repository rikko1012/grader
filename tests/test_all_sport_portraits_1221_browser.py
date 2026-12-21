"""The member portrait renderer on a phone, using isolated same-origin test pictures."""
import json
from pathlib import Path

from tests.test_upgrade_browser import browser  # noqa: F401
from tests.test_img_cache import png
from tests.test_more_portraits_1221 import SPORTS


def test_exact_identity_on_phone_and_repaint(browser):
    app = "http://127.0.0.1:8123"
    assets = Path(__file__).resolve().parents[1] / "web" / "v3"
    context = browser.new_context(viewport={"width": 375, "height": 820})
    page = context.new_page()
    errors, requests = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def serve(route):
        url = route.request.url
        requests.append(url)
        if url == app + "/":
            rows = "".join(f'<tr data-record="{s}|p|1" data-face-id="{s}17"><td class="h-c-player">'
                           '<button class="h-player"><b>Same name</b></button></td></tr>' for s in SPORTS)
            route.fulfill(content_type="text/html", body=(
                '<html data-ui-v3="1" data-v3-page="member"><body><main id="u-hub"><table><tbody id="hub-rows">'
                + rows + '</tbody></table><section id="hub-detail" data-id="dota|p|1"><header class="h-card-head">'
                '<span class="v3p-avatar">S</span><b id="hub-card-title">Same name</b></header></section></main></body></html>'))
        elif url.startswith(app + "/img/index/"):
            sport = url.split("/")[-1].split(".")[0]
            route.fulfill(content_type="application/json", body=json.dumps({
                "p": {sport + "17": [f"/img/p/{sport}/17.webp", "", ""]}, "n": {"Same name": sport + "17"}, "tn": {}}))
        elif url.startswith(app + "/img/p/"):
            route.fulfill(content_type="image/png", body=png(40, 40))
        else:
            route.abort()

    try:
        page.route("**/*", serve)
        page.goto(app)
        page.evaluate("""() => {
          window.ScoutV3 = {};
          document.querySelector('.h-card-head').__v3Card = {pid:"dota17"};
        }""")
        page.add_style_tag(path=str(assets / "faces.css"))
        page.add_script_tag(path=str(assets / "faces.js"))
        page.wait_for_function("n=>document.querySelectorAll('#hub-rows .v3f-img.is-in').length===n", arg=len(SPORTS))
        assert page.locator("#hub-detail img.is-in").get_attribute("src") == "/img/p/dota/17.webp"
        for sport in SPORTS:
            row = page.locator(f'tr[data-face-id="{sport}17"]')
            assert row.locator(".v3f-img").get_attribute("src") == f"/img/p/{sport}/17.webp"
        page.evaluate("""() => {
          const row = document.querySelector('tr[data-face-id="nhl17"]');
          row.dataset.faceId = "nhl18";
          row.querySelector("b").textContent = "Same name";
        }""")
        page.wait_for_function("""!document.querySelector('tr[data-face-id="nhl18"] img')""")
        assert all(url.startswith(app + "/") for url in requests)
        assert not errors
    finally:
        context.close()
