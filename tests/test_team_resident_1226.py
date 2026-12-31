"""Cold team-price cards can use a bounded pair of already published inputs."""
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import background_turn as bt
import board_handoff
import membudget
import server
import smoke_ns
import team_odds as team
import workspace_api as api
import workspace_game_books as winner
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture(params=["soccer", "tennis", "nba", "nfl"])
def pair(request, limits, monkeypatch):
    sport = request.param
    now = datetime.now(timezone.utc)
    start = (now + timedelta(hours=2)).isoformat()
    seen = (now - timedelta(seconds=35)).isoformat()
    soccer = sport == "soccer"
    teams = ["North Club", "Pine Town"]
    event = {"id": sport + ":espn:40", "teams": teams, "start_utc": start, "lock_utc": start, "status": "scheduled"}
    rec = {"sport": sport, "event": event}
    item = {"rec": rec} if sport in ("soccer", "tennis") else {"e": event["id"], "rec": json.dumps(rec).encode()}
    snap = {"body": b"published", "index": {i: item for i in range(10200)}, "at": now.timestamp(),
            "ua": api.units_all.key(), "price_due": now.timestamp() + 10, "gen": 11}
    quote = {"kind": "american", "prices": [135, 220, -110] if soccer else [-110, 135], "source": "Real book"}
    game = {"teams": [teams[1], "Draw", teams[0]] if soccer else teams, "start": start,
            "id": "espn:40", "seen_at": seen, "quotes": [quote]}
    doc = {"league": sport, "games": [game], "observed_at": seen}
    board, market = board_handoff.primary_key(sport), ("winner_games", sport)
    adapter = api._adapter(sport)
    monkeypatch.setattr(api, "_sport_q", lambda *a: sport)
    monkeypatch.setattr(team, "_EVENTS", {})
    monkeypatch.setattr(adapter, "_SNAP", {sport: snap})
    monkeypatch.setattr(winner, "moneylines", lambda *_: pytest.fail("another price read"))
    monkeypatch.setattr(adapter, "snapshot", lambda *_: pytest.fail("another board read"))
    monkeypatch.setattr(bt, "_HEAVY", threading.BoundedSemaphore(0))
    monkeypatch.setattr(bt, "COLD_WAIT_S", 0)
    server._RESULTS[board] = (snap["at"], 200, snap["body"], snap["at"] + 80)
    server._RESULTS[market] = (snap["at"], 200, json.dumps(doc).encode(), snap["at"] + 30)
    h = SimpleNamespace(send_shared=lambda key, status, body, headers: (status, json.loads(body)))
    obj = SimpleNamespace(sport=sport, snap=snap, market=market, board=board, doc=doc, item=item, event=event,
                          adapter=adapter, mem=limits, read=lambda: api.get_team_odds(h, server, {}, None, False, ""))
    yield obj
    assert not server._INFLIGHT and not membudget._OPTIONAL_RESERVED
    assert not team._LOCAL_CS2.locked()


