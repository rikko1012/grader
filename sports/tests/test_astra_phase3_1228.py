"""Acceptance tests for Astra Projection Upgrades Phase 3:
  - T4.1 & T7.2: Per-stat, per-game-day skew-aware dispersion (dispersion.py)
  - T4.2: Market-bias measurement by source (market_bias.py)
  - T6.1-T6.6: Autonomous pipeline runtime (pipeline_runtime.py)
  - All-props unlock registry respecting GEMINI.md (prop_unlock.py)
"""
from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from sports.model import dispersion, locked_forward, market_bias, pipeline_runtime, prop_unlock


# ---------------------------------------------------------------------------
# T4.1 & T7.2: Per-stat, per-game-day skew-aware dispersion
# ---------------------------------------------------------------------------

def test_t4_1_gameday_variance_tighter_and_line_sensitive():
    # Higher line -> larger variance; count stat uses Negative Binomial
    v_low = dispersion.gameday_variance("nba", "points", line=12.5)
    v_high = dispersion.gameday_variance("nba", "points", line=30.5)
    assert v_high > v_low

    # Moving a line by +0.5 shifts P(Over) downward meaningfully
    p1 = dispersion.prob_over_under(mean=6.5, line=5.5, sport="nba", stat="assists")
    p2 = dispersion.prob_over_under(mean=6.5, line=6.5, sport="nba", stat="assists")
    assert p1["distribution"] == "negative_binomial"
    assert p1["p_over"] > p2["p_over"]
    assert abs((p1["p_over"] + p1["p_under"] + p1["p_push"]) - 1.0) < 1e-5


def test_t7_2_count_dispersion_is_right_skewed_asymmetric():
    # For a right-skewed Negative Binomial count distribution (assists),
    # moving +1 above mean vs -1 below mean does NOT produce mirror-image tails.
    mu = 4.0
    above = dispersion.prob_over_under(mean=mu, line=mu + 0.5, sport="nba", stat="assists")
    below = dispersion.prob_over_under(mean=mu, line=mu - 0.5, sport="nba", stat="assists")
    # Median < mean for right-skewed NB, so P(Under 3.5) + P(Over 4.5) is asymmetric
    assert above["p_over"] != below["p_under"]
    # Integer line yields explicit non-zero push probability
    at_int = dispersion.prob_over_under(mean=mu, line=4.0, sport="nba", stat="assists")
    assert at_int["p_push"] > 0.05
    assert abs((at_int["p_over"] + at_int["p_under"] + at_int["p_push"]) - 1.0) < 1e-5


def test_t4_1_crps_does_not_regress_vs_wide_season_sd():
    # Held-out actuals generated around game-day mean with game-day sd (~5.5)
    actuals = [18.0, 22.0, 19.5, 25.0, 15.0, 21.0, 24.0, 17.5, 20.0, 23.0]
    mu = 20.5
    gd_sd = math.sqrt(dispersion.gameday_variance("nba", "points", line=20.5, mean=mu))
    wide_season_sd = 12.0  # inflated whole-season dispersion
    crps_gd = sum(dispersion.crps_gaussian(mu, gd_sd, y) for y in actuals) / len(actuals)
    crps_wide = sum(dispersion.crps_gaussian(mu, wide_season_sd, y) for y in actuals) / len(actuals)
    assert crps_gd < crps_wide


# ---------------------------------------------------------------------------
# T4.2: Market-bias measurement by source
# ---------------------------------------------------------------------------

def test_t4_2_source_bias_detects_over_lean_and_flags_unmeasured():
    rows = []
    # Kalshi: 30 settled rows where midpoint Over = 0.60 but actual Over = 0.50 (+0.10 over_lean)
    for i in range(30):
        rows.append({
            "source": "kalshi",
            "side": "over" if i % 2 == 0 else "under",
            "midpoint": 0.60 if i % 2 == 0 else 0.40,
            "outcome": "over" if i < 15 else "under",
        })
    # Polymarket: only 5 settled rows (< min_n=20) -> flagged unmeasured_bias
    for i in range(5):
        rows.append({"source": "polymarket", "side": "over", "midpoint": 0.55, "outcome": "over"})

    table = market_bias.compute_source_bias(rows, known_sources=["kalshi", "polymarket", "pinnacle"], min_n=20)
    assert table["kalshi"]["measured"] is True
    assert table["kalshi"]["flag"] == "over_lean"
    assert abs(table["kalshi"]["over_bias"] - 0.10) < 1e-4

    assert table["polymarket"]["measured"] is False
    assert table["polymarket"]["flag"] == "unmeasured_bias"
    assert table["pinnacle"]["measured"] is False
    assert table["pinnacle"]["flag"] == "unmeasured_bias"


# ---------------------------------------------------------------------------
# T6.1-T6.6: Autonomous pipeline runtime
# ---------------------------------------------------------------------------

def _mem_con() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    pipeline_runtime.init_db(con)
    return con


