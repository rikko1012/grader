"""sweep-1220 D7 (Sports side): the primary board part names, per unstarted game, every roster player the av-1 hold rules out
("av_events"), including a player with no board row at all (live 2026-12-20: Drew Ogletree, IND, Out, had only a listed
Underdog row and it read "Research"). Same availability.hold call as the row holds; no hold, chance or grade changes.
Every name in the fixtures is a TEST FIXTURE."""
import json
from types import SimpleNamespace

from sports import availability as av
from sports import snapshots, store
from sports.tests import test_availability_av1 as base
from sports.tests.test_availability_av1 import KAT, MATE, inj, desig


def _ev(start, away="nba:team:espn:1", home="nba:team:espn:2"):
    return (None, SimpleNamespace(start_utc=start, away_team_id=away, home_team_id=home), None)


def test_av_events_lists_only_held_players_of_unstarted_games():
    events = {"nba:espn:1": _ev("2026-10-23T23:00:00Z"), "nba:espn:2": _ev("2026-10-23T01:00:00Z")}
    team_players = {"nba:team:espn:1": {"p1", "p2"}, "nba:team:espn:2": {"p3"}}
    codes = {("p1", "nba:espn:1"): "av_out", ("p3", "nba:espn:1"): "av_injured_reserve", ("p1", "nba:espn:2"): "av_out"}
    out = snapshots._av_events(events, team_players, "2026-10-23T20:00:00Z", lambda p, e: codes.get((p, e)))
    assert out == {"nba:espn:1": {"p1": av.x_of("av_out"), "p3": av.x_of("av_injured_reserve")}}   # started game left off
    assert snapshots._av_events(events, team_players, "2026-10-23T20:00:00Z", lambda p, e: None) == {}


def _setup(tmp_path, monkeypatch, mate_rd):
    con = store.connect()
    base._world(con)
    store.put(con, inj(KAT, "questionable", "2026-10-23T20:30:00Z"))
    store.put(con, inj(MATE, "out", "2026-10-23T20:30:00Z", as_of="2026-10-23T17:00:00Z"))
    base._news(tmp_path, monkeypatch, {KAT: desig("QUESTIONABLE"), MATE: desig("OUT", mate_rd, "2026-10-23T17:00Z")})
    return con


def test_build_names_a_held_teammate_with_no_board_row(tmp_path, monkeypatch):
    # MATE has no offer on the board; ESPN rules him out past the game -> named for that game. KAT (questionable, with a
    # graded row) is not named and his quotes are not held.
    con = _setup(tmp_path, monkeypatch, "2026-10-25")
    board, pf, _, _ = base._build(con, tmp_path / "b")
    assert board["av_events"] == {pf["markets"][0]["event_id"]: {MATE: av.x_of("av_out")}}
    assert all((q.get("x") or {}).get("v") != "av-1" for q in base._quotes(pf))
    # rollback: the key is never written; everything else on the board is identical
    monkeypatch.setenv("SPORTS_BOARD_AV_EVENTS", "0")
    board0, pf0, _, _ = base._build(con, tmp_path / "c")
    assert "av_events" not in board0
    strip = lambda b: {k: v for k, v in b.items() if k not in ("av_events", "built_at", "as_of")}
    assert json.dumps(strip(board), sort_keys=True) == json.dumps(strip(board0), sort_keys=True)
    con.close()


def test_build_expected_back_is_not_named_and_no_key_is_written(tmp_path, monkeypatch):
    # ESPN expects MATE back by the game (return date = the game's US date): no hold, so no entry and no key at all
    con = _setup(tmp_path, monkeypatch, "2026-10-23")
    board, _, _, _ = base._build(con, tmp_path / "b")
    assert "av_events" not in board
    con.close()


def test_build_held_row_player_is_named_with_the_same_code_as_his_quotes(tmp_path, monkeypatch):
    con = store.connect()
    base._world(con)
    store.put(con, inj(KAT, "out", "2026-10-23T20:30:00Z"))
    base._news(tmp_path, monkeypatch, {KAT: desig(date="2026-10-23T18:00Z")})
    board, pf, _, _ = base._build(con, tmp_path / "b")
    qs = base._quotes(pf)
    assert qs and all(q["x"]["b"] == "av_out" for q in qs)
    eid = pf["markets"][0]["event_id"]
    assert board["av_events"][eid][KAT]["b"] == "av_out"
    con.close()
