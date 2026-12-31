"""Audit 2026-12-31: a member's own picks of a sport whose rows are marked for research (soccer, hockey, college football), opened after a
reload. They are asked for as the member's own and the server opens them. These tests first expected the check of a generated slip
(automated True), and "Not opened:" for hockey and football: the page refused by the mark research_only alone, which only keeps a row
from Grader's own picks. The server's check of a member's own pick always took these rows. Made-up players only."""
import pytest

import grade_every
import league_ready
import server
from tests.test_every_track_1223_browser import env, find  # noqa: F401
from tests.test_every_track_sports_1223 import every  # noqa: F401
from tests.test_gen_sports_1223 import CLUBS, NAMES
from tests.test_slip_expansion_1126 import exp  # noqa: F401
from tests.test_ui_v3_browser import v3_page
from tests.test_upgrade_browser import browser  # noqa: F401
from tests.test_upgrade_browser import env as page_env  # noqa: F401
from tests.test_workspace_newsports_1211 import SW, ns, offer, publish  # noqa: F401

DESK = {"width": 1440, "height": 900}
OPEN = "#hub-studio-body [data-u=open-entry]"
SAID = "() => [...document.querySelectorAll('.u-toast')].map(t => t.textContent).join('|')"


@pytest.fixture
def opens(monkeypatch):
    league_ready.reset()
    monkeypatch.setattr(server, "PP_OPEN_LINK", True)
    monkeypatch.setattr("league_ready._feeds_due", lambda srv: False)
    monkeypatch.setenv("SCOUT_DRAFT_TERMS", "1")


@pytest.fixture
def newer(ns, every, opens, monkeypatch):  # noqa: F811
    for k in ("SCOUT_GEN_ALL_SPORTS", "SCOUT_WORKSPACE_V2", "SCOUT_SELECTION_PRICE"):
        monkeypatch.setenv(k, "1")
    for sport, stat, line, n in (("nhl", "points", .5, 91001), ("cfb", "rec", 2.5, 92001)):
        rows = [offer(sport, str(n + i), stat=stat, line=line, team=a, team_name=a.title(), opponent=b, teams=[a, b], match=f"{a} @ {b}", player=NAMES[i])
                for i, (a, b) in enumerate(CLUBS[:4])]
        publish(ns, monkeypatch, sport, rows, p_over=.7)
        monkeypatch.setenv(SW[sport], "1")
    yield ns
    grade_every.reset()


def two(p, fx, sport, who):
    """two picks added by hand on the board, then the slip after a reload -> (what the rows say, what Open sent)"""
    p.goto(fx.url + f"/#/board?sport={sport}")
    p.wait_for_selector(f'#hub-rows tr[data-record^="{sport}|"]', timeout=30000)
    for i, name in enumerate(who):
        find(p, name)
        row = p.locator("#hub-rows tr[data-record]", has_text=name)
        row.first.wait_for(timeout=10000)
        p.wait_for_timeout(600)
        row.locator('[data-hub="add"]').first.click()
        p.wait_for_function("n => window.GraderDistinct.legs().length === n", arg=i + 1, timeout=10000)
    rows = p.evaluate("""s => Object.values(ScoutV3.boardRecs()).filter(r => r.sport === s && GraderDistinct.legs().some(l => l.row_id === r.offer.offer_id))
      .map(r => [r.research_only === true, r.slip_ok === true])""", sport)
    p.goto(fx.url + "/#/slips?tab=slip")
    p.wait_for_timeout(2500)                                     # the slip is saved on the account
    p.reload()
    p.wait_for_function("!!window.GraderDistinct && GraderDistinct.legs().length === 2", timeout=30000)
    p.wait_for_selector(OPEN, timeout=25000)
    p.wait_for_timeout(1500)
    with p.expect_request(lambda r: r.url.endswith("/api/upgrade/recheck") and "automated" in r.post_data_json, timeout=15000) as ask:      # Open's own check
        p.locator(OPEN).first.click()
    return rows, ask.value.post_data_json["automated"]


def test_own_soccer_picks_open_after_a_reload(browser, exp, every, opens, monkeypatch):  # noqa: F811
    c, p = v3_page(browser, exp, monkeypatch, "slips", DESK, "dark")
    try:
        rows, sent = two(p, exp, "soccer", ["Soccer Player 0", "Soccer Player 1"])
        assert rows == [[True, True]] * 2, rows                  # marked for research, and a slip pick
        assert sent is False                                     # was True: a soccer slip took the check of a generated one
        p.wait_for_selector("#u-book-open[open]", timeout=10000)
        assert p.locator("#u-book-open a").first.get_attribute("href").startswith("https://app.prizepicks.com/board?projections=")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("sport", ["nhl", "cfb"])
def test_own_picks_of_a_newer_sport_open_after_a_reload(browser, newer, monkeypatch, sport):  # noqa: F811
    c, p = v3_page(browser, newer, monkeypatch, "slips", DESK, "dark")
    try:
        rows, sent = two(p, newer, sport, NAMES[:2])
        assert all(r[0] and not r[1] for r in rows), rows
        assert sent is False                                     # was True, and then "Not opened: This line cannot go on a generated slip right now."
        p.wait_for_selector("#u-book-open[open]", timeout=10000)
        assert p.locator("#u-book-open a").first.get_attribute("href").startswith("https://app.prizepicks.com/board?projections=")
        assert "Not opened" not in p.evaluate(SAID)
        assert not p.errors, p.errors
    finally:
        c.close()
