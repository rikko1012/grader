"""Blocked QBs must not starve later exact observations in the same NFL pass."""
import json
import time

import pytest

from history_point import nfl_ladder_periods as wire
from sports import nfl_ladder_periods as worker
from sports.tests.test_nfl_ladder_periods_1226 import NOW, _sample_game, row, web


def _observe(log, pid, i, fault=""):
    meta, details = _sample_game(pid, i)
    packed, n, team, opp, totals, complete = details
    keys = ("pass_att", "pass_cmp", "pass_yds", "pass_td", "pass_int")
    game = dict(event_id=meta[0], n_plays=n, participants=1, pbp_source="full")
    if fault == "partial":
        game["pbp_source"] = "partial"
    stats = {pid: {"q1": {"pass_cmp": complete}}} if fault != "missing" else {}
    log.observe(game, {pid: dict(team_id=team, opp_id=opp)}, {pid: dict(zip(keys, totals))},
                {team: "IND", opp: "TEN"}, stats, packed, meta[1], meta[1]+100, meta[2])
    assert log.retained <= worker.PACKED_LIMIT


def _size(pid, i):
    packed = _sample_game(pid, i)[1][0].row
    return len(packed["cols"]) + len(packed["data"])


def _read(log):
    stats = {}
    result = log.append(b'{"v":1,"league":"nfl"}', {}, NOW, time.monotonic()+2,
                        worker.WIRE_LIMIT, web._team, stats)
    return dict(json.loads(result), at=NOW)


@pytest.mark.parametrize("problem", ("partial", "missing", "two_gaps", "overflow"))
def test_blocked_sample_frees_space_without_publishing_a_prefix(monkeypatch, problem):
    log = worker.Samples([], set())
    other = row()
    other[3:5] = ["43", "Other Player"]
    log.bound["99"] = [other]
    log.bound["87"] = [row(), row(1)]
    monkeypatch.setattr(worker, "PACKED_LIMIT", max(_size("99", 1), _size("87", 4)))
    if problem == "two_gaps":
        _observe(log, "99", 1)
        _observe(log, "99", 2, "missing")
        _observe(log, "99", 3, "partial")
    else:
        _observe(log, "99", 1, problem)
        _observe(log, "99", 2)
    _observe(log, "87", 4)
    proof = _read(log)
    assert set(proof.get(wire.FIELD, {})) == {wire.key(row()), wire.key(row(1))}
    assert wire.lookup(other, proof, NOW, None, web._team) is None
    assert log.retained == _size("87", 4)
    assert "99" not in log.logs
    for n, value in enumerate((2, 0)):
        pid, games, point = wire.lookup(row(n), proof, NOW, None, web._team)
        assert pid == "87" and [g[-1] for g in games] == [value] and point is None


def test_one_early_gap_and_later_gaps_still_allowed():
    log = worker.Samples([], set())
    log.bound["87"] = [row()]
    for i in range(1, 6):
        _observe(log, "87", i, "missing" if i in (2, 4, 5) else "")
    proof = _read(log)
    assert [g[0] for g in proof[wire.FIELD][wire.key(row())][2]] == ["1", "3"]
    assert log.retained == _size("87", 1) + _size("87", 3)
