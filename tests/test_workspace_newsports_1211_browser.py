"""ns-member-1 in a real browser (phone 390 px and desktop, the redesign members see): with SCOUT_NEWSPORT_MEMBER_WNBA / _VALORANT on in
this test env only, over a fixture snapshot built by the real sports member job, the existing board shows the sport tabs, a lettered
row and a Model estimate row (no letter), the research card opens, Valorant reads Maps 1-2 Over only; switches off, no tab. No network.
NS_SHOTS=<folder> keeps the screenshots."""
import os
import re
from pathlib import Path

import pytest

import server
from tests.test_upgrade_browser import browser, env, context, DESK, PHONE, no_h_scroll  # noqa: F401
from tests.test_workspace_newsports_1211 import S, SW, ns, offer, publish  # noqa: F401  (ns is the fixture)

SHOTS = Path(os.environ.get("NS_SHOTS") or "")
BAD = re.compile(r"\bundefined\b|\bNaN\b|\[object|\bhit rate\b|\bunvalidated\b|\bshadow\b|\bpending review\b|\bbeta\b"
                 r"|\bplayer research\b|\bno grade\b", re.I)      # member wording = main's: "Model estimate", never a status label


# main's shared card footer (every sport, not this branch) - not a label on the row; see the review report
SHARED = re.compile(r"Past results are not a model estimate\.", re.I)


def clean(text):
    return SHARED.sub("", text)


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


def stats_tab(page):
    """The Stats tab's text; the card is back on its first tab afterwards."""
    tab = lambda t: page.locator(f'#hub-card [data-hub="card-tab"][data-id="{t}"]').first.click()  # noqa: E731
    tab("stats")
    text = clean(page.locator("#hub-card").inner_text()).casefold()
    tab("overview")
    return text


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
        for sport in ("valorant", "cs2", "nba"):
            page.locator(f'#hub-sports [data-id="{sport}"]').wait_for(timeout=10000)
        tabs = page.locator("#hub-sports").inner_text().upper()          # the redesign upper-cases tab labels
        assert "WNBA" in tabs and "VALORANT" in tabs and "MLB" not in tabs
        ids = tabs_clean(page)
        assert ids.index("cs2") < ids.index("valorant") < ids.index("nba") < ids.index("wnba")
        table = page.locator("#hub-table").inner_text()
        assert "Jordan Avery-Holloway" in table and "Sam Reyes" in table
        assert "model estimate" in page.locator("#hub-table tr[data-record]").filter(has_text="Sam Reyes").first.inner_text().casefold()
        assert not BAD.search(table), BAD.search(table).group(0)
        no_h_scroll(page)
        shot(page, f"ns-board-wnba-{size['width']}")
        page.locator("#hub-table tr[data-record]").filter(has_text="Jordan Avery-Holloway").locator(".h-player").first.click()
        page.locator("#hub-card-title").wait_for(timeout=10000)
        page.wait_for_function("!document.querySelector('#hub-card .h-detail-loading')||!/Loading/.test(document.querySelector('#hub-card .h-detail-loading').textContent)", timeout=10000)
        card = clean(page.locator("#hub-card").inner_text())
        stats = stats_tab(page)
        assert "recent results" in stats and "wnba rotation" not in stats      # these games carry no minutes: the block promises none
        assert "recent results" not in card.casefold()                          # and it is printed once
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
        card = clean(page.locator("#hub-card").inner_text())
        assert "maps 1-2" in card.casefold() and not BAD.search(card), card[:400]
        assert page.locator("#hub-card .v3p-maps-list, #hub-card [data-v3p-map], #hub-card .v3p-mapdetail").count() == 0   # no CS2 map panel
        adds = page.locator("#hub-card button").filter(has_text=re.compile(r"Add Under", re.I))
        assert all(not adds.nth(i).is_enabled() for i in range(adds.count()))        # Over only: Under can never be added
        assert "view only." in card.casefold() and "not connected" not in card.casefold()   # an ungraded row: no status words
        no_h_scroll(page)
        shot(page, f"ns-card-valorant-{size['width']}")
        assert not page.errors, page.errors
    finally:
        c.close()


