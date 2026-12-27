"""Every played teammate still participates in the five team totals."""
from contextlib import closing
import json
import time

import pytest

from sports import listed_research as lr, listed_stats as scores, names
from sports.tests.test_nfl_period_gaps_1220 import NOW, PID, WHO, build, row


def run(monkeypatch, other, *, target=None):
    target = target or {"receiving.receivingTargets": 1, "receiving.receptions": 1,
                        "receiving.receivingYards": 17, "defensive.totalTackles": 1}
    db, _ = build([(target, [])])
    with closing(db):
        db.execute("INSERT INTO sports_game_players VALUES (?,?,?,?,?,?,?,?,?,?)", (
            "nfl", "1", "another player", "Another Player", "88", "h", "v", 1,
            other if type(other) is str else json.dumps(other), 1))
        totals = dict(rushingAttempts=3, completions=1, passingAttempts=2, fumblesLost=1)
        for club, opp, info in (("h", "v", totals), ("v", "h", {"interceptions": 1})):
            db.execute("INSERT INTO sports_game_teams VALUES (?,?,?,?,?)",
                       ("nfl", "1", club, opp, json.dumps(info)))
        requested = []
        for stat in ("rush_yds", "rec_yds", "rush_rec_yds", "pass_att", "defensive_ints", "fumbles_lost"):
            r = list(row("full_game"))
            r[8] = stat
            requested.append(r)
        repeated = requested + [list(r) for r in reversed(requested)]
        result = lr.compute(db, "nfl", repeated, NOW, time.monotonic()+5)
        assert all(pid == PID for pid, _, _ in result.values())
        return {r[8]: result[lr.binding("nfl", r)][1][0][-1]
                for r in requested if lr.binding("nfl", r) in result}


OTHER = {"rushing.rushingAttempts": 3, "passing.passingAttempts": 2, "receiving.receptions": 0,
         "interceptions.interceptions": 1, "fumbles.fumblesLost": 1, "receiving.receivingYards": 70}


def test_unrequested_player_still_proves_team_totals(monkeypatch):
    calls, key = [], names.key

    def record(name):
        calls.append(name)
        return key(name)

    monkeypatch.setattr(names, "key", record)
    assert run(monkeypatch, OTHER) == {
        "rush_yds": 0, "rec_yds": 17, "rush_rec_yds": 17,
        "pass_att": 0, "defensive_ints": 0, "fumbles_lost": 0,
    }
    # The fixture builder itself makes one call to store the player.
    assert calls.count(WHO) == 2


@pytest.mark.parametrize("source,target", [
    ("rushing.rushingAttempts", "rush_yds"), ("passing.passingAttempts", "pass_att"),
    ("interceptions.interceptions", "defensive_ints"), ("fumbles.fumblesLost", "fumbles_lost")
])
@pytest.mark.parametrize("amount", [True, None, -1, 8, "3", float("nan")])
def test_no_non_target_mismatch_is_filled_with_zero(monkeypatch, source, target, amount):
    result = run(monkeypatch, {**OTHER, source: amount})
    assert target not in result and result["rec_yds"] == 17


def test_non_target_catches_and_invalid_box_still_count(monkeypatch):
    # This player had an offensive touch but no listed catch. A teammate
    # must account for the complete club total before a zero is possible.
    primary = {"rushing.rushingAttempts": 1, "rushing.rushingYards": 6}
    other = {**OTHER, "rushing.rushingAttempts": 2, "receiving.receptions": 1}
    assert run(monkeypatch, other, target=primary)["rec_yds"] == 0
    assert "rec_yds" not in run(monkeypatch, OTHER, target=primary)
    assert run(monkeypatch, "{") == {"rec_yds": 17}


def test_pass_never_reuses_the_previous_name_resolution(monkeypatch):
    assert run(monkeypatch, OTHER)["rush_yds"] == 0
    monkeypatch.setattr(names, "key", lambda s: "same alias")
    # Both played IDs are now ambiguous, with no official roster to disambiguate.
    # The stored non-target provider key is not a trusted fallback either.
    assert not run(monkeypatch, OTHER)
