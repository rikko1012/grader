"""Personal-only offered sides cannot enter either the main or reserve pick pools."""
from datetime import datetime, timezone

import pytest

import gen_sports
import grade_every
import server
import slip_quality
import workspace_api
from tests.test_every_track_sports_1223 import against, env, every, exp, layer, one, wire  # noqa: F401


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_automation_never_uses_the_personal_side(exp, every, monkeypatch, sport):  # noqa: F811
    monkeypatch.setenv("SCOUT_DRAFT_TERMS", "1")
    against(exp, sport, 0)
    row = next(x for x in layer(exp, sport) if x["scout"].get("personal_side"))
    current = one(exp, row)
    shown = current["current"]["shown"]
    assert current["ok"] and shown["side"] == "over" and shown["p"] == .4
    assert shown["units"] == 0 and shown["grade"] is None
    assert not one(exp, row, side="under")["ok"]
    now = datetime.now(timezone.utc)
    for board in ("0", "1"):
        monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", board)
        assert gen_sports.board_on() == (board == "1")
        assert gen_sports.board_row(sport, None, row) == (None, "side")
        for generated in (False, True):
            checked = workspace_api._check_one(server, wire(row), None, {}, now, {sport: True},
                                               automated=True, generated=generated)
            assert not checked["ok"]
        for record in [row, *grade_every.for_slips(sport, [row]), dict(row, gen_board=True)]:
            for relaxed in (False, True):
                assert slip_quality.exclusion(record, now, research_ok=True, relaxed=relaxed)
