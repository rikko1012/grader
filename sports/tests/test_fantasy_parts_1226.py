"""Components from the exact final. No second read or reconstructed missing statistic."""

from contextlib import closing
import json
import time

import pytest

from history_point import fantasy, offer_stats as rules
from sports import listed_research as research, listed_stats as scores, nba_observed
from sports.tests.test_fantasy_listed_1226 import line, receiver, PID
from sports.tests.test_listing_continuity_1213 import base, send, run
from sports.tests.test_nba_box_observations_1213 import offer, box
from sports.tests.test_nba_extra_periods_1213 import events, stats
from sports.tests.test_nfl_period_gaps_1220 import build
from sports.tests.test_period_inventory_1213 import NOW, play


def test_final_box_parts_are_bound_to_each_app_and_not_stored_in_every_series(base):
    root, db = base
    with db:
        db.execute("UPDATE sports_game_players SET stats=? WHERE event_id!='8'", (json.dumps(box()),))
    pp = offer(rules.PP_NBA, "Fantasy Score")
    ud = offer(rules.UD_POINTS, "Fantasy Points")
    send(root, "underdog", NOW, [ud])
    send(root, "prizepicks", NOW, [pp])
    proof = run(root, NOW)["research"]
    assert len(proof["fantasy_parts"]) == 2
    for r in (pp, ud):
        key = rules.binding("nba", r)
        pid, games, point = proof["series"][key]
        token, detail = proof["fantasy_parts"][key]
        assert pid == "77" and len(games) == point["n"] == 3 and point["projection"] == 35.7
        assert [g[0] for g in detail] == ["1", "2", "3"]
        assert all(g[3:] == [box()[k] for k, _, _ in fantasy.NBA] for g in detail)
        assert all(g[1] < g[2] <= NOW for g in detail)
        assert all(len(g) == 3 for g in games)
    assert len({v[0] for v in proof["fantasy_parts"].values()}) == 2
    assert run(root, NOW+1)["research"]["fantasy_parts"] == proof["fantasy_parts"]


def test_first_half_contributions_require_full_game_reconciliation():
    bx = scores.box("nba", stats())
    bx.update(nba_observed.observed(stats()))
    proof = scores.basketball(events(), {"9": bx}, set(), True)["9"]
    assert proof["first_half"]["_parts"] == [2, 1, 1, 1, 1, 1]
    assert proof["first_half"][rules.PP_NBA] == 9.7
    bx["blocks"] = 0
    failed = scores.basketball(events(), {"9": bx}, set(), True)["9"]["first_half"]
    assert rules.PP_NBA not in failed and "_parts" not in failed
    assert "_parts" not in scores.basketball(events(), {"9": bx}, set())["9"]["first_half"]


def test_nfl_components_reached_from_one_pass_per_final(monkeypatch):
    db, logs = build([receiver()]*3)
    pp, ud = rules.PP_NFL, rules.UD_POINTS
    rows = [line(pp), line(pp, "first_half"), line(pp, "q1"), line(ud)]
    calls = []

    def plays(_, lg, eid):
        calls.append(eid)
        return logs[eid]

    monkeypatch.setattr(research.store, "plays", plays)
    parts = {}
    with closing(db):
        for eid in logs:
            db.execute("INSERT INTO sports_game_teams VALUES ('nfl',?,'h','v',?)",
                       (eid, json.dumps(dict(completions=2, rushingAttempts=1, fumblesLost=1))))
            db.execute("INSERT INTO sports_game_teams VALUES ('nfl',?,'v','h',?)",
                       (eid, json.dumps(dict(interceptions=0))))
        series = research.compute(db, "nfl", rows, NOW, time.monotonic()+5, fantasy_parts=parts)
    assert calls == ["1", "2", "3"]
    inputs = dict(prizepicks=rows[:3], underdog=rows[3:])
    data = fantasy.extension("nfl", inputs, series, parts, NOW, time.monotonic()+5, fantasy.MAX_BYTES)
    entries = json.loads(b'{"ok":true' + data)["fantasy_parts"]
    assert len(entries) == 4
    for r, actual in zip(rows, (15.9, 11, 2, 7.9)):
        key = rules.binding("nfl", r)
        assert series[key][2]["projection"] == actual
        assert len(entries[key][1]) == 3
    assert parts[PID, "full_game", pp][0][3:] == [0,0,0,-1,0,2,30,1,1,0,0,1]
    assert parts[PID, "full_game", ud][0][3:] == [0,0,0,-1,0,2,30,1,1,0,0]
    assert parts[PID, "first_half", pp][0][3:] == [0,0,0,0,0,2,30,1,0,0,0,0]
    assert parts[PID, "q1", pp][0][3:] == [0,0,0,0,0,1,10,0,0,0,0,0]
    for room, end in ((20, time.monotonic()+5), (fantasy.MAX_BYTES, 0)):
        assert not fantasy.extension("nfl", inputs, series, parts, NOW, end, room)
    parts[PID, "q1", pp].pop()
    assert len(json.loads(b'{"ok":true' + fantasy.extension(
        "nfl", inputs, series, parts, NOW, time.monotonic()+2, 50000))["fantasy_parts"]) == 3


def test_kicker_distances_and_misses_are_counts_and_remain_separate():
    kicker = dict(field_goals=3, fg_att=4, xp_att=2, extra_points=1)
    plays = [play(i, i, "Field Goal Good" if i < 4 else "Field Goal Missed",
                  [(PID, "kicker")], yards=y) for i, y in enumerate((39,40,50,23), 1)]
    for n, status in enumerate(("GOOD", "MISSED"), 5):
        plays.append(play(n, 4, "Rushing Touchdown", [(PID, "kicker"), ("1", "scorer")],
                          text="Extra point is " + status))
    data = scores.football(plays, {PID:kicker}, with_fantasy=True, parts=True)[PID]
    assert data["full_game"]["_parts"] == [1,1,1,1,1,1]
    assert data["full_game"][rules.PP_NFL] == 11
    assert data["first_half"]["_parts"] == [1,1,0,0,0,0]
    assert data["q1"]["_parts"] == [1,0,0,0,0,0]
    assert rules.UD_POINTS not in data["full_game"]


def test_conversions_and_offensive_recoveries_cannot_be_guessed_from_the_score():
    facts, plays = receiver()
    plays[1].update(text="TWO POINT CONVERSION PASS ATTEMPT SUCCEEDS",
                    athletes=json.dumps(json.loads(plays[1]["athletes"]) + [
                        dict(id="12", role="patPasser"), dict(id=PID, role="patScorer")]))
    plays.append(play(6, 4, "Fumble Recovery (Own)", [(PID, "scorer")], scoring_type="touchdown"))
    data = scores.football(plays, {PID:scores.box("nfl", facts)}, with_fantasy=True, parts=True)[PID]
    assert data["full_game"]["_parts"][-3:] == [1,1,1]
    assert data["first_half"]["_parts"][-3:] == [1,0,0]
    assert data["full_game"][rules.PP_NFL] == 23.9
    assert data["full_game"][rules.UD_POINTS] == 15.9
