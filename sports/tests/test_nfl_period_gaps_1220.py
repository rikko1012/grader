"""NFL period Form never averages a sample that silently lost the player's busy games.

Sweep 1220 D2: a rush/rec/pass group whose play log does not reconcile with the
official box is dropped for that game. Empty games (0 = 0) always reconcile, so
the leftover period sample was biased toward 0 (Anthony Richardson Sr. 1H rush
yards showed Form 0.0 from n=4 while his 61- and 53-yard starts were missing).
"""

import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from sports import listed, listed_research as research, names
from sports.tests.test_period_inventory_1213 import NOW

PID = "4429084"
WHO = "Anthony Richardson Sr."
DAY = 86400


def box(att, yds, td=0, rushing=True):
    facts = {"passing.passingAttempts": 0, "passing.completions": 0, "passing.passingYards": 0,
             "passing.passingTouchdowns": 0}
    if rushing:
        facts.update({"rushing.rushingAttempts": att, "rushing.rushingYards": yds,
                      "rushing.rushingTouchdowns": td})
    return facts


def rushes(q_yards):
    """Return a valid 4-quarter log with one rush per (quarter, yards) pair."""
    out = []
    for seq, (q, y) in enumerate(q_yards, 1):
        out.append(dict(seq=seq, period=q, play_id="r%d" % seq, type="Rush", yards=y,
                        athletes=json.dumps([dict(id=PID, role="rusher")])))
    for q in (1, 2, 3, 4):
        seq = len(out) + 1
        out.append(dict(seq=seq, period=q, play_id="o%d" % seq, type="Timeout", yards=0, athletes="[]"))
    out.sort(key=lambda p: (p["period"], p["seq"]))
    for i, p in enumerate(out, 1):
        p["seq"] = i
    return out