@pytest.mark.parametrize("ui", ["v3", "classic-next"])
@pytest.mark.parametrize("width", [390, 360])
@pytest.mark.parametrize("new", [True, False], ids=["with-new", "existing-only"])
def test_phone_sport_strip_never_overlaps_with_many_sports(browser, env, ns, monkeypatch, tmp_path, width, ui, new):
    """Soccer, tennis and Dota on (the existing 8-tab strip) with WNBA + Valorant: on a 390 / 360 phone, in the v3 interface and the
    SCOUT_UI_V3=0 rollback, every tab keeps its width and label, and the open tab (first and last) is in view. Without them (every
    new-sport switch off) the same layout checks apply."""
    monkeypatch.setenv("SCOUT_UI_V3", "1" if ui == "v3" else "0")
    for flag in ("SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED", "SCOUT_DOTA_ENABLED"):
        monkeypatch.setenv(flag, "1")
    fixture_board(ns, monkeypatch, tmp_path)
    if not new:
        monkeypatch.delenv(SW["wnba"])
        monkeypatch.delenv(SW["valorant"])
    # This geometry test needs positive inventory for each extra tab; the empty
    # soccer, tennis and Dota fixtures now correctly have no tabs by default.
    import workspace_api
    original = workspace_api.GET["sport-lines"]
    def with_inventory(h, srv, q, *args):
        if q.get("sport") in {"soccer", "tennis", "dota"}:
            return h.send(200, {"sport": q["sport"], "books": ["underdog"]})
        return original(h, srv, q, *args)
    monkeypatch.setitem(workspace_api.GET, "sport-lines", with_inventory)
    c, page = open_board(browser, env, dict(PHONE, width=width), "wnba" if new else "cs2")
    try:
        if not new:
            # review 2026-12-11 (flag-off identity): every switch off, new sports remain disabled
            assert page.evaluate("document.documentElement.hasAttribute('data-new-sports')") is False
        page.locator('#hub-sports [data-id="tennis"]').wait_for()
        ids = tabs_clean(page)
        assert {"soccer", "tennis", "dota"} <= set(ids) and (("wnba" in ids and "valorant" in ids) == new), ids
        shot(page, f"ns-tabs-{'new' if new else 'existing'}-{ui}-{width}")
        # Give the synthetic last tab a real, nonempty response on selection too.
        if not new:
            def populated(route):
                doc = route.fetch(url=route.request.url.split("?")[0]).json()
                for row in doc["records"]:
                    row["sport"] = last
                route.fulfill(json=doc)
            page.route("**/board?sport=" + ids[-1], populated)
        last = ids[-1] if ids[-1] != "all" else ids[-2]
        page.locator(f'[data-hub="sport"][data-id="{last}"]').click()
        page.wait_for_timeout(300)
        tabs_clean(page)
        if ui == "v3":
            # Even when the browser rounds scrollLeft to an integer, the
            # right fade must not touch the selected last league's label.
            rail = page.evaluate(TAB_BOXES)
            active = next(b for b in rail["tabs"] if b["on"])
            assert active["text"][1] <= rail["strip"][1] - 14, (rail["strip"], active)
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
        page.locator("#hub-sports [data-id=cs2]").first.wait_for(timeout=20000)
        tabs = page.locator("#hub-sports").inner_text().upper().split()
        assert "CS2" in tabs
        for word in ("WNBA", "CBB", "CFB", "MLB", "NHL", "VALORANT", "COD"):
            assert word not in tabs, tabs
        shot(page, f"ns-off-{size['width']}")
    finally:
        c.close()


