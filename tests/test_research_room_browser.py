"""Community integration using local fixtures and the server's owner/member permissions."""
import os
from pathlib import Path

import pytest

import server
from tests.test_research_views_browser import select_view
from tests.test_ui_v3_board_browser import PROD_FLAGS, ROW
from tests.test_upgrade_browser import browser, context, env, no_h_scroll, open_page  # noqa: F401
from tests.test_workspace_api import call
from tests.test_research_room import headers


def launch(browser, fx, user, width):
    ctx = context(browser, fx, {"width": width, "height": 844 if width < 800 else 900}, user=user)
    ctx.route("https://**/*", lambda route: route.abort())
    ctx.add_init_script("localStorage.setItem('scout-theme','" + ("dark" if width < 800 else "light") + "')")
    page = open_page(ctx, fx, "/#/board?sport=cs2")
    page.set_default_timeout(7500)
    page.locator(ROW).first.wait_for()
    page.wait_for_timeout(300)
    return ctx, page


def capture(page, name):
    if os.environ.get("GAME_VIEW_SHOTS"):
        path = Path(os.environ["GAME_VIEW_SHOTS"])
        path.mkdir(parents=True, exist_ok=True)
        page.locator(".ot-room").evaluate("e=>e.scrollIntoView({block:'start',behavior:'instant'})")
        page.screenshot(path=str(path / f"room-{name}-{page.viewport_size['width']}.png"))


def test_unposted_room_is_hidden_and_add_rechecks_the_feed(browser, env, monkeypatch):
    for flag in (*PROD_FLAGS, "SCOUT_UI_V3", "SCOUT_WB_ONETIME", "SCOUT_RESEARCH_1220"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SPORTS_UI_ALLOW", server.sports_allow_id("owner"))
    ctx, p = launch(browser, env, "member", 390)
    try:
        with p.expect_response(lambda r: r.url.endswith("/onetime-room")) as empty:
            select_view(p, "community")
        assert empty.value.json()["rows"] == []
        assert p.locator(".ot-room").count() == 0
    finally:
        ctx.close()
    env.port = int(env.url.rsplit(":", 1)[1])
    status, doc = call(env, "GET", "/api/upgrade/onetime-drafts", user="owner")
    assert status == 200, doc
    row, = [r for r in doc["rows"] if r["player"] == "vargo" and r["book"] == "underdog"]
    body = dict(action="mark", member=doc["member"], **{k: row[k] for k in ("book", "id", "proof")})
    assert call(env, "POST", "/api/upgrade/onetime-room", body, user="owner", headers=headers(env))[0] == 200
    ctx, p = launch(browser, env, "member", 390)
    try:
        select_view(p, "community")
        add = p.locator('.ot-room [data-ot="add"]')
        add.wait_for()
        with p.expect_response(lambda r: "onetime-room?verify=1" in r.url) as current:
            p.locator('.ot-room [data-ot="check"]').click()
        assert current.value.json()["rows"][0]["state"] == "same"
        env.feed_ok["underdog"] = False
        with p.expect_response(lambda r: "onetime-room?verify=1" in r.url) as check:
            add.click()
        assert check.value.json()["rows"][0]["state"] == "unavailable"
        p.locator("#hub-card").wait_for()
        assert p.locator("#hub-slip-count").text_content() == "0"
        assert not p.errors
    finally:
        ctx.close()


@pytest.mark.parametrize("width", [390, 1280])
def test_owner_confirmation_and_member_add(browser, env, monkeypatch, width):
    for flag in (*PROD_FLAGS, "SCOUT_UI_V3", "SCOUT_WB_ONETIME", "SCOUT_RESEARCH_1220"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SPORTS_UI_ALLOW", server.sports_allow_id("owner"))
    ctx, p = launch(browser, env, "owner", width)
    try:
        posts = []
        p.on("request", lambda r: posts.append(r) if r.method == "POST" and "onetime-room" in r.url else None)
        assert p.locator(".ot-room").count() == 0
        select_view(p, "community")
        room = p.locator(".ot-room")
        room.locator('[data-ot="drafts"]').click()
        current = room.locator(".ot-admin .ot-card").filter(has_text="vargo").filter(has_text="Underdog")
        current.locator('[data-ot="confirm"]').click()
        current.locator('[data-ot="cancel"]').click()
        assert not posts
        current.locator('[data-ot="confirm"]').click()
        capture(p, "owner")
        current.locator('[data-ot="mark"]').click()
        room.locator(".ot-note").wait_for()
        assert room.locator('[data-ot="add"]').count(), (room.inner_text(), p.errors)
        assert len(posts) == 1 and "Saved to the room" in room.inner_text()
        assert not p.errors
    finally:
        ctx.close()
    ctx, p = launch(browser, env, "member", width)
    try:
        urls = []
        p.on("request", lambda r: urls.append(r.url))
        select_view(p, "community")
        room = p.locator(".ot-room")
        room.locator('[data-ot="add"]').wait_for()
        assert not room.locator('[data-ot="drafts"]').count() and all("onetime-drafts" not in u for u in urls)
        assert "Still 38.5" in room.inner_text() and "61.2%" in room.inner_text()
        assert "tracked since posting" not in room.inner_text()
        no_h_scroll(p)
        assert room.evaluate("r=>getComputedStyle(r.querySelector('h3')).color === getComputedStyle(r).color")
        assert room.evaluate("""r=>r.scrollWidth<=r.clientWidth+1 && [...r.querySelectorAll('button,a')].every(
            b=>b.getBoundingClientRect().width>=43.5 && b.getBoundingClientRect().height>=43.5)""")
        capture(p, "member")
        assert p.locator("#hub-slip-count").text_content() == "0"
        room.locator('[data-ot="add"]').click()
        p.wait_for_function("document.querySelector('#hub-slip-count').textContent==='1'")
        assert not p.errors
    finally:
        ctx.close()
