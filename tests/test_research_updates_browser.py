"""Two local member visits with mocked public quotes. No real accounts or feeds."""
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

import whop_auth
from tests.test_upgrade_browser import browser, context, env, no_h_scroll, open_page  # noqa: F401


STORE = """()=>Object.keys(localStorage).filter(k=>k.startsWith('scout-visit-v1:'))
    .map(k=>JSON.parse(localStorage.getItem(k)))"""
PREFIX = ".ru-stream"
USER_A = "synthetic-account-A"


def switch_member(ctx, env, user):
    # Use the same fixture session for /me and the guarded /state and /mine reads.
    ctx.add_cookies([{"name": whop_auth.COOKIE, "value": "good-" + user, "url": env.url}])


def configure(browser, env, monkeypatch, width):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    c = context(browser, env, {"width": width, "height": 844}, user=USER_A)
    c.route("https://**/*", lambda route: route.abort())
    c.add_init_script("localStorage.setItem('scout-theme','" + ("dark" if width < 600 else "light") + "')")
    state = {"grade": "B", "scratch": False}

    def answers(route):
        path = urlsplit(route.request.url).path
        if path not in ("/api/upgrade/board", "/api/upgrade/me"):
            return route.fallback()
        response = route.fetch()
        body = response.json()
        if path == "/api/upgrade/me":
            state["member"] = body["member"]
            if state["scratch"]:
                body["scratch"] = True
        elif any(r.get("sport") == "cs2" for r in body.get("records") or []):
            selected = None
            for row in body.get("records") or []:
                if row["market"].get("line_type") not in ("standard", None) or row["state"]["kind"] not in ("ok", "fresh", "ready"):
                    continue
                if not row["offer"].get("over", {}).get("offered"):
                    continue
                selected = row
                break
            if selected:
                selected["scout"].update(grade=state["grade"], hold=None, side="over", chance_withheld=False,
                                         letter_held=False, p_side=.65, p_over=.65, p_under=.35, p_push=0)
                selected["scout"].pop("offer_fact", None)
                state["player"] = selected["player"]["name"]
                state["book"] = selected["offer"]["platform_label"]
                state["offer"] = selected["offer"]["offer_id"]
        route.fulfill(response=response, json=body)

    c.route("**/api/upgrade/**", answers)
    return c, state


def visit(ctx, env):
    page = open_page(ctx, env, "/#all-sports")
    page.set_default_timeout(7000)
    page.wait_for_selector(".rx-bar")
    assert page.evaluate("typeof window.ScoutUpdates?.create") == "function"
    return page


@pytest.mark.parametrize("width", [390, 1280])
def test_visit_reload_open_correct_current_prop_then_clean_next_visit(browser, env, monkeypatch, width):
    ctx, state = configure(browser, env, monkeypatch, width)
    try:
        page = visit(ctx, env)
        page.wait_for_function("()=>(" + STORE + ")().some(d=>d.cuts.cs2?.rows?.length)")
        assert not page.locator(PREFIX).count() and not page.errors
        initial = page.evaluate(STORE)
        assert "player" in state, state
        assert len(initial) == 1 and all(k not in str(initial) for k in (USER_A, state["member"], state["player"], state["book"]))
        page.close()
        state["grade"] = "A-"
        page = visit(ctx, env)
        strip = page.locator(PREFIX)
        strip.locator("summary").wait_for()
        assert "1 update" in strip.inner_text()
        assert not strip.evaluate("el=>el.open")
        strip.locator("summary").click()
        assert "New A-" in strip.inner_text() and "Over B" in strip.inner_text()
        assert state["player"] in strip.inner_text() and state["book"] in strip.inner_text()
        assert strip.locator("button").first.bounding_box()["height"] >= 44
        assert strip.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        no_h_scroll(page)
        if os.environ.get("GAME_VIEW_SHOTS"):
            directory = Path(os.environ["GAME_VIEW_SHOTS"])
            directory.mkdir(exist_ok=True, parents=True)
            strip.screenshot(path=str(directory / f"since-{width}.png"))
        # The local latest snapshot is already A-. This tab still compares with B.
        page.reload()
        strip.locator("summary").click()
        item = strip.locator(".ru-change")
        assert item.count() == 1 and "Over B" in item.inner_text()
        item.click()
        page.wait_for_selector("#hub-card:visible")
        assert state["player"] in page.locator("#hub-card").inner_text()
        assert not page.errors
        page.close()
        page = visit(ctx, env)
        page.wait_for_function("()=>Object.keys(sessionStorage).some(k=>k.startsWith('scout-visit-v1:'))")
        assert not page.locator(PREFIX).count() and not page.errors
    finally:
        ctx.close()


def test_member_change_scratch_and_disabled_storage_never_show_previous_book(browser, env, monkeypatch):
    ctx, state = configure(browser, env, monkeypatch, 390)
    try:
        page = visit(ctx, env)
        page.wait_for_function("()=>(" + STORE + ")().some(d=>d.cuts.cs2?.rows?.length)")
        page.close()
        member_a = state["member"]
        state["grade"] = "A-"
        switch_member(ctx, env, "synthetic-account-B")
        page = visit(ctx, env)
        page.wait_for_function("()=>Object.keys(sessionStorage).some(k=>k.startsWith('scout-visit-v1:'))")
        assert state["member"] != member_a
        assert not page.locator(PREFIX).count()
        observed = page.evaluate(STORE)
        assert len(observed) == 2
        page.close()
        state["scratch"] = True
        switch_member(ctx, env, USER_A)
        page = visit(ctx, env)
        page.wait_for_timeout(450)
        assert state["member"] == member_a
        assert not page.locator(PREFIX).count()
        assert observed == page.evaluate(STORE)
        page.close()
        state.update(scratch=False)
        ctx.add_init_script("""const set=Storage.prototype.setItem;
        Storage.prototype.setItem=function(k,v){if(k.startsWith('scout-visit-v1:'))throw new Error('disabled');
          return set.call(this,k,v)}""")
        page = visit(ctx, env)
        page.wait_for_timeout(500)
        assert not page.locator(PREFIX).count()
        assert not page.errors
    finally:
        ctx.close()
