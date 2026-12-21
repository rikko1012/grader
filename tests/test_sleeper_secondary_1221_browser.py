"""A book can offer both ordinary board lines and view-only prices, even in one league."""
import time
from datetime import datetime

import pytest

from sports.tests import test_new_sports_member_1211 as fixtures
from tests.test_exchange_filters_1221_browser import choose, isolate_prices, price, supply  # noqa: F401
from tests.test_iphone_welcome_member_browser import APPS, ROW, phone, settled, shot  # noqa: F401
from tests.test_phase4_browser import offer, sleeper  # noqa: F401
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_workspace_newsports_1211 import SW, ns, offer as league_offer, publish  # noqa: F401
from tests.workspace_other_fixture import market, quote

pytestmark = pytest.mark.usefixtures("isolate_prices")

COVERAGE = '[data-cov-id="sleeper"]'
NOTICE = "#hub-health .h-extra-state"
QUOTE = ROW + ".h-comparison-offer"
BUTTON = APPS + '[data-id="sleeper"]'


def setup_nba(env, sleeper, monkeypatch, *, life=300):
    """Exercise both real member response paths. The extra comparison is for a distinct stat."""
    monkeypatch.setenv("SCOUT_DFS_SLEEPER", "1")
    monkeypatch.setenv("SCOUT_BOOK_LINES", "1")
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "1")
    doc = env.sports.boards["nba"][0]
    start = datetime.fromisoformat(doc["events"]["nba:espn:1"]["start_utc"].replace("Z", "+00:00")).timestamp()
    doc["stats"]["pra"] = "Pts+Rebs+Asts"
    doc["markets"].append(market("nba", "nba:espn:1", "nba:player:espn:302", "Jay Brown", "F", "BOS",
                                 "nba:team:espn:BOS", "pra", [quote("prizepicks", "pp:880", 36.5)]))
    row = offer("Reed Lean", "CHI", 6.5, stat="assists", period="game", sid="31")
    row.update(sport="nba", raw_stat="assists")
    sleeper.update(at=time.time(), offers=[row])
    now = time.time()
    q = price("nba", "Jay Brown", ["NYK", "BOS"], start, now-1, life=life, stat="pra", line=35.5,
              book="sleeper", kind="multiplier", over=1.84, under=None, source_id="combo")
    supply(monkeypatch, [q])
    return q


def coverage(p):
    p.evaluate("location.hash='#/books'")
    row = p.locator(COVERAGE)
    row.wait_for()
    return row


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_same_sport_sleeper_mixed_prices(phone, env, sleeper, monkeypatch, width):
    setup_nba(env, sleeper, monkeypatch)
    theme = "dark" if width == 390 else "light"
    p = phone("/#/board?sport=nba", width=width, setup=lambda pg: pg.emulate_media(color_scheme=theme))
    settled(p, "nba")
    assert not p.locator(QUOTE).count()
    choose(p, "sleeper")
    p.wait_for_selector(QUOTE)
    p.wait_for_selector(ROW + ":not(.h-comparison-offer)")
    assert p.locator(ROW).count() == 2
    primary, comparison = p.locator(ROW + ":not(.h-comparison-offer)"), p.locator(QUOTE)
    assert "Reed Lean" in primary.inner_text()
    assert "58.0%" in primary.inner_text()
    assert "Jay Brown" in comparison.inner_text()
    assert "1.84x" in comparison.inner_text() and "View only" in comparison.inner_text()
    assert "58.0%" not in comparison.inner_text() and "Stake" not in comparison.inner_text()
    assert "1 view-only comparison" in p.locator(NOTICE + " summary").inner_text()
    no_h_scroll(p)
    shot(p, f"sleeper-mixed-nba-{width}")
    p.locator(NOTICE + " summary").click()
    assert "no grade or stake" in p.locator(NOTICE).inner_text()
    assert not p.evaluate("GraderBell().records.some(r=>r.comparison_only)")
    p.locator(NOTICE + " summary").click()
    comparison.evaluate("x=>x.scrollIntoView({block:'center'})")
    shot(p, f"sleeper-rows-{width}")
    comparison.locator(".h-player").click()
    dlg = p.locator('dialog[open][data-kind="contract"]')
    dlg.wait_for()
    assert "1.84x" in dlg.inner_text() and "Side multiplier" in dlg.inner_text()
    assert dlg.locator(".rx-exchange>div").count() == 1
    assert not dlg.locator("[data-hub=add]").count()
    assert p.locator("#hub-slip-count").text_content() == "0"
    p.keyboard.press("Escape")
    row = coverage(p)
    assert row.locator(".h-cov-n b").inner_text() == "2"
    assert "1 view-only comparison" in row.inner_text()
    assert "Grades on eligible lines" in row.inner_text()
    assert "Research only" in row.inner_text()
    row.scroll_into_view_if_needed()
    shot(p, f"sleeper-mixed-coverage-{width}")
    no_h_scroll(p)
    assert not p.errors


def test_expired_quote_drops_while_sheet_is_open_but_primary_stays(phone, env, sleeper, monkeypatch):
    setup_nba(env, sleeper, monkeypatch, life=24)
    p = phone("/#/board?sport=nba", setup=lambda pg: pg.clock.install())
    settled(p, "nba")
    choose(p, "sleeper")
    p.wait_for_selector(ROW + ":not(.h-comparison-offer)")
    p.locator(QUOTE + " .h-player").click()
    p.wait_for_selector("dialog[open] .rx-exchange")
    p.clock.fast_forward(25000)
    p.wait_for_selector(QUOTE, state="detached")
    assert "Quote unavailable" in p.locator("dialog[open]").inner_text()
    assert "1.84x" not in p.locator("dialog[open]").inner_text()
    p.keyboard.press("Escape")
    assert p.locator(ROW).count() == 1 and "Reed Lean" in p.locator(ROW).inner_text()
    assert "comparison" not in p.locator(NOTICE + " summary").inner_text()
    assert "Graded with the same model" in p.locator(NOTICE).text_content()
    assert p.locator(BUTTON).get_attribute("aria-pressed") == "true"
    assert not p.errors


