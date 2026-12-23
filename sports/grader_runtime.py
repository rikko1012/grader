"""Owner-only PG-01 sports process snapshot. No fits, database reads or writes."""

from __future__ import annotations

import os
from pathlib import Path

from gradecore import new_sports_policy, runtime_state as state

from . import board_view, capabilities, expansion_elig, expansion_forecasts, slate_read
from .model import cal, chance_cal, daily, nflpa, sm3_residual
from .new_sports import forecast, member


def inspect():
    def switch(name):
        return os.environ.get(name, "0").strip().lower() in ("1", "true", "on", "yes")

    flags = {
        "sports.slate_read": slate_read.enabled(),
        "sports.cal_mi": cal.enabled(),
        "sports.cal_chance": chance_cal.enabled(),
        "sports.sm3": sm3_residual.enabled(),
        "sports.autofit": daily.autofit_on(),
        "sports.gradecheck": daily.gradecheck_on(),
        "sports.role_guard": board_view.role_guard_on(),
        "sports.unsupported": board_view.unsupported_hold_on(),
        "sports.books": board_view.books_hold_on(),
        "sports.price_age": board_view.price_age_hold_on(),
        "sports.withhold": board_view.chance_withhold_on(),
        "sports.all_held": board_view.cw_all_held_on(),
        "nba.stats8": capabilities.nba_stats8_on(),
        "nba.stats8_shadow": capabilities.nba_stats8_shadow_on(),
        "tennis.serves": os.getenv("SCOUT_TENNIS_SERVES_1213", "1") == "1",
        "tennis.name_pairs": os.getenv("SCOUT_TENNIS_NAMES_1213", "1") == "1",
        "soccer.lineups": os.getenv("SCOUT_SOCCER_LINEUPS_1213", "1") == "1",
        "soccer.name_pairs": os.getenv("SOCCER_VERIFIED_LINKS_1213", "1") == "1",
        "nfl.pmf_cap": switch("SPORTS_NFL_PMF_CAP"),
        "nfl.pa1": nflpa.on("nfl"),
        "nfl.rush1": switch("SPORTS_NFL_RUSH1"),
        "nfl.f12": switch("SPORTS_NFL_F12_SHADOW"),
        "expansion.no_games": expansion_elig.zero_on(),
        "expansion.coverage": expansion_elig.coverage_on(),
        "expansion.thin_failed": expansion_elig.failed_on(),
        "expansion.unpassed": expansion_elig.unpassed_on(),
        "expansion.ratio": expansion_elig.ratio_on(),
        "expansion.doubles": expansion_elig.doubles_zero_on(),
        "new.snapshot": member.snapshot_on(),
        "new.eval_configured": bool(os.environ.get(new_sports_policy.ARTIFACT_ENV, "").strip()),
        "settled_feedback": os.getenv("SCOUT_SETTLED_FEEDBACK", "1") != "0",
        "expansion.price_point": os.getenv("SCOUT_PRICE_REFRESH_PROJECTION", "1") != "0",
        "research.opponents": (os.getenv("SCOUT_SETTLED_FEEDBACK", "1") != "0"
                               and os.getenv("SCOUT_H2H_TRIALS", "1") != "0"),
    }
    flags.update({"member." + s: member.member_on(s) for s in new_sports_policy.SPORTS})
    # grades-nhl-1220 >>> NHL letter gate switch (gradecore/nhl_grades.enabled; read here from the env because PG-01 lets
    # this status reader import only new_sports_policy + runtime_state from gradecore)
    flags["new.nhl_grades"] = os.environ.get("SPORTS_NHL_GRADES", "1").strip().lower() not in ("0", "false", "no", "off")
    # <<< grades-nhl-1220
    versions = {
        "nba": "sm-1",
        "nfl": "sm-1",
        "sports_policy": board_view.GRADE_POLICY,
        "expansion": expansion_forecasts.VERSION,
        "new": forecast.VERSION,
    }
    root = Path(__file__).resolve().parent
    files = {
        s + ".sm1": state.fingerprint(root / "model" / "artifacts" / ("sm1_" + s + ".json"))
        for s in ("nfl", "nba")
    }
    files.update(
        {
            "nba.stats8": state.fingerprint(root / "model" / "artifacts" / "nba8_nba.json"),
            "new.forecast": {"state": "ok", "sha256": forecast.ARTIFACT_SHA256},
            "sports.cal_mi": state.calibration(cal.load),
            "sports.chance": state.calibration(chance_cal.load),
            "entry.rules": state.fingerprint(root.parent / "gradecore" / "pickem_payouts.json"),
        }
    )
    return state.report("sports", flags, versions, files)
