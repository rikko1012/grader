"""All inputs are synthetic or the repository's stored ESPN summary fixtures."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest

import research_games as games
import team_odds
from sports import game_books


NOW = datetime(2026, 11, 20, 13, 10, tzinfo=timezone.utc)
TEAMS = ["First Club", "Other Club"]


def iso(delta=0):
    return (NOW + timedelta(seconds=delta)).isoformat()


def server():
    def forbidden(*args, **kwargs):
        raise AssertionError("optional enrichment must never warm a feed")
    return SimpleNamespace(_RESULTS={}, _RG=threading.Lock(), shared=forbidden, moneylines_payload=forbidden)


def install(srv, key, doc, when=NOW, status=200):
    srv._RESULTS[key] = (when.timestamp(), status, json.dumps(doc).encode(), when.timestamp() + 30, 400)


def quote(**kw):
    return dict({"kind": "american", "prices": [120, -140], "source": "DraftKings", "teams": TEAMS,
                 "seen_at": iso(-30), "expires_at": iso(170)}, **kw)


def doc(sport="nfl", eid="nfl:espn:1", **kw):
    return {"sport": sport, "events": {eid: quote(**kw)}}


def result(srv, cut, now=NOW):
    return games.payload(srv, cut["sport"], cut, now)["events"]


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setenv("SCOUT_TEAM_ODDS", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setattr(games, "_CUTS", {})
    monkeypatch.setattr(games, "_PREVIOUS", games.OrderedDict())


@pytest.mark.parametrize("sport", team_odds.SPORTS)
def test_fourteen_sports_use_existing_primary_only(sport):
    if sport in team_odds.POLY or sport == "lol":
        kw = {"kind": "chance", "source": "Polymarket", "prices": [.34, .66]}
    elif sport == "cs2":
        kw = {"kind": "decimal", "source": "Thunderpick", "prices": [1.6, 2.23]}
    else:
        kw = {"draw": 240} if sport == "soccer" else {}
    event = result(server(), doc(sport, "event", **kw))["event"]
    book, = event["books"]
    assert sum(book["fair"]) == pytest.approx(1)
    assert len(book["fair"]) == (3 if sport == "soccer" else 2)
    if book["kind"] == "chance":
        assert book["reference_only"] and "best" not in event
        assert book["fair"] == pytest.approx([.34, .66])
    else:
        assert len(event["best"]) == len(book["fair"])
    assert not {"model", "value", "form"}.intersection(event)
    assert "move" not in book


@pytest.mark.parametrize("bad", [
    {"prices": [120, None]}, {"prices": [120, -56]}, {"prices": [float("nan"), -140]},
    {"prices": [120, False]}, {"prices": [120]}, {"prices": [120, -110, 175]},
    {"seen_at": iso(1)}, {"seen_at": iso(-21601)}, {"seen_at": "2026-11-20T13:00:00"},
    {"seen_at": "!"}, {"expires_at": iso(0)}, {"expires_at": None}, {"draw": 210},
    {"teams": ["ABC", "abc"]}, {"teams": ["OK", ""]}, {"source": ""}, {"kind": "unsupported"},
    {"kind": "decimal", "prices": [1, 2]}, {"kind": "chance", "prices": [.51, 1]},
])
def test_incomplete_unbound_or_stale_primary_is_hidden(bad):
    assert result(server(), doc(**bad)) == {}


def test_only_source_stamp_changes_establish_movement():
    srv = server()
    def read(eid="E", **kw):
        return result(srv, doc("nba", eid, **kw))[eid]["books"][0]
    first = read()
    point = {"seen_at": iso(-10), "prices": [110, -130]}
    latest = read(**point)
    assert latest["move"] == pytest.approx([v - old for v, old in zip(latest["fair"], first["fair"])])
    assert latest["previous_at"] == first["seen_at"]
    assert latest == read(**point)
    assert "move" not in read()  # a late old cut cannot roll the cursor back
    assert "move" not in read("other", **point)
    assert "move" not in read(teams=TEAMS[::-1], **point)
    assert "move" not in read(source="Different", **point)
    assert "move" not in read(seen_at=iso(-10), prices=[160, -170])  # conflicting timestamp
    assert "move" not in read(seen_at=iso(-3), prices=[155, -165])


def soccer_game():
    return {"id": "fixture:test", "teams": ["Other Club", "Draw", "First Club"], "start": iso(1900),
            "seen_at": iso(-30), "quotes": [
                {"source": "DraftKings", "kind": "american", "prices": [150, 210, 242]},
                {"source": "BetRivers", "kind": "american", "prices": [160, 214, 232], "seen_at": iso(-20)},
                {"source": "Late", "kind": "american", "prices": [999, 999, 999], "seen_at": iso(-301)},
                {"source": "OneSide", "kind": "american", "prices": [999, None, 999]}],
            "pick": {"team": "Other Club", "version": "winner-research-1"}}


def test_regulation_draw_orientation_all_three_prices_and_best():
    srv = server()
    game = soccer_game()
    install(srv, ("winner_games", "soccer"), {"league": "soccer", "games": [game]})
    cut = doc("soccer", "evt", prices=[242, 150], draw=210)
    before = deepcopy(cut)
    event = result(srv, cut)["evt"]
    assert cut == before
    dk, br = event["books"]
    assert dk["decimal"] == pytest.approx([3.42, 2.5, 3.1])
    assert br["prices"] == [232, 160] and br["draw"] == 214
    implied = [1 / 3.32, 1 / 2.6, 1 / 3.14]
    assert br["fair"] == pytest.approx([v / sum(implied) for v in implied])
    assert [p["source"] for p in event["best"]] == ["DraftKings", "BetRivers", "BetRivers"]
    assert [p["decimal"] for p in event["best"]] == pytest.approx([3.42, 2.6, 3.14])
    assert "model" not in event and "value" not in event
    assert not result(srv, doc("soccer", "evt", prices=[242, 150]))


@pytest.mark.parametrize("change", ["duplicate", "academy", "replayed", "timestamp", "wrong_league", "started", "draw", "same_pair_twice"])
def test_unverified_secondary_identity_fails_closed(change):
    srv = server()
    game = soccer_game()
    body = {"league": "soccer", "games": [game]}
    cut = doc("soccer", "evt", prices=[242, 150], draw=210)
    if change == "duplicate":
        body["games"].append(dict(game, id="other", start=iso(44000)))
    if change == "academy":
        game["teams"][0] += " U21"
    if change == "replayed":
        game["quotes"][0]["prices"][0] += 1
    if change == "timestamp":
        game["quotes"][0]["seen_at"] = iso(-27)
    if change == "wrong_league":
        body["league"] = "tennis"
    if change == "started":
        game["start"] = iso(0)
    if change == "draw":
        game["teams"][1] = "Unknown"
    if change == "same_pair_twice":
        cut["events"]["a second event"] = deepcopy(cut["events"]["evt"])
    install(srv, ("winner_games", "soccer"), body)
    assert len(result(srv, cut)["evt"]["books"]) == 1


def test_cs2_linked_event_uses_exchange_orientation_and_own_contracts():
    srv = server()
    match = {"match_id": "hltv:1", "start": iso(3200), "teams": {"a": TEAMS[1], "b": TEAMS[0]},
             "thunderpick": {"eligible": True, "odds_a": 1.45, "odds_b": 2.65, "retrieved_at": iso(-30)},
             "platforms": {
                 "polymarket": {"team_a_name": TEAMS[0], "team_b_name": TEAMS[1], "usable": True, "prob_a": .42},
                 "kalshi": {"team_a_name": TEAMS[1], "team_b_name": TEAMS[0], "usable": True,
                            "prob_a": .56, "prob_b_yes": .46}}}
    body = {"matches": [match], "at": iso(), "sources": {"kalshi": {"age_s": 12}, "polymarket": {"age_s": 30}}}
    cut = doc("cs2", "hltv:1", source="Thunderpick", kind="decimal", prices=[2.65, 1.45])
    install(srv, ("moneylines",), body)
    event = result(srv, cut)["hltv:1"]
    books = {b["source"]: b for b in event["books"]}
    assert books["Polymarket"]["prices"] == [.42, .58]
    assert books["Kalshi"]["prices"] == [.46, .56]
    assert books["Kalshi"]["fair"][0] == pytest.approx(.46 / 1.02)
    assert all(p["source"] == "Thunderpick" for p in event["best"])
    del match["platforms"]["kalshi"]["prob_b_yes"]
    body["sources"]["polymarket"]["age_s"] = 181
    install(srv, ("moneylines",), body)
    assert len(result(srv, cut)["hltv:1"]["books"]) == 1


def test_cs2_history_requires_exact_resident_fixture_pair_and_current_hltv_cut(monkeypatch):
    srv = server()
    match = {"match_id": "hltv:1", "start": iso(3600), "teams": {"a": TEAMS[1], "b": TEAMS[0]},
             "thunderpick": {"eligible": True, "odds_a": 1.45, "odds_b": 2.65, "retrieved_at": iso(-30)}}
    install(srv, ("moneylines",), {"at": iso(-5), "matches": [match]})
    board = {"match_id": "hltv:1", "start": iso(3600), "teams": {
        "a": {"key": "team:2", "name": TEAMS[1]}, "b": {"key": "team:1", "name": TEAMS[0]}}}
    cache = {"at": NOW.timestamp() - 20, "data": [board]}
    observed = NOW.timestamp() - 80
    day = NOW.date().isoformat()

    def form(team, scores):
        return {"key": team, "form": {"series": [
            {"date": (NOW - timedelta(days=i + 2)).date().isoformat(), "hltv_match": i + 20,
             "won": s[0] > s[2], "maps": s} for i, s in enumerate(scores)]}}

    def blocked(*args, **kwargs):
        raise AssertionError("no board build or evidence reads")

    left = form("team:1", ["2-0", "2-1", "1-2"])
    right = form("team:2", ["0-2", "2-1"])
    evidence = {"ok": True, "source": "hltv", "cutoff_day": day, "teams": {"a": left, "b": right}}
    entry = {"at": observed, "ok": True, "ev": evidence}
    monkeypatch.setitem(sys.modules, "moneyline", SimpleNamespace(_BOARD=cache, board=blocked))
    monkeypatch.setitem(sys.modules, "ml_sides", SimpleNamespace(
        _LOCK=threading.Lock(), _ckey=lambda a, b, d: (*sorted((a, b)), d.isoformat()),
        _EV={("team:1", "team:2", day): entry}, FORM_DAYS=120, EVIDENCE_TTL=900,
        evidence=blocked, sides_for_board=blocked))
    cut = doc("cs2", "hltv:1", source="Thunderpick", kind="decimal", prices=[2.65, 1.45])

    def view():
        return result(srv, cut)["hltv:1"]

    first, second = view()["form"]
    assert first == {"n": 3, "margins": [2, 1, -1], "streak": "W2", "rest_days": 1,
                     "last_date": "2026-11-18", "unit": "maps"}
    assert second["margins"] == [-2, 1] and second["streak"] == "L1"
    assert "model" not in view()
    for target, key, bad in ((cache, "at", NOW.timestamp() - 121), (board, "start", iso(3800)),
                             (board, "match_id", "hltv:2"), (board["teams"]["a"], "key", "team:3"),
                             (entry, "at", NOW.timestamp() - 901), (entry, "ok", False),
                             (evidence, "source", "stored copy"), (evidence, "cutoff_day", "2020-01-01")):
        value = target[key]
        target[key] = bad
        assert "form" not in view()
        target[key] = value
    left["form"]["series"][0]["won"] = False
    assert view()["form"][0] is None
    right["form"]["series"][0]["date"] = day
    assert "form" not in view()


def make_form_event(sport="nba"):
    return {"id": "espn:1", "league": sport, "away": "First Club", "home": "Other Club",
            "winner_team_ids": ["1", "2"], "start_utc": iso(86400), "seen_at": iso(-30),
            "books": {"draftkings": {"label": "DraftKings", "markets": {
                "money-line": {"awayOdds": 120, "homeOdds": -140},
                "spread": {"awayOdds": -105, "homeOdds": -115, "awaySpread": 2.5, "homeSpread": -2.5},
                "totals": {"overOdds": -109, "underOdds": -111, "total": 215.5}}}},
            "winner_matchup": {"ESPN matchup projection": .4},
            "reference_props": [{"private": "unrelated row"}]}


def league_winner(sport):
    from gradecore import winner
    game = {"id": "espn:1", "teams": TEAMS[:], "away": TEAMS[0], "home": TEAMS[1], "start": iso(86400),
            "seen_at": iso(-30), "quotes": [{"source": "DraftKings", "kind": "american", "prices": [120, -140]}]}
    game["pick"] = winner.game_pick(game, {"ESPN matchup projection": .4})
    return {"league": sport, "observed_at": iso(), "games": [game]}


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_exact_released_pick_only_no_recomputation(sport):
    srv, cut, feed = server(), doc(sport, sport + ":espn:1", teams=["FST", "OTH"]), league_winner(sport)
    raw = make_form_event(sport)
    install(srv, ("ws_game_books", sport), {"league": sport, "source": "ESPN", "observed_at": iso(), "events": [raw]})
    install(srv, ("winner_games", sport), feed)
    event = result(srv, cut)[sport + ":espn:1"]
    pick = event["pick"]
    assert all(pick[k] == v for k, v in feed["games"][0]["pick"].items())
    assert event["scope"] == "Full game" and event["market_id"] == "espn:1"
    assert games._date(event["start"]) == games._date(raw["start_utc"])
    assert games._date(pick["at"]) == games._date(raw["seen_at"]) and pick["expires_at"] == event["expires_at"]
    assert set(pick) == {"team", "board_team", "basis", "version", "factors", "source", "at", "expires_at"}
    assert pick["board_team"] == ["FST", "OTH"][TEAMS.index(pick["team"])]
    reversed_cut = doc(sport, sport + ":espn:1", teams=TEAMS[::-1])
    assert "pick" not in result(srv, reversed_cut)[sport + ":espn:1"]
    for bad in ({"version": "future"}, {"factors": []}, {"basis": "grade"}, {"team": "Other"},
                {"factors": [{"team": TEAMS[0], "label": "Late", "weight": 1}]},
                {"factors": [{"team": TEAMS[0], "label": "DraftKings", "weight": .5}]}):
        broken = deepcopy(feed)
        broken["games"][0]["pick"].update(bad)
        install(srv, ("winner_games", sport), broken)
        assert "pick" not in result(srv, cut)[sport + ":espn:1"]


@pytest.mark.parametrize("change", [
    lambda d: d.update(observed_at=iso(-1801)),
    lambda d: d.update(observed_at=iso(1)),
    lambda d: d["games"][0].update(start=iso(84300)),
    lambda d: d["games"][0].update(id="espn:2"),
    lambda d: d["games"][0].update(seen_at=iso(-29)),
    lambda d: d["games"][0].update(teams=list(reversed(TEAMS))),
    lambda d: d["games"][0]["quotes"][0].update(prices=[121, -140]),
    lambda d: d["games"].append(deepcopy(d["games"][0])),
])
def test_mismatched_published_decision_has_no_scope_or_pick(change):
    srv, feed = server(), league_winner("nba")
    change(feed)
    install(srv, ("ws_game_books", "nba"), {"league": "nba", "source": "ESPN", "observed_at": iso(),
                                          "events": [make_form_event()]})
    install(srv, ("winner_games", "nba"), feed)
    event = result(srv, doc("nba", "nba:espn:1"))["nba:espn:1"]
    assert event["books"] and not set(event).intersection({"pick", "market_id", "scope"})


def test_series_pick_follows_current_decision_and_map_pool_never_waits_for_expired_exchange():
    from workspace_game_books import attach_series_pick
    srv = server()
    match = {"match_id": "hltv:1", "start": iso(200), "teams": {"a": TEAMS[1], "b": TEAMS[0]},
             "scope": "series", "bo": 3, "started": False, "tie_possible": False,
             "thunderpick": {"eligible": True, "odds_a": 1.45, "odds_b": 2.65, "p_a": .65, "p_b": .35,
                             "retrieved_at": iso(-30)}, "side": {"composite": {"signals": {"map_pool": .7}}},
             "platforms": {"polymarket": {"team_a_name": TEAMS[1], "team_b_name": TEAMS[0],
                                           "usable": True, "prob_a": .42}}}
    attach_series_pick(match, None)
    body = {"matches": [match], "at": iso(), "sources": {"polymarket": {"age_s": 177}}}
    cut = doc("cs2", "hltv:1", source="Thunderpick", kind="decimal", prices=[2.65, 1.45])
    install(srv, ("moneylines",), body)
    event = result(srv, cut)["hltv:1"]
    assert event["pick"]["team"] == match["research_pick"]["team"] == TEAMS[1]
    assert event["scope"] == "Series · Bo3" and event["situations"][0]["label"] == "Map pool · " + TEAMS[1]
    assert games._date(event["pick"]["expires_at"]) == games._date(iso(3))
    expired = result(srv, cut, NOW + timedelta(seconds=4))["hltv:1"]
    assert expired["books"] and "pick" not in expired and "situations" not in expired
    body["sources"]["polymarket"]["age_s"] = 30
    match["thunderpick"]["retrieved_at"] = iso(-200)
    install(srv, ("moneylines",), body)
    poly = doc("cs2", "hltv:1", source="Polymarket", kind="chance", prices=[.58, .42])
    event = result(srv, poly)["hltv:1"]
    assert event["pick"]["team"] == match["pick_without_book"]["team"] == TEAMS[0]
    assert "best" not in event
    match["scope"] = "map"
    install(srv, ("moneylines",), body)
    assert "pick" not in result(srv, poly)["hltv:1"]


def test_fixture_scope_is_full_market_with_exact_teams_start_and_draw_not_a_winner_grade():
    srv, game = server(), soccer_game()
    game["id"] = "fixture:" + json.dumps([TEAMS[1], TEAMS[0], game["start"]])
    game["pick"] = league_winner("nba")["games"][0]["pick"]
    install(srv, ("winner_games", "soccer"), {"league": "soccer", "observed_at": iso(), "games": [game]})
    event = result(srv, doc("soccer", "evt", prices=[242, 150], draw=210))["evt"]
    assert event["scope"] == "Match result (90 min + stoppage)" and "pick" not in event


def final(days, gap, **kw):
    return dict({"home_id": "1", "away_id": "2", "home_score": 87 + gap, "away_score": 87,
                 "start": iso(-86400 * days), "fetched_at": iso(-86400 * days + 8000)}, **kw)


def test_recorded_finals_recent_only_by_cutoff_and_raw_teams():
    event = make_form_event()
    history = [final(n, 3 if n <= 3 else -7) for n in range(12, 0, -1)] + [
        final(1, 24, fetched_at=iso(-5)), final(1, 19, available_at=iso(-5)), final(121, 14),
        final(1, 44, away_id="1"), final(2, 36, away_id="A", home_id="B"), final(0, 11)]
    event["recent_form"] = game_books.recent_form(history, event, event["seen_at"])
    assert game_books.recent_form([final(1, 0)], event, event["seen_at"])[0]["streak"] == "T1"
    assert game_books.recent_form([final(121, 14)], event, event["seen_at"]) is None
    assert game_books.recent_form([final(1, 18, away_id="3")], event, event["seen_at"])[1] is None
    srv = server()
    install(srv, ("ws_game_books", "nba"), {"league": "nba", "events": [event]})
    cut = doc("nba", "nba:espn:1", teams=["FC", "OC"])
    out = result(srv, cut)["nba:espn:1"]
    left, right = out["form"]
    assert left["margins"] == [3, 3, 3] + [-7] * 7
    assert right["margins"] == [-v for v in left["margins"]]
    assert left["n"] == 10 and left["rest_days"] == 1
    assert left["streak"] == "W3" and right["streak"] == "L3"
    book, = out["books"]
    assert book["spread"]["lines"] == [2.5, -2.5] and book["spread"]["prices"] == [-105, -115]
    assert book["total"]["line"] == 215.5 and book["total"]["prices"] == [-109, -111]
    assert sum(book["total"]["fair"]) == pytest.approx(1.0)
    assert not {"model", "value", "reference_props", "winner_matchup"}.intersection(out)
    assert "unrelated row" not in json.dumps(out)


def test_bad_spread_or_partial_total_cannot_borrow_a_side():
    srv = server()
    event = make_form_event()
    markets = event["books"]["draftkings"]["markets"]
    markets["spread"]["homeSpread"] = -4
    del markets["totals"]["underOdds"]
    install(srv, ("ws_game_books", "nba"), {"league": "nba", "events": [event]})
    event = result(srv, doc("nba", "nba:espn:1"))["nba:espn:1"]
    assert not {"spread", "total"}.intersection(event["books"][0])


def test_sports_snapshot_projects_only_prior_recorded_finals(tmp_path, monkeypatch):
    from sports.games import store

    target = tmp_path / "game-books.json"
    monkeypatch.setattr(game_books, "path", lambda league: target)
    db = store.connect(tmp_path / "games.sqlite", dsn="")
    try:
        event = make_form_event()
        for i, row in enumerate([final(4, -6), final(2, 8), final(1, -12, fetched_at=iso(-1))]):
            store.save_game(db, {"game": dict(row, league="nba", event_id="past-" + str(i), completed=1),
                                 "teams": [], "players": [], "plays": []})
        store.save_snapshot(db, "nba", event["id"], "book_game_prices", "espn", event, NOW - timedelta(seconds=30))
        assert game_books.refresh(db, "nba", NOW) == {"events": 1}
    finally:
        db.close()
    saved = json.loads(target.read_bytes())
    current = saved["events"][0]
    assert current["recent_form"][0]["margins"] == [8, -6]
    assert "recent_form" not in current["winner_matchup"]
    assert current["winner_matchup"]["ESPN matchup projection"] == .4
    srv = server()
    install(srv, ("ws_game_books", "nba"), saved)
    summary = result(srv, doc("nba", "nba:espn:1"))["nba:espn:1"]
    assert summary["form"][1]["margins"] == [-8, 6]
    assert "model" not in summary and "value" not in summary


def fixture(sport):
    path = Path(__file__).resolve().parents[1] / "sports" / "tests" / "fixtures" / "game_books"
    data = json.loads((path / (sport + ".json")).read_text(encoding="utf-8"))
    info = data["header"]["competitions"][0]
    # The stored NBA summary is post-game. Borrow the market schema only,
    # make the pregame state and probabilities in this scenario explicit.
    if sport == "nba":
        assert game_books.parse_summary(data) is None
    info["status"] = {"type": {"state": "pre", "completed": False}}
    info["date"] = iso(2700)
    data["predictor"] = {team["homeAway"] + "Team": {
        "id": team["team"]["id"], "gameProjection": "46.2" if team["homeAway"] == "away" else "53.8"}
        for team in info["competitors"]}
    return data


def projection_case(sport, body, change=lambda raw: None):
    raw = game_books.parse_summary(body)
    raw["seen_at"] = iso(-30)
    money = raw["books"]["draftkings"]["markets"]["money-line"]
    eid = sport + ":" + raw["id"]
    cut = doc(sport, eid, teams=[raw["away"], raw["home"]], prices=[money["awayOdds"], money["homeOdds"]])
    bundle = {"league": sport, "source": "ESPN", "observed_at": iso(-5), "events": [raw]}
    change(bundle)
    srv = server()
    install(srv, ("ws_game_books", sport), bundle)
    return result(srv, cut)[eid]


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_verified_external_model_and_two_way_net_per_unit(sport):
    body = fixture(sport)
    out = projection_case(sport, body)
    assert out["model"]["ps"] == pytest.approx([.462, .538])
    assert out["model"]["source"] == "ESPN matchup predictor"
    assert out["model"]["at"] == out["seen_at"]
    if sport == "nba":
        assert out["value"] == pytest.approx([.462 * 2.3 - 1, .538 * (1 + 100 / 154) - 1])
    else:
        assert "value" not in out
    del body["predictor"]
    out = projection_case(sport, body)
    assert "model" not in out and "value" not in out


@pytest.mark.parametrize("change", ["wrong_id", "sum", "missing", "event", "team", "replaced", "lagged", "future", "old_cut", "stale"])
def test_unverified_forecast_is_never_reconstructed(change):
    body = fixture("nba")
    if change == "wrong_id":
        body["predictor"]["awayTeam"]["id"] = "not this team"
    if change == "sum":
        body["predictor"]["awayTeam"]["gameProjection"] = "45.8"
    if change == "missing":
        del body["predictor"]["homeTeam"]["gameProjection"]

    def alter(bundle):
        event = bundle["events"][0]
        if change == "event":
            event["research_projection"]["event_id"] = "espn:different"
        if change == "team":
            event["winner_team_ids"] = event["winner_team_ids"][::-1]
        if change == "replaced":
            event["books"]["draftkings"]["markets"]["money-line"]["awayOdds"] += 1
        if change == "lagged":
            event["seen_at"] = iso(-38)
        if change == "future":
            bundle["observed_at"] = iso(1)
        if change == "old_cut":
            bundle["observed_at"] = iso(-1801)
        if change == "stale":
            bundle["stale"] = True

    out = projection_case("nba", body, alter)
    assert "model" not in out and "value" not in out


@pytest.mark.parametrize("change", ["period", "header", "three_way", "missing_team", "mismatch", "other_price", "scope", "multiple"])
def test_uncertain_settlement_preserves_projection_but_not_value(change):
    body = fixture("nba")
    provider = body["pickcenter"][0]
    if change == "period":
        provider["period"] = "1H"
    if change == "header":
        provider["header"]["text"] = "Regulation Only"
    if change == "three_way":
        provider["moneyline"]["tie"] = {"close": {"odds": "+1800"}}
    if change == "missing_team":
        del provider["homeTeamOdds"]["teamId"]
    if change == "mismatch":
        provider["moneyline"]["home"]["close"]["link"] = {"tracking": {"tags": {"gameId": "other"}}}
    if change == "scope":
        provider["moneyline"]["scope"] = "regulation"
    if change == "multiple":
        body["pickcenter"].append(deepcopy(provider))

    def alter(bundle):
        if change == "other_price":
            bundle["events"][0]["research_projection"]["draftkings_2way_ot"] = [160, -180]

    out = projection_case("nba", body, alter)
    assert "model" in out and "value" not in out


def test_shared_never_creates_a_cold_price_and_respects_switches(monkeypatch):
    srv = server()
    for key in (("ws_team_odds", "nba"), ("ws_team_odds", "nfl")):
        install(srv, key, doc(), when=datetime.now(timezone.utc) - timedelta(seconds=121))
    for sport in ("nba", "nfl", "cs2", "lol"):
        status, raw = games.shared(srv, sport)
        assert status == 200 and json.loads(raw) == {"sport": sport, "events": {}, "pending": True}
    assert games.shared(srv, "bad")[0] == 404
    assert games.shared(srv, "nba", b"invalid")[0] == 503
    assert games.shared(srv, "nba", json.dumps(doc()).encode())[0] == 503
    for gate in ("SCOUT_TEAM_ODDS", "SCOUT_RESEARCH_1220"):
        monkeypatch.setenv(gate, "0")
        assert games.shared(srv, "nba")[0] == 404
        monkeypatch.setenv(gate, "1")


def test_shared_build_once_across_readers_never_reuses_an_expired_quote(monkeypatch):
    class Clock(datetime):
        current = NOW

        @classmethod
        def now(cls, tz=None):
            return cls.current

    monkeypatch.setattr(games, "datetime", Clock)
    srv = server()
    cuts = []
    original = games.payload

    def count(*args, **kwargs):
        cuts.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(games, "payload", count)
    install(srv, ("ws_team_odds", "nfl"), doc(expires_at=iso(2)))
    with ThreadPoolExecutor(max_workers=24) as pool:
        responses = list(pool.map(lambda _: games.shared(srv, "nfl"), range(700)))
    assert len(cuts) == 1
    assert all(status == 200 and data is responses[0][1] for status, data in responses)
    assert "nfl:espn:1" in json.loads(responses[0][1])["events"]
    Clock.current += timedelta(seconds=2)
    assert json.loads(games.shared(srv, "nfl")[1])["events"] == {}
    install(srv, ("ws_team_odds", "nfl"), doc(prices=[116, -124]))
    assert json.loads(games.shared(srv, "nfl")[1])["events"]["nfl:espn:1"]["prices"] == [116, -124]
    assert len(cuts) == 3
