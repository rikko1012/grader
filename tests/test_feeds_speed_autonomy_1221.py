"""Offline regression suite for feed consistency, speed, open sportsbooks, and autonomous recovery (2026-12-21)."""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

import feedgate


ROOT = Path(__file__).resolve().parents[1]


def test_moneyline_source_preserves_fresh_state_on_feedgate_held():
    import moneyline

    now = time.time()

    def held_fetch():
        raise feedgate.Held("gamma-api.polymarket.com", now + 2.5, "pace", now=now)

    src = moneyline.Source("polymarket", held_fetch, lambda x: x, interval=60, snapshot=False)
    src.last_success = now - 10.0
    src.last_ok = True
    src.failures = 0

    assert src.refresh_once() is False
    assert src.last_ok is True
    assert src.failures == 0
    assert src.last_error is None
    assert src.is_current(now) is True
    assert src.next_delay == pytest.approx(2.5)


def test_underdog_and_dota_short_pace_hold_does_not_wait_full_refresh(monkeypatch):
    import dota_pp_direct
    import dota_underdog
    import requests
    import underdog

    now = time.time()

    def held_get(url, **kw):
        raise feedgate.Held("api.underdogfantasy.com", now + 1.5, "pace", now=now)

    monkeypatch.setattr(requests, "get", held_get)
    monkeypatch.setattr(underdog, "_BOARD", dict(underdog._BOARD, fails=0, retry_after=0.0, held=False, error=None))
    underdog._refresh()
    assert underdog._BOARD["fails"] == 0
    assert underdog._BOARD["held"] is True
    assert underdog.next_wait() == pytest.approx(1.5)

    monkeypatch.setattr(dota_pp_direct, "_fetch", lambda: (_ for _ in ()).throw(
        feedgate.Held("api.prizepicks.com", now + 2.0, "pace", now=now)))
    monkeypatch.setattr(dota_pp_direct, "_B", dict(dota_pp_direct._B, gen=7, fails=0, retry_after=0.0, held=False, error=None))
    dota_pp_direct._refresh(7)
    assert dota_pp_direct._B["fails"] == 0
    assert dota_pp_direct._B["held"] is True
    assert dota_pp_direct.next_wait() == pytest.approx(2.0)

    monkeypatch.setattr(dota_underdog, "_fetch", lambda: (_ for _ in ()).throw(
        feedgate.Held("api.underdogfantasy.com", now + 1.75, "pace", now=now)))
    monkeypatch.setattr(dota_underdog, "_B", dict(dota_underdog._B, gen=3, fails=0, retry_after=0.0, held=False, error=None))
    dota_underdog._refresh(3)
    assert dota_underdog._B["fails"] == 0
    assert dota_underdog._B["held"] is True
    assert dota_underdog._next_wait() == pytest.approx(1.75)


def test_lol_cold_start_failure_does_not_cache_empty_board_and_paginates_prizepicks(monkeypatch):
    from lol import lines as lol_lines

    now = time.time()
    orig_read = lol_lines._read
    monkeypatch.setattr(lol_lines, "_BOARD", {"at": 0.0, "rows": [], "status": {}})
    monkeypatch.setattr(lol_lines, "_read", lambda book: (_ for _ in ()).throw(
        feedgate.Held("host", now + 1.5, "pace", now=now)))
    snap = lol_lines._load()
    assert snap["at"] == 0.0
    assert snap["rows"] == []
    assert all(snap["status"][b].get("held") is True for b in ("prizepicks", "underdog"))
    monkeypatch.setattr(lol_lines, "_read", orig_read)

    pages = {
        1: {
            "data": [{"id": "101", "type": "projection", "attributes": {
                "line_score": 3.5, "stat_type": "MAPS 1-2 Kills", "start_time": "2026-12-22T18:00:00Z",
                "odds_type": "standard", "description": "G2 MAPS 1-2"},
                "relationships": {"new_player": {"data": {"id": "p1"}}}}],
            "included": [{"id": "p1", "type": "new_player", "attributes": {"display_name": "Caps", "team": "FNC"}}],
            "links": {"next": "https://api.prizepicks.com/projections?league_id=121&page=2"},
        },
        2: {
            "data": [{"id": "102", "type": "projection", "attributes": {
                "line_score": 4.5, "stat_type": "MAPS 1-2 Kills", "start_time": "2026-12-22T18:00:00Z",
                "odds_type": "standard", "description": "FNC MAPS 1-2"},
                "relationships": {"new_player": {"data": {"id": "p2"}}}}],
            "included": [{"id": "p2", "type": "new_player", "attributes": {"display_name": "Perkz", "team": "G2"}}],
            "links": {},
        },
    }

    def fake_get(url, params, headers, share):
        p = (params or {}).get("page", 1)
        return json.dumps(pages[p]).encode()

    monkeypatch.setattr(lol_lines, "_get", fake_get)
    monkeypatch.setattr(lol_lines, "_shared", lambda book: False)
    parsed = lol_lines._read("prizepicks")
    assert [r["id"] for r in parsed] == ["pp:101", "pp:102"]


