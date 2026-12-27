"""The pair worker can reuse conversions, never an eligibility or evidence decision."""
from copy import deepcopy
import json
import time

import pytest

from history_point import paired, paired_games as contract
from sports import listed, listed_research as lr, paired_games as worker
from sports.tests.test_nfl_pair_history_1226 import feed, render, NOW


def run(db, rows, series, lookup, report=None):
    return worker.extension(db, rows, series, NOW, time.monotonic() + 1, lr.team,
                            "nfl", {}, (), report, lookup)


def test_one_indexed_read_same_wire_and_unchanged_clocks(feed, monkeypatch):
    db, rows, series = feed
    expected = run(db, rows, series, lr.binding)
    original = lr.binding
    calls = []

    def counted(league, fields):
        calls.append(league)
        return original(league, fields)

    monkeypatch.setattr(lr, "binding", counted)
    lookup = lr._pass_bindings()
    for r in rows[:2]:
        lookup("nfl", r)
    reads, report = [], {}
    db.set_trace_callback(reads.append)
    actual = run(db, rows, series, lookup, report)
    assert expected and expected == actual and len(calls) == 2
    assert sum("INDEXED BY sports_game_players_ath" in q for q in reads) == 1
    assert report["pair_ready"] == 2 and report["pair_budget_ms"] == 450
    proof = dict(v=1, league="nfl", at=NOW, series=series, **json.loads(b'{"ok":1' + actual))
    assert len(render(rows, proof)) == 2
    assert not render(rows, proof, at=NOW + paired.TTL)
    assert not render(rows, dict(proof, at=NOW-2400))
    assert not render(rows, dict(proof, at=NOW+1))
    assert not render(rows, dict(proof, at=NOW-1))  # retimestamped proof fails its digest


@pytest.mark.parametrize("change", ["additional_owner", "role", "scope", "club", "identity",
                                     "previous_only", "bad_side", "fixture", "clock"])
def test_already_seen_binding_cannot_bypass_checks(feed, change):
    db, rows, series = feed
    lookup = lr._pass_bindings()
    assert run(db, rows, series, lookup)
    if change == "additional_owner":
        other = deepcopy(rows[0])
        other[0], other[4] = "441", "Other Punter"
        rows.append(other)
    elif change == "role":
        rows[0][7] = "K"
    elif change == "scope":
        rows[0][10] = "q1"
    elif change == "club":
        rows[0][5] = "CLE"
    elif change == "identity":
        rows[0][4] += " Jr"
    elif change == "previous_only":
        series[lr.binding("nfl", rows[0])][2] = {"previous_clubs_only": True}
    elif change == "bad_side":
        rows[0][12:14] = [None, False]
    elif change == "fixture":
        rows[0][2] = "557"
    elif change == "clock":
        rows[0][1] += 1
    assert not run(db, rows, series, lookup)
    assert not run(db, rows, series, lr.binding)


def test_later_correction_and_changed_clock_win(feed):
    db, rows, series = feed
    lookup = lr._pass_bindings()
    baseline = run(db, rows, series, lookup)
    db.execute("UPDATE sports_game_players SET stats=? WHERE event_id='701' AND athlete_id='91'",
               (json.dumps({"punting.punts": 8, "punting.touchbacks": 2}),))
    after = run(db, rows, series, lookup)
    assert baseline != after and after == run(db, rows, series, lr.binding)
    db.execute("UPDATE sports_game_games SET fetched_at=?", (listed.iso(NOW + 1),))
    assert not run(db, rows, series, lookup)


def test_exact_spellings_keep_the_existing_normalization():
    assert contract._name("A. One") == contract._name("Á. One")
    for other in ("A One", "a. one", "A. One Jr.", "A.  One"):
        assert contract._name(other) != contract._name("A. One")
