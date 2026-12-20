"""Sportsbook research group through the actual browser, authenticated handler, writer and records table."""
from datetime import datetime, timedelta, timezone
import json
from urllib.parse import urlsplit

import pytest

import research_tickets as rt
import server
import team_odds
import whop_auth
import workspace_api
from gradecore import winner
from tests.test_research_game_views_browser import NBA, residents, shots
from tests.test_research_games_1220 import NOW, install, league_winner, make_form_event, server as clean_server
from tests.test_research_tickets_1220 import make
from tests.test_research_views_browser import select_view
from tests.test_ui_v3_board_browser import ROW, open_board
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401


PANEL = '[data-scout-tickets="games"]'
MINE = '[data-scout-tickets="mine"]'
SLIP = '[data-scout-tickets="slip"]'
ADD = NBA + ' [data-rt=add]'


def instruments(monkeypatch):
    residents(monkeypatch)
    original = team_odds.shared
    saved = {}

    def shared(srv, sport, snapshot, record):
        if sport != "nba":
            return original(srv, sport, snapshot, record)
        eid = "nba:espn:1"
        if not saved:
            teams, start = team_odds.board_events(snapshot(), record)[eid]
            now = datetime.now(timezone.utc)
            stamp = lambda delta: team_odds._iso(now + timedelta(seconds=delta))
            m, raw = league_winner(sport), make_form_event(sport)
            m["observed_at"] = stamp(-10)
            names = [{"NYK": "New York Knicks", "BOS": "Boston Celtics"}.get(t, t+" Club") for t in teams]
            m["games"][0].update(teams=names, away=names[0], home=names[1], seen_at=stamp(-60), start=start.isoformat())
            m["games"][0]["pick"] = winner.game_pick(m["games"][0], raw["winner_matchup"])
            raw.update(away=names[0], home=names[1], start_utc=start.isoformat(), seen_at=stamp(-60))
            saved[("winner_games", sport)] = m
            saved[("ws_game_books", sport)] = {"league": sport, "observed_at": stamp(-10),
                                             "source": "ESPN", "events": [raw]}
            saved[("ws_team_odds", sport)] = {"sport": sport, "events": {eid: {"teams": teams, "prices": [120, -140],
                         "kind": "american", "source": "DraftKings", "seen_at": stamp(-60), "expires_at": stamp(180)}}}
        for key, d in saved.items():
            response = srv.shared(key, lambda: (200, json.dumps(d).encode()), ttl=30)
        return response
    monkeypatch.setattr(team_odds, "shared", shared)
    return saved


def visit(browser, env, monkeypatch, width, enabled=True):
    saved = instruments(monkeypatch)
    monkeypatch.setenv("SCOUT_RESEARCH_TICKETS", "1" if enabled else "0")
    ctx, p = open_board(browser, env, monkeypatch, "/#all-sports", {"width": width, "height": 844},
                        "dark" if width < 600 else "light")
    ctx.route("https://**/*", lambda r: r.abort())
    p.set_default_timeout(8500)
    log = []
    p.on("request", lambda req: log.append((urlsplit(req.url).path.rsplit("/", 1)[-1], req.method)))
    p.locator('#hub-sports [data-hub=sport][data-id=nba]').click()
    p.wait_for_function("()=>document.documentElement.dataset.scSport==='nba'")
    p.wait_for_selector(ROW)
    select_view(p, "games")
    p.wait_for_selector(NBA)
    p.wait_for_selector(NBA+" .rx-novig")
    return ctx, p, saved, log


def click(container, what):
    container.locator("[data-rt=" + what + "]").first.click()


