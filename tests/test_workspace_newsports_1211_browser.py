"""ns-member-1 in a real browser (phone 390 px and desktop, the redesign members see): with SCOUT_NEWSPORT_MEMBER_WNBA / _VALORANT on in
this test env only, over a fixture snapshot built by the real sports member job, the existing board shows the sport tabs, a lettered
row and a Model estimate row, the research card opens, Valorant reads Maps 1-2 Over only; switches off, no tab. No network.
NS_SHOTS=<folder> keeps the screenshots."""
import os
import re
from pathlib import Path

import pytest

import server
from tests.test_upgrade_browser import browser, env, context, DESK, PHONE, no_h_scroll  # noqa: F401
from tests.test_workspace_newsports_1211 import S, SW, ns, offer, publish  # noqa: F401  (ns is the fixture)

SHOTS = Path(os.environ.get("NS_SHOTS") or "")
BAD = re.compile(r"\bundefined\b|\bNaN\b|\[object|\bhit rate\b|\bunvalidated\b|\bshadow\b|\bpending review\b|\bbeta\b", re.I)


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(300)
        p.screenshot(path=str(SHOTS / f"{name}.png"))


def fixture_board(ns, monkeypatch, tmp_path):
    art = S.artifact(tmp_path)                                               # authorises wnba / prizepicks / points / full_game
    publish(ns, monkeypatch, "wnba", [offer(oid="w1", player="Jordan Avery-Holloway"),
                                      offer(oid="w2", stat="rebounds", line=6.5, player="Sam Reyes", team="CCC", opponent="DDD",
                                            teams=["CCC", "DDD"], match="CCC @ DDD")], art=art)
    publish(ns, monkeypatch, "valorant", [offer("valorant", "v1", stat="kills", scope="maps1_2", line=32.5, platform="underdog",
                                                sides=("over",), player="Kaito", team="Paper Rex", opponent="Sentinels",
                                                teams=["Paper Rex", "Sentinels"], match="Paper Rex vs Sentinels")],
            p_over=0.61, platform="underdog", art=art)
    monkeypatch.setenv(SW["wnba"], "1")
    monkeypatch.setenv(SW["valorant"], "1")


TAB_BOXES = """() => { const st = document.querySelector('#hub-sports'), sr = st.getBoundingClientRect();
  return {strip: [sr.left, sr.right], tabs: [...st.querySelectorAll('[data-hub=sport]')].map(b => { const r = b.getBoundingClientRect();
    return {id: b.dataset.id, left: r.left, right: r.right, top: r.top, bottom: r.bottom, on: b.getAttribute('aria-pressed') === 'true',
            clipped: [b, ...b.children].filter(e => e.scrollWidth > e.clientWidth + 0.5).map(e => e.textContent),
            text: (() => { const g = document.createRange(); g.selectNodeContents(b); const q = g.getBoundingClientRect();
                           return [q.left, q.right]; })()}; })}; }"""


def tabs_clean(page, clear=3):
    """Every sport tab keeps its full width: no two tab boxes intersect (a segmented strip's tabs may touch at their divider),
    each label sits inside its own box with `clear` px to spare on both sides (so it never runs into the next tab), no label is
    cut (scrollWidth <= clientWidth on the tab and its parts), and the open tab is entirely inside the strip's visible area."""
    m = page.evaluate(TAB_BOXES)
    tabs = sorted(m["tabs"], key=lambda t: t["left"])
    for a, b in zip(tabs, tabs[1:]):
        overlap_y = a["top"] < b["bottom"] and b["top"] < a["bottom"]
        assert not overlap_y or b["left"] >= a["right"] - 0.5, (a, b)
    for t in tabs:
        assert t["text"][0] >= t["left"] + clear - 0.5 and t["text"][1] <= t["right"] - clear + 0.5, t
    assert not [t for t in tabs if t["clipped"]], [t for t in tabs if t["clipped"]]
    on = [t for t in tabs if t["on"]]
    assert on and on[0]["left"] >= m["strip"][0] - 0.5 and on[0]["right"] <= m["strip"][1] + 0.5, (on, m["strip"])
    return [t["id"] for t in m["tabs"]]


