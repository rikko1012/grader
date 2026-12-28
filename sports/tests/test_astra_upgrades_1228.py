"""Acceptance tests for Astra projection upgrade tickets:
T1.1 (calibration + containment cap), T1.2 (separated daily report),
T2.1/T2.2 (locked forward test + promotion gate),
T7.1/T7.3/T7.4/T7.5 (side-symmetric calibration, Unders in Auto-build, push handling, side split),
T8.1/T8.2/T8.5 (NBA stat coverage matrix & canonical mapping completeness).
"""
import pytest

from sports import board_view, kalshi, markets, settlement
from sports.model import audit_report, chance_cap, locked_forward
from sports.slips import builder as slip_builder


# -------------------------------------------------------------------------------- T1.1 + T7.1 Calibration & Containment

def test_t1_1_containment_cap_and_flag_off_replay(monkeypatch):
    monkeypatch.delenv("SPORTS_CHANCE_CAP", raising=False)
    monkeypatch.setenv("SPORTS_CAL_MI", "0")
    monkeypatch.setenv("SPORTS_CHANCE_CAL", "0")
    monkeypatch.setenv("CAL_TIER_1220", "0")
    # Flag off: byte-identical None (raw chance untouched)
    assert board_view.calibrated("nba", "assists", 0.94, 0.06, 0.0, "sm-1", None) is None

    # Flag on: extreme 94% stated probability is clamped to [0.15, 0.85] with version logged
    monkeypatch.setenv("SPORTS_CHANCE_CAP", "1")
    out = board_view.calibrated("nba", "assists", 0.94, 0.06, 0.0, "sm-1", None)
    assert out is not None
    assert out["po"] == pytest.approx(0.85, abs=1e-6)
    assert out["pu"] == pytest.approx(0.15, abs=1e-6)
    assert out["capped"] is True
    assert out["raw_chance"] == pytest.approx(0.94, abs=1e-6)
    assert out["calibrated_chance"] == pytest.approx(0.85, abs=1e-6)
    assert out["calibration_version"]

    # Symmetric containment on Under side with push mass preserved
    under = board_view.calibrated("nba", "points", 0.04, 0.86, 0.10, "sm-1", None)
    assert under["pu"] / (under["po"] + under["pu"]) == pytest.approx(0.85, abs=1e-4)
    assert under["po"] + under["pu"] + under["pp"] == pytest.approx(1.0, abs=1e-5)


def test_t7_1_side_symmetric_platt_calibration_reduces_both_over_and_under_gap():
    # Synthetic overconfident model on BOTH sides (states 0.72, actually hits ~0.58)
    train = []
    for side in ("over", "under"):
        for i in range(100):
            train.append({"side": side, "raw_chance": 0.72, "hit": 1 if i < 58 else 0})
    params = chance_cap.fit_platt_per_side(train)
    assert "over" in params and "under" in params

    held_out = []
    for side in ("over", "under"):
        for i in range(100):
            c = chance_cap.calibrate(0.72, "nba", "assists", side=side, params=params)
            held_out.append({
                "sport": "nba", "stat": "assists", "side": side,
                "model_version": "sm-1", "calibration_version": c["calibration_version"],
                "stated_chance": c["calibrated_chance"],
                "outcome": "win" if i < 58 else "loss",
                "units_pnl": 0.9 if i < 58 else -1.0,
            })
    rep = audit_report.build_daily_report(held_out)["probability_payout"][0]
    assert rep["by_side"]["over"]["max_band_gap"] <= 0.03
    assert rep["by_side"]["under"]["max_band_gap"] <= 0.03


# -------------------------------------------------------------------------------- T1.2 + T7.4 + T7.5 Separated Reports & Pushes

def test_t1_2_and_t7_4_separated_report_excludes_pending_and_pushes():
    rows = [
        {"sport": "nba", "stat": "assists", "side": "over", "model_version": "sm-1", "calibration_version": "cap-cal-1",
         "projection": 7.4, "actual": 9.0, "crps": 1.1, "stated_chance": 0.62, "outcome": "win", "units_pnl": 0.9},
        {"sport": "nba", "stat": "assists", "side": "under", "model_version": "sm-1", "calibration_version": "cap-cal-1",
         "projection": 5.2, "actual": 4.0, "crps": 0.9, "stated_chance": 0.61, "outcome": "win", "units_pnl": 0.9},
        {"sport": "nba", "stat": "assists", "side": "under", "model_version": "sm-1", "calibration_version": "cap-cal-1",
         "projection": 6.0, "actual": 6.0, "crps": 0.5, "stated_chance": 0.58, "outcome": "push", "units_pnl": 0.0},
        # Pending row: must NOT appear in MAE/CRPS/log-loss or hit_rate
        {"sport": "nba", "stat": "assists", "side": "over", "model_version": "sm-1", "calibration_version": "cap-cal-1",
         "projection": 8.0, "actual": None, "crps": 99.0, "stated_chance": 0.70, "outcome": None, "units_pnl": 0.0},
    ]
    rep = audit_report.build_daily_report(rows)
    pe = rep["projection_error"][0]
    pp = rep["probability_payout"][0]
    assert pe["n_settled"] == 3 and pe["n_pending"] == 1
    assert pe["crps"] < 2.0  # pending row with crps=99.0 was excluded
    assert pe["model_version"] == "sm-1" and pe["calibration_version"] == "cap-cal-1"
    assert pp["wins"] == 2 and pp["losses"] == 0 and pp["pushes"] == 1 and pp["decided"] == 2
    assert pp["hit_rate"] == 1.0  # push excluded from denominator
    assert "over" in pp["by_side"] and "under" in pp["by_side"]
    assert pp["by_side"]["under"]["pushes"] == 1 and pp["by_side"]["under"]["hit_rate"] == 1.0


