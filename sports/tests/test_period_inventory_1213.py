"""Secondary inventory is derived from the SAME validated stream, never another send."""

from types import SimpleNamespace
import json
import sqlite3
import time

import pytest

from sports import api_board, listed, listed_research as research, listed_stats as stats
from sports import names, pp_slate as pp, ud_slate as ud
from sports.tests.test_combined_slate_1213 import NOW, chunks, prize


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED", "SCOUT_UD_COMBINED"):
        monkeypatch.setenv(flag, "1")


def ppdoc():
    d = prize()
    start = listed.iso(NOW + 3600)
    rel = {}
    for kind, rid, attrs in [
        ("league", "9091", dict(name="NBA1Q")),
        ("new_player", "new-1", dict(name="One Player", team="GSW", position="G")),
        ("duration", "quarter", dict(name="1Q")),
        (
            "game",
            "game-a",
            dict(
                start_time=start,
                status="pre-game",
                metadata=dict(
                    game_info=dict(teams=dict(away=dict(abbreviation="GSW"), home=dict(abbreviation="SAS")))
                ),
            ),
        ),
    ]:
        rel[kind] = dict(data=dict(id=rid, type=kind))
        d["included"].append({"id": rid, "type": kind, "attributes": attrs})
    line = dict(
        id="new-id",
        attributes=dict(
            odds_type="standard", stat_type="1Q Points", start_time=start, status="pre_game", line_score=6.5
        ),
        relationships=rel,
    )
    d["data"].append(line)
    d["meta"]["total_count"] = len(d["data"])
    return d


def dogdoc():
    return dict(
        appearances=[dict(id="a1", match_type="Game", player_id="p", match_id="g", team_id="v")],
        games=[
            dict(
                id="g",
                sport_id="NFL",
                scheduled_at=listed.iso(NOW + 3600),
                status="scheduled",
                abbreviated_title="SF @ NYG",
                away_team_id="v",
                home_team_id="h",
            )
        ],
        over_under_lines=[
            dict(
                id="offer2",
                status="active",
                line_type="balanced",
                stat_value="12.5",
                expires_at=listed.iso(NOW + 3500),
                over_under=dict(
                    category="player_prop",
                    appearance_stat=dict(
                        appearance_id="a1",
                        match_type="Game",
                        match_id="g",
                        stat="period_1_2_receiving_yds",
                        display_stat="1H Receiving Yards",
                    ),
                ),
                options=[
                    dict(status="active", choice="lower", payout_multiplier="1.06"),
                    dict(status="suspended", choice="higher"),
                ],
            )
        ],
        players=[dict(id="p", sport_id="NFL", first_name="Test", last_name="Receiver", position_name="WR")],
    )


def read(path, lg, at=NOW):
    status, body, kind = listed.response(path, lg, at)
    assert status == 200 and kind == "application/json"
    return json.loads(body)


def test_exact_sport_period_and_price_from_one_real_stream_shape(tmp_path, monkeypatch):
    pp.save_stream(tmp_path / pp.FILE, chunks(ppdoc()), NOW)
    ud.save_stream(tmp_path / ud.FILE, chunks(dogdoc()), NOW)
    doc = read(tmp_path, "nba")
    first = doc["books"][0]["rows"][0]
    assert first[4:14] == ["One Player", "GSW", "SAS", "G", "points", "Points", "q1", 6.5, True, True]
    assert doc["books"][1]["rows"] == []
    nfl = read(tmp_path, "nfl")
    assert nfl["books"][0]["rows"] == []
    second = nfl["books"][1]["rows"][0]
    assert second[4:] == [
        "Test Receiver",
        "SF",
        "NYG",
        "WR",
        "rec_yds",
        "Receiving Yards",
        "first_half",
        12.5,
        None,
        1.06,
        0,
        NOW + 3500,
    ]
    assert first[1] == second[1] == NOW + 3600
    assert read(tmp_path, "nba", NOW + pp.MAX_AGE + 1) == {"books": []}
    # Endpoint reads only the saved bytes even while the writer is down.
    monkeypatch.setattr(pp, "location", lambda: tmp_path / pp.FILE)
    monkeypatch.setattr(time, "time", lambda: NOW + 1)
    result = api_board.board(SimpleNamespace(query={"league": "nba", "part": "inventory"}))
    assert json.loads(result[1]) == doc
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "0")
    assert read(tmp_path, "nba") == {"books": []}