@pytest.mark.parametrize("enabled", [True, False])
def test_unavailable_comparisons_leave_primary_coverage_alone(phone, env, sleeper, monkeypatch, enabled):
    q = setup_nba(env, sleeper, monkeypatch)
    if enabled:
        supply(monkeypatch, [dict(q, seen=time.time()-901), dict(q, source_id="empty", over=None, under=None),
                             dict(q, source_id="closed", closed=True)])
    else:
        monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "0")
    p = phone("/#/board?sport=nba")
    settled(p, "nba")
    choose(p, "sleeper")
    p.wait_for_selector(ROW + ":not(.h-comparison-offer)")
    assert not p.locator(QUOTE).count()
    assert "view-only comparison" not in p.locator(NOTICE).text_content()
    row = coverage(p)
    assert row.locator(".h-cov-n b").inner_text() == "1" and "comparison" not in row.inner_text()
    assert row.locator(".h-cov-tag").inner_text() == "Graded"
    assert not p.errors


def test_held_sleeper_line_stays_held_beside_a_comparison(phone, env, sleeper, monkeypatch):
    setup_nba(env, sleeper, monkeypatch)
    for side in ("over", "under"):
        sleeper["offers"][0][side]["payout"] = 1.35
    p = phone("/#/board?sport=nba", width=320)
    settled(p, "nba")
    choose(p, "sleeper")
    primary = p.locator(ROW + ":not(.h-comparison-offer)")
    primary.wait_for()
    assert "Reed Lean" in primary.inner_text() and "Stake" not in primary.inner_text()
    assert "Priced far from even" in primary.inner_text()
    assert "1.84x" in p.locator(QUOTE).inner_text()
    assert "Check each line for its grade or hold" in p.locator(NOTICE).text_content()
    assert "Graded with the same model" not in p.locator(NOTICE).text_content()
    no_h_scroll(p)
    assert not p.errors


def test_tools_apply_only_to_the_eligible_part_of_a_mixed_sportsbook(phone, env, sleeper, monkeypatch):
    combo = setup_nba(env, sleeper, monkeypatch)
    for key in ("SCOUT_BOOK_FANDUEL", "SCOUT_MARKET_TOOLS"):
        monkeypatch.setenv(key, "1")
    supply(monkeypatch, [price("nba", "Karl Anders", ["NYK", "BOS"], combo["start"], time.time()-1,
                               line=22.5, book="fanduel", kind="decimal", over=1.80, under=2.10)])

    def setup(p):
        p.route("**/api/upgrade/book-lines", lambda r: r.fulfill(json={
            "books": {"fanduel": {"nba": 1}},
            "about": {"fanduel": {"group": "sportsbook", "priced": ["nba"]}},
        }))

    p = phone("/#/board?sport=nba", width=320, setup=setup)
    settled(p, "nba")
    p.evaluate("location.hash='#/books'")
    row = p.locator('[data-cov-id="fanduel"]')
    row.wait_for()
    assert row.locator(".h-cov-n b").inner_text() == "2"
    assert "1 view-only comparison" in row.inner_text()
    assert "EV · Arbitrage · eligible lines only" in row.inner_text()
    no_h_scroll(p)
    assert not p.errors


@pytest.mark.parametrize(("sport", "stat", "line"), [
    ("cbb", "points", 15.5), ("cfb", "pass_yds", 245.5), ("nhl", "shots_on_goal", 2.5)
])
def test_one_league_of_each_type(phone, env, sleeper, ns, monkeypatch, sport, stat, line):
    setup_nba(env, sleeper, monkeypatch)
    if sport == "nhl":
        # The generic member fixture uses ESPN. Hockey's authoritative IDs are NHL.
        original = fixtures.proof

        def hockey(o):
            return dict(original(o), source="nhl", player_id="nhl:nhl:P-101", event_id="nhl:nhl:E-101")

        monkeypatch.setattr(fixtures, "proof", hockey)
    base = league_offer(sport, "101", stat=stat, line=line, player="Jordan Avery")
    publish(ns, monkeypatch, sport, [base])
    monkeypatch.setenv(SW[sport], "1")
    start = datetime.fromisoformat(base["start"].replace("Z", "+00:00")).timestamp()
    supply(monkeypatch, [price(sport, "Jordan Avery", ["AAA", "BBB"], start, time.time()-1, stat=stat,
                               line=line, book="sleeper", kind="multiplier", over=None, under=1.79)])
    calls = []
    p = phone("/#/board?sport=" + sport, setup=lambda pg: pg.on("request", lambda r: calls.append(r.url)))
    settled(p, sport)
    choose(p, "sleeper")
    p.wait_for_selector(QUOTE)
    assert "1.79x" in p.locator(QUOTE).inner_text()
    assert not p.locator(NOTICE).count()
    assert not any("/api/upgrade/book-board?" in path for path in calls)
    row = coverage(p)
    assert row.locator(".h-cov-n b").inner_text() == "2"
    assert "1 view-only comparison" in row.inner_text()
    assert row.locator(".h-cov-tag").inner_text() == "Grades on eligible lines · NBA"
    assert sport.upper() in row.inner_text()
    no_h_scroll(p)
    assert not p.errors