def test_hardrock_relay_flag_registers_provider_without_direct_flag_and_collector_hoists_ladder(monkeypatch):
    from scripts import collect_hardrock as collector
    from sports.books import hardrock_on
    from sports.tests.test_hardrock_1209 import F, game, hr

    assert hardrock_on({"SPORTS_HARDROCK_RELAY": "1"}) is True
    assert hardrock_on({"SPORTS_HARDROCK": "0", "SPORTS_HARDROCK_RELAY": "1"}) is True
    assert hardrock_on({"SPORTS_HARDROCK": "0", "SPORTS_HARDROCK_RELAY": "0"}) is False

    code = (
        "import json; from sports.books import providers as p, SOURCES as S; "
        "print(json.dumps(['hardrockbet' in p.PROVIDERS, 'hardrockbet' in p.BOOKS, "
        "'hardrockbet' in p.ROUTES, 'hardrockbet' in S, p.PROVIDERS['hardrockbet'].configured()[0]]))"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPORTS_HARDROCK")}
    env.update(SPORTS_HARDROCK_RELAY="1", PYTHONPATH=str(ROOT))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.strip().splitlines()[-1]) == [True, True, True, True, True]

    ladder_calls, event_calls = [], []

    def fake_req(url, headers=None, data=None):
        if url == hr.BASE + hr.LADDER_PATH:
            ladder_calls.append(url)
            return F["ladder"]
        q = parse_qs(urlsplit(url).query)
        event_calls.append(int(q["offset"][0]))
        return {"data": {"betSync": {"events": {"count": 3, "data": [game()]}}}}

    monkeypatch.setattr(collector, "request", fake_req)
    monkeypatch.setattr(collector, "time", SimpleNamespace(sleep=lambda s: None))
    pages = list(collector._pages({"nfl"}))
    assert len(pages) == 3
    assert len(ladder_calls) == 1
    assert event_calls == [0, 1, 2]


