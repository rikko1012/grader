"""A stalled photo index can't freeze a single sport for the rest of the session."""
from pathlib import Path

from tests.test_img_cache import png
from tests.test_upgrade_browser import browser  # noqa: F401


def test_visible_cfb_board_and_research_recover_from_an_empty_restart_index(browser):
    assets = Path(__file__).resolve().parents[1] / "web" / "v3"
    ctx = browser.new_context(viewport={"width": 320, "height": 710})
    page, app = ctx.new_page(), "http://127.0.0.1:8123"
    calls, files, errors = [], [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def serve(route):
        url = route.request.url
        if url == app + "/":
            route.fulfill(content_type="text/html", body="""
              <html data-ui-v3="1" data-v3-page="member"><body><main id="u-hub"><table><tbody id="hub-rows">
              <tr data-record="cfb|underdog|1" data-face-id="cfb:espn:501"><td class="h-c-player">
              <span class="u-face">SN</span><button class="h-player"><b>Same Name</b></button>
              </td></tr></tbody></table><div class="rx-body">
              <span class="u-face" data-rx-portrait="cfb" data-face-id="cfb:espn:501">SN</span>
              <span class="u-face" data-rx-portrait="cfb" data-face-id="cfb:espn:502" data-name="Same Name">SN</span>
              </div></main></body></html>""")
        elif url == app + "/img/index/cfb.json":
            calls.append(url)
            index = {} if len(calls) == 1 else {"cfb:espn:501": ["/img/p/cfb/espn501.webp", "", "AAA"]}
            route.fulfill(json={"p": index, "n": {"Same Name": "cfb:espn:501"} if index else {}, "tn": {}})
        elif url.startswith(app + "/img/"):
            files.append(url)
            route.fulfill(content_type="image/png", body=png(40, 40))
        else:
            route.abort()

    try:
        page.route("**/*", serve)
        page.clock.install()
        page.goto(app)
        page.evaluate("window.ScoutV3={}")
        page.add_style_tag(path=str(assets / "faces.css"))
        page.add_style_tag(content=".u-face{display:inline-block;width:36px;height:36px}")
        with page.expect_response(app + "/img/index/cfb.json") as first:
            page.add_script_tag(path=str(assets / "faces.js"))
        assert first.value.json()["p"] == {}
        page.clock.fast_forward(14000)
        assert len(calls) == 1 and not files and not page.locator(".v3f-img").count()
        page.clock.fast_forward(9500)
        for parent in ("#hub-rows", ".rx-body"):
            page.locator(parent + ' [data-face-id="cfb:espn:501"] .v3f-img.is-in').wait_for(timeout=3000)
        assert len(calls) == 2 and set(files) == {app + "/img/p/cfb/espn501.webp"}
        assert not page.locator('[data-face-id="cfb:espn:502"] img').count()
        assert not errors
    finally:
        ctx.close()


def test_stalled_face_reads_retry_per_visible_sport(browser):
    assets = Path(__file__).resolve().parents[1] / "web" / "v3"
    ctx = browser.new_context(viewport={"width": 320, "height": 710})
    app = "http://127.0.0.1:8123"
    page = ctx.new_page()
    errors, calls = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def serve(route):
        url = route.request.url
        if url == app + "/":
            rows = "".join(
                f'<tr data-record="{s}|underdog|1" data-face-id="{s}17"><td class="h-c-player">'
                '<span class="u-face">SN</span><button class="h-player"><b>Same Name</b></button></td></tr>'
                for s in ("cfb", "dota", "nba"))
            route.fulfill(content_type="text/html", body=(
                '<html data-ui-v3="1" data-v3-page="member"><body><main id="u-hub"><table><tbody id="hub-rows">'
                + rows + '</tbody></table></main></body></html>'))
        elif url.startswith(app + "/img/index/"):
            sport = url.split("/")[-1].split(".")[0]
            calls.append(sport)
            route.fulfill(json={"p": {sport + "17": [f"/img/p/{sport}/17.webp", "", ""]}, "n": {}, "tn": {}})
        elif url.startswith(app + "/img/p/"):
            route.fulfill(content_type="image/png", body=png(40, 40))
        else:
            route.abort()

    try:
        page.route("**/*", serve)
        page.clock.install()
        page.goto(app)
        page.evaluate("""() => {
          window.ScoutV3={};
          window.scoutEarlyImg={dota:new Promise(resolve=>window.late=()=>resolve({
            p:{dota17:['/img/p/dota/outdated.webp','','']},n:{},tn:{}}))};
          const real=window.fetch.bind(window);
          window.started=0;window.aborted=0;
          window.fetch=(url,options)=>{
            if(url==='/img/index/cfb.json'&&++window.started===1){
              return new Promise((resolve,reject)=>options.signal?.addEventListener('abort',()=>{
                window.aborted++;
                reject(new Error('timed out'));
              }));
            }
            return real(url,options);
          };
        }""")
        page.add_style_tag(path=str(assets / "faces.css"))
        page.add_style_tag(content=".u-face{display:inline-block;width:36px;height:36px}")
        page.add_script_tag(path=str(assets / "faces.js"))
        page.locator('[data-face-id=nba17] .v3f-img.is-in').wait_for(timeout=3000)
        assert calls == ["nba"]
        assert page.locator(".v3f-img").count() == 1
        page.clock.fast_forward(13000)
        assert page.evaluate("window.aborted") == 1
        page.clock.fast_forward(10500)
        for s in ("cfb", "dota", "nba"):
            portrait = page.locator(f"[data-face-id={s}17] .v3f-img.is-in")
            portrait.wait_for(timeout=3000)
            assert portrait.get_attribute("src") == f"/img/p/{s}/17.webp"
        page.evaluate("window.late()")
        page.clock.fast_forward(23500)
        assert page.locator("[data-face-id=dota17] img").get_attribute("src") == "/img/p/dota/17.webp"
        assert sorted(calls) == ["cfb", "dota", "nba"]
        assert page.evaluate("window.started") == 2
        assert not errors
    finally:
        ctx.close()