def build(games):
    """games: newest first, each (facts, plays). Event ids are '1'..'n'."""
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE sports_game_games (
          league, event_id, start, home_id, away_id, home_abbr, away_abbr, n_plays,
          pbp_source, participants, ended_at, fetched_at, state, season_type, box_source, completed);
        CREATE TABLE sports_game_players (
          league, event_id, player_key, player, athlete_id, team_id, opp_id, starter, stats, played);
        CREATE TABLE sports_game_teams (league, event_id, team_id, opp_id, stats);
    """)
    logs = {}
    for i, (facts, plays) in enumerate(games, 1):
        when = NOW - i * 7 * DAY
        eid = str(i)
        logs[eid] = plays
        db.execute(
            "INSERT INTO sports_game_games VALUES (" + ",".join("?" * 16) + ")",
            ("nfl", eid, listed.iso(when), "h", "v", "IND", "TEN", len(plays), "full", 1,
             listed.iso(when + 12000), listed.iso(when + 13000), "post", 2, "full", 1),
        )
        db.execute(
            "INSERT INTO sports_game_players VALUES (" + ",".join("?" * 10) + ")",
            ("nfl", eid, names.key(WHO), WHO, PID, "h", "v", 1, json.dumps(facts), 1),
        )
    db.commit()
    return db, logs


def row(scope):
    return listed.make_row("pp-" + scope, NOW + 3 * DAY, "game", "athlete", WHO, "IND", "TEN", "QB",
                           "rush_yds", "Rush Yards", scope, 24.5, True, True)


def run(monkeypatch, games, store_plays=None):
    db, logs = build(games)
    monkeypatch.setattr(
        research, "store",
        SimpleNamespace(plays=store_plays or (lambda _reader, _lg, eid: [dict(p) for p in logs[eid]])),
    )
    rows = [row("first_half"), row("full_game")]
    out = research.compute(db, "nfl", rows, NOW, time.monotonic() + 30)
    return {r[10]: out.get(research.binding("nfl", r)) for r in rows}


ZERO = (box(0, 0), rushes([]))
# 61 official yards on 9 carries, but the log only binds 8 carries (a fumbled
# carry is logged under another play type). The group cannot reconcile.
BUSY_61 = (box(9, 61), rushes([(1, 10), (1, 8), (2, 12), (2, 5), (3, 6), (3, 4), (4, 6), (4, 3)]))
BUSY_53 = (box(13, 53), rushes([(1, 4)] * 12))
GOOD_61 = (box(3, 61), rushes([(1, 40), (2, 11), (3, 10)]))


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    monkeypatch.delenv("SPORTS_NFL_PERIOD_GAP_GUARD", raising=False)


def test_richardson_shape_two_unreconciled_starts_plus_four_zeros_gives_no_form(monkeypatch):
    got = run(monkeypatch, [BUSY_61, BUSY_53, ZERO, ZERO, ZERO, ZERO])
    assert got["first_half"] is None  # no Form number and no L5/L10 tally
    pid, games, point = got["full_game"]
    assert pid == PID and [g[2] for g in games] == [61, 53, 0, 0, 0, 0]
    assert point["n"] == 6


def test_rollback_flag_restores_old_zero_form(monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_PERIOD_GAP_GUARD", "0")
    got = run(monkeypatch, [BUSY_61, BUSY_53, ZERO, ZERO, ZERO, ZERO])
    pid, games, point = got["first_half"]
    assert [g[2] for g in games] == [0, 0, 0, 0]
    assert point["projection"] == 0.0 and point["n"] == 4


def test_fully_reconciled_player_is_unchanged(monkeypatch):
    on = run(monkeypatch, [GOOD_61, GOOD_61, ZERO, ZERO, ZERO])
    monkeypatch.setenv("SPORTS_NFL_PERIOD_GAP_GUARD", "0")
    off = run(monkeypatch, [GOOD_61, GOOD_61, ZERO, ZERO, ZERO])
    assert on == off
    assert [g[2] for g in on["first_half"][1]] == [51, 51, 0, 0, 0]


def test_one_older_miss_keeps_form_but_two_of_last_three_withholds(monkeypatch):
    kept = run(monkeypatch, [GOOD_61, BUSY_53, GOOD_61, ZERO, ZERO])
    assert [g[2] for g in kept["first_half"][1]] == [51, 51, 0, 0]
    assert run(monkeypatch, [GOOD_61, BUSY_53, BUSY_61, ZERO, ZERO, ZERO])["first_half"] is None


def test_latest_game_without_a_rushing_line_is_not_a_miss(monkeypatch):
    no_rush = (box(0, 0, rushing=False), rushes([]))
    got = run(monkeypatch, [no_rush, GOOD_61, ZERO, ZERO])
    assert [g[2] for g in got["first_half"][1]] == [51, 0, 0]
    assert got["first_half"][2]["n"] == 3


def test_unusable_whole_game_log_counts_as_a_miss(monkeypatch):
    games = [GOOD_61, ZERO, ZERO, ZERO, ZERO]

    def broken(_reader, _lg, eid):
        if eid == "1":
            raise ValueError("corrupt play record")
        return [dict(p) for p in ZERO[1]]

    assert run(monkeypatch, games, broken)["first_half"] is None
    monkeypatch.setenv("SPORTS_NFL_PERIOD_GAP_GUARD", "0")
    assert run(monkeypatch, games, broken)["first_half"][2]["projection"] == 0.0


def test_appearance_and_gap_rules():
    assert research._nfl_appearance({"rush_yds": 0}, "rush_yds", None)
    assert not research._nfl_appearance({"pass_yds": 200}, "rush_yds", None)
    # Play-log-only stat: the full-game value or real usage makes it expected.
    assert research._nfl_appearance({}, "pp_fantasy", {"pp_fantasy": 12.4})
    assert research._nfl_appearance({"pass_att": 30}, "pp_fantasy", {})
    assert research._nfl_appearance({"fg_att": 2}, "pp_fantasy", None)
    assert not research._nfl_appearance({"tackles": 4, "rush_att": 0}, "pp_fantasy", None)
    assert not research._gapped([]) and not research._gapped([True, False, True])
    assert research._gapped([False]) and research._gapped([True, False, False])


def test_rollback_flag_values(monkeypatch):
    assert research._gap_guard()
    monkeypatch.setenv("SPORTS_NFL_PERIOD_GAP_GUARD", "off")
    assert not research._gap_guard()
    monkeypatch.setenv("SPORTS_NFL_PERIOD_GAP_GUARD", "1")
    assert research._gap_guard()


def test_flag_is_part_of_the_research_cache_token(tmp_path, monkeypatch):
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED", "SCOUT_UD_COMBINED"):
        monkeypatch.setenv(flag, "1")
    root = tmp_path / "new_sports"
    root.mkdir()
    listed.write(root, "nfl", "underdog",
                 dict(v=1, league="nfl", book="underdog", at=NOW, rows=[row("first_half")]))

    def token():
        plan = research._prepare(root, "nfl", NOW, {"inputs": {}}, root / "listed-nfl-stats.json")
        return plan[2]

    on = token()
    monkeypatch.setenv("SPORTS_NFL_PERIOD_GAP_GUARD", "0")
    assert token() != on
