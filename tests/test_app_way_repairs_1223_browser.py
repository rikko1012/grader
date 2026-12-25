"""What the independent check of the app's feel found on Dec 23, in a real WebKit (fixture data, real Handler):
the sport that was tapped keeps its place while its board loads; Line moves and Lines differ list lines also after Community; a card opens in its
finished layout and nothing on it moves when the detail comes; in the app old lines cannot be added and say which sport is behind; a release (the
proxy's own page on every address) is not "Offline"."""
import re

import pytest

from tests.test_app_frame_1222_browser import webkit, APP, SAFARI  # noqa: F401
from tests.test_app_native_1223_browser import phone, Boards, quiet, seconds, minutes, ROWS, LINE  # noqa: F401
from tests.test_ui_v3_board_browser import ROW
from tests.test_upgrade_browser import env  # noqa: F401

STRIP = "[...document.querySelectorAll('#hub-sports button')].map(b => b.dataset.id || '~' + b.dataset.reserving)"
LIT = "[...document.querySelectorAll('#hub-sports [aria-pressed=\"true\"]')].map(b => b.dataset.id)"
VIEW = "(document.querySelector('.rx-bar [data-rx=pane][aria-pressed=\"true\"]') || {dataset: {}}).dataset.rid"


@pytest.mark.parametrize("ua", [APP, SAFARI], ids=["app", "site"])
def test_the_tapped_sport_keeps_its_place_while_its_board_loads(phone, ua):
    held = []

    def setup(p):
        p.held = False
        p.route("**/api/upgrade/board?sport=nfl", lambda route: held.append(route) if p.held else route.fallback())
    p = phone("/#/board?sport=nba", setup=setup, ua=ua)
    p.wait_for_selector('#hub-sports [data-id="nfl"]')
    p.held = True
    p.locator('#hub-sports [data-id="nfl"]').first.click()
    p.wait_for_timeout(600)
    assert held, "the board of the tapped sport is still on its way"
    assert p.evaluate(LIT) == ["nfl"] and "nfl" in p.evaluate(STRIP)
    before = p.evaluate(STRIP)
    for r in held:
        r.fallback()
    p.wait_for_selector('#hub-rows>tr[data-record^="nfl|"]')
    assert p.evaluate(LIT) == ["nfl"] and p.evaluate(STRIP).index("nfl") == before.index("nfl") and not p.errors


@pytest.mark.parametrize("tool,button", [("moves", "#hub-movedOnly"), ("differ", "#hub-diff")])
def test_line_moves_and_lines_differ_list_lines_after_community(phone, monkeypatch, tool, button):
    monkeypatch.setenv("SCOUT_COMMUNITY_SLIPS", "1")
    p = phone("/#/board?sport=nba")
    p.locator(".rx-tabs [data-rid=community]").dispatch_event("click")
    p.wait_for_function(f"{VIEW} === 'community'")
    p.locator('.sc-v3-tabs [data-v3-nav="edge"]').click()
    p.locator(f'.sc-v3-edge [data-v3-edge="{tool}"]').first.click()
    p.wait_for_function(f"document.querySelector('{button}').getAttribute('aria-pressed') === 'true'")
    assert p.evaluate(VIEW) == "board" and p.locator("#hub-board-section").is_visible()
    p.locator('.sc-v3-tabs [data-v3-nav="board"]').click()
    p.wait_for_timeout(300)
    assert p.evaluate(VIEW) == "board" and not p.errors


LOOK = """() => { const b = document.querySelector('#hub-detail'), q = s => b.querySelector(s), y = s => { const n = q(s); return n && n.getClientRects().length ? Math.round(n.getBoundingClientRect().top) : null; };
  const f = q('.h-card-head .u-face, .h-card-head .v3p-avatar'), h = q('.h-card-head h3');
  return {name: getComputedStyle(h).fontSize, at: y('.h-card-head h3'), face: Math.round(f.getBoundingClientRect().width), banner: y('.v3p-match'), pick: y('.v3p-sel3'), words: q('.v3p-sel3') && q('.v3p-sel3').textContent,
    chance: y('.h-dec-chance > b'), pct: q('.h-dec-chance > b') && q('.h-dec-chance > b').textContent.trim(), add: y('#hub-decision [data-hub="detail-add"]')}; }"""


