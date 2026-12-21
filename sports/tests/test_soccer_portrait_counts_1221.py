"""Counters are for source eligibility on fresh Underdog soccer offers, never a claim of cached photos."""
import json

from sports import expansion_board as board, expansion_history as history, expansion_images as images
from sports import expansion_odds, expansion_sources

ART = "https://assets.underdogfantasy.com/player-images/fifa/"
PHOTO = ART + "player_3f681c1e-528a-47c8-ae25-159d9442fce4.jpg"


def test_reasons_are_exclusive_and_deduplicated_by_exact_athlete(tmp_path):
    def player(i, url, **fields):
        return {"id": str(i), "sport_id": "FIFA", "image_url": url, **fields}

    shared = PHOTO.replace("3f681c1e", "3f681c1f")
    body = {"players": [player(1, PHOTO), player(2, None), player(3, ART + "avatar.png"),
                        player(4, shared, combo=True), player(5, PHOTO.replace("/fifa/", "/nba/")),
                        player(6, PHOTO + "?private"), player(7, shared), player(8, shared),
                        player(9, PHOTO.replace("3f681c1e", "3f681c1a")), player(9, None),
                        player("x", PHOTO)]}
    offers = [{"platform": "underdog", "player_id": f"soccer:underdog:{i}"} for i in (1, 1, 2, 3, 4, 5, 6, 7, 9, "x")]
    counts = {}
    images.remember(body, "soccer", tmp_path, offers=offers, report=counts)
    assert counts == dict(players=9, eligible=1, no_image=1, generic=1, combo=1, other_path=1, other_format=1,
                          shared_or_conflicting=2, invalid_id=1)
    assert images.for_board(tmp_path, offers) == images.from_body(body, "soccer") == {"soccer:underdog:1": PHOTO}
    for bad in [None, {}, {**counts, "url": PHOTO}, {**counts, "players": 1}, {**counts, "generic": True}]:
        assert images.checked_counts(bad) is None


def test_counts_in_existing_ops_only_no_extra_calls_or_stale_carry(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_SOCCER_UNDERDOG", "1")
    monkeypatch.setenv("SCOUT_SOCCER_PP_LEAGUES", "0")
    monkeypatch.setenv("SCOUT_SOCCER_PP_MLS", "0")
    monkeypatch.setattr(board, "_shared_pp", lambda sport: ([], {}))
    monkeypatch.setattr(expansion_odds, "collect", lambda *args: ([], {}))
    requests = []

    def read(sport, url, **kw):
        requests.append(kw["params"])
        return {"players": [{"sport_id": "FIFA", "id": "12", "last_name": "Example", "image_url": PHOTO}],
                "appearances": [{"id": "a", "match_id": "m", "player_id": "12", "team_id": "h"}],
                "games": [{"id": "m", "sport_id": "FIFA", "status": "scheduled", "scheduled_at": "2099-01-01T00:00:00Z",
                           "home_team_id": "h", "away_team_id": "v", "full_team_names_title": "Home vs Away"}],
                "over_under_lines": [{"id": "line", "status": "active", "stat_value": "0.5",
                                      "options": [{"status": "active", "choice": "higher"}],
                                      "over_under": {"category": "player_prop", "appearance_stat": {
                                          "appearance_id": "a", "stat": "period_1_2_goals"}}}]}

    monkeypatch.setattr(expansion_sources, "get_json", read)
    snapshot = board.collect("soccer")
    root = tmp_path / "soccer"
    assert requests == [{"sport_id": "FIFA"}]
    assert len(snapshot["offers"]) == 1
    before = (root / "board.json").read_bytes()
    assert b"underdog_portraits" not in before and "underdog_portraits" not in json.dumps(snapshot)
    report = history.storage_status("soccer")["quotes_history"]["underdog_portraits"]
    assert report["players"] == report["eligible"] == 1
    status = board._read_status(root)
    status["underdog_portraits"]["raw"] = PHOTO
    board._write_status(root, status)
    assert "underdog_portraits" not in history.quotes_history_status(root)
    board.save("soccer", snapshot["offers"], snapshot["sources"], snapshot["built_at"])
    assert before == (root / "board.json").read_bytes()
    assert "underdog_portraits" not in history.quotes_history_status(root)