def test_t6_1_idempotent_rerun_and_advisory_lock_and_fail_stale():
    con = _mem_con()
    now = datetime(2026, 12, 28, 3, 0, 0, tzinfo=timezone.utc)

    # Idempotent upsert: writing same rows twice yields identical count & content
    batch = [
        {"source": "prizepicks", "offer_id": "o1", "snapshot_ts": "2026-12-28T03:00:00Z", "line": 22.5},
        {"source": "prizepicks", "offer_id": "o2", "snapshot_ts": "2026-12-28T03:00:00Z", "line": 6.5},
    ]
    pipeline_runtime.upsert_snapshots(con, batch, now=now)
    pipeline_runtime.upsert_snapshots(con, batch, now=now)
    cnt = con.execute("SELECT COUNT(*) FROM stage_snapshots").fetchone()[0]
    assert cnt == 2

    # Two workers trying to acquire same lock -> second fails cleanly
    assert pipeline_runtime.acquire_lock(con, "ingest_lines", "worker-1", now=now) is True
    assert pipeline_runtime.acquire_lock(con, "ingest_lines", "worker-2", now=now) is False
    pipeline_runtime.release_lock(con, "ingest_lines", "worker-1")

    # Failed stage marks previous snapshot stale without deleting it
    def _boom():
        raise RuntimeError("upstream timeout")

    res = pipeline_runtime.run_stage(con, "ingest_lines", "worker-1", _boom, source_on_fail="prizepicks", now=now)
    assert res["status"] == "failed"
    rows = con.execute("SELECT offer_id, stale FROM stage_snapshots WHERE source='prizepicks'").fetchall()
    assert len(rows) == 2
    assert all(r[1] == 1 for r in rows)


def test_t6_2_freshness_slo_excludes_stale_from_downstream():
    con = _mem_con()
    now = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)
    offers = [
        {"source": "prizepicks", "offer_id": "fresh1", "updated_at": "2026-12-28T11:55:00Z"},  # 5m < 10m SLO
        {"source": "prizepicks", "offer_id": "stale1", "updated_at": "2026-12-28T11:00:00Z"},  # 60m > 10m SLO
        {"source": "kalshi", "offer_id": "k_ok", "updated_at": "2026-12-28T09:00:00Z"},        # 3h < 6h SLO
    ]
    fresh, stale = pipeline_runtime.filter_fresh_for_downstream(offers, now=now, con=con)
    assert [o["offer_id"] for o in fresh] == ["fresh1", "k_ok"]
    assert [o["offer_id"] for o in stale] == ["stale1"]
    assert stale[0]["autobuild_eligible"] is False
    assert stale[0]["gradable"] is False
    alerts = con.execute("SELECT kind, source FROM pipeline_alerts WHERE kind='slo_breach'").fetchall()
    assert ("slo_breach", "prizepicks") in alerts


def test_t6_3_gated_calibration_refresh_rejects_regression():
    con = _mem_con()
    rej = pipeline_runtime.gated_calibration_refresh(
        current_version="cal-v1",
        current_heldout_gap=0.018,
        candidate_version="cal-v2-bad",
        candidate_heldout_gap=0.045,
        tolerance=0.005,
        con=con,
    )
    assert rej["accepted"] is False
    assert rej["active_version"] == "cal-v1"

    acc = pipeline_runtime.gated_calibration_refresh(
        current_version="cal-v1",
        current_heldout_gap=0.018,
        candidate_version="cal-v2-good",
        candidate_heldout_gap=0.014,
        tolerance=0.005,
        con=con,
    )
    assert acc["accepted"] is True
    assert acc["active_version"] == "cal-v2-good"


def test_t6_4_feature_drift_and_missing_rate_gate():
    con = _mem_con()
    health = pipeline_runtime.check_feature_health(
        recent_values={
            "opp_pace": [108.0, 109.0, 110.0, 109.5],       # drifted > 2 SD from 99.0 +/- 2.0
            "snap_share": [None, None, None, 0.75],         # 75% missing -> dropped
            "game_total": [224.0, 226.0, 225.0, 223.0],     # healthy
        },
        train_stats={"opp_pace": (99.0, 2.0), "snap_share": (0.70, 0.15), "game_total": (225.0, 6.0)},
        con=con,
    )
    assert "snap_share" in health["dropped_features"]
    assert "opp_pace" in health["drifted_features"]
    assert health["drift_flagged"] is True
    assert health["auto_disabled"] is False