@pytest.mark.parametrize("ua", [APP, SAFARI], ids=["app", "site"])
@pytest.mark.parametrize("sport", ["nba", "cs2", "lol"])
def test_a_card_opens_in_its_finished_layout(phone, ua, sport):
    held = []
    p = phone(f"/#/board?sport={sport}", ua=ua, setup=lambda p: p.route("**/api/upgrade/line?*", lambda route: held.append(route)))
    p.locator(ROW + " .h-player").first.click()
    p.wait_for_selector("#hub-detail .v3p-c2.is-loading")
    p.wait_for_timeout(900)                                                  # it has slid in, and the match odds are here
    first = p.evaluate(LOOK)
    assert held and first["banner"] and first["pick"] and first["add"], first
    p.unroute("**/api/upgrade/line?*")
    for r in held:
        r.fallback()
    p.wait_for_selector("#hub-detail .v3p-c2:not(.is-loading)")
    p.wait_for_timeout(500)
    done = p.evaluate(LOOK)
    for k in ("name", "face", "words", "pct"):
        assert first[k] == done[k], (k, first, done)
    for k in ("at", "banner", "pick", "chance", "add"):
        assert abs(first[k] - done[k]) <= 24, (k, first, done)
    assert not p.errors


ADD = '#hub-rows>tr[data-record^="nba|"] .h-add'


@pytest.mark.parametrize("how", ["lost", "gate"])
def test_old_lines_cannot_be_added(phone, how):
    b = Boards()
    p = phone("/#/board?sport=nba", setup=b)
    rows = p.evaluate(ROWS)
    assert rows and p.locator(ADD).first.is_enabled()
    b.mode = how
    minutes(p, 2.5)
    assert p.evaluate(ROWS) == rows                                           # a short loss: nothing goes away
    if how == "lost":
        assert p.locator(ADD).first.is_enabled()
    else:                                                                     # the proxy's page is a failed read (Dec 25), as on the site: it is said, and nothing is added until a board comes
        assert "NBA did not refresh. You see the last lines we have." in " ".join(p.locator("#hub-sources").inner_text().split()) and p.locator(ADD).first.is_disabled()
    for _ in range(40):                                                       # four minutes after the last real answer, at the page's next question
        seconds(p, 6)
        n = p.locator(ADD)
        if not n.count() or n.first.is_disabled():
            break
    else:
        raise AssertionError("lines older than six minutes can still be added")
    assert "Offline" not in p.evaluate(LINE)
    b.mode = "ok"
    minutes(p, 2)
    p.wait_for_function(f"(document.querySelector('{ADD}') || {{disabled: true}}).disabled === false")
    assert p.evaluate(ROWS) == rows and not p.evaluate(LINE) and not p.errors


def test_all_says_which_sport_is_behind(phone):
    b, lost = Boards(), {"on": False}
    p = phone("/#/board", setup=b)
    quiet(p, b, 2)
    p.wait_for_function("document.querySelector('#hub-sports [data-id=\"nba\"]') && !document.querySelector('#hub-sports [data-reserving]')")
    assert len(p.evaluate("[...document.querySelectorAll('#hub-sports [data-id]')].map(n => n.dataset.id)")) > 2
    p.route("**/api/upgrade/board?sport=nba", lambda route: route.abort("connectionrefused") if lost["on"] else route.fallback())
    lost["on"] = True
    said = ""
    for _ in range(45):
        seconds(p, 6)
        said = p.evaluate(LINE)
        if said:
            break
    assert re.match(r"^NBA lines from \d+:\d\d\s[AP]M$", said), said
    lost["on"] = False
    minutes(p, 2.5)
    p.wait_for_function(f"!{LINE}")
    assert not p.errors


def test_a_release_is_not_offline(phone):
    b = Boards()
    p = phone("/#/board?sport=nba", setup=b)
    rows, said = p.evaluate(ROWS), []
    p.route("**/*", lambda route: route.fallback() if b.mode == "ok" else route.fulfill(status=502, content_type="text/html", body="<h1>Bad Gateway</h1>"))
    b.mode, b.asked = "gate", []
    p.locator("#u-hub .h-refresh").first.dispatch_event("click")
    for _ in range(10):
        seconds(p, 3)
        said.append((p.evaluate(LINE), p.evaluate("(document.querySelector('.af-say') || {}).textContent || ''")))
    assert p.evaluate(ROWS) == rows and not any("Offline" in a or c for a, c in said), said
    b.mode = "ok"
    p.locator("#u-hub .h-refresh").first.dispatch_event("click")
    p.wait_for_timeout(500)
    assert p.evaluate(ROWS) == rows and not p.evaluate(LINE) and not p.errors
