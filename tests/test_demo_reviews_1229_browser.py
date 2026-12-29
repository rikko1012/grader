"""Android demo review tools use page memory only. Loopback Handler, private fixture, zero remote requests."""
from urllib.parse import urlsplit

import pytest

import reviews
from tests.test_demo_member_http_1229 import (  # noqa: F401
    ORIGIN, UA, auth, cookie, credentials, login, request, service, site, whop,
)

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            app = pw.chromium.launch()
        except sync_api.Error as error:
            pytest.skip(f"Chromium missing: {error}")
        yield app
        app.close()


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_demo_private_view_edit_delete_and_regular_member(service, browser, width, monkeypatch):
    for switch in ("REVIEWS_PAGE", "REVIEWS_WRITE", "REVIEWS_PHOTOS"):
        monkeypatch.setenv(switch, "1")
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    normal = {auth.COOKIE: cookie()}
    live = {"stars": 3, "title": "Member review", "body": "The form timeline is useful."}
    assert request(service, "/api/reviews", normal, body=live).code == 201
    before = request(service, "/api/reviews").json
    jar = login(service)
    ctx = browser.new_context(viewport={"width": width, "height": 850}, user_agent=UA, service_workers="block")
    page = ctx.new_page()
    page.set_default_timeout(4500)
    incidents = []
    page.on("pageerror", lambda err: incidents.append(str(err)))

    def intercept(route):
        req = route.request
        url = urlsplit(req.url)
        if not req.url.startswith(ORIGIN + "/") or req.method != "GET":
            incidents.append((req.method, url.path))
            return route.abort()
        if url.path == "/favicon.ico":
            return route.fulfill(status=204)
        result = request(service, url.path + ("?" + url.query if url.query else ""), jar)
        return route.fulfill(status=result.code, content_type=result.headers["Content-Type"], body=result.raw)

    ctx.route("**/*", intercept)
    try:
        page.goto(ORIGIN + "/reviews#write")
        page.wait_for_selector("#rv-preview-submit")
        assert "Private preview" in page.inner_text("#write")
        bounds = page.eval_on_selector_all(".rate label", "xs => xs.map(x => [x.offsetTop,x.offsetWidth,x.offsetHeight])")
        assert len(bounds) == 5 and len({top for top, _, _ in bounds}) == 1
        assert all(w >= 44 and h >= 44 for _, w, h in bounds)
        assert page.locator("#rv-file, #rv-post, #rv-retry-tools, #rv-plans").count() == 0
        assert page.locator("#list .review").count() == 1 and page.inner_text("#avg") == "3.0"
        assert not page.locator("#list [aria-haspopup=dialog]:visible").count()
        page.click("#rv-preview-submit")
        assert "stars" in page.inner_text("#form-msg")
        page.check("input[name=stars][value='5']")
        page.fill("#rv-body", "Short")
        page.click("#rv-preview-submit")
        assert "at least" in page.inner_text("#form-msg")
        draft = "Private text <b>only</b> " + "z" * 120
        page.fill("#rv-title", "First draft")
        page.fill("#rv-body", draft)
        page.click("#rv-preview-submit")
        assert page.inner_text("#rv-preview .body") == draft
        assert page.locator("#rv-preview .body b").count() == 0
        assert page.locator("#rv-preview .stars").get_attribute("aria-label") == "5 out of 5 stars"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#rv-edit")
        assert page.input_value("#rv-body") == draft
        page.fill("#rv-title", "Edited draft")
        page.check("input[name=stars][value='1']")
        page.click("#rv-preview-submit")
        assert page.inner_text("#rv-preview h3") == "Edited draft"
        assert page.locator("#rv-preview .stars").get_attribute("aria-label") == "1 out of 5 stars"
        page.click("#rv-edit")
        page.fill("#rv-title", "Do not save")
        page.get_by_text("Cancel", exact=True).first.click()
        assert page.inner_text("#rv-preview h3") == "Edited draft"
        assert page.inner_text("#avg") == "3.0" and page.locator("#list .review").count() == 1
        page.click("#rv-delete")
        assert not page.locator("#rv-preview").count() and page.input_value("#rv-body") == ""
        assert "deleted" in page.inner_text("#form-msg")
        page.check("input[name=stars][value='4']")
        page.fill("#rv-body", draft)
        page.click("#rv-preview-submit")
        assert "Private text" not in page.evaluate("JSON.stringify([localStorage,sessionStorage])")
        page.reload()
        assert page.input_value("#rv-body") == "" and page.locator("#rv-preview").count() == 0
        jar = normal
        page.reload()
        page.wait_for_selector("#rv-post")
        assert page.input_value("#rv-body") == live["body"] and page.locator("#rv-file").count() == 1
        assert not page.locator("#rv-preview-submit").count()
        assert not incidents
        assert request(service, "/api/reviews").json == before
    finally:
        ctx.close()
