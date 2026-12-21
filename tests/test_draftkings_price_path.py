"""Offline: real ESPN -> revision store -> sports snapshot -> both member handlers."""
import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import book_providers
from price_contracts import draftkings_prices as prices
import workspace_api
import workspace_books
import workspace_draftkings as dk
import workspace_game_books as bridge
import workspace_sports
from sports import game_books
from sports.games import espn_props, store


SPORTS = {"nba": ("basketball", "Total Points", "points"),
          "nfl": ("football", "Total Passing Yards (incl. overtime)", "pass_yds")}


def item(league, price=None):
    family, name, _ = SPORTS[league]
    base = f"https://sports.core.api.espn.com/v2/sports/{family}/leagues/{league}"
    return {
        "competition": {"$ref": base + "/events/123/competitions/123?lang=en&region=us"},
        "athlete": {"$ref": base + "/seasons/2026/athletes/7"},
        "provider": {"$ref": base + "/casinos/100"},
        "type": {"id": "8", "name": name},
        "open": {"target": {"value": 123.5}},
        "current": {"target": {"value": 122.5}},
        "odds": {"american": {"value": price}},
        "lastUpdated": "2026-10-01T00:00Z",
    }


def parse(league, *items):
    return espn_props.parse({"items": list(items)}, league, SPORTS[league][0], "123", "100",
                            "DraftKings", {"7": {"player": "Synthetic Player"}})


def test_captured_nfl_thresholds_are_not_american_prices():
    path = Path(__file__).parents[1] / "sports/tests/fixtures/games/espn_propbets_nfl_401873011.json"
    rows = espn_props.parse(json.loads(path.read_bytes()), "nfl", "football", "401873011", "100", "DraftKings")
    assert any(row["line"] >= 100 for row in rows)
    assert all(row["reported_prices"] is row["price_under"] is row["price_over"] is None for row in rows)


@pytest.mark.parametrize("key,old,new", [
    ("competition", "competitions/123", "competitions/124"),
    ("competition", "events/123", "events/1234"),
    ("competition", "nfl", "nba"),
    ("provider", "casinos/100", "casinos/101"),
    ("athlete", "football", "basketball"),
    ("athlete", "espn.com", "espn.com.invalid"),
])
def test_mixed_source_identity_rejected_before_storage(key, old, new):
    raw = item("nfl", -111)
    raw[key]["$ref"] = raw[key]["$ref"].replace(old, new)
    assert parse("nfl", raw) == []


def test_no_guessing_fields_or_sides_or_choosing_by_order():
    raw = item("nba")
    raw["open"]["odds"] = {"american": {"value": -105}}
    raw["current"]["target"]["displayValue"] = "+123"
    raw["odds"]["american"]["displayValue"] = "-125"
    raw["side"] = "over"  # not an established part of the ESPN player contract
    assert parse("nba", raw)[0]["reported_prices"] is None
    raw["odds"]["american"]["value"] = "+115"
    parsed = parse("nba", raw, item("nba", -121))
    assert parsed == parse("nba", item("nba", -121), raw)
    assert json.loads(parsed[0]["reported_prices"]) == [-121, 115]
    assert parsed[0]["price_over"] is parsed[0]["price_under"] is None
    assert parse("nba", raw, item("nba", -121), item("nba", -103))[0]["reported_prices"] is None
    crossed = copy.deepcopy(raw)
    crossed["type"]["name"] = "Total Assists"
    assert not parse("nba", raw, crossed)


@pytest.mark.parametrize("value", [None, True, [], {}, 0, "N/A", "EVEN", "1e3", "1_13", 1.9, 99, 100001,
                                   -109.2, float("inf"), float("nan")])
def test_placeholders_are_not_prices(value):
    assert prices.fields([value], value, value) == {
        "reported_prices": [], "price_over": None, "price_under": None, "price_side_known": False}


def test_side_qualification_never_mixes_revisions():
    assert prices.fields([-120, 111], -130, 116)["reported_prices"] == []
    assert prices.fields([], -110, None, known=False) == prices.fields([-110])
    assert prices.fields(["-119"], None, -119)["price_over"] is None
    assert prices.fields([], None, "+113")["price_under"] == 113
    assert prices.fields([])["price_side_known"] is False