def test_real_winner_pair_matches_guarded_payload_without_a_large_turn(pair, monkeypatch):
    events = team.board_events(pair.snap, lambda x: x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"]))
    expected = team.games(pair.sport, events, pair.doc, team.fits(pair.sport, server._norm_team()), datetime.now(timezone.utc))
    assert expected[pair.event["id"]]["prices"] == [-110, 135]
    before = json.loads
    reads = []

    def check(raw, *args, **kwargs):
        assert raw is not pair.snap["body"]
        if raw is pair.item["rec"] or raw is server._RESULTS[pair.market][2]:
            reads.append(membudget._OPTIONAL_RESERVED)
        return before(raw, *args, **kwargs)

    monkeypatch.setattr(json, "loads", check)
    status, body = pair.read()
    assert status == 200 and body == {"sport": pair.sport, "events": expected}
    assert pair.read() == (status, body)
    assert reads == ([32, 32] if pair.sport in ("nba", "nfl") else [32])
    assert not team._EVENTS


@pytest.mark.parametrize("pair", ["tennis"], indirect=True)
@pytest.mark.parametrize("known", [True, False])
def test_a_match_listed_under_the_feeds_other_spelling_keeps_its_price(pair, known):
    pair.event["teams"] = ["Danil Prizman", "Aleksandr Testov"]                         # the board's one spelling (one_spelling)
    raw = dict(pair.doc, games=[dict(pair.doc["games"][0], teams=["Danil Prizman", "Alexander Testov"],
                                     start=(datetime.fromisoformat(pair.event["start_utc"]) + timedelta(minutes=30)).isoformat())])
    stamp, status, _, end = server._RESULTS[pair.market]
    server._RESULTS[pair.market] = (stamp, status, json.dumps(raw).encode(), end)
    if known:
        pair.snap["spellings"] = {pair.event["id"]: {"Aleksandr Testov": {"Alexander Testov"}}}
    got = team._local_games(server, "tennis")
    if not known:
        assert got is None
        return
    row = json.loads(got[1])["events"][pair.event["id"]]
    assert row["teams"] == pair.event["teams"] and row["prices"] == [-110, 135]


@pytest.mark.parametrize("reason", ["stale-board", "future-board", "replaced", "repriced", "wrong-flag",
                                    "old-winner", "wrong-league", "over-size", "rotated", "pending", "memory",
                                    "no-market", "failed", "locked", "too-many", "wrong-event", "future-price",
                                    "in-place", "refresh", "failed-refresh", "expired-price"])
def test_unproven_inputs_never_stand_in_for_cold_capacity(pair, monkeypatch, reason):
    cache = server._RESULTS
    stamp, status, raw, end = cache[pair.market]
    if reason == "stale-board":
        cache[pair.board] = (stamp - 25, 200, pair.snap["body"], end)
    elif reason == "future-board":
        pair.snap["at"] += 30
    elif reason == "replaced":
        pair.snap["body"] = b"new body"
    elif reason == "repriced":
        pair.snap["price_due"] = stamp - 1
    elif reason == "wrong-flag":
        pair.snap["ua"] = object()
    elif reason == "old-winner":
        stamp -= 35
    elif reason == "wrong-league":
        raw = json.dumps(dict(pair.doc, league="other")).encode()
    elif reason == "over-size":
        raw += b" " * team._MAX_PRICES
    elif reason == "rotated":
        prior = team.games
        def rotate(*args):
            cache.pop(pair.market)
            return prior(*args)
        monkeypatch.setattr(team, "games", rotate)
    elif reason == "pending":
        raw = json.dumps(dict(pair.doc, pending=True)).encode()
    elif reason == "memory":
        pair.mem["container_anon_mb"] = 4250
    elif reason == "no-market":
        cache.pop(pair.market)
    elif reason == "failed":
        status = 503
    elif reason == "locked":
        pair.event["lock_utc"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        if pair.sport in ("nba", "nfl"):
            pair.item["rec"] = json.dumps({"event": pair.event, "sport": pair.sport}).encode()
    elif reason == "too-many":
        pair.snap["index"] = {i: pair.item for i in range(20000)}
    elif reason == "wrong-event":
        pair.doc["games"][0].update(id="other", teams=["Other", "Draw", "Unknown"])
        raw = json.dumps(pair.doc).encode()
    elif reason == "future-price":
        pair.doc["games"][0]["seen_at"] = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        raw = json.dumps(pair.doc).encode()
    elif reason == "expired-price":
        pair.doc["games"][0]["seen_at"] = (datetime.now(timezone.utc) - timedelta(hours=9)).isoformat()
        raw = json.dumps(pair.doc).encode()
    elif reason == "in-place":
        prior = team.games
        def replace(*args):
            pair.snap["index"] = {}
            return prior(*args)
        monkeypatch.setattr(team, "games", replace)
    elif reason == "refresh":
        server._INFLIGHT[pair.board] = threading.Event()
    elif reason == "failed-refresh":
        cache[("!fail", pair.market)] = (stamp, (503, b"source"), None, end)
    if pair.market in cache:
        cache[pair.market] = (stamp, status, raw, end)
    try:
        assert pair.read() == (503, {"error": "temporarily_busy"})
    finally:
        server._INFLIGHT.pop(pair.board, None)
    assert ("ws_team_odds", pair.sport) not in cache


@pytest.mark.parametrize("update", ["winner", "board", "pending", "withdrawn", "locked", "unrelated", "same", "memory"])
def test_capacity_wait_may_finish_on_a_newly_published_pair_only(pair, update, monkeypatch):
    key = pair.board if update == "board" else pair.market
    old = server._RESULTS.pop(key)
    calls = []
    clock = [10.]
    original = team._local_games

    def check(*args):
        calls.append(pair.sport)
        return original(*args)

    def complete(kind, end, first):
        assert first and kind == "prices"
        clock[0] = end
        if update == "same":
            return False
        if update == "unrelated":
            server._RESULTS[("winner_games", "other")] = old
        else:
            server._RESULTS[key] = old
        if update == "pending":
            server._INFLIGHT[key] = threading.Event()
        elif update == "withdrawn":
            server._RESULTS[("!fail", key)] = (old[0], (503, b"source"), None, old[3])
        elif update == "locked":
            pair.snap["price_due"] = time.time() - 1
        elif update == "memory":
            pair.mem["container_anon_mb"] = 4250
        return False

    monkeypatch.setattr(team, "_local_games", check)
    monkeypatch.setattr(bt, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time))
    monkeypatch.setattr(bt, "COLD_WAIT_S", 3.)
    monkeypatch.setattr(bt, "_wait_slot", complete)
    try:
        status, body = pair.read()
        if update in ("board", "winner"):
            assert status == 200 and pair.event["id"] in body["events"]
            assert ("!fail", ("ws_team_odds", pair.sport)) not in server._RESULTS
            assert pair.read() == (status, body)
        else:
            assert (status, body) == (503, {"error": "temporarily_busy"})
        assert len(calls) == (1 if update in ("unrelated", "same") else 2)
    finally:
        server._INFLIGHT.pop(key, None)


def test_a_combined_team_label_does_not_hide_the_first_valid_pair(pair):
    # The first offer for an event can have one compound team field. Later
    # offers carry the ordered pair, just as in the regular board_events pass.
    rec = {"sport": pair.sport, "event": dict(pair.event, teams=["Pine/North"])}
    item = {"rec": rec} if pair.sport in ("soccer", "tennis") else {"e": pair.event["id"], "rec": json.dumps(rec).encode()}
    pair.snap["index"] = {0: item, 1: pair.item}
    status, payload = pair.read()
    assert status == 200 and payload["events"][pair.event["id"]]["prices"] == [-110, 135]


def test_never_join_foreign_callbacks_or_smoke_requests(pair):
    with smoke_ns.scope("offline"):
        assert pair.read()[0] == 503
    server._RESULTS.pop(("!fail", ("ws_team_odds", pair.sport)), None)
    def no(*args):
        pytest.fail("custom input accessed from a local join")
    assert team.shared(server, pair.sport, no, no) is server._ADMISSION_BUSY


def test_overlap_keeps_one_small_turn_and_never_runs_a_refresh_locally(pair, monkeypatch):
    def denied(*args):
        pytest.fail("refresh skipped its normal admission check")
    with team._LOCAL_CS2:
        assert pair.read()[0] == 503
    server._RESULTS.pop(("!fail", ("ws_team_odds", pair.sport)), None)
    monkeypatch.setattr(team, "_local_games", denied)
    def compute():
        pytest.fail("unexpected full build")
    compute.local_games = denied
    assert server._build_shared(("ws_team_odds", pair.sport), compute, optional=True) is server._ADMISSION_BUSY
