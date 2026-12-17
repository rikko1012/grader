"""The deployment estimates are private, exact-offer, pregame comparisons."""
from contextlib import closing
from copy import deepcopy

import pytest

from forecast_feedback import event_clock, opportunity as op, workload_evidence
from scripts import opportunity_report
from sports.new_sports import cbb_rotation, deployment_model as model, forecast
from sports.new_sports import settle, store, workload, workload_recovery as retry
from sports.tests.test_workload_1214 import BASE, STATS, data


def _source(sport):
    f, rows = data(sport)
    f["event_id"] = f["identity"]["event_id"] = f"{sport}:{event_clock.SOURCES[sport]}:123"
    f.update(version=forecast.VERSION, artifact_sha256=forecast.ARTIFACT_SHA256, evidence="prospective",
             shadow={"clock": "wall", "title_id": 3}, inputs_hash="a", pmf=[1/81]*81,
             outcome_probs=dict(over=71/81, under=10/81, push=0))
    f["quote"].update(stat=f["market"], scope=f["period"], line=f["line"], platform=f["platform"],
                      start=f["start_at"], offer_id=f["offer_id"])
    f["quote_hash"] = forecast._digest(f["quote"])
    return f, rows


def _pairs(path):
    with closing(op.reader(path)) as db:
        return [op.verified(*r)["forecasts"][0] for r in db.execute("SELECT body,receipt FROM pairs")]


@pytest.mark.parametrize("sport", STATS)
def test_scheduled_pair_shares_settlement_never_replaces_control(tmp_path, sport, monkeypatch):
    # Isolate the exact production export + reporter contract on a temp DB.
    monkeypatch.setenv("RENDER_SERVICE_ID", "test-only")
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK", "0")
    f, rows = _source(sport)
    store.append(tmp_path / sport / "history.db", rows)
    assert forecast.capture(tmp_path / forecast.DB_NAME, f, captured_at=op.iso(BASE+1)) == "inserted"
    def run(seconds):
        return retry.recover(tmp_path, budget=4, clock=lambda: BASE+seconds)

    def capture():
        return retry.capture_deployment(tmp_path, clock=lambda: BASE+32)

    assert run(20)["capture"]["forecast"] == 1
    pairs = _pairs(tmp_path)
    assert len(pairs) == 1 and pairs[0]["candidate_version"] == workload.VERSION
    assert capture()["forecast"] == 1
    assert not capture()
    old, new = sorted(_pairs(tmp_path), key=lambda p: p["issued"])
    assert old == pairs[0]
    assert old["ref"] == new["ref"] and old["locator"] == new["locator"]
    assert old["version"] == new["version"] and old["baseline"] == new["baseline"]
    assert new["candidate_version"] == model.VERSION != old["candidate_version"]
    assert op.ts(new["issued"]) == BASE+32 and new["candidate"] > 0
    assert new["tail_method"] == "pmf_deployment" and 0 < new["raw_candidate_over"] < 1
    assert not {"stake", "grade", "letter", "slip_ok"} & new.keys()
    evidence = dict(sport=sport, source=event_clock.SOURCES[sport], id=f["event_id"],
                    start=f["start_at"], status="scheduled", observed_at=op.iso(BASE+200))
    assert event_clock.log_schedule(tmp_path, sport, [evidence], clock=lambda: BASE+210) == 1
    receipt = dict(settle_version=settle.VERSION, sport=sport, platform=f["platform"],
                   offer_id=f["offer_id"], line=f["line"], event_id=f["event_id"],
                   player_id=f["player_id"], stat=f["market"], scope=f["period"],
                   side="over", value=13, status="win", settled_at=op.iso(BASE+4500),
                   outcome=1, revisions=[], reason=None, rule=None,
                   shadow=dict(clock="wall", forecast_inputs_hash=f["inputs_hash"]))
    path = tmp_path / settle.DB_NAME
    settle.record(path, receipt)
    assert run(4600)["results"]["settled"] == 1
    settle.record(path, dict(receipt, settled_at=op.iso(BASE+5000), value=15))
    assert run(7000)["results"]["corrected"] == 1
    with closing(op.reader(tmp_path)) as db:
        assert db.execute("SELECT actual FROM results ORDER BY id").fetchall() == [(13,), (15,)]
    status, page = workload_evidence.response(tmp_path, sport, {"basis": "production"})
    assert status == 200
    report = opportunity_report.evaluate([page], now=BASE+7010)
    assert report["selected"] == 2 and report["automatic_release"] is False
    by_model = {g["candidate_version"]: g for g in report["groups"]}
    assert set(by_model) == {model.VERSION, workload.VERSION}
    challenger = by_model[model.VERSION]
    assert challenger["verified_matched"]["decisions"] == 1
    assert challenger["verified_matched"]["mae"]["candidate"] == abs(new["candidate"] - 15)
    stats, = challenger["verified_probability_comparisons"]
    assert stats["method"] == "pmf_deployment" and stats["candidate_captured"] == 1