def test_t6_5_model_decision_logged_for_pass_and_fail():
    con = _mem_con()
    fail_report = {
        "sample_size": 100,
        "config_hash": "cfg-aaa",
        "cutoff_utc": "2026-12-20T00:00:00Z",
        "overall": {
            "sm2": {"crps": 2.50, "max_cal_gap": 0.02},
            "sm1": {"crps": 2.40, "max_cal_gap": 0.02},
        },
        "per_market": {"nba:points": {"sm2": {"crps": 2.50}, "sm1": {"crps": 2.40}}},
    }
    fail_dec = locked_forward.promotion_decision(fail_report)
    assert fail_dec["promote"] is False
    id1 = pipeline_runtime.record_model_decision(con, "sm-2", "cfg-aaa", fail_dec, {"sm2_crps": 2.50})

    cfg = {"version": "sm-2", "features": ["opp_pace"]}
    digest = locked_forward.config_hash(cfg)
    pairs = [dict(offer_id=str(i), event_id=f"g{i//5}", player_id=f"p{i}", sport="nba", stat="points",
                  platform="prizepicks", variant="standard", scope="full_game", side="over", line=20.5,
                  actual=22 if i % 5 < 3 else 19, outcome="win" if i % 5 < 3 else "loss",
                  forecast_at="2026-12-21T00:00:00Z", start_at="2026-12-21T01:00:00Z",
                  settled_at="2026-12-21T04:00:00Z",
                  sm2_version="sm-2", sm1_version="sm-1", config_hash=digest,
                  sm2_crps=2.20, sm1_crps=2.40, sm2_p=.60, sm1_p=.70) for i in range(300)]
    pass_report = locked_forward.run_locked_forward(pairs, cutoff_utc=fail_report["cutoff_utc"], config=cfg)
    pass_dec = locked_forward.promotion_decision(pass_report)
    assert pass_dec["promote"] is True
    id2 = pipeline_runtime.record_model_decision(con, "sm-2", digest, pass_dec, {"sm2_crps": 2.20})
    rows = con.execute("SELECT decision_id, promoted, config_hash FROM model_decisions ORDER BY decision_id").fetchall()
    assert rows == [(id1, 0, "cfg-aaa"), (id2, 1, digest)]


def test_t6_6_provider_circuit_breaker_403_cooldown_and_410_retire():
    con = _mem_con()
    t0 = datetime(2026, 12, 28, 3, 46, 16, tzinfo=timezone.utc)

    # 403 -> cooldown, cannot probe immediately, can probe after cooldown
    r403 = pipeline_runtime.record_provider_status(con, "dabble", 403, base_cooldown_sec=900, now=t0, provider_wide=True)
    assert r403["state"] == "cooldown"
    assert pipeline_runtime.can_probe_provider(con, "dabble", now=t0 + timedelta(seconds=60)) is False
    assert pipeline_runtime.can_probe_provider(con, "dabble", now=t0 + timedelta(seconds=901)) is True

    # 410 -> retired permanently from active jobs
    r410 = pipeline_runtime.record_provider_status(con, "epick", 410, now=t0, provider_wide=True)
    assert r410["state"] == "retired"
    assert pipeline_runtime.can_probe_provider(con, "epick", now=t0 + timedelta(days=30)) is False


# ---------------------------------------------------------------------------
# All-props unlock registry respecting GEMINI.md
# ---------------------------------------------------------------------------

def test_prop_unlock_default_off_preserves_capabilities(monkeypatch):
    monkeypatch.delenv("SPORTS_UNLOCK_ALL_PROPS", raising=False)
    pra = prop_unlock.classify_prop("nba", "pra")
    assert pra["status"] == "research_only"
    assert pra["display_gradable"] is False
    assert pra["autobuild_eligible"] is False

    pts = prop_unlock.classify_prop("nba", "points")
    assert pts["status"] == "supported"
    assert pts["display_gradable"] is True
    assert not pts["autobuild_eligible"] and not pts["stake_allowed"]


def test_prop_unlock_flag_on_unlocks_display_but_keeps_unvalidated_out_of_autobuild(monkeypatch):
    monkeypatch.setenv("SPORTS_UNLOCK_ALL_PROPS", "1")
    pra = prop_unlock.classify_prop("nba", "pra")
    assert pra["status"] == "unlocked_display"
    assert pra["display_gradable"] is True
    # GEMINI.md rule: research-only / unvalidated stays out of automated recommendations
    assert pra["autobuild_eligible"] is False
    assert pra["stake_allowed"] is False

    for sport, stat in (("nba", "pra"), ("nba", "points"), ("nfl", "unknown"),
                        ("soccer", "goals"), ("tennis", "aces"), ("nhl", "shots_on_goal")):
        entry = prop_unlock.classify_prop(sport, stat, validated_keys={(sport, stat)})
        assert entry == prop_unlock.classify_prop(sport, stat)
        assert not entry["stake_allowed"] and not entry["autobuild_eligible"]
        assert not prop_unlock.classify_prop(sport, stat, scope="first_half")["display_gradable"]
    assert prop_unlock.classify_prop("nba", "unmapped")["status"] == "unsupported"

    # Matrix covers NBA, NFL, Soccer, Tennis, NHL with zero dropped canonical props
    matrix = prop_unlock.unlock_matrix()
    leagues = {r["league"] for r in matrix}
    assert {"nba", "nfl", "soccer", "tennis", "nhl"} <= leagues
    assert all(r["display_gradable"] is True for r in matrix)
    assert not any(r["stake_allowed"] or r["autobuild_eligible"] for r in matrix)