def _share_url(env, r):
    from urllib.parse import urlencode
    return env.url + "/?" + urlencode({"sport": "wnba", "player": r["player"], "stat": "points", "period": "full_game",
                                       "book": "prizepicks", "line": "14.5"})


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_share_link_to_a_new_sport_prop(browser, env, ns, monkeypatch, tmp_path, size):
    """The card's Copy link for a WNBA prop opens that card for a member while the switch is on; with the switch off the same link
    opens the board without the sport (no card, no error, no 'undefined'); logged out it shows nothing of the prop."""
    fixture_board(ns, monkeypatch, tmp_path)
    r = {"player": "wnba:espn:P-w1"}
    c = context(browser, env, size)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    try:
        page.goto(_share_url(env, r))
        page.locator("#hub-card-title").wait_for(timeout=20000)
        assert "jordan avery-holloway" in page.locator("#hub-card-title").inner_text().casefold()
        card = clean(page.locator("#hub-card").inner_text())
        stats = stats_tab(page)
        assert "recent results" in stats and "wnba rotation" not in stats      # these games carry no minutes: the block promises none
        assert "recent results" not in card.casefold()                          # and it is printed once
        assert "points" in card.casefold() and not BAD.search(card), card[:400]
        shot(page, f"ns-share-on-{size['width']}")
        btn = page.locator('#hub-card [data-hub="copy-link"]')
        if btn.count():
            page.evaluate("() => { try { Object.defineProperty(navigator, 'clipboard', {value: undefined, configurable: true}); } catch (e) {} }")
            btn.first.click()
            f = page.locator("#hub-share-field")
            f.wait_for(timeout=5000)
            assert "sport=wnba" in f.input_value() and "player=wnba%3Aespn%3AP-w1" in f.input_value()
        assert not page.errors, page.errors
        monkeypatch.delenv(SW["wnba"])
        page.goto(_share_url(env, r))
        page.locator("#hub-sports [data-hub=sport]").first.wait_for(timeout=20000)
        page.wait_for_timeout(800)
        assert "WNBA" not in page.locator("#hub-sports").inner_text().upper()
        assert page.locator("#hub-card-title").count() == 0 or not page.locator("#hub-card-title").is_visible()
        body = page.locator("body").inner_text()
        assert not re.search(r"\bundefined\b|\bNaN\b", body), body[:300]
        shot(page, f"ns-share-off-{size['width']}")
        assert not page.errors, page.errors
    finally:
        c.close()
    monkeypatch.setenv(SW["wnba"], "1")
    anon = browser.new_context(viewport={"width": size["width"], "height": size["height"]})
    try:
        page = anon.new_page()
        page.goto(_share_url(env, r))
        page.wait_for_timeout(1500)
        body = page.locator("body").inner_text()
        assert "Jordan Avery-Holloway" not in body and "14.5" not in body
        shot(page, f"ns-share-anon-{size['width']}")
    finally:
        anon.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_tracked_new_sport_pick_after_the_switch_goes_off(browser, env, ns, monkeypatch, tmp_path, size):
    """A WNBA leg tracked while the switch was on: the switch goes off and the member opens My Picks - no error, no 'undefined', no
    WNBA tab (the receipt stays stored; its settlement keeps running server-side)."""
    from tests.test_upgrade_browser import OWNER
    from tests.test_workspace_newsports_1211 import call, API, wire
    fixture_board(ns, monkeypatch, tmp_path)
    publish(ns, monkeypatch, "wnba", [offer(oid="w1", player="Jordan Avery-Holloway"),
                                      offer(oid="w3", player="Rae Okafor", team="CCC", opponent="DDD", teams=["CCC", "DDD"],
                                            match="CCC @ DDD")], art=S.artifact(tmp_path))
    ns.port = int(env.url.rsplit(":", 1)[1])
    st, b = call(ns, "GET", API + "board?sport=wnba", user=OWNER)
    assert st == 200, b
    legs = [wire(x, "over") for x in b["records"] if x["slip_ok"]]
    assert len(legs) == 2
    st, tr = call(ns, "POST", API + "track", {"idem": "idem-t-browser", "legs": legs, "entry_key": "prizepicks",
                                               "entry_type": "power"}, user=OWNER)
    assert st == 200 and tr["ok"], {k: v for k, v in tr.items() if k != "legs"}
    monkeypatch.delenv(SW["wnba"])
    monkeypatch.delenv(SW["valorant"])
    c = context(browser, env, size)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    try:
        for route in ("/#/picks", "/#/slips", "/#/board"):
            page.goto(env.url + route)
            page.locator("#hub-sports [data-hub=sport]").first.wait_for(state="attached", timeout=20000)
            page.wait_for_timeout(1200)
            body = page.locator("body").inner_text()
            assert not re.search(r"\bundefined\b|\bNaN\b|\[object", body), (route, body[:400])
            assert "WNBA" not in (page.locator("#hub-sports").text_content() or "").upper()
            shot(page, f"ns-after-off{route.replace('/#/', '-')}-{size['width']}")
        assert not page.errors, page.errors
    finally:
        c.close()


