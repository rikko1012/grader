"""SCOUT_ALL_DFS_PROPS (2026-12-22): preserve every player prop offered on Sleeper, Dabble,
Splash, EPICK, and HotStreak instead of dropping unmapped stats."""
import book_providers as bp
import scout_flags


def test_sleeper_keeps_unmapped_props_when_flag_on(monkeypatch):
    raw = [{
        "sport": "nba",
        "status": "active",
        "game_status": "pre_game",
        "subject_type": "player",
        "outcome_type": "over_under",
        "line_type": "normal",
        "wager_type": "fantasy_score",
        "subject_id": "101",
        "game_id": "g1",
        "updated_at": 1700000000000,
        "options": [
            {"outcome": "over", "status": "active", "outcome_value": 34.5, "payout_multiplier": 1.77, "subject_team": "LAL", "line_id": "o1"},
            {"outcome": "under", "status": "active", "outcome_value": 34.5, "payout_multiplier": 1.77, "subject_team": "LAL", "line_id": "u1"},
        ],
    }]
    players = {"nba": {"101": {"name": "Test Player", "team": "LAL"}}}
    stats = {"nba": {"pts": ("points", "full_game")}}

    monkeypatch.delenv("SCOUT_ALL_DFS_PROPS", raising=False)
    off_offers, off_skipped, _ = bp.parse_sleeper(raw, 1700000100.0, players, stats)
    assert off_offers == []
    assert any("unmapped stat" in k for k in off_skipped)

    monkeypatch.setenv("SCOUT_ALL_DFS_PROPS", "1")
    on_offers, on_skipped, _ = bp.parse_sleeper(raw, 1700000100.0, players, stats)
    assert len(on_offers) == 1
    assert on_offers[0]["stat"] == "fantasy_score"
    assert on_offers[0]["period"] == "full_game"
    assert on_offers[0]["unmapped_stat"] is True
    assert not any("unmapped stat" in k for k in on_skipped)


def test_dabble_keeps_unmapped_props_when_flag_on(monkeypatch):
    doc = {
        "data": {
            "id": "fix-1",
            "status": "Open",
            "advertisedStart": "2099-01-01T00:00:00Z",
            "teams": [{"name": "Boston Celtics"}, {"name": "Miami Heat"}],
            "markets": [{"id": "m1", "status": "open", "isDfsAllowed": True, "isDisplayed": True}],
            "playerProps": [
                {"selectionId": "s1", "marketId": "m1", "lineType": "over", "value": 42.5, "isOptimal": True,
                 "isDisplayed": True, "stats": ["Fantasy Score"], "playerId": "p1", "playerName": "Jayson Tatum", "teamName": "Boston Celtics"},
                {"selectionId": "s2", "marketId": "m1", "lineType": "under", "value": 42.5, "isOptimal": True,
                 "isDisplayed": True, "stats": ["Fantasy Score"], "playerId": "p1", "playerName": "Jayson Tatum", "teamName": "Boston Celtics"},
            ],
            "prices": [
                {"marketId": "m1", "selectionId": "s1", "price": 1.85},
                {"marketId": "m1", "selectionId": "s2", "price": 1.85},
            ],
        }
    }
    stats = {"nba": {"Points": ("points", "full_game")}}

    monkeypatch.delenv("SCOUT_ALL_DFS_PROPS", raising=False)
    off_offers, off_skipped = bp.parse_dabble(doc, 1700000100.0, "nba", stats)
    assert off_offers == []
    assert any("unmapped stat" in k for k in off_skipped)

    monkeypatch.setenv("SCOUT_ALL_DFS_PROPS", "1")
    on_offers, on_skipped = bp.parse_dabble(doc, 1700000100.0, "nba", stats)
    assert len(on_offers) == 1
    assert on_offers[0]["stat"] == "fantasy_score"
    assert on_offers[0]["period"] == "full_game"
    assert on_offers[0]["unmapped_stat"] is True


def test_splash_keeps_unmapped_props_when_flag_on(monkeypatch):
    doc = {
        "data": [{
            "id": "sp1",
            "league": "nba",
            "game_id": "g1",
            "game_start": 4102444800000,
            "status": "active",
            "type": "first_quarter_points",
            "entity_name": "Stephen Curry",
            "entity_id": "sc1",
            "team_abbr": "GSW",
            "line": 7.5,
            "pick_config": {"options": [
                {"direction": "over", "probability": 0.52},
                {"direction": "under", "probability": 0.48},
            ]},
        }],
        "included": {
            "games": [{"id": "g1", "status": "SCHEDULED", "home_team": "GSW", "away_team": "LAL"}],
            "teams": [{"id": "t1", "alias": "GSW"}],
        },
    }
    stats = {"nba": {"points": ("points", "full_game")}}
    leagues = {"nba": "nba"}

    monkeypatch.setenv("SCOUT_ALL_DFS_PROPS", "1")
    offers, skipped = bp.parse_splash(doc, 1700000100.0, stats, leagues)
    assert len(offers) == 1
    assert offers[0]["stat"] == "first_quarter_points"
    assert offers[0]["period"] == "q1"


def test_flag_registered_in_scout_flags():
    names = {s.name for s in scout_flags.SWITCHES}
    assert "SCOUT_ALL_DFS_PROPS" in names
