"""Member projections use only matched early observations. Existing decisions remain immutable."""

import json
from copy import deepcopy
from datetime import timedelta

import pytest

from history_point import rate_projection as contract
from sports.new_sports import forecast, history_fit_1217, member, member_rate, store
from sports.tests import test_basketball_projection_1215 as hoops
from sports.tests import test_new_sports_member_1211 as board
from sports.tests import test_workload_1214 as old


def hockey(path, stat="shots_on_goal"):
    board.clock()
    now = board.NOW
    observed = board.iso(now - timedelta(seconds=25))
    o = board.offer(
        "nhl", "h1", stat=stat, line=2.5 if stat == "shots_on_goal" else 0.5
    )
    q = board.proof(o)
    q.update(
        player_id="nhl:nhl:777",
        event_id="nhl:nhl:1234",
        team_id="18",
        opponent_id="20",
        source="nhl",
    )
    at = board.iso(now - timedelta(seconds=10))
    rec = board.receipt(
        o,
        0.47,
        ident=q,
        projection=2.25,
        inputs_known_through=observed,
        forecast_at=at,
        captured_at=board.iso(now - timedelta(seconds=5)),
    )
    rec["quote"], rec["quote_hash"], rec["quote_known_at"] = forecast.quote_of(
        o, forecast.instant(at)
    )
    rows = old.data("nhl")[1]
    for j, r in enumerate(rows):
        date = now - timedelta(days=2 + j)
        reveal = board.iso(date + timedelta(hours=4))
        r.update(
            player_id=q["player_id"],
            source="nhl",
            name="Example",
            team="18",
            opponent="20",
            event_id="nhl:nhl:" + str(900 + j),
            start=board.iso(date),
            known_at=reveal,
            observed_at=reveal,
        )
        r["stats"].update(assists=j % 2, goals=int(j % 4 == 0))
        r["stats"]["points"] = r["stats"]["goals"] + r["stats"]["assists"]
    store.append(path / "nhl" / "history.db", rows)
    board.offers_file(path, "nhl", [o])
    board.put(path, rec)
    return rec, rows


def result(doc, stat):
    return next(r for r in doc["rows"] if r["offer"]["stat"] == stat)


@pytest.fixture
def fresh(tmp_path):
    hoops.college_world(tmp_path)
    return result(member.build(tmp_path, "cbb", env=board.on("cbb")), "rebounds")


def test_verified_revisions_reject_mutation_and_replay(fresh):
    assert contract.checked(fresh, "nhl") is None
    for section, name, bad in [
        ("forecast", "id", "wrong"),
        ("forecast", "artifact_sha256", "other"),
        ("forecast", "forecast_at", "2025-01-01T10:00:00Z"),
        ("forecast", "quote_hash", "other"),
        ("offer", "line", 1.5),
        ("offer", "platform", "underdog"),
        ("offer", "sides", {"over": {}}),
        ("offer", "variant", "demon"),
        ("offer", "scope", "half"),
        ("offer", "sport", "wnba"),
        ("offer", "stat", "assists"),
        ("identity", "player_id", "cbb:espn:another"),
        ("identity", "event_id", "cbb:espn:another"),
        ("join", "offer_revision", "oops"),
        ("policy", "letters", True),
        ("policy", "slip_ok", True),
        ("policy", "stake_units", 0.5),
    ]:
        d = deepcopy(fresh)
        d[section][name] = bad
        assert not contract.checked(d, "cbb"), (section, name)
    for k, x in (
        ("version", "other"),
        ("games", 2),
        ("mean", -3),
        ("mean", float("nan")),
        ("mean", 1500),
        ("mean", 12.777),
    ):
        d = deepcopy(fresh)
        d["workload"][0][k] = x
        assert not contract.checked(d, "cbb")
    assert not contract.checked(dict(fresh, inferred_roster=True), "cbb")


def test_skip_on_limits_or_missing_store_keeps_the_base(tmp_path, fresh):
    old = deepcopy(fresh)
    old.pop("workload")
    pending = {old["forecast"]["id"]: ("p", "x", "e", "t", "rebounds", "i")}
    for room, timer in [(0, 1), (512, 0.01), (99999, 1)]:
        doc = dict(sport="cbb", rows=[deepcopy(old)], counts={})
        member_rate.attach(tmp_path / "missing.db", doc, pending, room, timer)
        assert doc["rows"] == [old]


def test_late_revisions_cannot_rewrite_a_projection(tmp_path):
    _, rows = hockey(tmp_path)

    def one():
        return result(
            member.build(tmp_path, "nhl", env=board.on("nhl")), "shots_on_goal"
        )

    original = one()
    correction = deepcopy(rows[0])
    correction["stats"]["shots_on_goal"] = 60
    correction["known_at"] = correction["observed_at"] = board.iso(
        board.NOW + timedelta(hours=2)
    )
    store.append(tmp_path / "nhl" / "history.db", [correction])
    assert original["workload"][0] == one()["workload"][0]
