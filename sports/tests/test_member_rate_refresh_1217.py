"""An exact offer can tick without changing the verified game or the prediction."""

from copy import deepcopy
from datetime import timedelta

import pytest

from history_point import rate_projection as rate
from sports.new_sports import current_quotes, member
from sports.tests import test_basketball_projection_1215 as hoops
from sports.tests import test_current_quotes_1213 as quotes
from sports.tests import test_member_rate_1217 as mr


@pytest.fixture(params=["nhl", "cbb"])
def scenario(tmp_path, request):
    sport = request.param
    mr.board.clock()
    member._BOARD.clear()
    member._READ.clear()
    current_quotes._CACHE.clear()
    if sport == "nhl":
        mr.hockey(tmp_path)
        stat = "shots_on_goal"
    else:
        hoops.college_world(tmp_path)
        stat = "rebounds"
    env = mr.board.on(sport)
    assert member.run(tmp_path, env=env, sports=[sport])["status"] == "ok"
    row = mr.result(mr.board.snap(tmp_path, sport), stat)
    assert rate.checked(row, sport)
    mr.board.clock()
    yield sport, row
    member._BOARD.clear()
    member._READ.clear()
    current_quotes._CACHE.clear()


def test_member_total_survives_exact_recapture(tmp_path, scenario):
    sport, base = scenario
    offer = base["offer"]
    original = deepcopy(base)
    for i in (10, 22):
        quotes.put(tmp_path, [offer], secs=i, sport=sport, platform=offer["platform"])
        data = quotes.read(tmp_path, secs=i + 1, sport=sport)
        renewed = mr.result(data, offer["stat"])
        assert renewed["offer"]["observed_at"] != base["offer"]["observed_at"]
        result = rate.checked(renewed, sport)
        assert result and result[:2] == rate.checked(base, sport)[:2]
        assert result[2] == rate.seal(renewed, base["workload"][0])
        assert renewed["workload"][0] == base["workload"][0]
        assert renewed["workload"][1] != base["workload"][1]
        for key in ("identity", "policy", "forecast"):
            assert renewed[key] == base[key]
        for key in ("forecast_confirmed_at", "source_checked_at", "forecast_receipt_id"):
            assert renewed["join"][key] == base["join"][key]
        assert not renewed["policy"]["slip_ok"]
    assert mr.result(mr.board.snap(tmp_path, sport), offer["stat"]) == original


def test_reject_unverified_total_and_changed_offer(scenario, monkeypatch):
    sport, base = scenario
    now = mr.board.NOW + timedelta(seconds=10)
    offer = dict(base["offer"], observed_at=mr.board.iso(now))

    def renew(previous, **updates):
        return current_quotes._reconcile(sport, base["row_id"], dict(offer, **updates), previous, None, now)

    for change in (dict(line=offer["line"] + 1), dict(revision="9" * 64),
                   dict(scope="first_period"), dict(sides={"over": {}})):
        changed = renew(base, **change)
        assert "workload" not in changed and "forecast" not in changed
    for section in ("point", "id", "seal", "forecast", "clock"):
        bad = deepcopy(base)
        if section == "point":
            bad["workload"][0]["mean"] += 0.3
        elif section == "id":
            bad["identity"]["player_id"] += "-other"
        elif section == "forecast":
            bad["forecast"]["projection"] += 0.1
        elif section == "clock":
            bad["join"]["quote_age_s"] += 1
        else:
            bad["workload"][1] = "x" * 64
        refreshed = renew(bad)
        assert "workload" not in refreshed
        assert refreshed["forecast"] == bad["forecast"]
    monkeypatch.setenv("SCOUT_MEMBER_WORKLOAD", "0")
    assert "workload" not in renew(base)
