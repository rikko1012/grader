"""Sibling markets reuse a verified join only inside the same worker pass."""
from copy import deepcopy

from sports.new_sports import splits
from sports.tests.test_verified_splits_1213 import _nhl, ASOF, AT, NEXT


def test_sibling_source_reads_are_shared_but_revisions_and_periods_are_not(monkeypatch):
    game, rows = _nhl()
    detail = splits.hockey(game, rows, ASOF)
    proof = dict(event_id="nhl:nhl:246", player_id="nhl:nhl:3", source_start=NEXT)
    offer = dict(scope="full_game", stat="power_play_points", start=NEXT)
    original, calls, page = splits.binding, [], []
    def binding(row):
        calls.append(row["player_id"])
        return original(row)
    monkeypatch.setattr(splits, 'binding', binding)
    def read(o=offer, p=proof, boxes=rows, splits_in=detail, at=ASOF):
        return splits.games('nhl', o, p, boxes, splits_in, at, _pairs=page)
    assert [g['value'] for g in read()] == [1]
    count = len(calls)
    assert count
    other = dict(offer, stat="first_goal_scorer")
    got = read(other)
    assert len(calls) == count
    assert got == splits.games('nhl', other, proof, rows, detail, ASOF)
    assert not read(dict(offer, scope='q1'))
    assert not read(at=AT)
    assert not read(p=dict(proof, event_id="nhl:nhl:123"))
    assert not read(p=dict(proof, player_id="nhl:nhl:999"))
    assert read()
    update = deepcopy(rows)
    update[1]["stats"]["assists"] = 0
    assert not read(boxes=update)
    assert read()
    stale = deepcopy(detail)
    for row in stale:
        row["context"]["base"] = "changed"
    assert not read(splits_in=stale)
    assert read()
