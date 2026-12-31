"""Opening the lazy Market Desk first must reach the same ID-bound pictures as the board."""
from base64 import b64decode
from urllib.parse import urlsplit

import pytest

from tests.test_upgrade_browser import browser, context, env  # noqa: F401
from tests.workspace_other_fixture import forecast, market, quote


# A 48x48 solid PNG kept local to this browser-only test.
PIXELS = b64decode("iVBORw0KGgoAAAANSUhEUgAAADAAAAAwCAIAAADYYG7QAAAAQklEQVR4nO3OQQ0AIAwAsflXghRcgQuO"
                   "R5MK6Kx9vjL5QEhISKgeCAkJCdUDISEhoXogJCQkVA+EhISE6oGQkNBjF6cG6DzC/17VAAAAAElFTkSuQmCC")


@pytest.fixture(autouse=True)
def desk_flags(monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.setenv("SCOUT_IMG_WARM", "0")


@pytest.mark.parametrize("tool,width", [("markets", 390), ("dfs", 1280)])
def test_desk_first_paint_binds_exact_member_ids(browser, env, tool, width):
    # Give the two existing synthetic point profiles enough distinct stats
    # to appear in the salary-free DFS view as well as the price browser.
    board, _ = env.sports.boards["nba"]
    for i, source in enumerate(board["markets"][:2]):
        for n, stat in enumerate(("rebounds", "assists")):
            ref = 100 + 2 * i + n
            fid = f"fc-aaaaaaaa{ref:08d}"
            board["fc"][fid] = forecast(.57, .43, 6.9, line=6.5)
            board["markets"].append(market("nba", source["e"], source["pid"], source["n"], source["pos"],
                                           source["tm"], source["tid"], stat, [quote("prizepicks", f"pp:{ref}", 6.5, fid)]))
    # The NFL and name indexes intentionally point to different pictures.
    # Neither can substitute for an absent or changed NBA player ID.
    ctx = context(browser, env, {"width": width, "height": 860})
    page = ctx.new_page()
    requested, external, errors = [], [], []
    exact, absent = "nba:player:espn:301", "nba:player:espn:302"
    photo, logo = "/img/p/nba/301.webp", "/img/t/nba/nyk.webp"
    index = {"p": {exact: [photo, logo, "NYK"],
                   "nba:player:espn:999": ["/img/p/nba/wrong.webp", "", "NYK"],
                   "nfl:player:espn:301": ["/img/p/nfl/301.webp", "", "NYG"]},
             "n": {"Karl Anders": "nba:player:espn:999", "Jay Brown": "nba:player:espn:999"}, "tn": {}}
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def local(route):
        path = urlsplit(route.request.url).path
        if not route.request.url.startswith(env.url + "/"):
            if route.request.resource_type == "image":
                external.append(route.request.url)
            return route.abort()
        if path.startswith("/img/"):
            requested.append(path)
            if path == "/img/index/nba.json":
                return route.fulfill(json=index)
            if path.startswith("/img/index/"):
                return route.fulfill(json={"p": {}, "n": {}, "tn": {}})
            return route.fulfill(content_type="image/png", body=PIXELS)
        if path == "/api/upgrade/desk-prices":
            return route.fulfill(json={"v": 1, "sport": "nba", "groups": []})
        return route.continue_()

    page.route("**/*", local)
    try:
        page.goto(env.url + "/#/tools?v3=" + tool + "&lg=nba", wait_until="domcontentloaded")
        selector = '#v3-tool-section .pgd-face[data-rx-portrait="nba"]'
        box = page.locator(selector + f'[data-face-id="{exact}"]').first
        shot = box.locator("img.v3f-img.is-in")
        try:
            shot.wait_for(state="attached", timeout=8000)
        except Exception as exc:
            state = page.evaluate("""() => [document.querySelector('.pgd')?.innerText.slice(0,460),
                 [...document.querySelectorAll('.pgd-face')].slice(0,4).map(x=>[x.dataset.faceId,x.dataset.v3f])]""")
            raise AssertionError((state, requested, errors)) from exc
        assert shot.get_attribute("src") == photo
        assert shot.is_visible() and shot.evaluate("im => im.complete && im.naturalWidth > 0")
        assert box.locator("img.v3f-badge").get_attribute("src") == logo
        assert box.get_attribute("data-v3f-pid") == exact
        other = page.locator(selector + f'[data-face-id="{absent}"]').first
        assert other.count() == 1 and other.locator("img").count() == 0
        assert requested.count("/img/index/nba.json") == 1
        assert photo in requested and "/img/p/nba/wrong.webp" not in requested
        assert "/img/p/nfl/301.webp" not in requested
        assert not external and not errors
    finally:
        ctx.close()
