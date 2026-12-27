"""One NFL read may reuse exact inputs, never a reconciled box, ID decision or quote."""
from contextlib import closing
import json
import time

import pytest

from history_point import offer_stats
from sports import listed_research as lr
from sports.tests.test_nfl_period_gaps_1220 import NOW, PID, build, row


def test_only_binding_inputs_reused_for_one_read(monkeypatch):
    seen = []
    original = offer_stats.binding

    def count(league, r):
        seen.append(league)
        return original(league, r)

    monkeypatch.setattr(lr, "binding", count)
    first = lr._pass_bindings()
    r = row("full_game")
    r[8:10] = [offer_stats.PP_NFL, "Fantasy Score"]
    k = first("nfl", r)
    assert k == original("nfl", r)
    r[0], r[11:14] = "next", [17.5, None, True]
    assert first("nfl", r) == k and seen == ["nfl"]
    assert lr._pass_bindings()("nfl", r) == k and len(seen) == 2
    for i in range(1, 11):
        changed = list(r)
        changed[i] = r[i] + (1 if i == 1 else "x")
        assert first("nfl", changed) == original("nfl", changed) != k
    assert first("nba", r) == original("nba", r) != k
    archived = list(r)
    archived[3] = offer_stats.ArchivedAthlete(offer_stats.athlete_tag(r[3]))
    assert first("nfl", archived) == original("nfl", archived) == k
    r[1] = float(int(r[1]))
    assert first("nfl", r) == original("nfl", r)
    r[1] = int(r[1])
    assert first("nfl", r) == original("nfl", r)
    r[8] = "rush_yds"
    r[2] = []
    assert first("nfl", r) == original("nfl", r)


@pytest.mark.parametrize("large", [False, True])
def test_identical_unreconciled_boxes_still_need_independent_team_proof(monkeypatch, large):
    facts = {"receiving.receptions": 1, "receiving.receivingYards": 17}
    if large:
        facts["unused"] = "a" * 600
    db, _ = build([(facts, [])] * 3)
    target = row("full_game")
    original, calls = lr._nfl_raw, []

    def capture(raw, full):
        calls.append((raw, full))
        return original(raw, full)

    monkeypatch.setattr(lr, "_nfl_raw", capture)
    with closing(db):
        for game, attempts in (("1", 0), ("2", 1)):
            for club, opp, values in (("h", "v", dict(rushingAttempts=attempts, completions=1)),
                                      ("v", "h", dict(interceptions=0))):
                db.execute("INSERT INTO sports_game_teams VALUES (?,?,?,?,?)",
                           ("nfl", game, club, opp, json.dumps(values)))

        def read():
            result = lr.compute(db, "nfl", [target], NOW, time.monotonic() + 2)
            pid, games, _ = result[lr.binding("nfl", target)]
            assert pid == PID
            return [g[2] for g in games]

        # Only game 1 proves a zero. Neither a conflict nor missing totals do.
        assert read() == [0]
        assert len(calls) == (3 if large else 1)
        corrected = dict(facts, **{"rushing.rushingAttempts": 1, "rushing.rushingYards": 7})
        db.execute("UPDATE sports_game_players SET stats=? WHERE event_id='2'", (json.dumps(corrected),))
        assert read() == [0, 7]
        db.execute("UPDATE sports_game_players SET stats='{' WHERE event_id='1'")
        assert read() == [7]
        with pytest.raises(TimeoutError):
            lr.compute(db, "nfl", [target], NOW, time.monotonic() - 1)


def test_same_raw_payload_for_a_teammate_has_no_personal_stats():
    raw = json.dumps({"receiving.receptions": 1, "receiving.receivingYards": 21})
    db, _ = build([(json.loads(raw), [])])
    target = row("full_game")
    target[8] = "rec_yds"
    with closing(db):
        db.execute("INSERT INTO sports_game_players VALUES (?,?,?,?,?,?,?,?,?,?)",
                   ("nfl", "1", "teammate", "Another Player", "01", "h", "v", 1, raw, 1))
        out = lr.compute(db, "nfl", [target], NOW, time.monotonic() + 2)
        pid, games, _ = out[lr.binding("nfl", target)]
        assert pid == PID and games[0][2] == 21
        assert "rec_yds" not in lr._nfl_raw(raw, False)[1]