def test_real_shadow_and_member_policy(tmp_path):
    from sports.tests.test_basketball_projection_1215 import college_world, board, member
    assert workload.VERSION == cbb_rotation.MODEL
    assert forecast.ARTIFACT_SHA256 == cbb_rotation.CONTROL
    receipts = college_world(tmp_path)
    versions = {r["candidate_version"] for r in _pairs(tmp_path)}
    assert {workload.VERSION, model.VERSION} <= versions
    for r in _pairs(tmp_path):
        original = next(f for f in receipts if f["market"] == r["stat"])
        assert r["baseline"] == original["projection"]
    visible = member.build(tmp_path, "cbb", env=board.on("cbb"))
    assert len(visible["rows"]) == len(receipts) == 5
    for row in visible["rows"]:
        assert row["policy"]["stake_units"] == 0 and not row["policy"]["slip_ok"]
        assert row.get("rotation", {}).get("model", workload.VERSION) == workload.VERSION


@pytest.mark.parametrize("sport", STATS)
def test_cutoffs_filter_revisions_and_preserve_input_and_scope(sport):
    f, rows = _source(sport)
    original = deepcopy((f, rows))
    p = model.prediction(f, rows, 3)
    assert (f, rows) == original
    assert p["candidate"] != p["baseline"]
    late = [dict(rows[0], **{key: op.iso(BASE+1)}) for key in ("imported_at", "observed_at", "known_at")]
    late += [dict(rows[0], event_id=f["event_id"]), dict(rows[0], player_id="other"),
             dict(rows[0], sport="wrong")]
    assert model.prediction(f, list(reversed(rows)) + late, 3) == p
    assert model.prediction(dict(f, quote_known_at=op.iso(BASE-1800)), rows, 3) is None
    assert model.prediction(dict(f, inputs_known_through=op.iso(BASE+1)), rows, 3) is None
    assert model.prediction(dict(f, shadow={"clock": "supplied"}), rows, 3) is None
    assert model.prediction(dict(f, quote_hash="forged"), rows, 3) is None
    for alt in ({"sides": ["over"]}, {"variant": "demon"}, {"fresh": False}, {"line": 12}):
        q = {**f["quote"], **alt}
        assert model.prediction(dict(f, quote=q, quote_hash=forecast._digest(q)), rows, 3) is None


def test_switch_and_reserve_leave_retries_available(tmp_path, monkeypatch):
    f, rows = _source("nhl")
    store.append(tmp_path / "nhl" / "history.db", rows)
    forecast.capture(tmp_path / forecast.DB_NAME, f, captured_at=op.iso(BASE+1))
    def capture():
        return retry.capture_deployment(tmp_path, clock=lambda: BASE+32)

    monkeypatch.setenv("SCOUT_NS_DEPLOYMENT_TRIAL", "0")
    assert not capture() and not (tmp_path / op.FILE).exists()
    monkeypatch.delenv("SCOUT_NS_DEPLOYMENT_TRIAL")
    with monkeypatch.context() as patch:
        patch.setattr(op, "CAP", 1)
        assert capture()["reserve_full"] == 1
    assert capture()["forecast"] == 1