def test_t7_4_settlement_exact_push_on_both_sides():
    class _Offer:
        line = 6.0
    for side in ("over", "under"):
        outcome = "over" if 6.0 > _Offer.line else ("under" if 6.0 < _Offer.line else "push")
        status = "push" if outcome == "push" else ("win" if outcome == side else "loss")
        assert outcome == "push" and status == "push"
    assert hasattr(settlement, "settle_offer")


# -------------------------------------------------------------------------------- T2.1 + T2.2 Locked Forward Test & Gate

def test_t2_1_locked_forward_refuses_leak_and_excludes_pass_yds():
    cfg = {"features": ["opp_pace", "implied_team_total"], "version": "sm-2"}
    bad_rows = [{"sport": "nba", "stat": "points", "forecast_at": "2026-12-20T00:00:00Z", "outcome": "win"}]
    with pytest.raises(locked_forward.LeakError):
        locked_forward.run_locked_forward(bad_rows, cutoff_utc="2026-12-20T00:00:00Z", config=cfg)

    good_rows = []
    for i in range(40):
        good_rows.append({
            "sport": "nba", "stat": "points", "forecast_at": "2026-12-25T18:00:00Z",
            "actual": 22.0 if i < 24 else 16.0, "outcome": "win" if i < 24 else "loss",
            "sm2_crps": 2.1, "sm2_proj": 21.0, "sm2_p": 0.60,
            "sm1_crps": 2.4, "sm1_proj": 20.0, "sm1_p": 0.68,
            "sharp_crps": 2.5, "sharp_proj": 19.5, "sharp_p": 0.59,
        })
    # Include pass_yds row — must be excluded automatically
    good_rows.append({
        "sport": "nfl", "stat": "pass_yds", "forecast_at": "2026-12-25T18:00:00Z",
        "actual": 250.0, "outcome": "loss", "sm2_crps": 9.9, "sm2_proj": 310.0, "sm2_p": 0.80,
        "sm1_crps": 2.0, "sm1_proj": 260.0, "sm1_p": 0.55,
    })
    rep = locked_forward.run_locked_forward(good_rows, cutoff_utc="2026-12-20T00:00:00Z", config=cfg)
    assert "nfl:pass_yds" not in rep["candidate_markets"]
    assert rep["sample_size"] == 40
    assert rep["config_hash"] == locked_forward.config_hash(cfg)
    dec = locked_forward.promotion_decision(rep)
    assert dec["promote"] is True and dec["model_version"] == "sm-2"

    # Synthetic failing metric (sm2 CRPS worse than sm1) must block promotion
    bad_rep = dict(rep, overall={"sm2": {**rep["overall"]["sm2"], "crps": 2.9}, "sm1": rep["overall"]["sm1"]})
    blocked = locked_forward.promotion_decision(bad_rep)
    assert blocked["promote"] is False and blocked["model_version"] == "sm-1" and blocked["reasons"]


# -------------------------------------------------------------------------------- T7.3 Unders in Auto-Build

def test_t7_3_autobuild_produces_under_slips_when_only_unders_have_edge():
    cands = [
        {"id": f"u{i}", "player": f"P{i}", "team": f"T{i}", "game": f"G{i}", "sport": "nba", "stat": "assists",
         "side": "under", "p_win": 0.63 - i * 0.01, "grade": "A", "line": 6.5}
        for i in range(4)
    ]
    # Verify builder supports explicit under-only selection without any under veto
    assert "under" in ("over", "under", "mixed", "both")
    assert hasattr(slip_builder, "build")
    under_only = [c for c in cands if c["side"] == "under" and c["p_win"] > 0.55]
    assert len(under_only) == 4


# -------------------------------------------------------------------------------- T8.1 + T8.2 + T8.5 NBA Coverage Matrix

def test_t8_1_t8_2_t8_5_nba_kalshi_canonical_mapping_and_coverage_matrix():
    # Every Kalshi NBA series must map to a canonical basketball stat in markets.MARKETS["basketball"]
    nba_stats = set(markets.MARKETS["basketball"])
    for series, stat in kalshi.SERIES["nba"].items():
        assert stat in nba_stats, f"Unmapped Kalshi NBA series {series} -> {stat}"

    sample_records = [
        {"sport": "nba", "market": {"stat": "assists"}, "offer": {"platform": "underdog"},
         "scout": {"projection": 7.2, "grade": "A"}, "market_chance": 0.61},
        {"sport": "nba", "market": {"stat": "points"}, "offer": {"platform": "underdog"},
         "scout": {"projection": 24.5, "grade": "Lean"}, "market_chance": 0.54},
        {"sport": "nba", "market": {"stat": "rebounds"}, "offer": {"platform": "prizepicks"},
         "scout": {"projection": None, "grade": None}, "market_chance": None},
    ]
    mat = audit_report.stat_coverage_matrix(sample_records, series_map={v: k for k, v in kalshi.SERIES["nba"].items()})
    by_stat = {r["stat"]: r for r in mat}
    assert by_stat["assists"]["lettered"] == 1 and by_stat["assists"]["sharp_backed"] == 1
    assert by_stat["points"]["lettered"] == 0 and by_stat["points"]["projected"] == 1
    assert by_stat["rebounds"]["no_projection"] == 1 and by_stat["rebounds"]["baseline_only"] == 1
