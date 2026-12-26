"""Independent faceoff and period evidence can be unavailable together."""
from datetime import timedelta
import pytest
from sports.new_sports import nhl_first_period as period, split_collect
from sports.tests.test_collector_recovery_1226 import EID, NOW
from sports.tests.test_nhl_period_coverage_1226 import run


@pytest.mark.parametrize("change,wins,has_report", [
    ("missing", {}, False),
    ("missing", {}, True),
    ("new_period", {}, False),
    ("missing", {(1, "3"):0}, True),
    ("missing", {(1, "4"):0}, True),
])
def test_only_a_wholly_absent_faceoff_report_can_be_weaker(tmp_path, monkeypatch, change, wins, has_report):
    outage = False
    tick = run(tmp_path, monkeypatch, missing=lambda:outage, change=change)
    monkeypatch.setattr(split_collect, "_faceoffs",
                        lambda *args: {EID:[{}]} if has_report or not outage else {})
    monkeypatch.setattr(split_collect.splits, "faceoffs",
                        lambda *args: wins if outage else {(1, "3"):2})
    _, _, old = tick(NOW)
    assert old["stats"]["full_game:faceoffs_won"] == 2 and old["stats"][period.FIELD] == 1
    outage = True
    report, state, current = tick(NOW+timedelta(hours=12))
    assert report["deferred"]["period_partial"] == 1 and state["period_missing"] == 1
    if change == "missing" and not has_report:
        assert report["deferred"]["faceoffs_pending"] == 1 and old == current
    else:
        assert period.FIELD not in current["stats"]
        assert current["stats"].get("full_game:faceoffs_won") == wins.get((1, "3"))
