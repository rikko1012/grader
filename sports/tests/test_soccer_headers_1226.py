"""Exact ESPN header goals still require a reconciled two-half final."""
import pytest

from sports.soccer_period_results import first_half
from sports.tests.test_soccer_period_results_1214 import final, PLAYER


def test_header_in_either_period_counts_once_for_the_scorer():
    body, match = final()
    for i in (0, 2):
        body["keyEvents"][i]["type"] = {"id": "137", "text": "Goal - Header", "type": "goal---header"}
    scores = first_half(body, match)
    assert len(scores) == 22
    assert scores[PLAYER + "1"] == 1
    assert scores[PLAYER + "2"] == scores[PLAYER + "3"] == scores[PLAYER + "13"] == 0


@pytest.mark.parametrize("change", [
    {"type": {"type": "goal---header"}}, {"type": {"id": "138", "type": "goal---header"}},
    {"type": {"id": "137", "type": "shot---header"}}, {"type": {"id": "137", "type": "goal---header-review"}},
    {"team": {"id":"2"}}, {"shootout": True}, {"period": {"number": 2}}, {"scoringPlay": False},
    {"participants": [{"athlete": {"id": "2"}}]},
])
def test_ambiguous_header_cannot_prove_a_result(change):
    body, match = final()
    body["keyEvents"][0]["type"] = {"id": "137", "type": "goal---header"}
    body["keyEvents"][0].update(change)
    with pytest.raises(ValueError):
        first_half(body, match)
