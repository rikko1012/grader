"""Member price views. Synthetic lines and times with the real app shell."""
from datetime import timedelta
import json
import os
from pathlib import Path

import pytest

from tests.test_edge_truth_1224_browser import aged_doc, edge_page, DESK, NOW, PHONE
from tests.test_hub_shell_browser import market_doc
from tests.test_pickem_ev_browser import ev_on  # noqa: F401
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401


def shot(p, name, size):
    if path := os.environ.get("PG_EDGE_SHOTS"):
        p.screenshot(path=str(Path(path) / f"member-{name}-{size['width']}.png"))


@pytest.mark.parametrize("size", [PHONE, DESK])
def test_no_positive_line_still_offers_read_only_research(browser, env, ev_on, monkeypatch, size):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, size, "/#/ev")
    try:
        p.wait_for_selector("#ev-entry")
        doc = aged_doc(p, 0)
        for r in doc["rows"]:
            r.update(ev=-.03, p_market=.97*r["be"])
        sample = dict(app="underdog", sport="nba", reference_only=True, event="Boston at Charlotte",
                      period_label="Full game", start_utc=(NOW() + timedelta(hours=2)).isoformat(),
                      offer_until=(NOW() + timedelta(minutes=8)).isoformat())
        doc["research_lines"] = [
            dict(sample, player="Mason Ellis", stat_label="Fantasy Score", inventory_only=True, line=33.5,
                 offer_until=(NOW() + timedelta(seconds=20)).isoformat()),
            dict(sample, player="Jordan Howard", stat_label="Assists", line=3.5,
                 comparisons=[dict(label="Alpha", line=4.5, expires_at=sample["offer_until"])]),
            dict(sample, player="Addison Lee", stat_label="3-Pointers", line=2.5),
        ]
        p.mode["ev"] = doc
        p.locator("[data-ev=refresh]").click()
        section = p.get_by_role("region", name="Line research")
        p.wait_for_function("document.querySelector('.ev-explore ol')?.innerText.includes('Mason Ellis')")
        assert "No leg beats the entry" in p.locator("[aria-label='Market priced legs']").inner_text()
        assert p.locator("#hub-ev-body .ev-row").count() == 0
        assert section.locator("[data-ev=add],[data-ev=generate],[data-ev=auto-add]").count() == 0
        assert "Alpha 4.5" in section.inner_text() and "Different book line" in section.inner_text()
        p.get_by_role("button", name="Research", exact=True).click()
        assert p.locator("#ev-research-market").evaluate("el=>document.activeElement===el")
        shot(p, "line-research", size)
        p.locator("#ev-research-market").select_option("Fantasy Score")
        assert "33.5 Fantasy Score" in section.inner_text() and "App scoring rules" in section.inner_text()
        assert "Jordan Howard" not in section.inner_text()
        p.clock.run_for(22000)
        assert "Mason Ellis" not in section.inner_text()
        no_h_scroll(p)
        drawer = p.locator("#hub-ev-body .ev-drawer")
        if not p.locator("#ev-market").is_visible():
            drawer.locator("summary").first.click()
        p.locator("#ev-market").select_option("Assists")
        assert "Jordan Howard" in section.inner_text() and "Addison Lee" not in section.inner_text()
        p.locator('[data-ev=unchip][data-id=market]').click()
        assert "Addison Lee" in section.inner_text()
        p.get_by_role("button", name="Open slip builder").click()
        p.wait_for_selector('#hub-studio-section [data-studio-panel="build"]')
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK])
def test_prices_from_other_sports_are_research_only(browser, env, ev_on, monkeypatch, size):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, size, "/#/ev")
    try:
        p.wait_for_selector("#ev-entry")
        doc = aged_doc(p, 0)
        end = (NOW() + timedelta(seconds=25)).isoformat()
        def example(lg, player, stat, book, kind, over, under):
            return dict(app=doc["app"], sport=lg, reference_only=True, posted_only=True, player=player,
                        stat_label=stat, line=2.5, event="Chicago at Boston", period_label="Full game",
                        start_utc=(NOW() + timedelta(hours=2)).isoformat(), offer_until=end,
                        comparisons=[dict(label=book, line=2.5, kind=kind, over=over, under=under, expires_at=end)])
        doc["research_lines"] = [
            example("nhl", "Mason Ellis", "Shots on goal", "Novig", "ask", .51, .52),
            example("nhl", "Casey Miller", "Blocks", "HotStreak", "multiplier", 1.75, 1.8),
            example("nhl", "Sam Jones", "Assists", "Splash", "chance", .58, .42),
            example("nfl", "Alex Summers", "Receptions", "BetRivers", "decimal", 1.87, 2.05),
        ]
        p.mode["ev"] = doc
        p.locator("[data-ev=refresh]").click()
        section = p.get_by_role("region", name="Line research")
        p.locator("#ev-research-sport").select_option("nfl")
        assert "decimal odds" in section.inner_text() and "2.05" in section.inner_text()
        p.locator("#ev-research-sport").select_option("nhl")
        text = section.inner_text()
        assert "51¢" in text and "1.75×" in text and "58" in text and "Alex Summers" not in text
        assert section.locator("[data-ev=add],[data-ev=generate],[data-ev=auto-add]").count() == 0
        p.get_by_role("button", name="Research", exact=True).click()
        no_h_scroll(p)
        shot(p, "posted", size)
        p.clock.run_for(26000)
        assert "Mason Ellis" not in p.locator("#hub-ev-body").inner_text()
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK])
def test_unfiltered_research_next_and_precise_price_terms(browser, env, ev_on, monkeypatch, size):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, size, "/#/ev")
    try:
        p.wait_for_selector("#ev-entry")
        doc = aged_doc(p, 0)
        r = doc["rows"][0]
        r.update(ev=-.02, stat_label="Pts+Asts")
        r["sources"][0].update(book="fanduel", label="FanDuel", line=r["line"], shifted=False, over=1.884956, under=2.120001)
        r["sources"][1].update(book="unibet_au", label="Unibet (AU)", line=r["line"], shifted=False, over=1.671245, under=2.358)
        sample = dict(app=doc["app"], sport="nba", reference_only=True, event="Boston at Charlotte",
                      period_label="Full game", start_utc=(NOW() + timedelta(hours=2)).isoformat(),
                      offer_until=(NOW() + timedelta(minutes=8)).isoformat())
        labels = ["Fantasy Score", "Assists", "Rebounds", "Points", "3-pointers made", "Pts+Rebs", "Steals", "Blocks"]
        doc.update(rows=[r], rows_total=1, model_only=[], research_lines=[
            dict(sample, player=f"Player {i + 1}", stat_label=label, inventory_only=True, line=i + .5)
            for i, label in enumerate(labels)])
        p.mode["ev"] = doc
        p.locator("[data-ev=refresh]").click()
        section = p.get_by_role("region", name="Line research")
        p.wait_for_function("document.querySelector('.ev-explore ol')?.innerText.includes('Player 1')")
        assert "1 / 2" in section.inner_text() and "Player 8" not in section.inner_text()
        section.get_by_role("button", name="Next").click()
        assert "2 / 2" in section.inner_text() and "Player 8" in section.inner_text()
        assert "Player 1" not in section.inner_text()
        shot(p, "all-markets-paged", size)
        section.get_by_role("button", name="Previous").click()
        assert "1 / 2" in section.inner_text() and "Player 1" in section.inner_text()
        p.locator("#ev-research-market").select_option("Blocks")
        assert "Player 8" in section.inner_text() and not section.locator("nav").count()
        p.locator("[data-ev=evonly]").click()
        p.locator("[data-ev=books]").first.click()
        table = p.locator(".ev-src").first.inner_text()
        assert "1.884956" in table and "2.120001" in table
        assert "unavailable in the US" in table and "1.671245" not in table
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def near_sheet():
    d = market_doc(empty=True)
    nba = d["sports"]["nba"]
    nba["arb_window"] = dict(lines=34, met=22, limit_s=300, freshest_s=20, median_s=170)
    nba["closest_pairs"] = []
    for player, stat, line in (("Cameron Lewis", "Rebounds", 6.5), ("Alex Fox", "Assists", 4.5),
                               ("Morgan Bailey", "Points", 21.5)):
        pair = market_doc()["sports"]["nba"]["arbitrage"][0]
        pair.update(player=player, stat_label=stat, line=line, event="Boston at Charlotte",
                    margin_pct=-2.503, reference_only=True, reason="below_cost")
        for leg, odds, american in zip(pair["legs"], (1.94, 1.96), ("-106", "-104")):
            leg.update(odds=odds, american=american)
        nba["closest_pairs"].append(pair)
    return d