def open_board(browser, env, size, sport):
    c = context(browser, env, size)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.goto(env.url + f"/#/board?sport={sport}")
    tab = page.locator(f'[data-hub="sport"][data-id="{sport}"]')
    tab.wait_for(timeout=20000)
    tab.click()
    page.locator("#hub-table tr[data-record]").first.wait_for(timeout=15000)
    return c, page


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_new_sport_board_and_card_match_the_existing_sports(browser, env, ns, monkeypatch, tmp_path, size):
    fixture_board(ns, monkeypatch, tmp_path)
    c, page = open_board(browser, env, size, "wnba")
    try:
        tabs = page.locator("#hub-sports").inner_text().upper()          # the redesign upper-cases tab labels
        assert "WNBA" in tabs and "VALORANT" in tabs and "MLB" not in tabs
        tabs_clean(page)
        table = page.locator("#hub-table").inner_text()
        assert "Jordan Avery-Holloway" in table and "Sam Reyes" in table
        assert "model estimate" in page.locator("#hub-table tr[data-record]").filter(has_text="Sam Reyes").first.inner_text().casefold()
        assert not BAD.search(table), BAD.search(table).group(0)
        no_h_scroll(page)
        shot(page, f"ns-board-wnba-{size['width']}")
        page.locator("#hub-table tr[data-record]").filter(has_text="Jordan Avery-Holloway").locator(".h-player").first.click()
        page.locator("#hub-card-title").wait_for(timeout=10000)
        page.wait_for_function("!document.querySelector('#hub-card .h-detail-loading')||!/Loading/.test(document.querySelector('#hub-card .h-detail-loading').textContent)", timeout=10000)
        card = page.locator("#hub-card").inner_text()
        assert "points" in card.casefold() and not BAD.search(card), card[:400]
        no_h_scroll(page)
        shot(page, f"ns-card-wnba-{size['width']}")
        page.keyboard.press("Escape")
        page.locator('[data-hub="sport"][data-id="valorant"]').click()
        row = page.locator("#hub-table tr[data-record]").filter(has_text="Kaito").first
        row.wait_for(timeout=10000)
        tabs_clean(page)
        text = row.inner_text()
        assert "maps 1-2" in text.casefold() and not BAD.search(text), text
        no_h_scroll(page)
        shot(page, f"ns-board-valorant-{size['width']}")
        row.locator(".h-player").first.click()
        page.locator("#hub-card-title").wait_for(timeout=10000)
        page.wait_for_function("!document.querySelector('#hub-card .h-detail-loading')||!/Loading/.test(document.querySelector('#hub-card .h-detail-loading').textContent)", timeout=10000)
        card = page.locator("#hub-card").inner_text()
        assert "maps 1-2" in card.casefold() and not BAD.search(card), card[:400]
        assert page.locator("#hub-card .v3p-maps-list, #hub-card [data-v3p-map], #hub-card .v3p-mapdetail").count() == 0   # no CS2 map panel
        adds = page.locator("#hub-card button").filter(has_text=re.compile(r"Add Under", re.I))
        assert all(not adds.nth(i).is_enabled() for i in range(adds.count()))        # Over only: Under can never be added
        assert "view only." in card.casefold() and "not connected" not in card.casefold()   # a Model estimate row: no status words
        no_h_scroll(page)
        shot(page, f"ns-card-valorant-{size['width']}")
        assert not page.errors, page.errors
    finally:
        c.close()


@pytest.mark.parametrize("ui", ["v3", "classic-next"])
@pytest.mark.parametrize("width", [390, 360])
@pytest.mark.parametrize("new", [True, False], ids=["with-new", "existing-only"])
def test_phone_sport_strip_never_overlaps_with_many_sports(browser, env, ns, monkeypatch, tmp_path, width, ui, new):
    """Soccer, tennis and Dota on (the existing 8-tab strip) with and without WNBA + Valorant: on a 390 / 360 phone, in the v3
    interface and the SCOUT_UI_V3=0 rollback, every tab keeps its width and label, and the open tab (first and last) is in view."""
    monkeypatch.setenv("SCOUT_UI_V3", "1" if ui == "v3" else "0")
    for flag in ("SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED", "SCOUT_DOTA_ENABLED"):
        monkeypatch.setenv(flag, "1")
    fixture_board(ns, monkeypatch, tmp_path)
    if not new:
        monkeypatch.delenv(SW["wnba"])
        monkeypatch.delenv(SW["valorant"])
    c, page = open_board(browser, env, dict(PHONE, width=width), "wnba" if new else "cs2")
    try:
        ids = tabs_clean(page)
        assert {"soccer", "tennis", "dota"} <= set(ids) and (("wnba" in ids and "valorant" in ids) == new), ids
        shot(page, f"ns-tabs-{'new' if new else 'existing'}-{ui}-{width}")
        last = ids[-1] if ids[-1] != "all" else ids[-2]
        page.locator(f'[data-hub="sport"][data-id="{last}"]').click()
        page.wait_for_timeout(300)
        tabs_clean(page)
        page.locator('[data-hub="sport"][data-id="cs2"]').click()
        page.wait_for_timeout(300)
        tabs_clean(page)
        no_h_scroll(page)
        assert not page.errors, page.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_switches_off_show_no_new_sport_tab(browser, env, ns, monkeypatch, tmp_path, size):
    fixture_board(ns, monkeypatch, tmp_path)
    monkeypatch.delenv(SW["wnba"])
    monkeypatch.delenv(SW["valorant"])
    c = context(browser, env, size)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    try:
        page.goto(env.url + "/#/board")
        page.locator("#hub-sports [data-hub=sport]").first.wait_for(timeout=20000)
        tabs = page.locator("#hub-sports").inner_text().upper().split()
        assert "CS2" in tabs
        for word in ("WNBA", "CBB", "CFB", "MLB", "NHL", "VALORANT", "COD"):
            assert word not in tabs, tabs
        shot(page, f"ns-off-{size['width']}")
    finally:
        c.close()
