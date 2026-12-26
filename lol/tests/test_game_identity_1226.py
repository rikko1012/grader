"""Two Leaguepedia bracket slots may exchange games without exchanging Riot game ids."""
import pytest

from lol.center import build, export, settle, store
from lol.tests.test_center import _ids, con, game_rows, load_world, put  # noqa: F401

FIRST = "2026-10-10T14:00:00Z"
SECOND = "2026-10-17T14:00:00Z"
NOW = "2026-10-18T14:00:00Z"


def fixture(con, *, legacy=False, simultaneous=False):
    load_world(con)
    # The first slot is reused. A distinct game has moved to the second
    # series. Even a rematch with the same teams and players is a new game.
    moved, players = game_rows("M2", 1, "Alpha Esports", "Beta Gaming", "2026-10-17 09:05:00",
                               kills1=(1, 2, 8, 4, 0))
    first = next(r for r in store.current_rows(con, "ScoreboardGames") if r["GameId"] == "M1_1")
    put(con, "ScoreboardGames", [dict(moved, RiotPlatformGameId="BR1_111"), dict(first, RiotPlatformGameId="BR1_222")], at=NOW)
    put(con, "ScoreboardPlayers", players, at=NOW)
    gid = store.entity(con, "game", build.SRC_GAME, "M1_1", at=FIRST)
    store.link_source(con, gid, "game", build.SRC_RIOT, "BR1_111", "first observed", at=FIRST)
    if legacy:
        store.link_source(con, gid, "game", build.SRC_RIOT, "BR1_222", "old collision", at=FIRST if simultaneous else SECOND)
        store.link_source(con, gid, "game", build.SRC_GAME, "M2_1", "reused slot", at=SECOND)
    return gid


@pytest.mark.parametrize("legacy", [False, True])
def test_reassigned_slot_keeps_earlier_riot_game_and_rebuild_is_stable(con, legacy):
    old = fixture(con, legacy=legacy)
    report = build.build(con, NOW)
    assert report["checks"]["game_identity_split"] == 1
    new = store.find_entity(con, "game", build.SRC_RIOT, "BR1_222")
    assert old != new and new
    assert store.find_entity(con, "game", build.SRC_GAME, "M2_1") == old
    assert store.find_entity(con, "game", build.SRC_GAME, "M1_1") == new
    assert store.find_entity(con, "game", build.SRC_RIOT, "BR1_111") == old
    assert con.execute("SELECT COUNT(*) FROM c_games").fetchone()[0] == 3
    assert con.execute("SELECT COUNT(*) FROM c_player_games").fetchone()[0] == 30
    assert con.execute("SELECT COUNT(*) FROM c_player_games p JOIN c_games g USING(gid) WHERE p.sid != g.sid").fetchone()[0] == 0
    assert len(export.rows(con)[1]) == 30
    pid, _ = _ids(con)
    sid = con.execute("SELECT sid FROM c_series WHERE lp_match_id='M1'").fetchone()[0]
    result = settle.settle(con, "underdog", "kills", "maps_1", pid, sid, 4.5)
    assert result["status"] == "graded" and result["actual"] == 3 and result["games"] == [new]
    n = con.execute("SELECT COUNT(*) FROM entity_history WHERE change = 'game_slot_moved'").fetchone()[0]
    assert n == 2
    assert not build.build(con, NOW)["checks"].get("game_identity_split")
    assert con.execute("SELECT COUNT(*) FROM entity_history WHERE change = 'game_slot_moved'").fetchone()[0] == n
    assert store.find_entity(con, "game", build.SRC_RIOT, "BR1_222") == new


def test_unclear_original_does_not_get_a_made_up_history(con):
    fixture(con, legacy=True, simultaneous=True)
    assert build.build(con, NOW)["checks"]["game_identity_ambiguous"] == 2
    assert [r[0] for r in con.execute("SELECT lp_game_id FROM c_games")] == ["M1_2"]
    pid, sid = _ids(con)
    assert settle.settle(con, "underdog", "kills", "maps_1_2", pid, sid, 4.5)["status"] == "pending"


def test_reused_riot_id_or_competing_schedule_id_does_not_duplicate_players(con):
    load_world(con)
    put(con, "ScoreboardGames", [dict(r, RiotPlatformGameId="BR1_111") for r in store.current_rows(con, "ScoreboardGames")], at=NOW)
    assert build.build(con, NOW)["checks"]["game_identity_ambiguous"] == 2
    assert con.execute("SELECT COUNT(*) FROM c_player_games").fetchone()[0] == 0
    original = next(r for r in store.current_rows(con, "ScoreboardGames") if r["GameId"] == "M1_1")
    put(con, "ScoreboardGames", [dict(original, RiotPlatformGameId="BR1_222")], at=NOW)
    sch = next(r for r in store.current_rows(con, "MatchScheduleGame") if r["GameId"] == "M1_1")
    put(con, "MatchScheduleGame", [dict(sch, RiotPlatformGameId="BR1_333")], at=NOW)
    assert build.build(con, NOW)["checks"]["game_identity_ambiguous"] == 1
    assert [r[0] for r in con.execute("SELECT lp_game_id FROM c_games")] == ["M1_2"]


@pytest.mark.parametrize("change", ["sid='other'", "gid='other'", "game_n=3"])
def test_inconsistent_player_row_is_not_a_dnp_or_a_partial_grade(con, change):
    load_world(con)
    build.build(con, NOW)
    pid, sid = _ids(con)
    con.execute(f"UPDATE c_player_games SET {change} WHERE game_n = 1 AND pid = ?", (pid,))
    assert len(export.rows(con)[1]) == 19
    assert settle.settle(con, "underdog", "kills", "maps_1_2", pid, sid, 4.5)["status"] == "pending"
    assert settle.settle(con, "underdog", "kills", "maps_2", pid, sid, 4.5)["actual"] == 4