@pytest.mark.parametrize(
    "patch",
    [
        {"odds_type": "goblin"},
        {"odds_type": "demon"},
        {"is_promo": True},
        {"is_live": True},
        {"stat_type": "1H Points"},
        {"allowed_wager_types": ["over", "unknown"]},
        {"line_score": "NaN"},
        {"start_time": listed.iso(NOW - 1)},
        {"status": "in_game"},
    ],
)
def test_unconfirmed_prize_lines_do_not_appear(tmp_path, patch):
    d = ppdoc()
    d["data"][-1]["attributes"].update(patch)
    pp.save_stream(tmp_path / pp.FILE, chunks(d), NOW)
    assert read(tmp_path, "nba")["books"][0]["rows"] == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("live_event", True),
        ("line_type", "alternate"),
        ("status", "suspended"),
        ("options", []),
        ("non_discounted_stat_value", 12.5),
        ("expires_at", listed.iso(NOW)),
    ],
)
def test_underdog_unavailable_and_discounted_lines_stay_out(tmp_path, field, value):
    d = dogdoc()
    d["over_under_lines"][0][field] = value
    ud.save_stream(tmp_path / ud.FILE, chunks(d), NOW)
    assert read(tmp_path, "nfl")["books"][0]["rows"] == []


def test_partial_download_cannot_replace_good_inventory(tmp_path, monkeypatch):
    pp.save_stream(tmp_path / pp.FILE, chunks(ppdoc()), NOW)
    saved = read(tmp_path, "nba")
    d = ppdoc()
    d["meta"]["total_pages"] = 2
    with pytest.raises(ValueError):
        pp.save_stream(tmp_path / pp.FILE, chunks(d), NOW + 45)
    assert saved == read(tmp_path, "nba")

    # A failed optional write must not take down the real slate.
    def broken(*args):
        raise OSError("write failed")

    monkeypatch.setattr(listed, "write", broken)
    result = pp.save_stream(tmp_path / pp.FILE, chunks(ppdoc()), NOW + 65)
    assert result["observed"] == NOW + 65
    assert read(tmp_path, "nba") == saved
    ud.save_stream(tmp_path / ud.FILE, chunks(dogdoc()), NOW)
    monkeypatch.undo()
    (tmp_path / "listed-nba-underdog.json").write_bytes(b"broken")
    assert read(tmp_path, "nba") == saved


def play(seq, q, kind, people=(), **facts):
    return dict(
        seq=seq,
        period=q,
        play_id=str(seq),
        type=kind,
        athletes=json.dumps([dict(id=p, role=r) for p, r in people]),
        **facts,
    )


def test_basketball_period_requires_final_total_and_presence():
    logs = [
        play(
            1,
            1,
            "Make",
            [("a", "shooter"), ("g", "assist")],
            text="Shot (assist)",
            scoring=1,
            shooting=1,
            score_value=3,
        ),
        play(2, 2, "Defensive Rebound", [("a", "rebound")]),
        play(3, 3, "Other"),
        play(4, 4, "Other"),
    ]
    assert stats.valid_plays(logs, 4)
    assert not stats.valid_plays(logs[:-1], 3)
    assert not stats.valid_plays(logs + [logs[-1]], 5)
    assert not stats.valid_plays(logs, 15)
    totals = {
        "a": dict(points=3, rebounds=1, assists=0, threes=1),
        "g": dict(points=0, assists=2),
        "b": dict(points=0),
    }
    split = stats.basketball(logs, totals, {"a", "g"})
    assert split["a"]["first_half"]["pra"] == 4
    assert split["a"]["q1"]["rebounds"] == 0
    assert "q3" not in split["a"] and not split["b"]
    assert "assists" not in split["g"]["q1"]
    assert (
        stats.box("nba", dict(points=12, rebounds=11, assists=10, steals=1, blocks=1))["triple_double"] == 1
    )
    assert "double_double" not in stats.box("nba", dict(points=12, rebounds=11))


