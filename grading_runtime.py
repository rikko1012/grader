"""PG-01 owner snapshot. Only effective switches and hashes, no general environment access."""

import os
from pathlib import Path
import re
import time

from gradecore import dota_policy, runtime_state as state

BASE = Path(__file__).resolve().parent


def dota_evidence(document, latest, now):
    import esports_stale

    status = (document or {}).get("status") or {}
    last = status.get("last_pass") or {}
    if not isinstance(last, dict):
        last = {}
    version = last.get("model_version")
    if not isinstance(version, str) or not re.fullmatch(r"dota-[a-z0-9.+_-]{1,72}", version):
        version = None
    age = state.elapsed(esports_stale.ts(last.get("ok_at")), now)
    stage = (
        "missing"
        if age is None
        else "stale"
        if age > esports_stale.DOTA_PASS_MAX_AGE_S
        else "failed"
        if last.get("failed")
        else "refused"
        if last.get("refused")
        else "current"
    )
    prior = (latest or {}).get("cohorts") or {}
    cohort = prior.get(version) or {}
    if not cohort:
        eligibility = "version_mismatch" if prior else "missing_evaluation"
    elif cohort.get("verdict") == dota_policy.ELIGIBLE:
        # The summary cannot authorize a release. Re-check the full current artifact.
        import dota_estimates

        try:
            artifact = dota_estimates.artifact_for(version, dota_estimates._ledger())
            eligibility = (
                "invalid_artifact"
                if dota_policy.artifact_problems(artifact, version)
                else "unpromoted"
                if dota_policy.promotion_problems(artifact)
                else "passed"
            )
        except Exception:
            eligibility = "invalid_artifact"
    else:
        eligibility = "not_passed"
    failed = [
        row["id"]
        for row in cohort.get("thresholds", [])
        if isinstance(row, dict) and isinstance(row.get("id"), int) and row.get("pass") is False
    ]
    return dict(
        state=stage,
        last_success_age_s=age,
        model_version=version,
        eligibility=eligibility,
        failed_checks=failed,
        override_matches=dota_policy.owner_override(version),
    )


def inspect(release):
    import cs2_holds
    import dota_estimates
    import dota_forecast_worker
    import esports_cal
    import grader
    import letter_containment
    import offer_sides
    import picklog
    import potd
    import units_all
    import workspace_newsports
    import workspace_sports
    from lol import cal, lpf1_client

    flags = {
        "display.units_all": units_all.enabled(),
        "display.containment": letter_containment.enabled(),
        "display.chance_calibration": esports_cal.on(),
        "display.potd": potd.enabled(),
        "display.side_facts": offer_sides.enabled(),
        "display.one_sided_stake": offer_sides.stake_rule_on(),
        "display.price_age": workspace_sports.price_age_hub_on(),
        "display.chance_withheld": workspace_sports.chance_withhold_on(),
        "display.all_held": workspace_sports.cw_all_held_on(),
        "expansion.thin_failed": units_all.elig_failed_thin_on(),
        "expansion.unpassed": units_all.elig_unpassed_thin_on(),
        "expansion.ratio": units_all.ratio_guard_on(),
        "expansion.doubles": units_all.elig_doubles_zero_on(),
        "display.expansion_zero_stake": units_all.elig_zero_stake_on(),
        "display.expansion_withhold": units_all.expansion_chance_withhold_on(),
        "cs2.cm2": os.environ.get("CM2_LIVE", "1") != "0",
        "cs2.cm2_hs": os.environ.get("CM2_HS_LIVE", "1") != "0",
        "cs2.awp": grader.awp_hs_1_enabled(),
        "cs2.bo3": grader.sr_bo3_1_enabled(),
        "cs2.no_legacy": cs2_holds.no_legacy(),
        "cs2.namesake": cs2_holds.namesake_refuse(),
        "cs2.kill_cap": grader.CONFIG["p_cap_kills"],
        "lol.cal": cal.enabled(),
        "lol.autofit": cal.autofit_enabled(),
        "lol.lpf1": lpf1_client.enabled(),
        "lol.lpf1_markets": sorted(set(lpf1_client.live_stats()) & {"kills", "assists", "deaths"}),
        "dota.worker": dota_forecast_worker.enabled(),
        "dota.c2": dota_forecast_worker._c2_enabled(),
        "dota.fantasy": os.environ.get("SCOUT_DOTA_FANTASY_FORECAST") == "1",
        "dota.estimate": dota_estimates.show_enabled(),
        "dota.override_configured": bool(os.environ.get(dota_policy.OWNER_ENV, "").strip()),
        "dota.promotion_configured": bool(os.environ.get(dota_policy.PROMOTE_ENV, "").strip()),
        "settled_feedback": os.getenv("SCOUT_SETTLED_FEEDBACK", "1") != "0",
    }
    flags.update({"member." + s: s in workspace_newsports.enabled() for s in workspace_newsports.NEW_SPORTS})
    models = {
        "cs2": picklog.MODEL_VERSION,
        "lol": lpf1_client.VERSION,
        "lol_calibration": cal.VERSION,
        "stake_display": units_all.VERSION,
    }
    files = {
        "cs2.cm2": state.fingerprint(BASE / "cm2_model.json"),
        "lol.lpf1": state.fingerprint(lpf1_client.ARTIFACT),
        "lol.cal": state.calibration(cal.load),
        "entry.rules": state.fingerprint(BASE / "gradecore" / "pickem_payouts.json"),
        "esports.chance": state.fingerprint(BASE / "gradecore" / "chance_cal_ec1.json"),
    }
    try:
        evidence = dota_evidence(dota_forecast_worker.admin_status(), release(), time.time())
    except Exception:
        evidence = {"state": "unreadable", "eligibility": "unknown"}
    models["dota"] = evidence.get("model_version")
    return state.report("web", flags, models, files, {"dota": evidence})
