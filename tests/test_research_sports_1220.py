"""research-1220 NBA / NFL research (research_sports): gamelog and split sample numbers from the card's own trimmed history file
(workspace_sports.trim shape), through the routes with the card's shared player read (no other sports-service read)."""
import json

import research_sports as S


def _hist(n=20):
    games = []
    for i in range(n):
        games.append({"start_utc": f"2026-12-{20 - i:02d}T01:00:00Z", "opponent": "BOS" if i % 2 else "NYK", "opp_id": "t1" if i % 2 else "t2",
                      "home": i % 2 == 0, "played": i != 3, "values": {"pts": 20 + i % 5, "reb": None if i == 5 else 7},
                      "season": 2026, "season_type": "regular", "parts": {"min": 30 + i % 4}})
    return {"games": games}


X = {"st": "pts", "l": 21.5, "scope": "full_game", "pid": "nba:player:espn:1"}


def test_gamelog_and_split_from_the_card_file():
    gl = S.gamelog(X, _hist(), "nba")
    assert gl["coverage"]["games"] == 19 and gl["series"][0]["date"] == "2026-12-20" and "hit rate" not in json.dumps(gl).lower()
    assert "reb" not in gl["series"][4]["values"]                     # game 5 (game 3 not played): missing is absent, never 0
    sp = S.split(X, _hist(), {"home": "away", "last": "5", "tier": "S"}, "nba")
    assert sp["n"] == 5 and sp["filters"] == {"last": "5", "home": "away"} and sp["split_chance"]["available"] is False
    sp = S.split(X, _hist(), {"opp": "BOS", "min_lo": "32"}, "nba")
    assert all(v >= 0 for v in sp["histogram"][0]) and sp["n"] == sum(1 for i in range(20) if i % 2 and i != 3 and 30 + i % 4 >= 32)
    assert sp["thin"] == (sp["n"] < 8)


def test_period_lines_never_count_full_game_values():
    """Review finding 5: the history holds full-game values; a 1Q / 1H line was tallied against them (nearly all Over)."""
    x = dict(X, scope="1q", l=5.5)
    sp = S.split(x, _hist(), {"last": "10"}, "nba")
    assert sp["available"] is False and sp["reason"] == S.PERIOD_SPLIT and sp["split_chance"]["available"] is False
    assert "over" not in sp and "n" not in sp
    gl = S.gamelog(x, _hist(), "nba")
    assert gl["line"] is None and gl["note"] and gl["coverage"]["games"] == 19
    assert S.gamelog(X, _hist(), "nba")["line"] == 21.5


class _H:
    def __init__(self):
        self.out = None

    def send(self, status, body, headers=None):
        self.out = (status, json.loads(body) if isinstance(body, (bytes, bytearray)) else body)


def test_routes_read_the_card_file(monkeypatch):
    import server
    import research_api
    import research_cache
    import workspace_api as wa
    import workspace_sports as ws
    reads = []
    snap = dict(ws._SNAP["nba"], index={("prizepicks", "pp:9"): dict(X)})
    monkeypatch.setitem(ws._SNAP, "nba", snap)
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: snap)
    monkeypatch.setattr(ws, "_player", lambda srv, lg, pid, path: reads.append(path) or _hist())
    monkeypatch.setattr(wa, "_sport_q", lambda h, srv, q: q.get("sport"))
    server._RESULTS.clear()
    research_cache.clear()
    q = {"sport": "nba", "book": "prizepicks", "id": "pp:9"}
    h = _H()
    research_api.get_research(h, server, dict(q, tab="gamelog"), "m", False, "research")
    assert h.out[0] == 200 and h.out[1]["market"] == "pts" and reads == ["/api/sports/history"]
    research_api.get_research(h, server, dict(q, tab="defense"), "m", False, "research")
    assert h.out == (200, {"sport": "nba", "available": False, "reason": S.UNAVAILABLE["defense"]})
    research_api.get_split(h, server, dict(q, last="10"), "m-sports-test", False, "research-split")
    assert h.out[0] == 200 and h.out[1]["n"] == 10
    research_api.get_research(h, server, dict(q, id="pp:none", tab="gamelog"), "m", False, "research")
    assert h.out[0] == 404
    monkeypatch.setattr(ws, "_player", lambda srv, lg, pid, path: None)        # the sports service did not answer: 503, never data
    server._RESULTS.clear()
    research_cache.clear()
    research_api.get_research(h, server, dict(q, tab="gamelog"), "m", False, "research")
    assert h.out[0] == 503
