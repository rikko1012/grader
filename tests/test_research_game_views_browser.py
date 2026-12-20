"""Games tab integration through the real local handler and the actual cached enrichment.

Only upstream cuts are fixtures. No public requests, real accounts or wagers.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path

import pytest

import research_games
import team_odds
import workspace_sports
from sports import game_books
from tests.test_build_modes_browser import fx, names, pressed  # noqa: F401
from tests.test_expansion_main_board import source
from tests.test_research_games_1220 import fixture as summary_fixture
from tests.test_research_views_browser import select_view
from tests.test_ui_v3_board_browser import ROW, open_board
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401


SIZES = pytest.mark.parametrize("width", [390, 1280])
NBA = '.rx-game[data-event="nba|nba:espn:1"]'
OTHER = '.rx-game[data-event="nba|nba:espn:2"]'
SOCCER = '.rx-game[data-event="soccer|soccer:event:1"]'


def shots(page, node, name):
    if os.environ.get("GAME_VIEW_SHOTS"):
        root = Path(os.environ["GAME_VIEW_SHOTS"])
        root.mkdir(parents=True, exist_ok=True)
        if node.evaluate("el=>el.offsetHeight") < page.viewport_size["height"]:
            node.screenshot(path=str(root / f"{name}-{page.viewport_size['width']}.png"))
        else:
            node.evaluate("el=>el.scrollIntoView({block:'start',behavior:'instant'})")
            page.screenshot(path=str(root / f"{name}-{page.viewport_size['width']}.png"))


def residents(monkeypatch, stale=False, drift=False, short=False):
    monkeypatch.setenv("SCOUT_TEAM_ODDS", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_BUILD_MODES", "1")
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("AUTOBUILD_LOG", "0")
    monkeypatch.setattr(research_games, "_PREVIOUS", research_games.OrderedDict())
    monkeypatch.setattr(research_games, "_CUTS", {})
    soccer = source("soccer")
    call = workspace_sports.call

    def from_fixture(srv, path, query=None, **kw):
        if path == "/api/sports/expansion/board" and query.get("sport") == "soccer":
            return soccer, None
        return call(srv, path, query, **kw)

    monkeypatch.setattr(workspace_sports, "call", from_fixture)
    now = datetime.now(timezone.utc)

    def iso(seconds):
        return (now + timedelta(seconds=seconds)).isoformat(timespec="seconds").replace("+00:00", "Z")

    def primary(a, b, prices, **more):
        return {"teams": [a, b], "prices": prices, "kind": "american", "source": "DraftKings",
                "seen_at": iso(-60), "expires_at": iso(-1 if stale else 220), **more}

    # Explicitly bind the repository's ESPN market schema to this test's synthetic fixture.
    summary = summary_fixture("nba")
    summary["header"]["id"] = "1"
    competition = summary["header"]["competitions"][0]
    competition.update(id="1", date=iso(10800))
    for t in competition["competitors"]:
        t["team"]["displayName"] = "NYK" if t["homeAway"] == "away" else "BOS"
    event = game_books.parse_summary(summary)
    event["seen_at"] = iso(-60)
    away, home = event["winner_team_ids"]
    prior = [{"away_id": away, "home_id": home, "away_score": 105 + gap, "home_score": 105,
              "start": iso(-86400 * day), "fetched_at": iso(6000 - 86400 * day)}
             for day, gap in enumerate([3, 10, -5, 2, -3, 4, 5, 1, 4, -1], start=2)]
    event["recent_form"] = game_books.recent_form(prior, event, event["seen_at"])
    extras = {
        ("ws_game_books", "nba"): {"league": "nba", "observed_at": iso(-25), "source": "ESPN", "events": [event]},
        ("winner_games", "soccer"): {"league": "soccer", "games": [{
            "id": "fixture:1", "teams": ["Test Opponent", "Draw", "Example FC"], "start": iso(10800),
            "seen_at": iso(-60), "quotes": [
                {"source": "DraftKings", "kind": "american", "prices": [150, 210, 242]},
                {"source": "BetRivers", "kind": "american", "prices": [160, 214, 232], "seen_at": iso(-40)},
                {"source": "Expired", "kind": "american", "prices": [910, 920, 930], "seen_at": iso(-305)}]}]},
    }
    cuts = {"nba": {"nba:espn:1": primary("NYK", "BOS", [130, -154]),
                    "nba:espn:2": primary("CHI", "MIA", [310, -419], expires_at=iso(-1))},
            "soccer": {"soccer:event:1": primary("Example FC", "Test Opponent", [242, 150], draw=210)}}

    def shared(srv, sport, snapshot, record):
        def save(key, body):
            return srv.shared(key, lambda: (200, json.dumps(body).encode()), ttl=35)

        for key, extra in extras.items():
            if key[1] == sport:
                save(key, extra)
        if short and sport == "nba":
            cuts[sport]["nba:espn:1"]["expires_at"] = (datetime.now(timezone.utc) + timedelta(seconds=7)).isoformat()
        status, raw = save(("ws_team_odds", sport), {"sport": sport, "events": cuts.get(sport, {})})
        if drift and sport == "nba":
            # The card's primary request and the subsequent shared cut can straddle an update.
            data = json.loads(raw)
            data["events"]["nba:espn:1"]["prices"] = [140, -165]
            return 200, json.dumps(data).encode()
        return status, raw

    monkeypatch.setattr(team_odds, "shared", shared)


def open_games(browser, env, monkeypatch, width, sport="nba", **options):
    residents(monkeypatch, **options)
    size = {"width": width, "height": 844}
    ctx, page = open_board(browser, env, monkeypatch, "/#all-sports", size, "dark" if width < 600 else "light")
    page.set_default_timeout(7500)
    page.wait_for_selector(".rx-bar")
    tab = page.locator(f"#hub-sports [data-hub=sport][data-id={sport}]")
    tab.click()
    page.wait_for_function("sport=>document.documentElement.dataset.scSport===sport", arg=sport)
    page.wait_for_selector(ROW)
    page.wait_for_selector(".rx-bar")
    select_view(page, "games")
    page.wait_for_selector(".rx-game")
    return ctx, page


def fit(page, card):
    no_h_scroll(page)
    assert card.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    assert not page.errors
    assert all(x not in card.inner_text() for x in ("NaN", "undefined", "Infinity"))


@SIZES
def test_nba_label_recent_results_market_and_exact_props_link(browser, env, monkeypatch, width):
    ctx, page = open_games(browser, env, monkeypatch, width)
    try:
        card = page.locator(NBA)
        card.locator(".rx-external").wait_for()
        info = card.locator(".rx-external").inner_text()
        assert "ESPN matchup predictor" in info and "46.2%" in info and "53.8%" in info
        assert "6.3% EV" in info and "before fees" in info
        assert "DraftKings" in card.locator(".rx-money").inner_text()
        margins = card.locator(".rx-spark")
        assert margins.count() == 2 and margins.first.locator("i").count() == 10
        assert "3, 10, -5" in margins.first.get_attribute("aria-label")
        assert "-3, -10, 5" in margins.last.get_attribute("aria-label")
        assert "W2" in card.inner_text() and "L2" in card.inner_text()
        assert not page.locator(OTHER + " .rx-external," + OTHER + " .rx-money").count()
        card.locator(".rx-booklist summary").click()
        detail = card.locator(".rx-market-detail").inner_text()
        assert "227.5" in detail and "-115" in detail and "-106" in detail
        fit(page, card)
        shots(page, card, "nba-games")
        card.locator("[data-hub=game-board]").click()
        page.locator(ROW).first.wait_for()
        players = " ".join(page.locator(ROW).all_inner_texts())
        assert "Karl Anders" in players and "Jay Brown" in players, players
        assert "Alex Hold" not in players and "Reed Lean" not in players
        assert not page.errors
    finally:
        ctx.close()


@SIZES
def test_soccer_three_way_reversed_fixture_draw_and_book_order(browser, env, monkeypatch, width):
    ctx, page = open_games(browser, env, monkeypatch, width, "soccer")
    try:
        card = page.locator(SOCCER)
        card.locator(".rx-booklist summary").click()
        assert not card.locator(".rx-external").count()
        assert "Expired" not in card.inner_text()
        table = card.locator(".rx-booklist table")
        header = [x.lower() for x in table.locator("th").all_inner_texts()]
        assert header == ["source", "example fc", "draw", "test opponent"]
        rows = table.locator("tbody tr")
        assert rows.count() == 2
        for i, (label, values) in enumerate((("DraftKings", [242, 210, 150]), ("BetRivers", [232, 214, 160]))):
            cells = rows.nth(i).locator("td").all_inner_texts()
            assert label in cells[0] and [str(v) for v in values] == [w.strip("+ ") for w in cells[1:]], cells
        tiles = card.locator(".rx-money>div").all_inner_texts()
        assert all(text in tiles[i] for i, text in enumerate(["3.42", "2.60", "3.14"])), tiles
        assert "DraftKings" in tiles[0] and all("BetRivers" in text for text in tiles[1:])
        fit(page, card)
        shots(page, card, "soccer-games")
    finally:
        ctx.close()


@pytest.mark.parametrize("stale,drift", [(True, False), (False, True)])
def test_expired_base_or_changed_primary_suppresses_detail(browser, env, monkeypatch, stale, drift):
    ctx, page = open_games(browser, env, monkeypatch, 390, stale=stale, drift=drift)
    try:
        card = page.locator(NBA)
        card.wait_for()
        page.wait_for_function("performance.getEntriesByType('resource').some(x=>x.name.includes('research-games?sport=nba'))")
        page.wait_for_timeout(220)
        assert card.locator(".rx-money").count() == int(not stale)
        assert not card.locator(".rx-booklist,.rx-external,.rx-margins").count()
        assert "ESPN" not in card.inner_text()
        fit(page, card)
    finally:
        ctx.close()


def test_expiry_removes_live_quote_form_and_forecast_on_open_screen(browser, env, monkeypatch):
    ctx, page = open_games(browser, env, monkeypatch, 390, short=True)
    try:
        card = page.locator(NBA)
        card.locator(".rx-external").wait_for()
        card.locator(".rx-money").wait_for(state="detached", timeout=22000)
        assert not card.locator(".rx-booklist,.rx-external,.rx-margins").count()
        fit(page, card)
    finally:
        ctx.close()


def test_uncovered_sport_never_offers_a_build_button(browser, fx, monkeypatch):
    ctx, page = open_games(browser, fx, monkeypatch, 390, "soccer")
    try:
        card = page.locator(SOCCER)
        card.locator(".rx-booklist").wait_for()
        assert not card.locator("[data-rx=build]").count()
        assert card.locator("[data-hub=game-board]").is_visible()
    finally:
        ctx.close()


@SIZES
def test_game_to_auto_build_selects_only_requested_event(browser, fx, monkeypatch, width):
    ctx, page = open_games(browser, fx, monkeypatch, width, "cs2")
    try:
        card = page.locator(".rx-game").filter(has_text="Team1A")
        assert card.count() == 1
        action = card.locator("[data-rx=build]")
        target = card.get_attribute("data-event")
        assert action.get_attribute("data-rid") == target
        with page.expect_response(lambda r: "/build-games?" in r.url) as response:
            action.click()
        resp = response.value
        page.wait_for_timeout(410)
        assert resp.ok and "platform=underdog" in resp.url, (resp.url, card.locator(".rx-game-apps").all_inner_texts())
        ids = [game["id"] for game in resp.json()["games"]]
        assert target in ids, (target, resp.url, ids, page.locator("#hub-build-panel").text_content(), page.errors)
        assert pressed(page) == ["game"], (ids, page.errors)
        page.wait_for_function(
            "!document.querySelector('#hub-generate').disabled && /\\w/.test(document.querySelector('#hub-generation-status').textContent)",
            timeout=15000)
        note = page.locator("#hub-generation-status").inner_text()
        assert pressed(page) == ["game"], note
        batch = names(page)
        assert batch and all(n.startswith("plr1") for slip in batch for n in slip), (note, batch)
        no_h_scroll(page)
        assert not page.errors
    finally:
        ctx.close()
