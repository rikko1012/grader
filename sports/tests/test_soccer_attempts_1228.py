"""Both existing team feeds preserve verified attempts without changing saved SOT rules."""
import json

import pytest

from sports import soccer_team_boxes as boxes
from sports.tests.test_soccer_team_1215 import A, AT, PAST, game, set_stat


@pytest.mark.parametrize("value", [None, -1, 0, 4, 9.1, 12, "nan", "bad"])
def test_total_is_exact_or_unknown(value):
    summary, match = game(1)
    set_stat(summary, 0, "totalShots", value)
    row = boxes.final(summary, match)["teams"][A]
    assert row["passes"] == 500
    assert row["shots"] == (12 if value == 12 else None)
    assert row["sot"] == (5 if value == 12 else None)


def test_zero_is_a_count_but_missing_or_conflicting_sot_never_is():
    summary, match = game(1)
    set_stat(summary, 0, "shotsOnTarget", 0)
    set_stat(summary, 0, "totalShots", 0)
    assert boxes.final(summary, match)["teams"][A]["shots"] == 0
    stats = summary["boxscore"]["teams"][0]["statistics"]
    stats.append({"name": "shotsOnTarget", "displayValue": "0"})
    assert boxes.final(summary, match)["teams"][A]["shots"] is None
    set_stat(summary, 0, "shotsOnTarget", None)
    set_stat(summary, 0, "shotsOnTarget", None)
    assert boxes.final(summary, match)["teams"][A]["shots"] is None


def test_earlier_cutoff_and_existing_join_tolerance_do_not_validate_attempts():
    _, match = game(1)
    eid = match["event_id"]
    a, b = match["participants"]
    row = dict(file="E0",slug="eng.1",home_team_id=a["id"],away_team_id=b["id"],
               home=a["name"],away=b["name"],event_id=eid,fthg=1,ftag=0,start=match["start"],
               fetched_at=PAST,stats=json.dumps({k:{"shots":12,"shots_on_target":5}for k in ("home","away")}))
    assert boxes._football_data(row,{eid:match},AT)["teams"][A]["shots"] == 12
    assert boxes._football_data(row,{eid:match},AT - 172800) is None
    row["start"] = "2026-12-01T14:30:00Z"
    assert boxes._football_data(row,{eid:match},AT)["teams"][A] == {"sot":5, "shots":None}
