"""CS2 input guards. Exercise production SQL offline with local rows and native adapters."""

import importlib.util
import re
import sqlite3
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta

import pytest

import cs2_scout as scout
import hltv
import hltv_source as source
import hltv_store
import perf_live
import picklog

PERF = "CS2_HLTV_PERF_PARTIAL_1215"
MAP = "CS2_HLTV_MAP_PARTIAL_1215"
DATE = "CS2_HLTV_DATE_CUTOFF_1215"
TEAM = "CS2_HLTV_SEARCH_TEAM_1215"
FLAGS = (PERF, MAP, DATE, TEAM)


@pytest.fixture(autouse=True)
def local(monkeypatch):
    for flag in FLAGS:
        monkeypatch.delenv(flag, raising=False)
    monkeypatch.setattr(hltv, "_connect", lambda: pytest.fail("offline test attempted a DB connection"))
    monkeypatch.setattr(source, "team_name", lambda i: {1: "Alpha", 2: "Bravo"}.get(i))
    monkeypatch.setattr(scout, "_hltv_series", lambda *args: [])
    source._MEM.clear()
    yield
    source._MEM.clear()


def read_live():
    # SQL and cache policy are frozen together at process startup.
    spec = importlib.util.spec_from_file_location("perf_live_isolated", perf_live.__file__)
    live = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(live)
    return live


def test_every_switch_has_an_independent_grade_tag():
    baseline = picklog._model_version({"dummy": "1"})
    assert all((name, "0") in picklog.GRADE_ENV_SWITCHES for name in FLAGS)
    assert {picklog._model_version({name: "0"}) for name in FLAGS} == {baseline}
    assert len({baseline} | {picklog._model_version({name: "1"}) for name in FLAGS}) == 5


