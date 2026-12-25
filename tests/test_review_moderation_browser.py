"""Review moderation in real browsers against the local server and temporary accounts.
Install Playwright Chromium or WebKit. REVIEW_TEST_CHROMIUM_CHANNEL can select a local Chrome build.
"""
import os

import pytest

import reviews
import whop_auth
from tests.test_reviews import TOKEN, post_review, req, srv, upload  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(autouse=True)
def no_pixel(monkeypatch):
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")


@pytest.fixture(scope="module", params=["chromium", "webkit"])
def browser(request):
    with sync_api.sync_playwright() as pw:
        options = {}
        if request.param == "chromium" and os.environ.get("REVIEW_TEST_CHROMIUM_CHANNEL"):
            options["channel"] = os.environ["REVIEW_TEST_CHROMIUM_CHANNEL"]
        try:
            app = getattr(pw, request.param).launch(**options)
        except sync_api.Error as exc:
            pytest.skip(f"{request.param} unavailable: {exc}")
        yield app
        app.close()


def page_for(browser, srv, user=None, width=320, admin=False):
    base = srv["base"]
    ctx = browser.new_context(viewport={"width": width, "height": 724}, has_touch=True,
                              is_mobile=width < 650, service_workers="block")
    ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
    if user:
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": "good-" + user, "url": base}])
    p = ctx.new_page()
    p.set_default_timeout(10000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(base + ("/admin/reviews?token=" + TOKEN if admin else "/reviews"))
    p.wait_for_selector("#list article")
    return p


def layout(p):
    assert not p.errors
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    assert p.evaluate("""() => [...document.querySelectorAll('button, select, .review-tools a, #report-dialog label')].every(n=>{
      const r=n.getBoundingClientRect(); return !r.width || !r.height || (r.width>=44 && r.height>=44)
    })""")


def confirm(p, yes=True):
    p.once("dialog", lambda d: d.accept() if yes else d.dismiss())


def seed(srv):
    author = "user_sample_author"
    photo = upload(srv, author)["json"]["photo"]
    data = post_review(srv, author, photos=[photo["id"]], title="Sample <b>literal</b>",
                     body="A fixture review with a visible photo and a comment.")["json"]["review"]
    return author, data


def test_photo_report_hide_and_reversal(browser, srv):
    author, r = seed(srv)
    p = page_for(browser, srv, "user_reporter")
    p.wait_for_selector(".rv-hide")
    layout(p)
    assert not p.locator(".review h3 b").count()
    thumb = p.locator(".thumbs button")
    thumb.tap()
    p.locator("#lb-report").tap()
    p.locator("#report-dialog[open]").wait_for(state="visible")
    assert p.locator("#report-title").inner_text() == "Report review or photo"
    assert p.evaluate("document.activeElement.name==='reason'")
    layout(p)
    p.keyboard.press("Escape")
    p.wait_for_function("document.activeElement.id==='lb-report'")
    assert p.locator("#lightbox[open]").count() == 1
    p.locator("#lb-report").tap()
    p.locator('[name=reason][value=personal_info]').check()
    with p.expect_request("**/api/reviews/report") as sent:
        p.locator("#report-send").tap()
    assert sent.value.post_data_json == {"report_id": r["report_id"], "reason": "personal_info"}
    p.get_by_text("Report sent.", exact=False).wait_for()
    p.locator("#report-cancel").tap()
    p.locator("#lb-close").tap()
    p.wait_for_function("document.activeElement===document.querySelector('.thumbs button')")
    assert p.locator(".review-tools").inner_text().startswith("Reported")
    p.locator(".rv-hide").tap()
    p.wait_for_selector(".rv-undo")
    assert not p.locator("#list .body,#list img").count()
    assert p.evaluate("JSON.parse(localStorage.getItem('pg.hidden-reviews.v1'))") == [r["report_id"]]
    p.reload()
    p.wait_for_selector(".rv-undo")
    p.locator(".rv-undo").tap()
    p.wait_for_selector(".rv-hide")
    assert p.locator("#list img").count() == 1
    p.locator(".review-tools button").first.tap()
    p.locator('[name=reason][value=personal_info]').check()
    p.locator("#report-send").tap()
    p.get_by_text("You already reported this review.").wait_for()
    assert author not in p.content() and r["report_id"] not in p.content()
    layout(p)
    p.context.close()


def test_lapsed_delete_only_own_and_other_review_untouched(browser, srv):
    author, r = seed(srv)
    viewer = "free_sample"
    reviews.upsert(viewer, "Former member", {"stars": 4, "title": "Past review", "body": "A prior member wrote this before access ended."})
    p = page_for(browser, srv, viewer)
    p.wait_for_selector("#rv-delete")
    assert p.locator("#write-body a[href='/?account=delete']").is_visible()          # SCOUT_DELETE_ACCOUNT=0: /contact, tests/test_account_delete_1224_browser.py
    assert p.locator("#review-form,#rv-post,#rv-file").count() == 0
    assert p.locator(".rv-hide").count() == 1
    assert p.locator(".rv-plan").count() > 0
    layout(p)
    confirm(p, False)
    p.locator("#rv-delete").tap()
    assert reviews.own_review(viewer)
    confirm(p)
    with p.expect_request("**/api/reviews/delete") as sent:
        p.locator("#rv-delete").tap()
    assert sent.value.post_data_json == {}
    p.get_by_text("Your review has been deleted.").wait_for()
    assert reviews.own_review(viewer) is None and reviews.own_review(author)["report_id"] == r["report_id"]
    assert not p.locator("#rv-delete").count()
    layout(p)
    p.context.close()


def test_signed_out_and_maintenance(browser, srv, monkeypatch):
    author, _ = seed(srv)
    p = page_for(browser, srv)
    p.locator(".review-tools button").first.tap()
    p.locator("#report-login").wait_for()
    assert p.locator("#report-send").is_hidden()
    assert p.locator("#report-login").get_attribute("href") == "/auth/login?next=reviews"
    layout(p)
    p.context.close()
    monkeypatch.setenv("REVIEWS_WRITE", "0")
    p = page_for(browser, srv, "user_viewer")
    p.wait_for_selector(".rv-hide")
    assert p.locator(".review-tools button:visible").count() == 1
    p.locator(".thumbs button").tap()
    assert not p.locator("#lb-report").is_visible()
    p.context.close()
    own = page_for(browser, srv, author)
    assert not own.locator("#rv-delete,#rv-post").count()
    own.context.close()


def test_report_refusals_and_retry_without_false_success(browser, srv):
    seed(srv)
    p = page_for(browser, srv, "user_retry")
    p.locator(".rv-hide").wait_for()
    for code, notice in [(401, "Sign in again"), (404, "no longer"), (429, "Too many"), (503, "Couldn’t send")]:
        p.route("**/api/reviews/report", lambda route: route.fulfill(status=code, json={"ok": False}), times=1)
        p.locator(".review-tools button").first.tap()
        p.locator('[name=reason][value=spam]').check()
        p.locator("#report-send").tap()
        p.wait_for_function("text=>document.querySelector('#report-status').textContent.includes(text)", arg=notice)
        assert p.locator("#report-login").is_visible() == (code == 401)
        assert p.locator("#report-send").is_visible() == (code in (429, 503))
        p.locator("#report-cancel").tap()
        p.wait_for_function("document.activeElement===document.querySelector('.review-tools button')")
        assert "Reported" not in p.locator(".review-tools").inner_text()
    p.locator(".review-tools button").first.tap()
    p.locator('[name=reason][value=spam]').check()
    p.locator("#report-send").tap()
    p.get_by_text("Report sent.", exact=False).wait_for()
    layout(p)
    p.context.close()


def test_storage_unavailable_and_undo(browser, srv):
    seed(srv)
    p = page_for(browser, srv, "user_no_storage")
    p.evaluate("() => { Storage.prototype.setItem = () => { throw new Error('storage unavailable') } }")
    p.locator(".rv-hide").tap()
    p.wait_for_selector(".rv-undo")
    assert "only applies until you reload" in p.locator(".local-hide").inner_text()
    assert not p.locator(".thumbs img").count()
    p.locator(".rv-undo").tap()
    p.wait_for_selector(".thumbs img")
    layout(p)
    p.context.close()


def test_owner_queue_independent_actions_and_deleted_author_block(browser, srv):
    author, r = seed(srv)
    post_review(srv, "user_second", stars=2)
    for viewer in ("user_a", "user_b"):
        assert req(srv, "POST", "/api/reviews/report", {"report_id": r["report_id"], "reason": "abuse"}, user=viewer)["status"] == 200
    p = page_for(browser, srv, admin=True)
    assert "?" not in p.url
    assert p.locator("#list article").first.locator(".reports").count() == 1
    card = p.locator("#review-" + str(r["id"]))
    assert "2 reports" in card.locator(".reports").inner_text()
    assert all(x not in p.content() for x in [TOKEN, "user_a", "user_b", author, r["report_id"]])
    layout(p)
    card.locator(".publishing button").tap()
    assert not reviews.publishing_blocked(author)
    card.locator(".publishing select").select_option("abuse")
    confirm(p)
    card.get_by_text("Block publishing", exact=True).tap()
    card.get_by_text("Publishing blocked", exact=True).wait_for()
    assert reviews.publishing_blocked(author) and not reviews.own_review(author)["hidden"]
    own = page_for(browser, srv, author, width=1280)
    own.locator("#rv-delete").wait_for()
    assert not own.locator("#rv-post").count()
    layout(own)
    confirm(p)
    card.get_by_text("Resolve reports").tap()
    p.get_by_text("No pending reports").wait_for()
    assert not reviews.own_review(author)["hidden"] and reviews.publishing_blocked(author)
    card.get_by_label("Reason to hide review", exact=False).select_option("abuse")
    card.get_by_text("Hide", exact=True).tap()
    card.get_by_text("Unhide (publish again)").wait_for()
    assert reviews.own_review(author)["hidden"]
    confirm(own)
    own.locator("#rv-delete").tap()
    own.get_by_text("Your review has been deleted.").wait_for()
    assert reviews.publishing_blocked(author)
    p.goto(srv["base"] + "/admin/reviews?token=" + TOKEN)
    p.locator("#blocked-title").tap()
    confirm(p)
    p.locator("#blocked-list button").tap()
    p.locator("#blocked").wait_for(state="hidden")
    assert not reviews.publishing_blocked(author)
    layout(p)
    own.context.close()
    p.context.close()


def test_account_read_failure_leaves_reviews_readable_and_retry_restores_reporting(browser, srv):
    seed(srv)
    p = page_for(browser, srv, "user_retry_read")
    try:
        # The public list and account state load independently. Force the account error to arrive first.
        p.add_init_script("""(() => {
          if (sessionStorage.getItem('list-first-check')) return;
          sessionStorage.setItem('list-first-check', '1');
          const get = window.fetch.bind(window);
          window.fetch = function (path, opts) {
            if (String(path).startsWith('/api/reviews?')) {
              return new Promise(resolve => { window.releaseList = () => resolve(get(path, opts)); });
            }
            return get(path, opts);
          };
        })();""")
        p.route("**/api/reviews/me", lambda route: route.fulfill(status=503, json={}), times=1)
        p.reload()
        p.locator("#rv-retry-tools").wait_for()
        p.locator('#reviews[aria-busy="true"]').wait_for(state="attached")
        p.evaluate("window.releaseList()")
        p.locator("#list .review").wait_for()
        assert p.locator("#list .review").is_visible()
        assert not p.locator("#rv-post,#rv-delete,.review-tools button[aria-haspopup=dialog]:visible").count()
        layout(p)
        p.locator("#rv-retry-tools").tap()
        p.locator(".review-tools button[aria-haspopup=dialog]").tap()
        p.locator("#report-reasons").wait_for()
        layout(p)
    finally:
        p.context.close()