@pytest.mark.parametrize("sport", ["cbb", "wnba"])
def test_role_shooting_and_component_identity(sport):
    f, rows = data(sport)
    def project(market):
        return model.candidate(dict(f, market=market), rows)["candidate"]

    total = project("pra")
    assert total == pytest.approx(sum(project(k) for k in ("points", "rebounds", "assists")), abs=2e-6)
    ra = project("ra")
    for r in rows[:4]:
        r["stats"]["fga"] += 5
    assert project("pra") > total and project("ra") == ra
    rows[3]["team"] = "other"
    assert model.candidate(f, rows)["missing"] == "short_current_rotation"


def test_ice_time_step_needs_independent_evidence():
    f, rows = data("nhl")
    for r in rows:
        r["stats"].update(minutes=15, shifts=16)
    for r in rows[:4]:
        r["stats"].update(minutes=20)
    first = model.candidate(f, rows)["evidence"]
    assert first["deployment_change"] == 0
    for r in rows[:3]:
        r["stats"].update(shifts=21)
    new = model.candidate(f, rows)["evidence"]
    assert new["deployment_change"] == 1 and new["minutes"] > first["minutes"]
    for r in rows:
        r["stats"].update(saves=23, shots_against=26)
        r["context"].update(role="goalie")
    f["market"] = "saves"
    assert model.candidate(f, rows)["missing"] == "short_goalie_starts"
    for r in rows[:4]:
        r["context"].update(goalie_started=True)
    assert model.candidate(f, rows)["candidate"] == 23


def test_quarterback_attempt_share_and_carry_steps():
    f, rows = data("cfb")
    before = model.candidate(f, rows)
    for r in rows:
        r["stats"]["rush_att"] = 10 if r in rows[:3] else 2
    assert model.candidate(f, rows)["candidate"] != before["candidate"]
    result = model.candidate(dict(f, market="rush_att"), rows)
    assert result["evidence"]["deployment_change"] == 1


def test_baseball_starting_conditions():
    f, rows = data("mlb")
    rows[0]["context"]["batting_order"] = "101"
    assert model.candidate(f, rows)["evidence"]["starts"] == 9
    f["market"] = "pitcher_strikeouts"
    for j, r in enumerate(rows):
        r["stats"].update(pitch_count=93-j, pitcher_strikeouts=9, batters_faced=19+j)
        r["context"]["pitcher_started"] = j >= 2
    p = model.candidate(f, rows)
    assert p["evidence"]["starts"] == 8
    rows[0]["stats"]["pitch_count"] = 300
    assert model.candidate(f, rows)["candidate"] == p["candidate"]


def test_map_duration_normalization_and_exact_title():
    f, rows = data("valorant")
    for i, r in enumerate(rows):
        r["context"]["map_name"] += f"  {i+20}:30"
    p = model.candidate(f, rows)
    assert all(r["repeated"] == 2 and r["agent_maps"] == 20 for r in p["evidence"]["positions"])
    for r in rows[:8]:
        r["context"]["patch"] = "13.10"
    assert model.candidate(f, rows)["candidate"] != p["candidate"]
    f, rows = data("cod")
    assert model.candidate(f, rows, title=4)["missing"] == "no_usable_history"
    result = model.candidate(f, rows, title=3)["evidence"]["positions"]
    assert [p["modes"] for p in result] == [["Hardpoint"], ["Search & Destroy"]]
    rows[1]["stats"]["minutes"] = 300
    assert model.candidate(f, rows, title=3)["evidence"]["positions"] == result
