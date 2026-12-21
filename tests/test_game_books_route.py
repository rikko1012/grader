from types import SimpleNamespace
import workspace_api


def test_game_prices_require_the_leagues_existing_access(monkeypatch):
    import workspace_game_books
    calls = []
    monkeypatch.setattr(workspace_api, "access", lambda *a: {"nba": False, "nfl": False})
    monkeypatch.setattr(workspace_game_books, "shared", lambda *a: calls.append(a))
    h = SimpleNamespace(send=lambda status, body: (status, body))
    assert workspace_api.get_game_books(h, None, {"league": "nba"}, None, None, None)[0] == 404
    assert workspace_api.get_game_books(h, None, {"league": "cs2"}, None, None, None)[0] == 400
    assert not calls


def test_game_prices_pass_only_valid_league_to_shared_cache(monkeypatch):
    import workspace_game_books
    calls = []
    monkeypatch.setattr(workspace_api, "access", lambda *a: {"nba": True, "nfl": True})
    def shared(srv, league):
        calls.append(league)
        return 200, b'{"events":[]}'
    monkeypatch.setattr(workspace_game_books, "shared", shared)
    encoded = []
    def send_shared(key, status, body, keep):
        encoded.append((key, body, keep))
        return status, body
    h = SimpleNamespace(send_shared=send_shared)
    for league in ("nfl", "nba"):
        assert workspace_api.get_game_books(h, None, {"league": league}, None, None, None)[0] == 200
    assert calls == ["nfl", "nba"]
    assert encoded == [(("ws_game_books", league), b'{"events":[]}', 60) for league in calls]

def test_bridge_wrong_league(monkeypatch):
    import workspace_game_books as bridge
    import workspace_sports
    class Server:
        def shared(self,key,compute,ttl):return compute()
    monkeypatch.setattr(workspace_sports,'call',lambda *a: ({'league':'nba','events':[]},None))
    assert bridge.shared(Server(),'nfl')[0]==503


def test_winner_games_keep_only_real_moneylines_on_the_offered_team(monkeypatch):
    import json
    import workspace_game_books as bridge
    srv = SimpleNamespace(shared=lambda key, compute, ttl: compute())
    event = {"id": "espn:42", "home": "Home", "away": "Away", "seen_at": "seen", "start_utc": "start",
             "books": {"dk": {"label": "DraftKings", "markets": {"money-line": {"homeOdds": -120},
                                                                  "spread": {"awayOdds": -110}}}},
             "reference_props": ["player threshold"]}
    doc = {"observed_at": "read", "events": [event, dict(event, id="spread-only", books={})]}
    monkeypatch.setattr(bridge, "shared", lambda *args: (200, json.dumps(doc).encode()))
    status, body = bridge.moneylines(srv, "nba")
    games = json.loads(body)["games"]
    assert status == 200 and len(games) == 1 and games[0]["teams"] == ["Away", "Home"]
    assert games[0]["quotes"] == [{"source": "DraftKings", "kind": "american", "prices": [None, -120]}]
    assert games[0]["seen_at"] == "seen" and b"reference_props" not in body
    assert games[0]["pick"]["team"] in games[0]["teams"]
    assert "tie-break" in games[0]["pick"]["basis"]


# ------------------------------------------------------------------ soccer / tennis: columns from explicit provider fields
import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data" / "v3_moneylines"


