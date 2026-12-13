"""MLB schedule and priority paths must agree on whether a game was played."""

from datetime import date
import json
import pytest
from sports.new_sports import collect, priority


def game(event, status):
    return dict(
        gamePk=event, status=status, gameDate="2026-03-18T17:00:00Z", teams={"home": {"team": {"id": 1}}}
    )


class Client:
    def __init__(self, games):
        self.index = {"dates": [{"games": games}]}
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        assert "/schedule?" in url
        return json.dumps(self.index)


@pytest.mark.parametrize(
    "status",
    [
        {
            "abstractGameState": "Final",
            "codedGameState": "C",
            "statusCode": "CG",
            "detailedState": "Cancelled: Wet Grounds",
        },
        {
            "abstractGameState": "Final",
            "codedGameState": "C",
            "statusCode": "CR",
            "detailedState": "Cancelled: Rain",
        },
        {"abstractGameState": "Final", "detailedState": "Canceled: Rain"},
        {"abstractGameState": "Final", "codedGameState": "D", "detailedState": "Postponed"},
        {"abstractGameState": "Final", "detailedState": "Suspended: Fog"},
        {"abstractGameState": "Preview"},
    ],
)
def test_unplayed_events_do_not_poison_backfill(status, tmp_path):
    day = date(2026, 3, 18)
    c = Client([game(831455, status)])
    assert collect.targets("mlb", day, c) == []
    assert priority.targets(c.index, "mlb", "1", day) == []
    result = collect.collect("mlb", day, tmp_path, client=c)
    assert not result["errors"] and result["fetched"] == 0 and result["cycle_complete"]


def test_finished_box_still_required_including_shortened_games():
    day = date(2026, 3, 18)
    c = Client(
        [
            game(5, {"abstractGameState": "Final", "codedGameState": "F", "detailedState": "Final: Rain"}),
            game(6, {"abstractGameState": "Final", "detailedState": "Completed Early: Rain"}),
            game(7, {"abstractGameState": "Final"}),
        ]
    )
    for result in [collect.targets("mlb", day, c), priority.targets(c.index, "mlb", "1", day)]:
        assert {e["gamePk"] for url, e in result} == {5, 6, 7}
