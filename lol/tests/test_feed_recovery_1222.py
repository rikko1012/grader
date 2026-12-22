import json
import time

import feedgate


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
