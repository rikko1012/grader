"""PG-01 owner snapshot. Only effective switches and hashes, no general environment access."""

import json
import os
from pathlib import Path
import re
import time

from gradecore import dota_policy, runtime_state as state

BASE = Path(__file__).resolve().parent


def _auto_tune_dir():
    v = (os.environ.get("AUTO_TUNE_DIR") or "").strip()
    if v:
        return Path(v)
    v = (os.environ.get("SPORTS_DATA_DIR") or "").strip()
    return Path(v) / "auto_tune" if v else Path(os.environ.get("CS2_DATA_DIR") or BASE) / "auto_tune"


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


def lol_status(center, now):
    """Consume only the LoL worker's bounded, typed status. No web import of the model."""
    import esports_stale

    try:
        path = Path(center) / "status.json"
        if path.is_symlink() or not path.is_file():
            return {}, {"state": "missing"}
        with path.open("rb") as f:
            raw = f.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            return {}, {"state": "too_large"}
        doc = json.loads(raw)
        age = state.elapsed(esports_stale.ts(doc.get("at")), now)
        if age is None or age > 300:
            return {}, {"state": "stale"}
        snap = doc["grading"]
        if not all(type(snap[name]) is bool for name in ("cal", "autofit", "lpf1")):
            raise ValueError
        if not re.fullmatch(r"lpf-[0-9.]{1,14}", snap["model"]) or not re.fullmatch(r"lc-[0-9.]{1,14}", snap["version"]):
            raise ValueError
        if not isinstance(snap["markets"], list):
            raise ValueError
        result = {key: snap[key] for key in ("version", "model", "cal", "autofit", "lpf1")}
        result["markets"] = sorted(set(snap["markets"]) & {"kills", "assists", "deaths"})
        if snap.get("source") is None and snap.get("hash") is None:
            return result, {"state": "inactive_or_missing"}
        if snap["source"] not in ("file", "default") or not re.fullmatch("[0-9a-f]{16}", snap["hash"]):
            raise ValueError
        active = [k for k in snap["active"] if re.fullmatch("[a-z0-9_]{1,30}(:[a-z0-9_]{1,30})?", k)]
        return result, dict(state="ok", source=snap["source"], active=sorted(active), sha=snap["hash"])
    except Exception:
        return {}, {"state": "unreadable"}


def inspect(release, lol_center):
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

    league, calibration = lol_status(lol_center, time.time())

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
        "lol.cal": league.get("cal"),
        "lol.autofit": league.get("autofit"),
        "lol.lpf1": league.get("lpf1"),
        "lol.lpf1_markets": league.get("markets"),
        "dota.worker": dota_forecast_worker.enabled(),
        "dota.c2": dota_forecast_worker._c2_enabled(),
        "dota.fantasy": os.environ.get("SCOUT_DOTA_FANTASY_FORECAST") == "1",
        "dota.estimate": dota_estimates.show_enabled(),
        "dota.override_configured": bool(os.environ.get(dota_policy.OWNER_ENV, "").strip()),
        "dota.promotion_configured": bool(os.environ.get(dota_policy.PROMOTE_ENV, "").strip()),
        "settled_feedback": os.getenv("SCOUT_SETTLED_FEEDBACK", "1") != "0",
        "expansion.price_point": os.getenv("SCOUT_PRICE_REFRESH_PROJECTION", "1") != "0",
        "research.opponents": (os.getenv("SCOUT_SETTLED_FEEDBACK", "1") != "0"
                               and os.getenv("SCOUT_H2H_TRIALS", "1") != "0"),
    }
    flags.update({"member." + s: s in workspace_newsports.enabled() for s in workspace_newsports.NEW_SPORTS})
    models = {
        "cs2": picklog.MODEL_VERSION,
        "lol": league.get("model"),
        "lol_calibration": league.get("version"),
        "stake_display": units_all.VERSION,
    }
    files = {
        "cs2.cm2": state.fingerprint(BASE / "cm2_model.json"),
        "lol.lpf1": state.fingerprint(BASE / "lol" / "lpf1_model.json.gz"),
        "lol.cal": calibration,
        "entry.rules": state.fingerprint(BASE / "gradecore" / "pickem_payouts.json"),
        "esports.chance": state.fingerprint(BASE / "gradecore" / "chance_cal_ec1.json"),
        "esports.chance_tier": state.fingerprint(BASE / "gradecore" / "cal_tier_1220.json"),
        # auto-tune-1221: the live daily versions (= gradecore.autotune.default_dir(), not imported: PG-01 boundary)
        "esports.auto_tune": state.fingerprint(_auto_tune_dir() / "current.json"),
        "expansion.auto_tune": state.fingerprint(_auto_tune_dir() / "remote.json"),
    }
    try:
        evidence = dota_evidence(dota_forecast_worker.admin_status(), release(), time.time())
    except Exception:
        evidence = {"state": "unreadable", "eligibility": "unknown"}
    models["dota"] = evidence.get("model_version")
    return state.report("web", flags, models, files, {"dota": evidence})