DRAWN = "window.__drawn = []; const f = CanvasRenderingContext2D.prototype.fillText; " \
        "CanvasRenderingContext2D.prototype.fillText = function (t, ...a) { window.__drawn.push(String(t)); return f.call(this, t, ...a); }; 0;"


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_slip_share_card_with_new_sport_legs(browser, env, ns, monkeypatch, tmp_path, size):
    """A 2-leg WNBA PrizePicks entry built on the board: the lineup share card downloads as a PNG, every line drawn on it names the
    sport and player (no 'undefined' / 'NaN' / hedge words), nothing is tracked, and the page logs no error."""
    fixture_board(ns, monkeypatch, tmp_path)
    publish(ns, monkeypatch, "wnba", [offer(oid="w1", player="Jordan Avery-Holloway"),
                                      offer(oid="w3", player="Rae Okafor", team="CCC", opponent="DDD", teams=["CCC", "DDD"],
                                            match="CCC @ DDD")], art=S.artifact(tmp_path))
    monkeypatch.setenv("SCOUT_WORKSPACE_V2", "1")          # the share-card button's own switch (as tests/test_workspace_v2_browser.py)
    c, page = open_board(browser, env, size, "wnba")
    try:
        page.evaluate(DRAWN)                                   # the board is a single page: hash routes never reload
        for name in ("Jordan Avery-Holloway", "Rae Okafor"):
            page.locator("#hub-table tr[data-record]").filter(has_text=name).first.locator("[data-hub=add]").first.click()
        page.wait_for_function("+document.getElementById('hub-slip-count')?.textContent === 2", timeout=10000)
        page.evaluate("location.hash='/slips'")
        page.wait_for_function("document.querySelector('#hub-studio-body').textContent.includes('1 of 1 entry ready')", timeout=20000)
        page.wait_for_function("document.querySelector('#hub-studio-sync').textContent.includes('Saved to your account')", timeout=20000)
        shot(page, f"ns-slip-{size['width']}")
        try:
            with page.expect_download(timeout=15000) as dl:
                page.locator("#hub-studio-section [data-hub=share-card], [data-hub=share-card]").first.click()
        except Exception:
            pytest.fail("no download: " + page.evaluate("[...document.querySelectorAll('.u-toast')].map(t => t.textContent).join(' | ')"))
        assert dl.value.suggested_filename == "1Time-Grader-lineup.png"
        path = tmp_path / "lineup.png"
        dl.value.save_as(path)
        assert path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        drawn = page.evaluate("window.__drawn")
        legs = [t for t in drawn if " / " in t]
        assert sorted(legs) == sorted(["WNBA  /  Jordan Avery-Holloway", "WNBA  /  Rae Okafor"]), drawn
        assert not [t for t in drawn if BAD.search(t)], drawn
        assert page.evaluate("fetch('/api/upgrade/mine').then(r => r.json())")["receipts"] == []      # sharing never tracks
        assert not page.errors, page.errors
    finally:
        c.close()

def test_sport_tabs_follow_selected_book(browser, env, ns, monkeypatch, tmp_path):
    fixture_board(ns, monkeypatch, tmp_path)
    c, page = open_board(browser, env, DESK, "wnba")
    try:
        page.locator('#hub-sports [data-id="all"]').click()
        for book, present, absent in (("prizepicks", "wnba", "valorant"), ("underdog", "valorant", "wnba")):
            page.locator(f'#hub-platform [data-id="{book}"]').click()
            page.locator(f'#hub-sports [data-id="{present}"]').wait_for(timeout=10000)
            page.locator(f'#hub-sports [data-id="{absent}"]').wait_for(state="detached", timeout=10000)
        page.locator('#hub-platform [data-id="all"]').click()
        for sport in ("wnba", "valorant"):
            page.locator(f'#hub-sports [data-id="{sport}"]').wait_for(timeout=10000)
        assert not page.errors
    finally:
        c.close()