def test_direct_member_prices_preserve_the_exact_us_line(browser, env, ev_on, monkeypatch, size=DESK):  # noqa: F811
    import workspace_market_research as research
    from tests.test_posted_prices_1226 import T, direct_fixture
    c, p = edge_page(browser, env, monkeypatch, size, "/#/ev")
    try:
        p.wait_for_selector("#ev-entry")
        doc = aged_doc(p, 0)
        for provider in ("FANDUEL", "BETRIVERS", "BOVADA", "UNIBET_AU", "POINTSBET_AU"):
            monkeypatch.setenv("SCOUT_BOOK_" + provider, "1")
        tick = NOW()
        end = (tick + timedelta(seconds=30)).isoformat()
        start = (tick + timedelta(hours=2)).isoformat()
        doc.update(rows=[], model_only=[], research_lines=[], plays={"prizepicks": 0, "underdog": 0})
        for sport, book, player, stat, line in (
                ("nba", "bovada", "Alex Carter", "Points", 22.5),
                ("nba", "fanduel", "Jordan King", "Rebounds", 8.5),
                ("nfl", "bovada", "Casey Miller", "Receptions", 4.5),
                ("nba", "unibet_au", "Hidden source", "Points", 12.5)):
            app, quote, snap = direct_fixture(sport, book)
            for row in (app, quote):
                row["player"]["name"] = player
                row["market"].update(stat=stat.lower(), stat_label=stat)
                row["offer"]["line"] = line
                o = row["offer"]
                snap["index"][o["platform"], o["offer_id"]].update(l=line, st=stat.lower())
            books = research.direct_books(sport)
            assert "unibet_au" not in books and "pointsbet_au" not in books
            idx = research.direct_index(sport, [app, quote], snap, {}, T, books)
            x = snap["index"]["underdog", app["offer"]["offer_id"]]
            got = research.direct_prices(sport, app, x, idx, [], T, books)
            if book == "unibet_au":
                assert not got
                continue
            q, = got
            assert q["line"] == app["offer"]["line"] == quote["offer"]["line"] == line
            assert (q["over"], q["under"]) == (quote["offer"]["over"]["price"], quote["offer"]["under"]["price"])
            # Align the static provider fixture with the browser's clock.
            leg = dict(app=doc["app"], sport=sport, player=player, stat_label=stat, line=line, event=app["event"]["label"],
                       period_label="Full game", start_utc=start, offer_until=end,
                       _posted=[dict(q, seen_at=tick.isoformat(), expires_at=end)])
            doc["research_lines"].append(research.reference(leg, None, {}, tick.timestamp(), {}))
        p.mode["ev"] = doc
        p.locator("[data-ev=refresh]").click()
        market = p.get_by_role("region", name="Line research")
        market.get_by_text("Alex Carter").wait_for()
        p.get_by_role("button", name="Research", exact=True).click()
        text = market.inner_text()
        for expected in ("22.5 Points", "8.5 Rebounds", "4.5 Receptions", "FanDuel", "Bovada",
                         "Over 1.91 / Under 1.93", "Settlement rules unverified", "Active roster may count without a snap"):
            assert expected in text, text
        assert "Hidden source" not in text and "Unibet" not in text
        assert not market.locator("[data-ev=add],[data-ev=generate],[data-ev=auto-add]").count()
        assert not p.locator("#hub-ev-body .ev-row").count()
        no_h_scroll(p)
        shot(p, "direct-prices", size)
        p.clock.run_for(32000)
        assert "Alex Carter" not in p.locator("#hub-ev-body").inner_text()
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK])
def test_explore_matched_prices_without_promoting_them_to_pairs(browser, env, monkeypatch, size):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, size, "/#/arb", sheet=near_sheet())
    try:
        group = p.get_by_role("region", name="Closest matched prices")
        group.wait_for()
        assert p.get_by_role("button", name="Generate best paired slips").is_disabled()
        assert "Cameron Lewis" in group.inner_text() and "Alex Fox" in group.inner_text()
        assert group.locator("[data-hub=price-draft]").count() == 0
        p.locator("#hub-mt-stat").select_option("Rebounds")
        assert "Cameron Lewis" in group.inner_text() and "Alex Fox" not in group.inner_text()
        assert "Over 6.5" in group.inner_text() and "Under 6.5" in group.inner_text()
        no_h_scroll(p)
        shot(p, "matched-prices", size)
        p.locator("#hub-mt-stat").select_option("all")
        p.get_by_role("button", name="Compare lines", exact=True).click()
        assert group.locator("h3").evaluate("el=>el===document.activeElement")
        shot(p, "comparisons", size)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK])