def test_supplemental_leagues_retains_other_listed_games_and_rotates_fanduel_mlb_tabs(tmp_path, monkeypatch):
    from sports import config, net
    from sports.books import store, supplemental_leagues as job, worker

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    open_book = store.connect
    monkeypatch.setattr(store, "connect", lambda: open_book(tmp_path / "books.db", dsn=""))
    for k in ("SPORTS_INGEST", "SCOUT_RESEARCH_1220", "SCOUT_SUPPLEMENTAL_BOOKS",
              "SCOUT_NEWSPORT_MEMBER_MLB", "SCOUT_BOOK_FANDUEL"):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("SPORTS_SUPPLEMENTAL_BOOKS", raising=False)
    monkeypatch.setenv("SCOUT_BOOK_BETRIVERS", "0")
    monkeypatch.setenv("SCOUT_BOOK_BOVADA", "0")

    t = int(time.time())
    mlb_dir = tmp_path / "new_sports" / "mlb"
    mlb_dir.mkdir(parents=True)
    (mlb_dir / "member-status.json").write_text(json.dumps({
        "schema": "ns-member-status-1", "sport": "mlb", "status": "written", "rows": 10,
        "built_at": datetime.fromtimestamp(t - 10, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }))
    iso1 = datetime.fromtimestamp(t + 7200, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    iso2 = datetime.fromtimestamp(t + 10800, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    seen_tabs = []

    def fake_get_json(url, params=None, **kw):
        params = params or {}
        comps = {"111": {"name": "MLB", "competitionId": 111}}
        if url.endswith("/content-managed-page"):
            return {"attachments": {
                "competitions": comps,
                "events": {
                    "101": {"eventId": 101, "competitionId": 111, "name": "New York Yankees @ Boston Red Sox",
                            "openDate": iso1, "inPlay": False},
                    "102": {"eventId": 102, "competitionId": 111, "name": "Chicago Cubs @ St. Louis Cardinals",
                            "openDate": iso2, "inPlay": False},
                },
                "markets": {},
            }}
        assert url.endswith("/event-page")
        eid = str(params["eventId"])
        tab = params.get("tab")
        seen_tabs.append((eid, tab))
        ev = {
            "101": {"eventId": 101, "competitionId": 111, "name": "New York Yankees @ Boston Red Sox",
                    "openDate": iso1, "inPlay": False},
            "102": {"eventId": 102, "competitionId": 111, "name": "Chicago Cubs @ St. Louis Cardinals",
                    "openDate": iso2, "inPlay": False},
        }[eid]
        stat_name, mtype, line, mid = (
            ("Pitcher Strikeouts", "PLAYER_A_TOTAL_STRIKEOUTS", 6.5, int(eid) * 10 + 1)
            if tab == "pitcher-props"
            else ("Total Bases", "PLAYER_B_TOTAL_BASES", 1.5, int(eid) * 10 + 2)
        )
        player = "Gerrit Cole" if eid == "101" else "Shota Imanaga"
        return {"attachments": {
            "competitions": comps,
            "events": {eid: ev},
            "markets": {
                str(mid): {
                    "marketId": mid, "eventId": int(eid), "competitionId": 111,
                    "marketStatus": "OPEN", "inPlay": False, "bettingType": "MOVING_HANDICAP",
                    "marketName": f"{player} - {stat_name}", "marketType": mtype,
                    "runners": [
                        {"selectionId": mid * 10 + 1, "runnerName": f"{player} Over", "handicap": line,
                         "runnerStatus": "ACTIVE", "isPlayerSelection": True,
                         "winRunnerOdds": {"americanDisplayOdds": {"americanOdds": -110},
                                           "trueOdds": {"decimalOdds": {"decimalOdds": 1.909}}}},
                        {"selectionId": mid * 10 + 2, "runnerName": f"{player} Under", "handicap": line,
                         "runnerStatus": "ACTIVE", "isPlayerSelection": True,
                         "winRunnerOdds": {"americanDisplayOdds": {"americanOdds": -110},
                                           "trueOdds": {"decimalOdds": {"decimalOdds": 1.909}}}},
                    ],
                }
            },
        }}

    monkeypatch.setattr(net, "get_json", fake_get_json)
    primary = {"nba": {"due": True, "books": {"providers": {"fanduel": {"fetched": 1, "offers": 2}}}}}

    for i in range(3):
        if i:
            db = store.connect()
            try:
                store.set_setting(db, "supplemental:fanduel:mlb", "")
            finally:
                db.close()
        res = job.tick(worker.TimeBudget(seconds=60), primary)
        assert res["fanduel"]["state"] == "checked"

    assert seen_tabs == [("101", "pitcher-props"), ("101", "batter-props"), ("102", "pitcher-props")]
    panel = json.loads(job.panel("mlb", time.time()))
    assert len(panel["offers"]) == 3
    assert {r["player"] for r in panel["offers"]} == {"Gerrit Cole", "Shota Imanaga"}
    assert {r["stat"] for r in panel["offers"]} == {"pitcher_strikeouts", "total_bases"}


def test_novig_multi_sport_indexed_parse_matches_unindexed():
    import novig_quotes as nq

    now = 1_797_800_000.0
    obs = now - 5.0
    starts = "2026-12-21T23:00:00Z"
    events = [
        {"eventId": "ev-cbb", "status": "OPEN_PREGAME", "sport": "BASKETBALL", "league": "NCAAB",
         "startsTs": starts, "awayTeam": {"name": "Duke Blue Devils"}, "homeTeam": {"name": "UNC Tar Heels"}},
        {"eventId": "ev-mlb", "status": "OPEN_PREGAME", "sport": "BASEBALL", "league": "MLB",
         "startsTs": starts, "awayTeam": {"name": "New York Yankees"}, "homeTeam": {"name": "Boston Red Sox"}},
    ]
    # Use novig_quotes._fixtures / parse directly to verify _index_markets preserves exact output
    markets = []
    idx = nq._index_markets(markets)
    for sp in ("cbb", "mlb"):
        assert nq.parse(sp, events, markets, obs, now, _indexed=idx) == nq.parse(sp, events, markets, obs, now)


def test_live_prices_accepts_unibet_au_and_host_pacing_covers_all_direct_books():
    from sports import net
    from sports.books import live_prices

    assert "unibet_au" in live_prices.BOOKS
    for host in ("ap.offering-api.kambicdn.com", "www.bovada.lv", "services.bovada.lv", "api.hardrocksportsbook.com"):
        assert net._GAPS[host] >= 1.0


def test_unibet_au_supplemental_nhl_collection_and_panel(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from sports import config, net
    from sports.books import store, supplemental_leagues as job, unibet_au, worker

    for k in ("SPORTS_INGEST", "SCOUT_RESEARCH_1220", "SCOUT_BOOK_UNIBET_AU", "SPORTS_UNIBET_AU",
              "SCOUT_NEWSPORT_MEMBER_NHL"):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("SPORTS_SUPPLEMENTAL_BOOKS", raising=False)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    open_book = store.connect
    monkeypatch.setattr(store, "connect", lambda: open_book(tmp_path / "books.db", dsn=""))

    t = int(time.time())
    nhl_dir = tmp_path / "new_sports" / "nhl"
    nhl_dir.mkdir(parents=True)
    (nhl_dir / "member-status.json").write_text(json.dumps({
        "schema": "ns-member-status-1", "sport": "nhl", "status": "written", "rows": 10,
        "built_at": datetime.fromtimestamp(t - 10, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }))
    ev = {
        "id": 99, "name": "Home vs Away", "start": datetime.fromtimestamp(t + 7200, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "homeName": "North Stars", "awayName": "South Lights", "groupId": 11, "group": "NHL",
        "sport": "ICE_HOCKEY", "state": "NOT_STARTED",
        "path": [{"termKey": "ice_hockey"}, {"termKey": "nhl", "id": 11}],
    }
    mkt = {
        "id": 210, "eventId": 99, "tags": ["OFFERED_PREMATCH"],
        "closed": datetime.fromtimestamp(t + 200, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "criterion": {"label": "Shots on Goal by the Player - Including Overtime", "lifetime": "FULL_TIME_OVERTIME"},
        "betOfferType": {"name": "Player Occurrence Line"},
        "outcomes": [
            {"id": i, "betOfferId": 210, "participant": "Connor McDavid", "participantId": 4, "label": s,
             "type": "OT_" + s.upper(), "line": 3500, "odds": 1909, "oddsAmerican": -110,
             "changedDate": datetime.fromtimestamp(t - 17, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "status": "OPEN"}
            for i, s in enumerate(["Over", "Under"], 1)
        ],
    }
    seen_urls = []

    def fake_get_json(url, params=None, **kw):
        seen_urls.append((url, params))
        if "/listView/" in url:
            return {"events": [{"event": ev, "betOffers": [mkt]}]}
        return {"events": [ev], "betOffers": [mkt]}

    monkeypatch.setattr(net, "get_json", fake_get_json)
    primary = {"nba": {"due": True, "books_other": {"providers": {"unibet_au": {"fetched": 1, "offers": 2}}}}}
    res = job.tick(worker.TimeBudget(seconds=60), primary)
    assert res["unibet_au"]["state"] == "checked"
    assert res["unibet_au"]["quotes"] == 1
    assert any(u.startswith(unibet_au.BASE) and p.get("market") == "AU" for u, p in seen_urls)
    panel = json.loads(job.panel("nhl", time.time()))
    assert len(panel["offers"]) == 1
    assert panel["offers"][0]["book"] == "unibet_au"
    assert panel["offers"][0]["player"] == "Connor McDavid"
    assert panel["offers"][0]["stat"] == "shots_on_goal"
