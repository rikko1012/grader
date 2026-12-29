"""A cached empty board must not outlive discovery of the first eligible quote."""
import pytest

import league_ready
import server
import workspace_newsports
from tests.test_workspace_newsports_1211 import (  # noqa: F401
    API, S, SW, board, call, env, member, ns, offer,
)


@pytest.mark.parametrize("sport,stat,scope,role", [
    ("mlb", "hits", "full_game", "1B"),
    ("wnba", "points", "full_game", "G"),
    ("cod", "kills", "map1", None),
    ("valorant", "kills", "maps1_2", None),
])
def test_discovery_replaces_cached_empty_board_and_retires_last_line(ns, monkeypatch, sport, stat, scope, role):
    monkeypatch.setattr(server.Handler, "_v3_on", lambda self: True, raising=False)
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    monkeypatch.setenv(SW[sport], "1")
    monkeypatch.delenv("SCOUT_NS_RESEARCH_SYNC_1228", raising=False)
    league_ready.reset()

    def refresh(offers):
        S.offers_file(ns.root, sport, offers)
        assert member.run(ns.root, sports=[sport])["sports"][sport]["rows"] == len(offers)
        # Simulate the periodic poll completing. Keep both the previous web
        # snapshot and the prepared response in place across the transition.
        workspace_newsports._build(server, sport)
        status, me = call(ns, "GET", API + "me")
        assert status == 200 and bool(me["sports"].get(sport)) == bool(offers)
        status, page = board(ns, sport)
        assert status == 200 and len(page["records"]) == len(offers)
        return league_ready._READY[sport]

    try:
        quiet = refresh([])
        line = offer(sport, "new", stat=stat, scope=scope, role=role)
        open_board = refresh([line])
        assert open_board is not quiet
        assert refresh([]) is not open_board
        assert refresh([line]) is not quiet
        monkeypatch.delenv(SW[sport])
        assert board(ns, sport)[0] == 404
    finally:
        league_ready.reset()