@pytest.mark.parametrize("width", [390, 1280])
def test_price_check_and_saved_record_survive_navigation_without_a_prop(browser, env, monkeypatch, width):
    ctx, page, data, calls = visit(browser, env, monkeypatch, width)
    try:
        page.locator(ADD).first.wait_for()
        assert page.locator(ADD).count() == 2
        explanation = page.locator(NBA + " .rx-winner")
        published = data[("winner_games", "nba")]["games"][0]["pick"]
        assert published["team"] in explanation.locator("summary").inner_text()
        explanation.locator("summary").click()
        assert all(f["label"] in explanation.inner_text() for f in published["factors"])
        assert "Factor weights" in explanation.inner_text()
        explanation.locator("summary").click()
        assert not any(name in ("research-tickets", "game-books") for name, method in calls)
        games = page.locator(PANEL)
        page.locator(ADD).first.click()
        page.locator(NBA + " [data-rt=review]").click()
        games.locator("[data-rt=check]").wait_for()
        assert games.evaluate("el=>el.querySelector('[data-rt=check]')===document.activeElement")
        assert "ESPN final" in games.inner_text() and "+120" in games.inner_text()
        assert ("research-tickets", "POST") not in calls
        no_h_scroll(page)
        requests = calls.count(("team-odds", "GET"))
        click(games, "check")
        games.locator("[data-rt=track]").wait_for()
        assert calls.count(("team-odds", "GET")) == requests + 1
        assert calls.count(("research-tickets", "POST")) == 1
        assert games.evaluate("""el=>[...el.querySelectorAll('button')].filter(b=>b.getClientRects().length)
            .every(b=>b.getBoundingClientRect().height>=43.5 && b.getBoundingClientRect().width>=43.5)""")
        shots(page, games, "ticket-ready")
        page.locator("[data-v3-nav=slips]:visible").first.click()
        page.locator('#hub-studio-section:not([hidden])').wait_for()
        page.locator('[data-hub=studio-tab][data-id=slip]').first.click()
        slip = page.locator(SLIP)
        click(slip, "panel")
        slip.locator("[data-rt=track]").wait_for()
        click(slip, "track")
        slip.get_by_text("Price tracked.", exact=False).first.wait_for()
        assert not any(name == "track" for name, method in calls)
        with workspace_api.store().reader() as con:
            assert con.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] == 0
            assert con.execute("SELECT COUNT(*) FROM research_tickets").fetchone()[0] == 1
        page.locator("[data-v3-nav=picks]:visible").first.click()
        mine = page.locator(MINE)
        click(mine, "panel")
        mine.locator("[data-rt=archive]").wait_for()
        assert "+120" in mine.inner_text() and "Full game" in mine.inner_text()
        shots(page, mine, "ticket-record")
        no_h_scroll(page)
        click(mine, "archive")
        mine.get_by_text("Record archived.").wait_for()
        click(mine, "archive-tab")
        click(mine, "restore")
        mine.get_by_text("Record restored.").wait_for()
        click(mine, "archive-tab")
        click(mine, "archive")
        mine.get_by_text("Record archived.").wait_for()
        click(mine, "archive-tab")
        click(mine, "remove")
        click(mine, "cancel")
        assert mine.locator("[data-rt=remove]").count() == 1
        click(mine, "remove")
        click(mine, "delete")
        mine.get_by_text("Record removed.").wait_for()
        assert "No records here" in mine.inner_text() and not page.errors
        assert ("game-books", "GET") not in calls
    finally:
        ctx.close()


def test_changed_price_after_review_is_never_persisted(browser, env, monkeypatch):
    ctx, p, data, calls = visit(browser, env, monkeypatch, 390)
    try:
        p.locator(ADD).first.click()
        panel = p.locator(PANEL)
        click(panel, "check")
        panel.locator("[data-rt=track]").wait_for()
        key = ("ws_game_books", "nba")
        data[key]["events"][0]["books"]["draftkings"]["markets"]["money-line"]["awayOdds"] = 142
        with server._RG:
            server._RESULTS.pop(key, None)
        server.shared(key, lambda: (200, json.dumps(data[key]).encode()), ttl=30)
        click(panel, "track")
        panel.locator(".rt-note[data-error=true]").wait_for()
        assert panel.locator("[data-rt=track]").count() == 0
        assert "tracked." not in panel.inner_text()
        click(panel, "drop")
        assert p.locator(ADD).first.get_attribute("aria-pressed") == "false"
        assert not p.errors
    finally:
        ctx.close()


