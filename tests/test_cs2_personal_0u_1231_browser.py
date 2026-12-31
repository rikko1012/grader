"""cs2-personal-1231 on the page: Add on the card and in the row, Stake 0U on the slip, kept after a reload, locked rows as before.
Made-up players only."""
from datetime import datetime, timezone

import pytest

import server
import underdog
import workspace_api
from tests.test_board_first_phone_1222_browser import engine, play  # noqa: F401
from tests.test_cs2_personal_0u_1231 import MIXED, SAME, SECOND, SWITCH, setup_board
from tests.test_upgrade_browser import DESK, PHONE, context, env, open_page  # noqa: F401
from tests.test_workspace_api import fresh

ADD = "#hub-decision [data-hub=detail-add]"
OPEN = "#hub-studio-body [data-u=open-entry]"
LEGS = "#hub-studio-body .u-leg"
NOTE = "For your own slip only. Stake 0U."


@pytest.fixture
def page(engine, env, monkeypatch):  # noqa: F811
    setup_board(env, monkeypatch)
    feed = env.ud_feed

    def dated(*a, **k):                                       # the app's quote carries its own read time
        doc = feed(*a, **k)
        at = datetime.fromtimestamp(env.updated, timezone.utc).isoformat()
        return dict(doc, rows=[dict(r, seen_at=at) for r in doc["rows"]])
    monkeypatch.setattr(underdog, "board", dated)
    monkeypatch.setattr(server, "PP_OPEN_LINK", True)
    monkeypatch.setattr("league_ready._feeds_due", lambda srv: False)
    for flag in ("SCOUT_UI_V3", "SCOUT_WORKSPACE_V2"):
        monkeypatch.setenv(flag, "1")
    fresh()
    ctx = context(engine, env, DESK)
    ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(env.url + "/") else route.abort())
    try:
        p = open_page(ctx, env, "/#/board?sport=cs2")
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=20000)
        yield p
        assert not p.errors
    finally:
        ctx.close()


def row_of(p, env, name):  # noqa: F811
    p.locator("#hub-q").fill(name)
    rid = env.of(int(name[4:]) // 100 * 100, int(name[4:]) % 100)["id"]
    row = p.locator(f'#hub-rows tr[data-record*="{rid}"]')
    row.wait_for(timeout=15000)
    return row


def card(p, env, name):  # noqa: F811
    row_of(p, env, name).locator(".h-player").first.evaluate("e => e.click()")
    p.wait_for_selector("#hub-decision", timeout=15000)
    p.wait_for_function("n => document.querySelector('#hub-detail')?.innerText.includes(n)", arg=name, timeout=15000)


def slip(p, n):
    p.evaluate("location.hash = '/slips?tab=slip'")
    p.wait_for_function("([s, n]) => document.querySelectorAll(s).length === n", arg=[LEGS, n], timeout=20000)
    p.wait_for_function("s => [...document.querySelectorAll(s)].every(e => /Stake\\s*0U/.test(e.innerText))", arg=LEGS, timeout=20000)


def test_a_pick_at_0u_goes_on_the_slip_and_stays_there(page, env):  # noqa: F811
    p = page
    card(p, env, f"Made{MIXED}")
    p.wait_for_selector(ADD + ":not([disabled])", timeout=20000)
    text = p.locator("#hub-decision").inner_text()
    assert NOTE in text and "View only" not in text and "Add Over 32.5" in text
    assert not p.locator("#hub-decision [data-hub=open-line], #hub-decision [data-hub=build-around]").count()
    assert "held on the current board" not in p.locator("#hub-detail").inner_text()
    p.locator(ADD).first.evaluate("e => e.click()")
    p.wait_for_selector(ADD + ".is-on", timeout=10000)
    p.evaluate("location.hash = '/board?sport=cs2'")
    row_of(p, env, f"Made{SECOND}").locator(".h-add:not([disabled])").first.evaluate("e => e.click()")
    if p.context.browser.browser_type.name == "webkit":
        p.set_viewport_size(PHONE)
    slip(p, 2)
    p.wait_for_selector("#hub-studio-body [data-u=track]:not([disabled])", timeout=20000)
    body = p.locator("#hub-studio-body").inner_text()
    assert "Pick EV" not in body and "B Over" in body and "58.0%" in body
    assert not p.locator(OPEN).count() and not p.locator("#hub-studio-body [data-u=copy]").count()
    for _ in range(80):
        legs = (p.evaluate("fetch('/api/upgrade/state').then(r => r.json())").get("slip") or {}).get("legs") or []     # null until the first save
        if len(legs) == 2:
            break
        p.wait_for_timeout(100)
    assert len(legs) == 2 and all(x["hand"]["id"] for x in legs)
    p.reload()
    slip(p, 2)
    p.wait_for_selector("#hub-studio-body [data-u=track]:not([disabled])", timeout=20000)
    assert not p.locator(OPEN).count() and "Pick EV" not in p.locator("#hub-studio-body").inner_text()
    with p.expect_response("**/api/upgrade/track", timeout=15000) as got:
        p.locator("#hub-studio-body [data-u=track]").first.evaluate("e => e.click()")
    assert got.value.status == 200
    receipts = p.evaluate("fetch('/api/upgrade/mine').then(r => r.json())")["receipts"]
    assert [(r.get("payload") or r)["units"] for r in receipts] == [0, 0]


def test_a_match_where_all_ten_lean_one_way_has_no_add(page, env):  # noqa: F811
    p = page
    card(p, env, f"Made{SAME}")
    p.wait_for_selector("#hub-decision .h-dec-view", timeout=20000)
    text = p.locator("#hub-decision").inner_text()
    assert "View only" in text and NOTE not in text and not p.locator(ADD).count()


def test_switch_0_shows_no_add(page, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv(SWITCH, "0")
    workspace_api.reset()
    fresh()
    p = page
    p.reload()
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=20000)
    card(p, env, f"Made{MIXED}")
    p.wait_for_selector("#hub-decision .h-dec-view", timeout=20000)
    assert "View only" in p.locator("#hub-decision").inner_text() and not p.locator(ADD).count()


def test_a_hold_that_comes_while_the_page_is_open_is_said_on_the_slip(page, env):  # noqa: F811
    p = page
    row_of(p, env, f"Made{MIXED}").locator(".h-add:not([disabled])").first.evaluate("e => e.click()")
    row_of(p, env, f"Made{SECOND}").locator(".h-add:not([disabled])").first.evaluate("e => e.click()")
    for i in (1, 6):
        env.of(MIXED, i)["side"] = "More"
    fresh()
    p.evaluate("location.hash = '/slips?tab=slip'")
    p.wait_for_function("([s, n]) => document.querySelectorAll(s).length === n", arg=[LEGS, 2], timeout=20000)
    p.wait_for_timeout(6000)                                  # the 5 s board copy
    p.locator("#hub-studio-body [data-u=check]").first.evaluate("e => e.click()")
    p.wait_for_function("() => /All 10 players in this match lean Over on kills for Maps 1-2, so this pick cannot go on a slip/.test(document.querySelector('#hub-studio-body').innerText)", timeout=20000)
    assert not p.locator("#hub-studio-body [data-u=track]:not([disabled])").count()