def test_public_filter_is_per_snapshot_validates_revision_and_preserves_game_metadata():
    quote = {"player_id": "7", "market": "points", "kind": "line", "period": "game", "line": 13.5,
             "seen_at": 10000, "reported_prices": [-115, 102]}
    event = {"league": "nba", "id": "espn:123", "start_utc": 30000, "reference_props": [quote]}
    doc = {"league": "nba", "events": [event], "recent_finals": [{"result": "example"}]}
    def posted(*refs, now=10005):
        body = json.dumps(dict(doc, events=[dict(event, reference_props=list(refs))])).encode()
        filtered = bridge._priced(body, "nba", now)
        assert bridge._priced(body, "nba", now) == filtered   # pure filter; priced() holds the TTL cache (prices-fix-1221)
        result = json.loads(filtered)
        assert result["recent_finals"] == doc["recent_finals"]
        assert json.loads(body)["events"][0]["reference_props"] == list(refs)
        return result["events"][0]["reference_props"]
    assert len(posted(quote)) == 1
    assert not posted(quote, dict(quote, seen_at=10001, reported_prices=[]))
    assert not posted(dict(quote, seen_at=10001, reported_prices=[]), quote)
    assert not posted(quote, dict(quote, reported_prices=[-105]))
    assert not posted(quote, now=15401)
    assert not posted(quote, now=9999)
    assert not posted(dict(quote, seen_at="2026-10-01T01:01:01"))
    assert not posted(dict(quote, source="Another book"))
    assert not posted(dict(quote, player_id=None))
    assert not posted(dict(quote, period=None))
    assert not posted(dict(quote, line=True))
    assert not posted(quote, now=30000)
    event["seen_at"] = 10001
    assert not posted(quote)
    event.pop("seen_at")
    doc["observed_at"] = 8199
    assert not posted(quote)
    doc["observed_at"] = 10002
    assert len(posted(quote)) == 1
    doc["stale"] = True
    assert not posted(quote)


def test_exact_event_clock_sport_and_team_market_do_not_inherit_grade(monkeypatch):
    base = {"sport": "nfl", "event": {"id": "nfl:espn:123", "start_utc": 10000, "status": "scheduled"},
            "player": {"id": "nfl:player:espn:7", "key": "seven"}, "market": {"stat": "pass_yds", "period": "game"},
            "offer": {"platform": "prizepicks", "platform_label": "PrizePicks", "offer_id": "pp", "line": 122.5},
            "scout": {"grade": "B", "side": "over", "projection": 133}, "history": {}}
    prop = {"player_id": "7", "market": "pass_yds", "kind": "line", "period": "game", "line": 122.5,
            "seen_at": 950, "price_over": -400, "price_under": 300}
    event = {"id": "espn:123", "start_utc": 10000, "reference_props": [prop]}
    doc = {"league": "nfl", "events": [event]}
    monkeypatch.setattr(workspace_books, "records", lambda *a: ([base], {}))
    monkeypatch.setattr(bridge, "shared", lambda *a: (200, json.dumps(doc).encode()))
    def read():
        return dk.build(None, "nfl", 1000)[1]["records"]
    assert read()[0]["scout"]["grade"] is None and read()[0]["scout"]["side"] is None
    event["start_utc"] = 11000
    assert not read()
    event["start_utc"] = 10000
    event["league"] = "nba"
    assert not read()
    event["league"] = "nfl"
    base["event"]["status"] = "started"
    assert not read()
    base["event"]["status"] = "scheduled"
    prop["player_id"] = None
    assert not read()


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(game_books.config, "DATA_DIR", tmp_path)
    con = store.connect(tmp_path / "test-game-prices.db", dsn="")
    try:
        yield con
    finally:
        workspace_books.reset()
        bridge._PRICED.clear()
        con.close()


