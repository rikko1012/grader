"""Finished sums that wait for the next turn are thrown away when the history file changed in between."""
import pytest
from sports.tests.test_research_steps_1231 import (world, stores, steps, db, turn, whole, pack,
                                                  _replaced, _cut, _vacuumed)

@pytest.mark.parametrize('sport', steps.SPORTS)
@pytest.mark.parametrize('change', [_replaced, _cut, _vacuumed])
def test_changed_after_done(world, monkeypatch, sport, change):
    world.pace = 0
    at = int(world.now)
    assert turn(world, sport, at=at, seconds=4.5) == (None, 'step')
    change(db(sport))
    later = at + 60
    doc, why = turn(world, sport, at=later)
    for i in range(1, 5):
        if doc:
            break
        doc, why = turn(world, sport, at=later + 60 * i)
    assert doc and doc['at'] == later, (doc and doc['at'], later, why)
    assert pack(doc) == whole(monkeypatch, world, sport, later)
