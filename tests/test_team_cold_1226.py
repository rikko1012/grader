"""Cold CS2 display odds while all full-board slots are busy. Local snapshots only."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

import background_turn as turns
import membudget
import server
import team_odds
import team_turn
import workspace_api as api
from tests import test_workspace_api as http
from tests.test_research_account import env, get, handle  # noqa: F401
from tests.test_web_headroom_1226 import limits  # noqa: F401

TEAM = ("ws_team_odds", "cs2")
MONEY = ("moneylines",)


@pytest.fixture
def ready(limits, monkeypatch):  # noqa: F811
    now = datetime.now(timezone.utc)
    start, seen = (now + timedelta(hours=2)).isoformat(), (now - timedelta(seconds=30)).isoformat()
    ua = api.units_all.key()
    key = ("ws_board", ua)
    row = {"id": "pp:1", "team": "Alpha", "opponent": "Beta", "match_id": "hltv:44",
           "start": start, "prop": "kills", "line": 10}
    board = json.dumps({"records": [api.record_of(row)]}).encode()
    doc = {"at": now.isoformat(), "matches": [
        {"match_id": "hltv:44", "teams": {"a": "Beta", "b": "Alpha"}, "start": start,
         "thunderpick": {"eligible": True, "odds_a": 2.1, "odds_b": 1.6, "retrieved_at": seen}}]}
    snap = {"body": board, "gen": 1, "index": {1: row}, "at": now.timestamp(), "ua": ua}
    monkeypatch.setattr(api, "_SNAP", snap)
    monkeypatch.setattr(team_odds, "_EVENTS", {})
    team_turn.reset()
    monkeypatch.setattr(turns, "_HEAVY", threading.BoundedSemaphore(0))
    monkeypatch.setattr(turns, "COLD_WAIT_S", 0)
    monkeypatch.setattr(server, "moneylines_payload", lambda: pytest.fail("rebuilt the moneylines feed"))
    assert server.shared(key, lambda: (200, board), ttl=server.BOARD_TTL)[0] == 200
    assert server.shared(MONEY, lambda: (200, json.dumps(doc).encode()), ttl=server.ML_TTL)[0] == 200
    return key, snap, doc


def ask():
    return team_odds.shared(server, "cs2", lambda: pytest.fail("unexpected snapshot call"), api.record_of)


def test_hot_inputs_join_once_before_capacity_wait(ready, monkeypatch):
    key, snap, doc = ready
    expected = team_odds.payload(server, "cs2", snap, api.record_of)
    copies = {k: server._RESULTS[k] for k in (key, MONEY)}
    called, gate = [], threading.Barrier(8)
    original = team_odds.cs2

    def local(*args):
        called.append(membudget._OPTIONAL_RESERVED)
        time.sleep(.03)
        return original(*args)

    monkeypatch.setattr(team_odds, "cs2", local)
    monkeypatch.setattr(turns, "allocation", lambda *a, **k: pytest.fail("queued a full board"))

    def run(_):
        gate.wait(timeout=5)
        return ask()

    with ThreadPoolExecutor(max_workers=8) as pool:
        answers = list(pool.map(run, range(8)))
    assert called == [team_odds._LOCAL_MB] and not membudget._OPTIONAL_RESERVED
    assert all(st == 200 and json.loads(body) == expected for st, body in answers)
    assert expected["events"]["hltv:44"]["prices"] == [1.6, 2.1]
    assert all(server._RESULTS[k] is value for k, value in copies.items())
    assert not server._INFLIGHT and ask() == answers[0]


@pytest.mark.parametrize("miss", ["no-board", "no-price", "expired", "old-snapshot", "old-cache", "changed",
                                  "truncated", "oversized", "old-receipt", "occupied", "no-memory", "replaced"])
def test_any_missing_or_invalid_input_still_needs_full_admission(ready, limits, monkeypatch, miss):  # noqa: F811
    key, snap, doc = ready
    cache = server._RESULTS
    at, status, raw, until, *extra = cache[MONEY]
    if miss == "no-board":
        cache.pop(key)
    elif miss == "no-price":
        cache.pop(MONEY)
    elif miss == "expired":
        until = time.time() - 1
    elif miss == "old-snapshot":
        snap["at"] -= 100
    elif miss == "old-cache":
        at -= 40
    elif miss == "changed":
        snap["body"] = b"other"
    elif miss == "truncated":
        raw = b"{"
    elif miss == "oversized":
        raw += b" " * team_odds._MAX_PRICES
    elif miss == "old-receipt":
        raw = json.dumps(dict(doc, at="2000-01-01T00:00:00Z")).encode()
    elif miss == "occupied":
        busy = threading.Lock()
        busy.acquire()
        monkeypatch.setattr(team_odds, "_LOCAL_CS2", busy)
    elif miss == "no-memory":
        limits["container_anon_mb"] = limits["container_limit_mb"]
    elif miss == "replaced":
        original = team_odds.cs2

        def rotate(*args):
            cache.pop(MONEY)
            return original(*args)
        monkeypatch.setattr(team_odds, "cs2", rotate)
    if MONEY in cache:
        cache[MONEY] = (at, status, raw, until, *extra)
    assert ask() is server._ADMISSION_BUSY
    assert TEAM not in cache and not membudget._OPTIONAL_RESERVED


@pytest.mark.parametrize("switch,room", [("0", 210), ("1", team_turn.SMALL_MB)])       # the whole board's room, or the small turn's
def test_cold_price_uses_normal_guarded_loader_if_capacity_is_available(ready, monkeypatch, switch, room):
    monkeypatch.setenv("SCOUT_TEAM_TURN_0101", switch)
    _, snap, doc = ready
    server._RESULTS.pop(MONEY)
    calls = []
    monkeypatch.setattr(turns, "_HEAVY", threading.BoundedSemaphore(1))
    monkeypatch.setattr(server, "moneylines_payload", lambda: calls.append(membudget._OPTIONAL_RESERVED) or doc)
    status, body = team_odds.shared(server, "cs2", lambda: snap, api.record_of)
    assert status == 200 and json.loads(body)["events"]["hltv:44"]["prices"] == [1.6, 2.1]
    assert calls == [room] and not membudget._OPTIONAL_RESERVED


def test_signed_in_route_uses_the_current_board_and_original_receipts(env, limits, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SCOUT_TEAM_ODDS", "1")
    monkeypatch.setattr(http, "API", "/api/upgrade/")
    headers = {"X-Upgrade-Member": handle(env, "one")}
    snap = api.snapshot(server)
    ev = api.record_of(next(iter(snap["index"].values())))["event"]
    now = datetime.now(timezone.utc)
    seen = (now - timedelta(seconds=133)).isoformat(timespec="seconds")
    match = {"match_id": ev["id"], "teams": dict(zip("ab", ev["teams"])), "start": ev["start_utc"],
             "thunderpick": {"eligible": True, "odds_a": 1.8, "odds_b": 2.2, "retrieved_at": seen}}
    doc = {"at": now.isoformat(), "matches": [match]}
    server.shared(MONEY, lambda: (200, json.dumps(doc).encode()), ttl=server.ML_TTL)
    monkeypatch.setattr(turns, "_HEAVY", threading.BoundedSemaphore(0))
    monkeypatch.setattr(turns, "COLD_WAIT_S", 0)
    route = "team-odds?sport=cs2"
    status, body = get(env, route, user="one", headers=headers)
    assert status == 200, body
    price = body["events"][ev["id"]]
    assert price["prices"] == [1.8, 2.2] and datetime.fromisoformat(price["seen_at"].replace("Z", "+00:00")) == datetime.fromisoformat(seen)
    assert datetime.fromisoformat(price["expires_at"].replace("Z", "+00:00")) == datetime.fromisoformat(seen) + timedelta(seconds=180)
    assert get(env, route, user="two", headers=headers) == (409, {"error": "account_changed"})
    assert get(env, route, user=None, headers=headers)[0] != 200


@pytest.mark.parametrize("reason", ["expired", "started", "not-linked", "different-teams"])
def test_hot_pair_keeps_normal_event_and_price_filters(ready, reason):
    _, snap, doc = ready
    m = doc["matches"][0]
    if reason == "expired":
        m["thunderpick"]["retrieved_at"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    elif reason == "started":
        m["started"] = True
    elif reason == "not-linked":
        m["match_id"] = None
    else:
        m["teams"] = {"a": "Two", "b": "Others"}
    server._RESULTS.pop(MONEY)
    server.shared(MONEY, lambda: (200, json.dumps(doc).encode()), ttl=server.ML_TTL)
    status, body = ask()
    assert status == 200 and json.loads(body) == team_odds.payload(server, "cs2", snap, api.record_of)
    assert not json.loads(body)["events"]