def test_late_sport_appears_without_page_reload(browser, env, ns, monkeypatch, tmp_path):
    fixture_board(ns, monkeypatch, tmp_path)
    c = context(browser, env, PHONE)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    try:
        def boot_without_val(route):
            me = route.fetch().json()
            assert me["features"]["sport_discovery"]
            del me["sports"]["valorant"]
            del me["features"]["new_sports"]["valorant"]
            route.fulfill(json=me)
        page.route("**/api/upgrade/me", boot_without_val, times=1)
        page.goto(env.url + "/#/board")
        page.locator('#hub-sports [data-id="wnba"]').wait_for(timeout=12000)
        tab = page.locator('#hub-sports [data-id="valorant"]')
        assert not tab.count()
        page.evaluate("() => {const now=Date.now; Date.now=()=>now()+62000; document.dispatchEvent(new Event('visibilitychange'))}")
        tab.wait_for(timeout=10000)
        tab.click()
        page.locator('#hub-table tr[data-record]').filter(has_text="Kaito").first.wait_for(timeout=10000)
    finally:
        c.close()


def test_newer_inventory_never_reuses_zero_from_old_board(browser, env, ns, monkeypatch, tmp_path):
    fixture_board(ns, monkeypatch, tmp_path)
    c, page = open_board(browser, env, DESK, "wnba")
    try:
        val = page.locator('#hub-sports [data-id="valorant"]')
        val.wait_for(timeout=10000)
        page.route("**/api/upgrade/board?sport=valorant*", lambda route: route.fulfill(json={"records": [], "feeds": {}}))
        page.locator('#hub-sports [data-id="all"]').click()
        val.wait_for(state="detached", timeout=10000)
        page.wait_for_function("document.querySelector('#hub-sports [data-id=wnba] span')?.textContent.trim().length > 0")
        page.evaluate("() => {const now=Date.now; Date.now=()=>now()+125000;}")
        page.locator('#hub-sports [data-id="wnba"]').click()
        val.wait_for(timeout=10000)
        assert "0" not in val.inner_text()
        assert not page.errors
    finally:
        c.close()


