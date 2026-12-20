"""grades-cbb-1220 in a real browser: the college basketball board (SCOUT_NEWSPORT_MEMBER_CBB on in this test env only) shows the
cbb-1 Lean rows (side + Grader chance, 0U, view only) on a 390 px WebKit phone with real taps and on 1440 px Chromium, and the
research card opens. Fixture snapshot built by the real sports member job. No network. NS_SHOTS=<folder> keeps the screenshots."""
import os
import re
from datetime import timedelta
from pathlib import Path

import pytest
from playwright import sync_api

import server
from tests.test_upgrade_browser import OWNER, env, context, DESK, PHONE, no_h_scroll  # noqa: F401
from tests.test_workspace_newsports_1211 import SW, fresh, ns, offer  # noqa: F401  (ns is the fixture)
from tests.test_workspace_newsports_1211_browser import BAD, clean

SHOTS = Path(os.environ.get("NS_SHOTS") or "")


@pytest.fixture(scope="module")
def browsers():
    """Chromium (desktop) and WebKit (phone, touch) from one Playwright instance."""
    with sync_api.sync_playwright() as pw:
        out = {}
        for name in ("chromium", "webkit"):
            try:
                out[name] = getattr(pw, name).launch()
            except sync_api.Error:
                out[name] = None
        yield out
        for b in out.values():
            if b is not None:
                b.close()


def _fixture(fx, monkeypatch):
    from sports.new_sports import cbb_grades as G, member, store
    from sports.tests import test_cbb_grades_1220 as T
    from sports.tests import test_new_sports_member_1211 as S
    monkeypatch.setenv(G.FLAG, "1")
    offers = [offer("cbb", "c1", line=29.5, stat="points", player="Jordan Avery-Holloway", team="DUKE", opponent="UNC",
                    teams=["DUKE", "UNC"], match="DUKE @ UNC"),
              offer("cbb", "c2", line=2.5, stat="rebounds", player="Sam Reyes", team="DUKE", opponent="UNC",
                    teams=["DUKE", "UNC"], match="DUKE @ UNC")]
    S.offers_file(fx.root, "cbb", offers)
    rows = []
    for o in offers:
        S.put(fx.root, S.receipt(o, p_over=0.7, ident=dict(S.proof(o), team_id="5", opponent_id="2"),
                                 inputs_hash="h-" + o["offer_id"]))
        rows += T._history(o, S.NOW)[:8]
    rows += T.population(end=S.NOW - timedelta(days=1))
    store.append(fx.root / "cbb" / "history.db", rows)
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    out = member.run(fx.root, sports=["cbb"])
    assert out["sports"]["cbb"]["status"] == "ok", out
    fresh()
    monkeypatch.setenv(SW["cbb"], "1")


def _shot(page, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        page.wait_for_timeout(300)
        page.screenshot(path=str(SHOTS / f"{name}.png"))


def _check(page, size, tap):
    rows = page.locator("#hub-table tr[data-record]")
    rows.first.wait_for(timeout=15000)
    table = page.locator("#hub-table").inner_text()
    assert "Jordan Avery-Holloway" in table and "Sam Reyes" in table
    pts = rows.filter(has_text="Jordan Avery-Holloway").first.inner_text()
    reb = rows.filter(has_text="Sam Reyes").first.inner_text()
    assert re.search(r"\bLean\b", pts) and re.search(r"Under", pts), pts
    assert re.search(r"\bLean\b", reb) and re.search(r"Over", reb), reb
    assert re.search(r"\d+\.\d%", pts), pts                           # a Grader chance with one decimal
    assert not BAD.search(table), BAD.search(table).group(0)
    no_h_scroll(page)
    _shot(page, f"cbb-board-{size['width']}")
    target = rows.filter(has_text="Jordan Avery-Holloway").locator(".h-player").first
    target.tap() if tap else target.click()
    page.locator("#hub-card-title").wait_for(timeout=10000)
    page.wait_for_function("!document.querySelector('#hub-card .h-detail-loading')||!/Loading/.test(document.querySelector('#hub-card .h-detail-loading').textContent)", timeout=10000)
    card = clean(page.locator("#hub-card").inner_text())
    assert "points" in card.casefold() and "lean" in card.casefold() and not BAD.search(card), card[:500]
    no_h_scroll(page)
    _shot(page, f"cbb-card-{size['width']}")
    assert not page.errors, page.errors


def _open(c, env):
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.goto(env.url + "/#/board?sport=cbb")
    tab = page.locator('[data-hub="sport"][data-id="cbb"]')
    tab.wait_for(timeout=20000)
    return page, tab


def test_cbb_lean_rows_desktop_chromium(browsers, env, ns, monkeypatch):
    if browsers["chromium"] is None:
        pytest.skip("chromium missing")
    _fixture(ns, monkeypatch)
    c = context(browsers["chromium"], env, DESK)
    try:
        page, tab = _open(c, env)
        tab.click()
        _check(page, DESK, tap=False)
    finally:
        c.close()


def test_cbb_lean_rows_phone_webkit_taps(browsers, env, ns, monkeypatch):
    if browsers["webkit"] is None:
        pytest.skip("webkit missing")
    _fixture(ns, monkeypatch)
    import whop_auth
    c = browsers["webkit"].new_context(viewport=PHONE, has_touch=True, is_mobile=True, device_scale_factor=2)
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    try:
        page, tab = _open(c, env)
        tab.tap()
        _check(page, PHONE, tap=True)
    finally:
        c.close()
