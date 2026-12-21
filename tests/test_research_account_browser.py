"""Two fixture accounts sharing one local browser profile. No external requests."""

import pytest

import whop_auth
from tests.test_pricing_1220_browser import load_page, pricing  # noqa: F401
from tests.test_ui_v3_picks_browser import seed_picks
from tests.test_upgrade_browser import DESK, PHONE, browser, context, env, open_page  # noqa: F401


def switch(context, fx, user):
    context.add_cookies([{"name": whop_auth.COOKIE, "value": "good-" + user, "url": fx.url}])


def test_queued_slip_save_cannot_follow_a_sign_in_change(browser, env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = context(browser, env, DESK, user="first")
    c.route("https://**/*", lambda r: r.abort())
    try:
        p = open_page(c, env, "/#/board?sport=cs2")
        p.set_default_timeout(10000)
        add = p.locator("#hub-rows .h-add:not([disabled])").first
        add.wait_for()
        p.wait_for_timeout(300)
        sent = []
        p.on("request", lambda r: sent.append(bool(r.headers.get("x-upgrade-member")))
             if r.url.endswith("/api/upgrade/state") and r.method == "POST" else None)
        with p.expect_response(lambda r: r.url.endswith("/api/upgrade/state") and r.request.method == "POST") as saved:
            add.click()
            switch(c, env, "second")
        assert saved.value.status == 409
        p.locator("#u-account-changed").wait_for()
        assert p.evaluate("""async () => {
          const d = await (await fetch('/api/upgrade/state')).json();
          return !d.slip?.legs?.length && d.rev === 0;
        }""")
        assert sent == [True] and not p.errors
    finally:
        c.close()


def worksheet(page):
    box = page.locator(".pg-pricing")
    box.locator('[data-pg-pane="arb"]').click()
    box.locator(".pg-my-books summary").click()
    return box, box.get_by_label("FanDuel stake cap")


def test_settings_are_member_scoped_and_scratch_never_saves(browser, pricing):
    c = context(browser, pricing, PHONE, user="first")
    try:
        c.add_init_script("""localStorage.setItem('scout-pricing-view-v1', JSON.stringify(
          {books:{fanduel:{use:true,weight:1,role:'optional',cap:'99'}}}));""")
        p = load_page(c, pricing, "arb")
        for i, (user, expected, new) in enumerate([("first", "", "12.50"), ("second", "", "3"), ("first", "12.50", "")]):
            if i:
                switch(c, pricing, user)
                p.reload()
            box, cap = worksheet(p)
            assert cap.input_value() == expected
            if new:
                cap.fill(new)
                box.locator('[data-pg-action="save"]').click()
                assert "Saved in this browser" in box.inner_text()

        def scratch(route):
            r = route.fetch()
            route.fulfill(response=r, json=dict(r.json(), scratch=True))

        p.route("**/api/upgrade/me", scratch)
        p.reload()
        box, cap = worksheet(p)
        assert cap.input_value() == ""
        cap.fill("11")
        box.locator('[data-pg-action="save"]').click()
        assert "only to this session" in box.inner_text()
        assert p.evaluate("""Object.keys(localStorage).filter(k=>k.startsWith('scout-pricing-view-v2:'))
          .map(k=>JSON.parse(localStorage.getItem(k)).books.fanduel.cap).sort()""") == ["12.50", "3"]
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("case", ["older", "first", "untagged", "state"])
def test_private_reads_never_mix_accounts(browser, env, monkeypatch, case):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = context(browser, env, PHONE, user="first")
    c.route("https://**/*", lambda r: r.abort())
    try:
        p = open_page(c, env, "/#/board?sport=cs2")
        p.set_default_timeout(9000)
        p.locator("#hub-rows [data-record]").first.wait_for()
        seed_picks(p, env)
        sent = []

        def read(route):
            sent.append(bool(route.request.headers.get("x-upgrade-member")))
            r = route.fetch()
            d = r.json()
            if "before=" not in route.request.url:
                if case == "older":
                    d["next_before"] = "2099-01-01T00:00:00Z"
                elif case == "untagged":
                    d.pop("member", None)
                elif case == "first":
                    d["member"] = "other"
            route.fulfill(response=r, json=d)

        p.route("**/api/upgrade/mine*", read)
        p.goto(env.url + "/#/picks")
        rows = p.locator("#hub-picks-body .u-pick")
        notice = p.locator("#u-account-changed")
        if case in ("older", "state"):
            rows.first.wait_for()
            p.locator("#hub-picks-section .v3c-score").wait_for()
            assert rows.count() == 6 and sent == [True]
            switch(c, env, "second")
            if case == "older":
                with p.expect_response(lambda r: "mine?before=" in r.url) as answer:
                    p.locator('[data-hub="pick-older"]').click()
            else:
                with p.expect_response(lambda r: r.url.endswith("/api/upgrade/state")) as answer:
                    p.evaluate("window.dispatchEvent(new Event('focus'))")
            assert answer.value.status == 409
        if case == "untagged":
            p.locator("#hub-picks-body .u-empty").filter(has_text="could not read").wait_for()
            assert not notice.count()
        else:
            notice.wait_for()
            assert "Reload" in notice.inner_text()
        assert sent and all(sent)
        assert rows.count() == 0
        p.locator("#hub-picks-section .v3c-score").wait_for(state="hidden")
        if case in ("older", "state"):
            notice.get_by_role("button").click()
            p.locator("#hub-picks-body .h-empty").filter(has_text="No tracked picks yet").wait_for()
        assert not p.errors
    finally:
        c.close()
