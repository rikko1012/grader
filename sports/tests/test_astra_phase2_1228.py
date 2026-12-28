"""Phase 2 acceptance tests:
T2.3 (ESPN depth/role/splits features with explicit null starter),
T3.1 (soccer.fit integration with leak check and separate participation gate),
T3.2 (tennis.simulate integration rejecting theScore percentages, separate retirement & first-server mixture).
"""
import pytest

from sports.model import espn_features, soccer_bridge, tennis_bridge
from sports.projection_candidates import soccer as soccer_cand


# -------------------------------------------------------------------------------- T2.3 ESPN Features

def test_t2_3_espn_features_coverage_and_no_silent_starter_default():
    times = dict(forecast_at="2026-12-20T11:00:00Z", start_at="2026-12-20T15:00:00Z")
    stamp = dict(observed_at="2026-12-20T10:00:00Z", team="KC")
    depth_idx = {f"p{i}": {**stamp, "position": "WR", "depth": (i % 3) + 1} for i in range(20)}
    injuries = [{**stamp, "player_id": "p99", "status": "Out"}]
    rows = [
        espn_features.extract_nfl_features(f"p{i}", "KC", depth_index=depth_idx, injuries=injuries, **times)
        for i in range(20)
    ]
    assert espn_features.coverage_rate(rows) >= 0.95
    assert all(r["depth_role"].startswith("WR") for r in rows)
    assert all(r["snap_share_source"] == "espn_depth" for r in rows)
    assert all(r["teammate_absence_confirmed"] == 1 for r in rows)
    # Null starter fields must NEVER silently default to True/"starter"
    assert all(r["starter_today"] is None for r in rows)

    # Unverified source also leaves starter_today as None
    unverified = espn_features.extract_nfl_features(
        "p0", "KC", depth_index=depth_idx, **times, pregame_starter={**stamp, "player_id":"p0", "source": "beat_writer_guess", "is_starter": True}
    )
    assert unverified["starter_today"] is None

    # Verified pregame source populates starter_today
    verified = espn_features.extract_nfl_features(
        "p0", "KC", depth_index=depth_idx, **times, pregame_starter={**stamp, "player_id":"p0", "source": "official_lineup", "is_starter": True}
    )
    assert verified["starter_today"] is True


# -------------------------------------------------------------------------------- T3.1 Soccer Candidate Bridge

def _fit_soccer_artifact():
    rows = []
    for i in range(20):
        rows.append({
            "sport": "soccer", "market": "shots", "period": "regulation",
            "event_id": f"e{i}", "player_id": f"p{i % 5}",
            "features_known_at": "2026-12-01T10:00:00Z",
            "forecast_at": "2026-12-01T11:00:00Z",
            "start_at": "2026-12-01T15:00:00Z",
            "result_known_at": "2026-12-01T18:00:00Z",
            "features": {"prior_minutes": 75 + (i % 15), "opp_allowance": 10.0 + (i % 5)},
            "minutes": 70 + (i % 20),
            "actual": 1 + (i % 4),
        })
    return soccer_cand.fit(
        rows, market="shots", period="regulation",
        columns=["prior_minutes", "opp_allowance"],
        fitted_at="2026-12-10T00:00:00Z", max_minutes=90,
    )


def test_t3_1_soccer_fit_bridge_leak_check_and_participation_gate():
    art = _fit_soccer_artifact()
    feats = {"prior_minutes": 82.0, "opp_allowance": 12.0}

    # Leak check: post-event actual_minutes forbidden
    with pytest.raises(soccer_bridge.LeakError):
        soccer_bridge.project_offer(
            art, {**feats, "actual_minutes": 90}, 1.5,
            known_at="2026-12-20T10:00:00Z", forecast_at="2026-12-20T11:00:00Z", start_at="2026-12-20T15:00:00Z",
        )

    # Leak check: post-kickoff timestamp forbidden
    with pytest.raises(soccer_bridge.LeakError):
        soccer_bridge.project_offer(
            art, feats, 1.5,
            known_at="2026-12-20T16:00:00Z", forecast_at="2026-12-20T11:00:00Z", start_at="2026-12-20T15:00:00Z",
        )

    # Valid starter: passes participation gate and carries model_version=soccer.fit
    ok = soccer_bridge.project_offer(
        art, feats, 1.5,
        known_at="2026-12-20T10:00:00Z", forecast_at="2026-12-20T11:00:00Z", start_at="2026-12-20T15:00:00Z",
        confirmed_starter=True, draws=500,
    )
    assert ok["model_version"] == "soccer.fit"
    assert ok["participation_p"] > 0.9 and ok["participation_eligible"] is True
    assert ok["stake_allowed"] is ok["autobuild_eligible"] is False
    assert ok["p_over"] + ok["p_under"] + ok["p_push"] == pytest.approx(1.0, abs=1e-4)

    # Low participation bench player: excluded from Auto-build, still carries projection separately
    bench = soccer_bridge.project_offer(
        art, feats, 1.5,
        known_at="2026-12-20T10:00:00Z", forecast_at="2026-12-20T11:00:00Z", start_at="2026-12-20T15:00:00Z",
        confirmed_starter=False, prior_start_rate=0.2, draws=500,
    )
    assert bench["participation_p"] < 0.70 and bench["autobuild_eligible"] is False
    assert not bench["participation_eligible"] and bench["projection"] > 0


# -------------------------------------------------------------------------------- T3.2 Tennis Simulate Bridge

def test_t3_2_tennis_simulate_rejects_thescore_percentages_and_models_mixture():
    # theScore research percentage dict must be rejected -> unprojected
    thescore_pct = {"source": "thescore_percent", "unit": "percent", "first_serve_in_pct": 64.0, "first_serve_won_pct": 72.0}
    valid_counts = {"source": "atp_charting", "service_points": 400, "service_points_won": 268, "aces": 36, "double_faults": 14}
    unproj = tennis_bridge.project_offer(thescore_pct, valid_counts, "aces", 6.5, draws=500)
    assert unproj["projected"] is False and unproj["reason"] == "unverified_serve_counts"

    # Verified integer counts -> produces tennis.simulate projection with retirement & first-server uncertainty
    opp_counts = {"source": "atp_charting", "service_points": 380, "service_points_won": 240, "aces": 22, "double_faults": 16}
    proj = tennis_bridge.project_offer(valid_counts, opp_counts, "aces", 6.5, first_server=None, retirement_rate=.03, draws=500)
    assert proj["projected"] is True
    assert proj["model_version"] == "tennis.simulate"
    assert proj["first_server_uncertain"] is True
    assert 0.9 < proj["p_complete"] < 1.0
    assert proj["p_over"] + proj["p_under"] + proj["p_push"] == pytest.approx(1.0, abs=1e-4)