def test_same_number_remake_does_not_supply_a_players_stat(con):
    load_world(con)
    build.build(con, NOW)
    pid, sid = _ids(con)
    con.execute("INSERT INTO c_games(gid, sid, game_n, remake) VALUES ('remake', ?, 1, 1)", (sid,))
    con.execute("INSERT INTO c_player_games(gid, pid, sid, game_n, kills) VALUES ('remake', ?, ?, 1, 90)", (pid, sid))
    result = settle.settle(con, "underdog", "kills", "maps_1_2", pid, sid, 4.5)
    assert result["status"] == "rule_unverified" and result["actual"] == 7
    assert "remake" not in result["games"]
    for scope in ("maps_1_1", "maps_0", "maps_-1"):
        assert settle.settle(con, "underdog", "kills", scope, pid, sid, 4.5)["status"] == "unsupported"


def test_fantasy_settlement_requires_the_archived_provider_and_offer_period(con):
    load_world(con)
    build.build(con, NOW)
    pid, sid = _ids(con)
    for platform, scope in (("underdog", "maps_2"), ("underdog", "maps_1_3"), ("prizepicks", "maps_1_2_3")):
        assert settle.settle(con, platform, "fantasy_points", scope, pid, sid, 39.5)["status"] == "unsupported"
    result = settle.settle(con, "underdog", "fantasy_points", "maps_1_2_3", pid, sid, 39.5)
    assert result["status"] == "graded" and result["actual"] == 35 and result["game_numbers"] == [1, 2]
    assert settle.settle(con, "underdog", "fantasy_points", "maps_1", pid, sid, 39.5)["actual"] == 16
    assert settle.settle(con, "underdog", "fantasy_points", "maps_1_2", pid, sid, 39.5)["actual"] == 35


def test_wrong_series_participants_block_only_the_conflicting_game_and_support_aliases(con):
    load_world(con)
    build.build(con, NOW)
    pid, sid = _ids(con)
    before = export.rows(con)[1]
    team = con.execute("SELECT team1 FROM c_games WHERE game_n = 2").fetchone()[0]
    con.execute("UPDATE c_games SET team1 = 'other' WHERE game_n = 2")
    assert len(export.rows(con)[1]) == 10
    assert settle.settle(con, "underdog", "kills", "maps_1_2", pid, sid, 4.5)["status"] == "pending"
    assert settle.settle(con, "underdog", "kills", "maps_1", pid, sid, 4.5)["actual"] == 3
    store.set_meta(con, "merged:other", team)
    assert export.rows(con)[1] == before  # All ten opponent totals also survive the merge.
    assert settle.settle(con, "underdog", "kills", "maps_1_2", pid, sid, 4.5)["actual"] == 7


@pytest.mark.parametrize("field", ["tid", "opp_tid"])
def test_inconsistent_player_teams_cannot_enter_a_read_or_grade(con, field):
    load_world(con)
    build.build(con, NOW)
    pid, sid = _ids(con)
    before = export.rows(con)[1]
    player = con.execute("SELECT * FROM c_player_games WHERE pid=? AND game_n=1", (pid,)).fetchone()
    con.execute(f"UPDATE c_player_games SET {field}='unknown' WHERE pid=? AND game_n=1", (pid,))
    assert len(export.rows(con)[1]) == 19
    assert settle.settle(con, "underdog", "kills", "maps_1_2", pid, sid, 5.5)["status"] == "pending"
    assert settle.settle(con, "underdog", "kills", "maps_2", pid, sid, 5.5)["actual"] == 4
    store.set_meta(con, "merged:unknown", player[field])
    assert export.rows(con)[1] == before
    assert settle.settle(con, "underdog", "kills", "maps_1_2", pid, sid, 5.5, tid=player["tid"])["actual"] == 7
    assert settle.settle(con, "underdog", "kills", "maps_1_2", pid, sid, 5.5, tid=player["opp_tid"])["status"] == "pending"


@pytest.mark.parametrize("scores", [(None, None), (1, 0), (1, 1), (2, 2), (2, None)])
def test_short_total_needs_a_terminal_score_even_when_a_winner_is_known(con, scores):
    load_world(con)
    build.build(con, NOW)
    pid, sid = _ids(con)
    con.execute("UPDATE c_series SET score1=?,score2=? WHERE sid=?", (*scores, sid))
    for stat in ("kills", "fantasy_points"):
        out = settle.record(con, "test", "underdog", stat, "maps_1_2_3", pid, sid, 5.5)
        assert out["status"] == "pending" and "actual" not in out
    assert not con.execute("SELECT * FROM lol_settlements").fetchall()
    assert settle.settle(con, "underdog", "kills", "maps_1", pid, sid, 5.5)["actual"] == 3


def test_nullified_series_and_forfeited_map_do_not_become_training_games(con):
    load_world(con)
    build.build(con, NOW)
    pid, sid = _ids(con)
    con.execute("UPDATE c_games SET ff=1 WHERE game_n=2")
    assert len(export.rows(con)[1]) == 10
    assert settle.settle(con, "underdog", "kills", "maps_1_2", pid, sid, 5.5)["status"] == "void"
    con.execute("UPDATE c_series SET nullified=1")
    assert not export.rows(con)[1]
    assert settle.settle(con, "underdog", "kills", "maps_1", pid, sid, 5.5)["status"] == "pending"