def test_pair_expires_while_stake_has_focus(browser, env, monkeypatch, size):  # noqa: F811
    d = market_doc()
    pair = d["sports"]["nba"]["arbitrage"][0]
    pair["leg_id"] = "nba|game|center|points|full_game|24.5"
    pair["lock_utc"] = (NOW() + timedelta(seconds=20)).isoformat()
    c, p = edge_page(browser, env, monkeypatch, size, "/#/arb", sheet=d)
    try:
        button = p.get_by_role("button", name="Generate best paired slips")
        button.wait_for()
        assert button.is_enabled()
        p.locator("#hub-mt-stake").fill("73.82")
        p.clock.run_for(22000)
        assert button.is_disabled()
        assert not p.locator("#hub-market-results .h-pc-arbs").count()
        assert not p.locator("#hub-market-results [data-hub=price-draft-copy]").count()
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_other_app_has_a_real_path_and_rechecks_revision_before_copy(browser, env, ev_on, monkeypatch):  # noqa: F811
    import workspace_auto
    legs = [dict(sport="nba", book="underdog", row_id=rid, player=name, line=20.5, side="over",
                 event=event, start_utc=(NOW() + timedelta(hours=2)).isoformat(), stat_label="Points",
                 period_label="Full game", p_market=.59, ev=.1, books_label="2 books", revision="earlier")
            for rid, name, event in [("a", "Player One", "A at B"), ("b", "Player Two", "C at D")]]
    slip = dict(platform="underdog", entry_type="standard", n=2, legs=legs, expires_at=(NOW()+timedelta(seconds=30)).isoformat())
    entry = dict(app="underdog", entry="standard", entry_label="Standard", n=2, break_even=.535, positive_legs=2, slips=[slip])
    auto = dict(version="auto-1", arb=None, ev=dict(state="ok", entries=[entry], sports=["nba"], books=[], priced_legs=2))
    monkeypatch.setattr(workspace_auto, "serve", lambda *a, **kw: (200, json.dumps(auto).encode()))
    c, p = edge_page(browser, env, monkeypatch, PHONE, "/#/ev")
    try:
        p.wait_for_selector("#ev-entry")
        p.locator('[data-ev=app][data-id=prizepicks]').click()
        link = p.get_by_role("button", name="View 1 Underdog slip")
        link.wait_for()
        d = aged_doc(p, 0)
        d["rows"][0].update(key="nba|underdog|a", revision="new", side="over", line=20.5)
        p.mode["ev"] = d
        link.click()
        p.wait_for_selector(".ev-ready-card")
        p.wait_for_function("document.activeElement.dataset.ev==='auto-add'")
        assert p.locator('[data-ev=app][data-id=underdog]').get_attribute("aria-pressed") == "true"
        p.locator('[data-ev=auto-copy]').first.click()
        p.wait_for_function("document.querySelector('.ev-ready-card [role=status]')?.textContent.includes('changed')")
        p.clock.run_for(31000)
        assert not p.locator(".ev-ready-card").count()
        assert not p.locator("[data-ev=ready]").count()
        assert not p.errors, p.errors
    finally:
        c.close()