@pytest.fixture
def scores():
    # The 24/29 OT shape is from the October 25 report. Player scores here are synthetic.
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE matches(matchid INT, mapid INT, teamid INT, sideid INT, score INT);
        CREATE TABLE match_overview(matchid INT, date TEXT, lan INT);
        CREATE TABLE match_maps(matchid INT, mapid INT, mapstatsid INT);
        CREATE TABLE map_rounds(mapstatsid INT, round INT, PRIMARY KEY(mapstatsid, round));
        CREATE TABLE player_stats(matchid INT, mapid INT, teamid INT, sideid INT, playerid INT,
                                  k INT, d INT, adr REAL, kast REAL, rating REAL);
        CREATE TABLE players(playerid INT, name TEXT);
        CREATE TABLE map_headshots(mapstatsid INT, playerid INT, hs INT);
        CREATE TABLE map_player_stats(mapstatsid INT, playerid INT, sideid INT, hs INT, a INT,
                                      fa INT, td INT, ok INT, od INT, mk INT, clutches INT);
    """)
    for pid in range(1, 11):
        db.execute("INSERT INTO players VALUES (?,?)", (pid, "brain47" if pid == 1 else f"Other {pid}"))
    for mid, n in enumerate([24, 29, 0, 30, 1], 1):
        db.execute("INSERT INTO match_overview VALUES (?, '2026-10-17',0)", (mid,))
        db.execute("INSERT INTO match_maps VALUES (?,1,?)", (mid, 100 + mid))
        db.executemany("INSERT INTO map_rounds VALUES (?,?)", [(100 + mid, j) for j in range(n)])
        db.executemany("INSERT INTO matches VALUES (?,1,?,0,?)", [(mid, 1, 16), (mid, 2, 13)])
        for pid in range(1, 11):
            db.execute(
                "INSERT INTO player_stats VALUES (?,1,?,0,?,?,12,82.3,74,1.1)",
                (mid, 1 if pid <= 5 else 2, pid, 16 + mid),
            )
            db.execute("INSERT INTO map_headshots VALUES (?,?,?)", (100 + mid, pid, mid))
    yield db
    db.close()


def player_or_team(db, sql):
    sql = sql.replace("= ANY(%(ids)s)", "= 1").replace("%(tid)s", "2").replace("%(since)s", "'2026-01-01'")
    return db.execute(sql).fetchall()


def test_live_player_and_opp_exclude_only_proven_short_maps_and_reload_after_repair(monkeypatch, scores):
    old = read_live()
    monkeypatch.setenv(PERF, "1")
    new = read_live()
    assert old.INPUT_RULE == new.INPUT_RULE == "n0-r4"
    assert old._ROUNDS_SQL_N0 == new._ROUNDS_SQL_N0  # independent results-only shadow
    for name in ("_PLAYER_SQL_N0", "_OPP_SQL"):
        before = player_or_team(scores, getattr(old, name))
        after = player_or_team(scores, getattr(new, name))
        assert sorted(x[-1] for x in before) == [1, 2, 3, 4, 5]
        assert sorted(x[-1] for x in after) == [2, 3, 4]
        assert after == [x for x in before if x[-1] in (2, 3, 4)]
    assert len(player_or_team(scores, new._PLAYER_SQL)) == 3
    scores.executemany("INSERT INTO map_rounds VALUES (101,?)", [(i,) for i in range(24, 29)])
    assert {r[-1] for r in player_or_team(scores, new._PLAYER_SQL_N0)} == {1, 2, 3, 4}
    assert {r[-1] for r in player_or_team(scores, new._OPP_SQL)} == {1, 2, 3, 4}


def test_live_revision_and_last_good_caches_are_separate_without_changing_n0(monkeypatch):
    old = read_live()
    monkeypatch.setenv(PERF, "1")
    new = read_live()
    monkeypatch.setattr(new.incident, "cache_suffix", lambda n0: ())
    for m in (old, new):
        m._IN["val"] = {"rule": "n0-r4", "sha": "same", "pre": {1, 2}, "late_in": {3}, "counts": {}}
    assert old.ROW_POLICY == "verified-history-1"
    assert new.ROW_POLICY != old.ROW_POLICY
    assert new.input_revision().startswith(old.input_revision())
    assert new.ROW_POLICY in new.input_revision()
    for name, args in (
        ("player_key", ("Test", "Team", "2026-01-01")),
        ("opponent_key", ("Team", "2026-01-01")),
    ):
        a, b = getattr(old, name)(*args), getattr(new, name)(*args)
        assert a != b and hltv_store.loose(a) != hltv_store.loose(b)


def test_ten_player_board_short_history_is_not_a_six_hour_copy(monkeypatch, scores):
    now = [10.0]
    monkeypatch.setattr(source.time, "time", lambda: now[0])

    def rows(cur, sql, params):
        # Translate just the bound Postgres integer arrays.
        values = [int(i) for i in params[0]]
        return scores.execute(sql.replace("= ANY(%s)", "IN (" + ",".join(map(str, values)) + ")")).fetchall()

    monkeypatch.setattr(source, "_exec", rows)
    monkeypatch.setattr(source, "_run", lambda fn: fn(None))
    assert len(source._boards([101])[101]) == 10
    assert source._MEM.get(("board", 101))[2] == 21600
    monkeypatch.setenv(MAP, "1")
    checked = source._boards([101, 102, 103])
    assert len(checked[101]) == 10 and all(r.get("partial") for r in checked[101])
    assert not any(r.get("partial") for r in checked[102] + checked[103])
    scores.execute("UPDATE player_stats SET k=30 WHERE matchid IN (1,2,3)")
    scores.executemany("INSERT INTO map_rounds VALUES (101,?)", [(i,) for i in range(24, 29)])
    now[0] += 299
    assert source._boards([101])[101][0]["kills"] == 17
    now[0] += 2
    fixed = source._boards([101, 102, 103])
    assert fixed[101][0]["kills"] == 30 and not fixed[101][0].get("partial")
    assert fixed[102][0]["kills"] == 18 and fixed[103][0]["kills"] == 19


class Boards:
    def __init__(self, short=1):
        self.prefetch = []
        self.short = short
        self.match = {
            "id": 99,
            "slug": "hltv-99",
            "status": "finished",
            "start_date": date.today().isoformat(),
            "team1_id": 1,
            "team2_id": 2,
            "team1": {"name": "Alpha"},
            "team2": {"name": "Bravo"},
            "games": [
                {
                    "id": i,
                    "number": i,
                    "map_name": f"map{i}",
                    "state": "done",
                    "partial": i == short,
                    "winner_clan_score": 16,
                    "loser_clan_score": 13,
                }
                for i in (1, 2)
            ],
        }

    def game_players_many(self, ids):
        self.prefetch.extend(ids)

    def game_players(self, game):
        return [
            {
                "steam_profile": {"player_id": i},
                "team_clan": {"team_id": 1},
                "kills": 10 * game,
                "headshots": 4,
                "death": 10,
                "win": True,
            }
            for i in range(1, 6)
        ]

    def team_recent(self, team):
        return {"results": [self.match]}


def test_projection_windows_prefetch_caps_series_and_opponent_defense(monkeypatch):
    b = Boards()
    rows = scout.window_games(b, [b.match], 30)
    assert scout.agg(scout.player_rows(rows, 1))["rounds"] == 58
    assert scout.opponent_defense(b, 2)["maps"] == 2
    b.prefetch.clear()
    monkeypatch.setenv(MAP, "1")
    assert scout.agg(scout.player_rows(rows, 1))["rounds"] == 29
    games = scout.window_games(b, [b.match], 30, cap=1)
    assert b.prefetch == [2] and [g["id"] for g, _ in games] == [2]
    assert scout.opponent_defense(b, 2)["maps"] == 1
    clean = scout.map_rows(b, 1, [b.match], lambda m, g: True)
    assert [r["number"] for r in clean] == [2]
    assert not scout._usable_series(clean, "kills", 1)  # map 2 may not become map 1
    assert not scout.recent_form(clean, 0.6, need=1)["matches"]
    assert not scout.recent_form(clean, 0.6, need=2)["matches"]
    assert b.prefetch == [2, 2]


def test_partial_scoreboard_cannot_bypass_an_older_complete_match_header(monkeypatch):
    b = Boards(short=0)
    read = b.game_players
    b.game_players = lambda g: [dict(row, partial=g == 1) for row in read(g)]
    monkeypatch.setenv(MAP, "1")
    assert [r["number"] for r in scout.map_rows(b, 1, [b.match], lambda m, g: True)] == [2]
    assert [g["id"] for g, _ in scout.window_games(b, [b.match], 30)] == [2]
    assert scout.opponent_defense(b, 2)["maps"] == 1


@pytest.mark.parametrize("short", [1, 2])
@pytest.mark.parametrize("stat", ["kills", "headshots"])
def test_partial_hltv_record_cannot_be_reintroduced_by_the_second_reader(monkeypatch, short, stat):
    b = Boards(short)
    native = scout.map_rows(b, 1, [b.match], lambda m, g: True)
    historical = [
        dict(r, match_id="hltv-99", source="hltv", hltv_match=99, partial=r["number"] == short) for r in native
    ]
    monkeypatch.setattr(scout, "_hltv_series", lambda *args: historical)
    pb = {"recent_maps": native, "_matches": [b.match]}
    original = deepcopy((pb, historical))
    monkeypatch.setenv(MAP, "1")
    for recent in (native, [], [r for r in native if r["number"] != short]):
        copy = dict(pb, recent_maps=recent)
        actual = scout._form_rows(copy, stat)
        assert not scout._usable_series(actual, stat, 2)
        assert len(scout._usable_series(actual, stat, 1)) == int(short == 2)
        assert not any(r["number"] == short for r in actual)
        assert not scout.h2h(scout._hltv_h2h(copy, recent, "Bravo"), "Bravo", stat=stat)["series"]
    assert (pb, historical) == original


def test_date_only_from_real_map_rows_is_never_a_midnight_start(monkeypatch):
    b = Boards(short=0)
    day = b.match["start_date"]
    rows = scout.map_rows(b, 1, [b.match], lambda m, g: True)
    moment = datetime.fromisoformat(day + "T17:00:00+00:00")
    assert scout._before_match(rows, moment.isoformat(), moment) == rows  # previous behavior
    monkeypatch.setenv(DATE, "1")
    assert scout._before_match(rows, moment.isoformat(), moment - timedelta(seconds=1)) == rows
    assert not scout._before_match(rows, moment.isoformat(), moment)
    assert not scout._before_match(rows, moment.isoformat(), moment + timedelta(seconds=1))
    assert scout._before_match(rows, None, moment) == rows
    original = deepcopy(rows)
    exact = [dict(r, start=day + "T00:00:00Z") for r in rows]
    assert scout._before_match(exact, moment.isoformat(), moment) == exact
    assert rows == original


def test_date_cutoff_uses_the_utc_day_for_a_scheduled_offset(monkeypatch):
    monkeypatch.setenv(DATE, "1")
    now = datetime(2026, 12, 16, 1, tzinfo=UTC)
    early = {"match_id": 1, "date": "2026-12-15", "start": "2026-12-15"}
    same = {"match_id": 2, "date": "2026-12-16", "start": "2026-12-16"}
    assert scout._before_match([early, same], "2026-12-15T19:00:00-06:00", now) == [early]
    assert scout._before_match([early, same], "2026-12-15T19:00:00-06:00", now - timedelta(seconds=1)) == [
        early,
        same,
    ]


@pytest.mark.skipif(sqlite3.sqlite_version_info < (3, 44), reason="ordered aggregate support required")
def test_alias_gate_uses_latest_in_window_team_not_an_out_of_window_row(monkeypatch, scores):
    # Approximate Postgres array_agg()[1] with ordered SQLite JSON. Explicitly
    # emulate Postgres DESC default null ordering to reproduce the old bug.
    scores.execute("INSERT INTO player_stats VALUES (55,1,2,0,1,5,1,1,1,1)")
    scores.execute("INSERT INTO match_overview VALUES (55,'2020-01-01',0)")
    scores.create_function("regexp_replace", 4, lambda v, pattern, rep, flags: re.sub(pattern, rep, v))

    def run(cur, sql, params):
        sql = sql.replace("= ANY(%(nicks)s)", "IN ('brain','brain47')").replace("%(like)s", ":like")
        sql = sql.replace("current_date - %(days)s::int", "'2025-10-01'")
        sql = sql.replace("array_agg(", "json_group_array(").replace(")[1]", ") ->> 0")
        sql = sql.replace("mo.date DESC,", "mo.date DESC NULLS FIRST,")
        return [(i, n, date.fromisoformat(d) if d else None, t) for i, n, d, t in scores.execute(sql, params)]

    monkeypatch.setattr(source, "_exec", run)
    monkeypatch.setattr(source, "_run", lambda fn: fn(None))
    monkeypatch.setattr(hltv, "same_team", lambda a, b: a == b)
    client = source.HLTVSource()

    def aliases(team):
        return [r for r in client.search_players("brain", team_hint=team)["results"] if r["id"] == 1]

    assert not aliases("Alpha") and aliases("Bravo")
    monkeypatch.setenv(TEAM, "1")
    assert aliases("Alpha")[0]["team"]["name"] == "Alpha"
    assert not aliases("Bravo")
    scores.execute("DELETE FROM match_overview WHERE matchid<>55")
    source._MEM.clear()
    assert not aliases("Bravo")
    inactive = client.search_players("brain47")["results"][0]
    assert inactive["last_map"] is None and inactive["team"] is None


@pytest.mark.parametrize("flag", [PERF, MAP])
def test_fallback_card_does_not_restore_a_known_partial_when_n0_has_no_usable_map(monkeypatch, flag):
    b = Boards(short=2)
    rows = scout.map_rows(b, 1, [b.match], lambda m, g: True)
    pb = {"data_source": "hltv", "recent_maps": rows, "_matches": [b.match]}
    assert [x[1] for x in scout.bo3_perf_rows(pb)] == [10, 20]
    monkeypatch.setenv(flag, "1")
    assert [x[1] for x in scout.bo3_perf_rows(pb)] == [10]
    assert len(pb["recent_maps"]) == 2