def _now_iso(sec=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _kambi(home, away, outcomes, sport="soccer", **kw):
    m = {"sport": sport, "platform": "betrivers", "source": "kambi", "jurisdiction": "US-OH", "offer_id": "1",
         "match": f"{home} - {away}", "teams": [home, away], "competition": "Italy / Serie A", "start": _now_iso(7200),
         "scope": "FULL_TIME" if sport == "soccer" else None, "market_type": "Match", "main": True,
         "outcomes": outcomes, "observed_at": _now_iso(-20)}
    m.update(kw)
    return m


def _o(label, american, participant=None, typ=None, sel=None):
    return {"selection_id": sel or label, "label": label, "participant": participant, "type": typ, "line": None, "american": american}


def _games(monkeypatch, sport, markets):
    import workspace_game_books as bridge
    import workspace_sports
    doc = {"sport": sport, "built_at": _now_iso(-10), "game_odds": markets}
    monkeypatch.setattr(workspace_sports, "call", lambda *a, **k: (doc, None))
    st, body = bridge.moneylines(SimpleNamespace(shared=lambda key, compute, ttl: compute()), sport)
    assert st == 200, body
    return json.loads(body)["games"]


LECCE = [_o("2", -129, "Atalanta", "OT_TWO"), _o("1", 300, "Lecce", "OT_ONE"), _o("X", 285, None, "OT_CROSS")]   # shuffled


def test_soccer_kambi_1x2_columns_named_by_participant_home_draw_away(monkeypatch):
    g, = _games(monkeypatch, "soccer", [_kambi("Lecce", "Atalanta", LECCE)])
    assert g["teams"] == ["Lecce", "Draw", "Atalanta"] and g["home"] == "Lecce" and g["away"] == "Atalanta"
    assert g["label"] == "Lecce vs Atalanta" and g["competition"] == "Italy / Serie A"
    assert g["quotes"] == [{"source": "BetRivers", "kind": "american", "prices": [300, 285, -129],
                            "description": "American odds · US-OH", "seen_at": g["seen_at"]}]
    assert g["pick"] is None


def test_soccer_espn_draftkings_heading_matches_column_order(monkeypatch):
    dk = _kambi("Espanyol", "Getafe", [_o("Getafe", 340, sel="away"), _o("Draw", 220, sel="draw"), _o("Espanyol", -105, sel="home")],
                platform="draftkings", source="espn", match="Getafe at Espanyol", competition="Soccer", scope="regulation",
                jurisdiction="US (feed does not identify state)")
    g, = _games(monkeypatch, "soccer", [dk])
    assert g["teams"] == ["Espanyol", "Draw", "Getafe"] and g["label"] == "Espanyol vs Getafe"
    assert g["quotes"][0]["prices"] == [-105, 220, 340] and "competition" not in g        # 'Soccer' is not a competition


def test_tennis_players_mapped_by_identity_when_fixture_order_differs(monkeypatch):
    t = _kambi("Luca Castagnola", "Ioannis Kountourakis",
               [_o("Ioannis Kountourakis", 150, "Ioannis Kountourakis", "OT_TWO"), _o("Luca Castagnola", -190, "Luca Castagnola", "OT_ONE")],
               sport="tennis", competition="Challenger / Chisinau")
    g, = _games(monkeypatch, "tennis", [t])
    assert g["teams"] == ["Luca Castagnola", "Ioannis Kountourakis"] and g["quotes"][0]["prices"] == [-190, 150]
    assert g["label"] == "Luca Castagnola vs Ioannis Kountourakis" and "home" not in g


@pytest.mark.parametrize("defect", ["identity_vs_type", "unplaced", "duplicate_side", "half_time", "set_scope", "no_teams"])
def test_unmappable_or_non_full_match_markets_dropped(monkeypatch, defect):
    sport = "tennis" if defect == "set_scope" else "soccer"
    m = _kambi("Lecce", "Atalanta", copy.deepcopy(LECCE))
    if defect == "identity_vs_type":                       # Atalanta's outcome typed as the home side: refused, never guessed
        m["outcomes"][0]["type"] = "OT_ONE"
        m["outcomes"][1]["type"] = "OT_TWO"
    if defect == "unplaced":
        m["outcomes"][2] = _o("Z", 285)
    if defect == "duplicate_side":
        m["outcomes"][2] = _o("1", 285, "Lecce", "OT_ONE")
    if defect == "half_time":
        m["scope"] = "FIRST_HALF"
    if defect == "set_scope":
        m = _kambi("A", "B", [_o("A", -150, "A", "OT_ONE"), _o("B", 120, "B", "OT_TWO")], sport="tennis", scope="SET_1")
    if defect == "no_teams":
        m.pop("teams")
    assert _games(monkeypatch, sport, [m]) == []


def test_same_fixture_two_books_one_card_two_rows(monkeypatch):
    br = _kambi("Lecce", "Atalanta", LECCE, observed_at=_now_iso(-40))
    dk = _kambi("Lecce", "Atalanta", [_o("Lecce", 290, sel="home"), _o("Draw", 270, sel="draw"), _o("Atalanta", -125, sel="away")],
                platform="draftkings", source="espn", match="Atalanta at Lecce", competition="Soccer", scope="regulation",
                jurisdiction="US (feed does not identify state)", observed_at=_now_iso(-5))
    other_start = _kambi("Lecce", "Atalanta", LECCE, start=_now_iso(90000))             # another start: its own card
    games = _games(monkeypatch, "soccer", [dk, br, other_start])
    assert len(games) == 2
    g = games[0]
    assert [q["source"] for q in g["quotes"]] == ["BetRivers", "DraftKings"]
    assert [q["prices"] for q in g["quotes"]] == [[300, 285, -129], [290, 270, -125]]
    assert g["seen_at"] == br["observed_at"] and g["competition"] == "Italy / Serie A"   # the oldest row; the named competition


def _real_board(sport):
    """Production rows (sports expansion board 2026-11-30, 06:52Z soccer / 07:16Z tennis), moved so the newest row is 20 s old."""
    board = json.loads((DATA / f"exp_{sport}.json").read_text(encoding="utf-8"))
    newest = max(m["observed_at"] for m in board["game_odds"])
    shift = datetime.now(timezone.utc) - timedelta(seconds=20) - datetime.fromisoformat(newest.replace("Z", "+00:00"))
    for m in board["game_odds"]:
        for k in ("start", "observed_at"):
            m[k] = (datetime.fromisoformat(m[k].replace("Z", "+00:00")) + shift).strftime("%Y-%m-%dT%H:%M:%SZ")
    return board


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_real_provider_rows_place_every_price_by_its_own_outcome(monkeypatch, sport):
    """Each column's price is the price of the outcome whose participant / ESPN side names that column, whatever the order."""
    board = _real_board(sport)
    games = _games(monkeypatch, sport, board["game_odds"])
    mains = [m for m in board["game_odds"] if m["main"] and m["market_type"] == "Match"]
    fixtures = {(m["teams"][0], m["teams"][1], m["start"]) for m in mains}
    assert len(games) == len(fixtures) == (8 if sport == "soccer" else 6)
    for g in games:
        cols = g["teams"]
        for q in g["quotes"]:
            src = next(m for m in mains if m["teams"][0] == cols[0] and m["teams"][-1] == cols[-1]
                       and (m["platform"] == "draftkings") == (q["source"] == "DraftKings"))
            want = []
            for c in cols:
                o = next(o for o in src["outcomes"] if (o.get("participant") or o["label"]) == c
                         or (c == "Draw" and (o.get("type") == "OT_CROSS" or o.get("selection_id") == "draw")))
                want.append(o["american"])
            assert q["prices"] == want, (g["label"], q)
    if sport == "soccer":
        assert sum(len(g["quotes"]) == 2 for g in games) == 3 and all(g["teams"][1] == "Draw" for g in games)
    else:
        assert any(m["outcomes"][0]["type"] == "OT_TWO" for m in mains)                    # the reversed listings are covered