def test_football_split_totals_and_first_stat_never_score_wrong_frame():
    logs = [
        play(1, 1, "Pass Reception", [("r", "receiver"), ("q", "passer")], yards=11),
        play(2, 2, "Rush", [("r", "rusher")], yards=-2),
        play(3, 3, "Passing Touchdown", [("r", "receiver"), ("q", "passer"), ("r", "scorer")], yards=31),
        play(4, 4, "Pass Incompletion", [("q", "passer")], yards=0),
    ]
    totals = {
        "r": dict(rush_att=1, rush_yds=-2, rush_td=0, rec=2, rec_yds=42, rec_td=1),
        "q": dict(pass_att=3, pass_yds=42, pass_cmp=2, pass_td=1),
    }
    split = stats.football(logs, totals)
    assert split["r"]["first_half"]["rush_rec_yds"] == 9
    assert split["r"]["full_game"]["first_reception_yds"] == 11
    assert split["r"]["full_game"]["first_td_scorer"] == 1
    assert split["q"]["full_game"]["longest_completion"] == 31
    assert split["q"]["full_game"]["first_td_scorer"] == 0
    assert split["q"]["q3"]["pass_yds"] == 31
    assert "first_5_rush" not in split["r"]["full_game"]
    totals["r"]["rec_yds"] = 41
    split = stats.football(logs, totals)
    assert "rec_yds" not in split["r"]["q1"]
    assert "first_reception_yds" not in split["r"]["full_game"]


def test_sparse_zero_requires_reconciled_team():
    boxes = {"x": dict(rush_att=2, rush_yds=4), "d": dict(tackles=5)}
    players = {k: dict(team_id="a") for k in boxes}
    teams = {
        "a": dict(opp="b", stats=dict(completions=1, rushingAttempts=2, fumblesLost=1)),
        "b": dict(opp="a", stats=dict(interceptions=1)),
    }
    stats.reconcile(boxes, players, teams)
    assert "rec" not in boxes["x"] and "defensive_ints" not in boxes["d"]
    assert "fumbles_lost" not in boxes["x"]
    teams["a"]["stats"].update(completions=0, fumblesLost=0)
    teams["b"]["stats"]["interceptions"] = 0
    stats.reconcile(boxes, players, teams)
    assert boxes["x"]["rec_yds"] == 0 and boxes["x"]["rush_rec_yds"] == 4
    assert boxes["d"]["defensive_ints"] == 0 and boxes["x"]["fumbles_lost"] == 0
    assert "rush_yds" not in boxes["d"]


def test_pp_fantasy_isolated_ppr_kick_misses_and_unresolved_conversion():
    plays = [
        play(1, 1, "Field Goal Missed", [("k", "kicker")], yards=45),
        play(2, 2, "Field Goal Good", [("k", "kicker")], yards=50),
        play(3, 3, "Passing Touchdown", [("r", "receiver"), ("q", "passer"), ("r", "scorer")], yards=15),
        play(4, 4, "Other"),
    ]
    boxes = {
        "k": dict(field_goals=1, fg_att=2, extra_points=0, xp_att=0),
        "r": dict(
            rec=1,
            rec_yds=15,
            rec_td=1,
            rush_att=0,
            rush_yds=0,
            rush_td=0,
            rush_rec_td=1,
            pass_td=0,
            pass_yds=0,
            pass_int=0,
            fumbles_lost=0,
        ),
    }
    extra = stats.football(plays, boxes)
    stats.pp_scores(plays, boxes, extra)
    assert extra["k"]["full_game"]["pp_fantasy"] == 4
    assert extra["k"]["q1"]["pp_fantasy"] == -1
    assert extra["r"]["full_game"]["pp_fantasy"] == 8.5
    assert "ud_fantasy" not in extra["r"]["full_game"]
    plays[2]["text"] = "TWO POINT ATTEMPT SUCCEEDS"
    extra = stats.football(plays, boxes)
    stats.pp_scores(plays, boxes, extra)
    assert "pp_fantasy" not in extra["r"]["full_game"]


