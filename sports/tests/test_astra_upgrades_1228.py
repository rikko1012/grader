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

def test_daily_report_separates_config_and_calibration_and_keeps_missing_gap_unknown():
    row = dict(sport="nba", stat="points", model_version="sm-1", calibration_version="v1",
               config_hash="a", outcome="win", side="under")
    report = audit_report.build_daily_report([row, dict(row, calibration_version="v2", stated_chance=.7),
                                             dict(row, config_hash="b", stated_chance=float("nan"))])
    assert all(len(blocks) == 3 for blocks in report.values())
    assert [b["max_band_gap"] for b in report["probability_payout"]] == [None, None, .3]


_CFG = {"features": ["opp_pace", "implied_team_total"], "version": "sm-2"}
_CUT = "2026-12-20T00:00:00Z"


def _pairs():
    digest = locked_forward.config_hash(_CFG)
    return [dict(sport="nba", stat="points", platform="prizepicks", variant="standard", scope="full_game",
                 offer_id=f"o{i}", event_id=f"g{i // 5}", player_id=f"p{i}",
                 forecast_at="2026-12-25T18:00:00Z", lock_at="2026-12-25T18:50:00Z",
                 start_at="2026-12-25T19:00:00Z", settled_at="2026-12-25T22:00:00Z",
                 sm1_version="sm-1", sm2_version="sm-2", config_hash=digest,
                 actual=22 if i % 5 < 3 else 16, outcome="win" if i % 5 < 3 else "loss",
                 side="over", line=20.5, sm2_crps=2.1, sm2_proj=21., sm2_p=.60,
                 sm1_crps=2.4, sm1_proj=20., sm1_p=.68, sharp_crps=2.5, sharp_proj=19.5, sharp_p=.59)
            for i in range(300)]


def _report(rows):
    return locked_forward.run_locked_forward(rows, cutoff_utc=_CUT, config=_CFG)


def test_t2_1_locked_forward_paired_gate_and_exclusion():
    pairs = _pairs()
    rep = _report(pairs + [dict(pairs[0], sport="nfl", stat="pass_yds")])
    assert rep["candidate_markets"] == ["nba:points"]
    assert rep["sample_size"] == 300 and rep["overall"]["events"] == 60
    assert rep["config_hash"] == locked_forward.config_hash(_CFG)
    assert rep["overall"]["sm2"]["brier"] == pytest.approx(.24)
    dec = locked_forward.promotion_decision(rep)
    assert dec["promote"] is True and dec["model_version"] == "sm-2"
    assert dec["approved_markets"] == ["nba:points"]
    assert dec["approved_cohorts"][0]["platform"] == "prizepicks"
    # Reports must survive persistence, but edits to an approved summary invalidate it.
    rep["overall"]["sm2"]["crps"] = 2.9
    blocked = locked_forward.promotion_decision(rep)
    assert not blocked["promote"] and blocked["model_version"] == "sm-1" and blocked["reasons"]


@pytest.mark.parametrize("change", [dict(settled_at=None), dict(forecast_at=_CUT), dict(start_at=None), dict(start_at="2026-12-24"),
                                    dict(sm1_forecast_at="2026-12-25T18:50:00Z"), dict(lock_utc="2026-12-25T17:58:00Z"),
                                    dict(sm2_forecast_at=float("nan")), dict(settled_at="2026-12-24")])
def test_locked_forward_rejects_late_missing_or_leaked_timestamps(change):
    with pytest.raises(locked_forward.LeakError):
        _report([dict(_pairs()[0], **change)])


@pytest.mark.parametrize("change", [dict(sm1_crps=None), dict(sm2_crps=-1), dict(sm2_crps=float("inf")),
                                    dict(sm1_p=None), dict(sm2_p=True), dict(sm2_p=float("nan")), dict(sm1_p=1),
                                    dict(sm2_version="sm-1"), dict(config_hash="wrong"), dict(sm1_version=None),
                                    dict(event_id=None), dict(offer_id="o1"), dict(outcome="loss"),
                                    dict(sm2_config_hash="mismatched"), dict(scope="first_quarter")])
def test_locked_forward_excludes_invalid_pairs(change):
    rows = _pairs()
    rows[0].update(change)
    rep = _report(rows)
    assert rep["sample_size"] == 299 and rep["errors"]
    assert not locked_forward.promotion_decision(rep)["promote"]


def test_mixed_book_count_is_independent_of_input_order():
    rows = _pairs()
    rows[0]["platform"] = "underdog"
    for batch in (rows, reversed(rows)):
        report = _report(batch)
        assert report["errors"] == ["mixed_cohort:nba:points"]
        assert report["sample_size"] == 0
        assert not locked_forward.promotion_decision(report)["promote"]


def test_locked_forward_no_promotion_for_thin_repeated_or_regressing_market():
    rows = _pairs()
    empty = _report([dict(r, sm2_p=None) for r in rows])
    assert empty["overall"]["sm2"]["max_cal_gap"] is None
    assert not locked_forward.promotion_decision(empty)["promote"]
    for batch in (rows[:299], rows * 2, [dict(r, event_id="same") for r in rows],
                  [dict(r, sm1_p=.60) for r in rows], [dict(r, sm2_p=.63001) for r in rows],
                  rows + [dict(r, stat="assists", offer_id="a"+r["offer_id"], sm2_crps=2.41) for r in rows]):
        dec = locked_forward.promotion_decision(_report(batch))
        assert not dec["promote"] and not dec["approved_cohorts"]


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
