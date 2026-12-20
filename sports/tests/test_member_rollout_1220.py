"""Only eligible CBB totals change. Preserve the original record of every offer."""

import pytest

from history_point import rate_projection as rate
from sports.new_sports import member, store, workload
from sports.tests import test_basketball_projection_1215 as hoops
from sports.tests import test_new_sports_member_1211 as board
from sports.tests.test_member_rate_1217 import result


@pytest.mark.parametrize("stat", ["assists", "rebounds"])
def test_matches_workload_and_restores_rate(tmp_path, monkeypatch, stat):
    original = hoops.college_fx.offer

    def offer(**kwargs):
        if kwargs["stat"] == "pa":
            kwargs["stat"] = "assists"
        return original(**kwargs)

    monkeypatch.setattr(hoops.college_fx, "offer", offer)
    receipts = hoops.college_world(tmp_path)
    source = next(f for f in receipts if f["market"] == stat)
    history = store.history(tmp_path / "cbb" / "history.db", "cbb", source["player_id"],
                            500, as_of=source["forecast_at"])
    candidate = workload.candidate(source, history)
    switch = "SCOUT_CBB_ROLE_" + stat.upper()
    env = board.on("cbb")
    row = result(member.build(tmp_path, "cbb", env=env), stat)
    old = result(member.build(tmp_path, "cbb", env={**env, switch: "0"}), stat)
    assert row["workload"][0]["version"] == workload.VERSION == rate.ROTATION
    assert rate.checked(row, "cbb")[:2] == (candidate["candidate"], candidate["evidence"]["appearances"])
    assert row["forecast"] == old["forecast"]
    assert row["policy"] == old["policy"]
    assert old["workload"][0]["version"] == rate.VERSION
    monkeypatch.setenv(switch, "0")
    assert rate.checked(row, "cbb") is None
    assert rate.checked(old, "cbb")


def test_unobserved_rotation_preserves_existing_estimate(tmp_path):
    hoops.college_world(tmp_path, tags=False)
    row = result(member.build(tmp_path, "cbb", env=board.on("cbb")), "rebounds")
    assert row["workload"][0]["version"] == rate.VERSION
    assert rate.checked(row, "cbb")
    for stat in ("threes", "points", "ra"):
        assert not rate.use_rotation("cbb", stat)
    assert not rate.use_rotation("nhl", "assists")