def game_db(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE sports_game_games (
          league, event_id, start, home_id, away_id, home_abbr, away_abbr, n_plays,
          pbp_source,participants, ended_at, fetched_at, state, season_type, box_source, completed);
        CREATE TABLE sports_game_players (
          league, event_id, player_key, player, athlete_id, team_id, opp_id, starter, stats, played);
    """)
    for i in range(1, 9):
        when = NOW - i * 86400
        if i == 4:
            when = NOW + 88400
        conn.execute(
            "INSERT INTO sports_game_games VALUES (" + ",".join(["?"] * 16) + ")",
            (
                "nba",
                str(i),
                listed.iso(when),
                "h",
                "v",
                "SA",
                "GS",
                0,
                "none",
                0,
                listed.iso(when + 5000),
                listed.iso(NOW + 100 if i == 5 else when + 5600),
                "post",
                1 if i == 6 else 2,
                "partial" if i == 7 else "full",
                1,
            ),
        )
        conn.execute(
            "INSERT INTO sports_game_players VALUES (" + ",".join(["?"] * 10) + ")",
            (
                "nba",
                str(i),
                names.key("One Player"),
                "One Player",
                "77",
                "v",
                "h",
                1,
                json.dumps({"minutes": 30 if i != 8 else 0, "points": i - 1}),
                1,
            ),
        )
    conn.commit()
    return conn


def test_untouched_finals_only_and_atomic_restart_cache(tmp_path, monkeypatch):
    root = tmp_path / "new_sports"
    root.mkdir()
    db = game_db(tmp_path / "games.db")
    r = listed.make_row(
        "line",
        NOW + 200,
        "game",
        "1",
        "One Player",
        "GSW",
        "SAS",
        "G",
        "points",
        "Points",
        "full_game",
        5.5,
        True,
        True,
    )
    k = research.binding("nba", r)
    rows = [r]
    for i, v in ((4, "Other Player"), (5, "LAL"), (10, "q1")):
        bad = list(r)
        bad[i] = v
        rows.append(bad)
    listed.write(root, "nba", "prizepicks", dict(v=1, league="nba", book="prizepicks", at=NOW, rows=rows))
    assert research.run(root, at=NOW) == {"nba": 1}
    assert research.run(root, at=NOW + 59) == {"nba": "current"}
    result = read(root, "nba")["research"]["series"]
    assert set(result) == {k}
    pid, games, estimate = result[k]
    assert pid == "77" and [g[-1] for g in games] == [0, 1, 2]
    assert estimate["n"] == 3
    assert db.execute("SELECT count(*) FROM sports_game_games").fetchone()[0] == 8
    assert read(root, "nba", NOW + 5000) == {"books": []}
    # Conflicting IDs suppress the association and the game log.
    db.execute("UPDATE sports_game_players SET athlete_id='78' WHERE event_id='2'")
    assert not research.compute(db, "nba", rows, NOW, time.monotonic() + 3)
    db.close()


def test_merge_without_reusing_a_live_or_partial_cache(tmp_path):
    db = game_db(tmp_path / "games.db")
    r = listed.make_row(
        "line",
        NOW + 200,
        "game",
        "1",
        "One Player",
        "GSW",
        "SAS",
        "G",
        "points",
        "Points",
        "full_game",
        5.5,
        True,
        True,
    )
    with pytest.raises(TimeoutError):
        research.compute(db, "nba", [r], NOW, time.monotonic() - 1)
    db.close()