def test_empty_sport_drops_and_returns_with_lines(browser, env, ns, monkeypatch, tmp_path):
    fixture_board(ns, monkeypatch, tmp_path)
    c, page = open_board(browser, env, DESK, "wnba")
    try:
        tab = page.locator('#hub-sports [data-id="wnba"]')
        pattern = "**/api/upgrade/board?sport=wnba*"
        page.route(pattern, lambda route: route.fulfill(json={"records": [], "feeds": {}}))
        page.locator('#hub-board-section [data-hub="refresh"]').first.evaluate("b=>b.click()")
        tab.wait_for(state="detached", timeout=10000)
        assert page.locator('#hub-sports [data-id="all"]').get_attribute('aria-pressed') == 'true'
        page.unroute(pattern)
        page.locator('#hub-board-section [data-hub="refresh"]').first.evaluate("b=>b.click()")
        tab.wait_for(state="visible", timeout=10000)
        assert not page.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_all_lines_board_with_no_forecast_and_model_estimate_rows(browser, env, ns, monkeypatch, tmp_path, size):
    """ns-all-lines-1212: every fresh offer is on the board. An offer with no forecast reads "No forecast" / "Stat not graded"
    (main's ungraded wording), a no-letter forecast reads its side and chance with "Model estimate", a lettered one its letter;
    the cards of each open with no page error and no status words."""
    art = S.artifact(tmp_path)
    lettered = offer(oid="w1", player="Jordan Avery-Holloway")
    estimate = offer(oid="w2", stat="rebounds", line=6.5, player="Sam Reyes", team="CCC", opponent="DDD", teams=["CCC", "DDD"],
                     match="CCC @ DDD")
    bare = offer(oid="w3", stat="assists", line=4.5, player="Riley Moreno-Castellanos")
    other = offer(oid="w4", stat="fantasy_score", label="Fantasy Score", line=30.5, player="Avery Kim")
    S.offers_file(ns.root, "wnba", [lettered, estimate, bare, other])
    S.put(ns.root, S.receipt(lettered, p_over=0.72, inputs_hash="h-w1"))
    S.put(ns.root, S.receipt(estimate, p_over=0.31, inputs_hash="h-w2"))
    monkeypatch.setenv(S.nsp.ARTIFACT_ENV, str(art))
    monkeypatch.setenv(S.member.SNAPSHOT_ENV, "1")
    assert S.member.run(ns.root, sports=["wnba"])["sports"]["wnba"]["rows"] == 4
    monkeypatch.setenv(SW["wnba"], "1")
    c, page = open_board(browser, env, size, "wnba")
    try:
        table = page.locator("#hub-table")
        for name in ("Jordan Avery-Holloway", "Sam Reyes", "Riley Moreno-Castellanos", "Avery Kim"):
            table.locator("tr[data-record]").filter(has_text=name).first.wait_for(timeout=10000)
        row = lambda name: table.locator("tr[data-record]").filter(has_text=name).first.inner_text()
        assert "no forecast" in row("Riley Moreno-Castellanos").casefold() and "%" not in row("Riley Moreno-Castellanos")
        assert "stat not graded" in row("Avery Kim").casefold()
        est = row("Sam Reyes")
        assert "model estimate" in est.casefold() and "69.0%" in est and "under" in est.casefold() and "lean" not in est.casefold()
        text = table.inner_text()
        assert not BAD.search(text), BAD.search(text).group(0)
        no_h_scroll(page)
        shot(page, f"ns-all-lines-board-{size['width']}")
        # a Model estimate row's add button never puts it on a slip (the hub's own refusal; recheck / track refuse it server side)
        action = table.locator("tr[data-record]").filter(has_text="Sam Reyes").locator("button.h-add").first
        assert action.text_content().strip() == "Info"
        action.click()
        page.locator("#hub-card-title").wait_for(timeout=10000)
        assert page.evaluate("+(document.getElementById('hub-slip-count')?.textContent || 0)") == 0
        page.keyboard.press("Escape")
        for name, want in (("Riley Moreno-Castellanos", "no forecast"), ("Sam Reyes", "model estimate")):
            table.locator("tr[data-record]").filter(has_text=name).locator(".h-player").first.click()
            page.locator("#hub-card-title").wait_for(timeout=10000)
            page.wait_for_function("!document.querySelector('#hub-card .h-detail-loading')||!/Loading/.test(document.querySelector('#hub-card .h-detail-loading').textContent)", timeout=10000)
            card = clean(page.locator("#hub-card").inner_text())
            assert name.casefold() in card.casefold() and want in card.casefold() and not BAD.search(card), card[:500]
            assert "view only." in card.casefold()
            no_h_scroll(page)
            shot(page, f"ns-all-lines-card-{name.split()[0].lower()}-{size['width']}")
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
        assert not page.errors, page.errors
    finally:
        c.close()


def test_stalled_board_cannot_block_other_tabs_or_steal_selection(browser, env, ns, monkeypatch, tmp_path):
    fixture_board(ns, monkeypatch, tmp_path)
    c = context(browser, env, PHONE)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.add_init_script("""{
          const real=window.fetch;
          window.fetch=async function(path,opts){
            if(String(path).includes('/board?sport=valorant')&&!window.valReads){
              window.valReads=1;
              await new Promise(resolve=>window.releaseSlow=resolve);
            }
            return real.call(this,path,opts);
          };
        }""")
        page.goto(env.url + "/#/board?sport=all", wait_until="domcontentloaded")
        page.wait_for_function("!!window.releaseSlow", timeout=8000)
        tab = page.locator('#hub-sports [data-id="wnba"]')
        tab.wait_for(timeout=7000)
        page.locator("#hub-table tr[data-record]").filter(has_text="Sam Reyes").first.wait_for(timeout=5000)
        # Reserve the slot while an unknown board is late, without making
        # an empty tab clickable. Ready tabs must stay usable immediately.
        assert page.locator('#hub-sports [data-id="valorant"]').count() == 0
        assert page.locator('#hub-sports button[data-reserving="valorant"]:disabled').count() == 1
        tab.focus()
        page.wait_for_timeout(130)
        assert page.evaluate("document.activeElement?.dataset?.id") == "wnba"
        tab.click()
        page.locator("#hub-table tr[data-record]").filter(has_text="Jordan Avery").first.wait_for(timeout=5000)
        page.evaluate("window.releaseSlow()")
        page.locator('#hub-sports [data-id="valorant"]').wait_for(timeout=9500)
        assert tab.get_attribute("aria-pressed") == "true"
        assert "Kaito" not in page.locator("#hub-table").inner_text()
        assert not errors
    finally:
        c.close()


