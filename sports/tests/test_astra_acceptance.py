"""Offline acceptance tests. Run from the grader repo with python -m pytest <this file>."""
from datetime import datetime, timezone
import sqlite3
import pytest
from sports import board_view
from sports.model import audit_report, espn_features, locked_forward as lf, pipeline_runtime as rt, prop_unlock as pu, tennis_bridge as tb

@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for name in ("UNLOCK_ALL_PROPS", "AUTO_PIPELINE", "CHANCE_CAP", "TENNIS_SIM", "ESPN_FEATURES"):
        monkeypatch.setenv("SPORTS_" + name, "1")

@pytest.mark.parametrize("case", ["after_start", "no_probs", "unpaired"])
def test_block_bad_promotion(case):
    row = dict(sport="nba", stat="points", forecast_at="2026-01-04", start_at="2026-01-05",
               outcome="win", sm2_crps=.1, sm1_crps=.3, sm2_p=.99, sm1_p=.98)
    if case == "after_start":
        row["start_at"] = "2026-01-03"
    if case == "no_probs":
        row.pop("sm2_p")
        row.pop("sm1_p")
    rows = [row] if case != "unpaired" else [dict(row, sm2_crps=None), dict(row, sm1_crps=None)]
    try:
        report = lf.run_locked_forward(rows, cutoff_utc="2026-01-01", config={})
    except lf.LeakError:
        return
    assert not lf.promotion_decision(report)["promote"]

def test_unmapped_stat_cannot_be_funded():
    entry = pu.classify_prop("nba","unmapped_market",{("nba","unmapped_market")})
    assert not entry["stake_allowed"] and not entry["autobuild_eligible"]

@pytest.mark.parametrize("stat", ["aces", "double_faults"])
def test_missing_tennis_counts_are_unknown(stat):
    counts = dict(service_points=100, service_points_won=62)
    result = tb.project_offer(counts, counts, stat, .5, draws=100)
    assert not result["projected"], result

@pytest.mark.parametrize("stat", ["total_games", "break_points_won"])
def test_registered_markets_project_or_return_explicit_unavailable(stat):
    counts = dict(service_points=100, service_points_won=62, aces=6, double_faults=2)
    if pu.classify_prop("tennis", stat)["display_gradable"]:
        result = tb.project_offer(counts, counts, stat, 5.5, draws=100)
        assert result.get("projected") or result.get("reason")

def test_preserve_push_mass():
    result = board_view.calibrated("nba", "blocks", .2, .1, .7, "sm-1", None, 1.0)
    assert result is None or result["pp"] == pytest.approx(.7)

def test_future_is_not_eligible():
    fresh, _ = rt.filter_fresh_for_downstream([dict(source="prizepicks",updated_at="2028-01-01")],
                                              now=datetime(2026,12,1,tzinfo=timezone.utc))
    assert not fresh

def test_nan_calibration_not_accepted():
    assert not rt.gated_calibration_refresh("old", .1, "new", float("nan"))["accepted"]

def test_failed_batch_keeps_last_good_payload():
    d = sqlite3.connect(":memory:")
    rt.init_db(d)
    row = dict(source="prizepicks", offer_id="1", snapshot_ts="2026-01-01",payload={"line":5.5})
    rt.upsert_snapshots(d,[row])
    def payload():
        return d.execute("select payload_json from stage_snapshots").fetchall()
    before = payload()
    status = rt.run_stage(d,"test","test",lambda: (2,rt.upsert_snapshots(d,[dict(row,payload={"line":9.5}),{}])),source_on_fail="prizepicks")
    assert status["status"] == "failed"
    assert payload() == before

def test_report_versions_separate():
    row = dict(sport="nba",stat="points",outcome="win")
    items = audit_report.build_daily_report([dict(row, model_version=v) for v in ("old","new")])
    assert {r["model_version"] for r in items["projection_error"]} == {"old","new"}

def test_doubtful_is_not_confirmed_out():
    result = espn_features.extract_nfl_features("1","ABC",injuries=[dict(team="ABC",player_id="2", status="doubtful")])
    assert result["teammate_absence_confirmed"] == 0