@pytest.mark.parametrize("league", ["nba", "nfl"])
def test_offline_price_path_and_withdrawal(db, league, tmp_path, monkeypatch):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    first = now - timedelta(minutes=5)
    start = (now + timedelta(hours=2)).isoformat()
    games = {"draftkings": {"label": "DraftKings", "markets": {"money-line": {"homeOdds": -155, "awayOdds": 135}}}}
    event = {"id": "espn:123", "league": league, "start_utc": start, "books": games,
             "away": "Away", "home": "Home", "winner_team_ids": ["1", "2"]}
    store.save_snapshot(db, league, "123", "book_game_prices", "espn", event, first)
    base = {"sport": league, "event": {"id": league + ":espn:123", "start_utc": start, "status": "scheduled"},
            "player": {"id": league + ":player:espn:7", "name": "Synthetic Player", "key": "seven"},
            "market": {"stat": SPORTS[league][2], "period": "full_game"},
            "offer": {"platform": "prizepicks", "platform_label": "PrizePicks", "offer_id": "pp", "line": 122.5},
            "scout": {"grade": None, "projection": 121}, "history": {}}

    def read_local(srv, path, q):
        assert path == "/api/sports/game-books" and q == {"league": league}
        code, payload, _ = game_books.view(SimpleNamespace(query=q))
        assert code == 200
        return json.loads(payload), None

    # No poller, network, account configuration or shared disk.
    monkeypatch.setattr(workspace_api, "access", lambda *a: {league: True})
    monkeypatch.setattr(workspace_api, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(book_providers, "enabled", lambda book: book == "draftkings")
    monkeypatch.setattr(book_providers, "start", lambda *a: None)
    monkeypatch.setattr(workspace_sports, "call", read_local)
    monkeypatch.setattr(workspace_books, "records", lambda *a: ([base], {}))
    srv = SimpleNamespace(shared=lambda key, compute, **kw: compute())
    handler = SimpleNamespace(send=lambda status, body, *a: (status, json.loads(body)))
    handler.send_shared = lambda key, status, body, **kw: handler.send(status, body)

    def read():
        assert game_books.refresh(db, league, now) == {"events": 1}
        code, public = workspace_api.get_game_books(handler, srv, {"league": league}, None, None, None)
        assert code == 200 and public["events"][0]["books"] == games
        code, board = workspace_api.get_book_board(handler, srv, {"sport": league, "book": "draftkings"}, None, None, None)
        assert code == 200
        return public["events"][0]["reference_props"], board

    unpriced = parse(league, item(league))[0]
    assert store.save_prop_lines(db, [unpriced], first) == 1
    refs, board = read()
    assert refs == board["records"] == [] and board["coverage"]["no_price"] == 1
    quoted = parse(league, item(league, "-115"), item(league, "+102"))[0]
    assert store.save_prop_lines(db, [quoted], first + timedelta(seconds=1)) == 1
    refs, board = read()
    offer = board["records"][0]["offer"]
    assert refs[0]["reported_prices"] == offer["reported_prices"] == [-115, 102]
    assert not offer["price_side_known"] and not offer["slip"]
    assert not offer["over"]["offered"] and not offer["under"]["offered"]

    # Existing nullable American side columns, independent of raw unordered ESPN data.
    labelled = dict(unpriced, price_over=-115, price_under=102)
    assert store.save_prop_lines(db, [labelled], first + timedelta(seconds=2)) == 1
    refs, board = read()
    offer = board["records"][0]["offer"]
    assert offer["price_side_known"] is True and refs[0]["price_over"] == offer["price_over"] == -115
    assert offer["reported_prices"] == [-115, 102] and offer["over"]["price"] is None
    assert board["records"][0]["extra"]["reference_only"] and not board["records"][0]["extra"]["price_comparable"]
    swapped = dict(labelled, price_over=102, price_under=-115)
    assert store.save_prop_lines(db, [swapped], first + timedelta(seconds=3)) == 1
    assert store.save_prop_lines(db, [labelled], first + timedelta(seconds=2)) == 0
    refs, board = read()
    assert refs[0]["price_over"] == board["records"][0]["offer"]["price_over"] == 102
    assert board["records"][0]["offer"]["revision"] != offer["revision"]

    # The newer summary has no corresponding player quote. Never carry the previous one forward.
    store.save_snapshot(db, league, "123", "book_game_prices", "espn", event, first + timedelta(seconds=4))
    refs, board = read()
    assert refs == board["records"] == []
    assert store.save_prop_lines(db, [swapped], first + timedelta(seconds=5)) == 0
    assert read()[0][0]["price_under"] == -115
    assert store.save_prop_lines(db, [unpriced], first + timedelta(seconds=6)) == 1
    refs, board = read()
    assert refs == board["records"] == [] and board["coverage"]["no_price"] == 1