@pytest.mark.parametrize("result", ["malformed", "503", "wrongSport", "badRow"])
def test_failed_refresh_recovers_without_erasing_fresh_lines(browser, env, ns, monkeypatch, tmp_path, result):
    fixture_board(ns, monkeypatch, tmp_path)
    c, page = open_board(browser, env, DESK, "wnba")
    try:
        requests = []
        def flake(route):
            requests.append(1)
            if len(requests) > 1:
                body = route.fetch(headers={"if-none-match": ""}).json()
                for r in body["records"]:
                    r["player"]["name"] = "Recovered " + r["player"]["name"]
                return route.fulfill(json=body)
            if result == "503":
                return route.fulfill(status=503, json={"error": "board_unavailable"})
            if result == "badRow":
                body = route.fetch(headers={"if-none-match": ""}).json()
                body["records"].insert(0, None)
                return route.fulfill(json=body)
            route.fulfill(json={"sport": "cod", "records": []} if result == "wrongSport" else {"bad": True})
        page.route("**/api/upgrade/board?sport=wnba*", flake)
        with page.expect_response("**/api/upgrade/board?sport=wnba*"):
            page.locator('#hub-board-section [data-hub="refresh"]').first.evaluate("b=>b.click()")
        page.wait_for_timeout(250)
        table = page.locator("#hub-table")
        assert "Sam Reyes" in table.inner_text() and "Jordan Avery" in table.inner_text()
        table.locator("tr[data-record]").filter(has_text="Recovered Sam").first.wait_for(timeout=12000)
        assert page.locator('#hub-sports [data-id="wnba"]').get_attribute("aria-pressed") == "true"
        assert len(requests) == 2 and not page.errors
    finally:
        c.close()


def test_late_inventory_restores_targeted_link(browser, env, ns, monkeypatch, tmp_path):
    fixture_board(ns, monkeypatch, tmp_path)
    c = context(browser, env, PHONE)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    try:
        def delayed(route):
            me = route.fetch().json()
            del me["sports"]["valorant"]
            del me["features"]["new_sports"]["valorant"]
            me["features"]["discovery_pending"] = True
            route.fulfill(json=me)
        page.route("**/api/upgrade/me", delayed, times=1)
        page.goto(env.url + "/#/board?sport=valorant")
        page.locator('#hub-sports [data-id="valorant"][aria-pressed=true]').wait_for(timeout=12000)
        page.locator("#hub-table tr[data-record]").filter(has_text="Kaito").first.wait_for(timeout=5000)
        assert "Sam Reyes" not in page.locator("#hub-table").inner_text()
        assert "sport=valorant" in page.url
    finally:
        c.close()


def test_failed_hint_keeps_recent_positive_inventory(browser, env, ns, monkeypatch, tmp_path):
    fixture_board(ns, monkeypatch, tmp_path)
    c, page = open_board(browser, env, DESK, "wnba")
    try:
        val = page.locator('#hub-sports [data-id="valorant"]')
        val.wait_for(timeout=10000)
        pattern = "**/api/upgrade/sport-lines?sport=valorant*"
        page.route(pattern, lambda r: r.fulfill(status=503, json={"error": "board_unavailable"}))
        with page.expect_response(pattern):
            page.evaluate("() => {const now=Date.now; Date.now=()=>now()+62000; document.dispatchEvent(new Event('visibilitychange'))}")
        page.wait_for_timeout(220)
        val.click(timeout=4500)
        page.locator("#hub-table tr[data-record]").filter(has_text="Kaito").first.wait_for(timeout=5000)
        assert not page.errors
    finally:
        c.close()
