"""Offline regression suite for feed consistency, speed, open sportsbooks, and autonomous recovery (2026-12-21)."""
import json
import time
import pytest

import feedgate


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


def test_novig_multi_sport_index_matches_real_two_sided_contract():
    import novig_quotes as nq
    from tests.test_novig_coverage import case, NOW, nv

    now = nv.timestamp(NOW).timestamp()
    nba, nfl = case(), case("nfl")
    events = nba["events"]["items"] + nfl["events"]["items"]
    markets = nba["markets"]["items"] + nfl["markets"]["items"]
    events[1]["eventId"] = markets[1]["eventId"] = "event2"
    markets[1]["marketId"] = "market2"
    for out in markets[1]["outcomes"]:
        out["outcomeId"] += "-2"
    for market in markets:
        market["outcomes"][0]["bid"]["price"] = "0.420"
        market["outcomes"][1]["bid"]["price"] = "0.570"
    for duplicate in (False, True):
        if duplicate:
            markets[1]["outcomes"][0]["outcomeId"] = markets[0]["outcomes"][0]["outcomeId"]
        idx = nq._index_markets(markets)
        for sport in ("nba", "nfl"):
            args = (sport, events, markets, now - 5, now)
            parsed = nq.parse(*args, _indexed=idx)
            assert parsed == nq.parse(*args)
            assert len(parsed["quotes"]) == (0 if duplicate else 1)


def test_novig_parallel_switch_and_start_idempotence(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import book_providers as bp
    import novig_quotes as nq

    calls = []

    def thread(target, name, daemon):
        return SimpleNamespace(start=lambda: calls.append(name), is_alive=lambda: True)

    monkeypatch.setattr(bp, "threading", SimpleNamespace(Thread=thread))
    monkeypatch.setattr(bp, "POLLERS", {})
    for running, parallel, expected in ((True, "1", ["novig-quotes", "book-providers"]),
                                        (True, "0", ["book-providers"]), (False, "1", [])):
        calls.clear()
        monkeypatch.setattr(bp, "_THREAD", {"t": None})
        monkeypatch.setattr(nq, "running", lambda: running)
        monkeypatch.setenv("SCOUT_NOVIG_PARALLEL", parallel)
        assert bp.start(tmp_path) is running
        assert bp.start(tmp_path) is running
        assert calls == expected
