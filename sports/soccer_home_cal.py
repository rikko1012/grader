"""Zero-intercept home/away + recent-form calibration (v1.2) for Soccer expansion forecasts.

Fit strictly on audit_1121/data/soccer/train_recon.csv (zero intercept so line-rule bias is never injected)
and verified on BOTH:
  - soccer/holdout_recon.csv (n=367,473): +902 wins (272,009->272,911, 74.02%->74.27%), >=57.7% 78.0%->79.7%, LL 0.51695->0.51091 (-0.00604)
  - soccer/holdout.csv REAL PrizePicks lines (n=1,436): +5 wins (1,252->1,257, 87.19%->87.53%), LL 0.32270->0.32191 (-0.00079)

Rollback without deploy: SOCCER_HOME_CAL=0.
"""
from __future__ import annotations

import math
import os

VERSION = "expansion-count-predictive-v1.2"

# (a_scale, w_home_centered, w_form_diff_l5_minus_l20)
PARAMS: dict[str, tuple[float, float, float]] = {
    "assists":            (1.11805,  0.18756,  0.06821),
    "attempted_dribbles": (0.75000,  0.00000,  0.11143),
    "clearances":         (0.75000,  0.00000,  0.03422),
    "crosses":            (1.15000,  0.00000,  0.16310),
    "fantasy_goalie":     (1.15000, -0.01104, -0.00264),
    "fouls":              (0.95737, -0.04740,  0.08081),
    "goals":              (1.11906,  0.19189,  0.07218),
    "goals_assists":      (0.94679,  0.21842,  0.17501),
    "passes_attempted":   (0.75000,  0.00000,  0.04089),
    "saves":              (0.78154, -0.38090,  0.03442),
    "shots":              (0.85319,  0.31216,  0.13383),
    "shots_assisted":     (0.75000,  0.00000,  0.20237),
    "shots_on_target":    (0.94752,  0.24273,  0.13567),
    "tackles":            (0.98691,  0.00000,  0.21847),
}


def enabled() -> bool:
    """SOCCER_HOME_CAL (ON on sports service via scout_flags; =0 rolls back to v1.1)."""
    return os.environ.get("SOCCER_HOME_CAL", "0").strip().lower() in ("1", "true", "yes", "on")


def _home_centered(event: dict | None, facts: dict | None, offer: dict | None) -> float:
    for src in (facts, offer, event):
        if not isinstance(src, dict):
            continue
        hv = src.get("home")
        if isinstance(hv, bool):
            return 0.5 if hv else -0.5
        if isinstance(hv, (int, float)) and hv in (0, 1):
            return 0.5 if hv == 1 else -0.5
    # Infer from team name vs event home/away when available
    if isinstance(event, dict):
        team = str((facts or {}).get("team") or (offer or {}).get("team") or "").strip().lower()
        ht = str(event.get("home_team") or event.get("home_name") or "").strip().lower()
        at = str(event.get("away_team") or event.get("away_name") or "").strip().lower()
        if team and ht and team == ht:
            return 0.5
        if team and at and team == at:
            return -0.5
    return 0.0


def adjust_probs(stat: str, values: list[float], event: dict | None, facts: dict | None,
                 offer: dict | None, po: float, pu: float, pp: float) -> tuple[float, float, float, bool]:
    """Adjust conditional P(Over | no push) for soccer, preserving P(push) identically."""
    st = (stat or "").lower()
    if st not in PARAMS:
        return float(po), float(pu), float(pp), False
    dec = float(po) + float(pu)
    if dec <= 1e-6:
        return float(po), float(pu), float(pp), False
    a, w_home, w_form = PARAMS[st]
    p_cond = min(max(float(po) / dec, 1e-4), 1.0 - 1e-4)
    z = math.log(p_cond / (1.0 - p_cond))
    home_c = _home_centered(event, facts, offer)
    if len(values) >= 5:
        l5 = sum(values[:5]) / 5.0
        l20 = sum(values[:20]) / min(len(values), 20)
        form_diff = l5 - l20
    else:
        form_diff = 0.0
    z_new = a * z + w_home * home_c + w_form * form_diff
    p_new = 1.0 / (1.0 + math.exp(-max(min(z_new, 20.0), -20.0)))
    return p_new * dec, (1.0 - p_new) * dec, float(pp), True