def test_changed_account_discards_the_previous_draft_before_loading_history(browser, env, monkeypatch):
    ctx, p, data, calls = visit(browser, env, monkeypatch, 390)
    try:
        p.locator(ADD).first.click()
        panel = p.locator(PANEL)
        panel.locator("[data-rt=check]").wait_for()
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": "good-another-synthetic-member", "url": env.url}])
        click(panel, "records")
        panel.locator("[data-rt=check]").wait_for(state="detached")
        assert "+120" not in panel.inner_text()
        assert p.locator(ADD).first.get_attribute("aria-pressed") == "false"
        assert not any(name == "research-tickets" and verb == "POST" for name, verb in calls)
        assert not p.errors
    finally:
        ctx.close()


def test_member_requests_an_exact_game_result_without_extra_background_reads(browser, env, monkeypatch):
    ctx, p, data, calls = visit(browser, env, monkeypatch, 390)
    try:
        p.locator(ADD).first.wait_for()
        user = ctx.request.get(env.url + "/api/upgrade/me").json()["member"]
        past = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=30)
        now = datetime.now(timezone.utc).replace(microsecond=0)
        fake = clean_server()
        fake._IDEM_RE = server._IDEM_RE

        def shifted(v):
            if isinstance(v, dict):
                return {k: shifted(b) for k, b in v.items()}
            if isinstance(v, list):
                return [shifted(b) for b in v]
            if isinstance(v, str) and v.startswith("2026-11-"):
                at = past + (datetime.fromisoformat(v.replace("Z", "+00:00")) - NOW)
                return team_odds._iso(at) if v.endswith("Z") else at.isoformat()
            return v

        offer = shifted(make(fake))
        for key, row in list(fake._RESULTS.items()):
            install(fake, key, shifted(json.loads(row[2])), when=past)
        with monkeypatch.context() as m:
            m.setattr(rt, "_now", lambda: past)
            rt.track(workspace_api.store(), fake, user, {"nba"}, offer, "past-record-01")
        proof = {"id": "espn:1", "team_ids": ["1", "2"], "scores": [110, 99], "start": offer["start"],
                 "ended_at": team_odds._iso(now - timedelta(hours=2)), "fetched_at": team_odds._iso(now - timedelta(hours=1))}
        with server._RG:
            install(server, ("ws_game_books", "nba"), {"source": "ESPN", "league": "nba", "events": [],
                         "observed_at": team_odds._iso(now), "recent_finals": [proof]}, now)
        p.locator("[data-v3-nav=picks]:visible").first.click()
        mine = p.locator(MINE)
        click(mine, "panel")
        mine.locator("[data-rt=result]").wait_for()
        assert ("game-books", "GET") not in calls
        click(mine, "result")
        mine.get_by_text("Final score verified.").wait_for()
        assert "First Club 110" in mine.inner_text() and "First Club won" in mine.inner_text()
        assert calls.count(("game-books", "GET")) == 1
        assert calls.count(("research-tickets", "POST")) == 1
        shots(p, mine, "ticket-final")
        no_h_scroll(p)
        assert not p.errors
    finally:
        ctx.close()


def test_ticket_switch_off_leaves_games_without_controls_or_ticket_traffic(browser, env, monkeypatch):
    ctx, p, data, calls = visit(browser, env, monkeypatch, 390, False)
    try:
        assert not p.locator("[data-scout-tickets],[data-rt]").count()
        assert not any(name == "research-tickets" for name, method in calls)
        assert not p.errors
    finally:
        ctx.close()
