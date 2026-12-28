"""Phase 4: Universal Bottom-Up Player Prop Projector (sports/model/universal_projector.py).

Ensures EVERY canonical player prop across NBA (all 12 stats incl. combos &
peripherals), NFL (all 11 stats), Soccer, Tennis, and NHL receives:
  - A real bottom-up projection (never blank or skipped as 'research_only' on display)
  - Joint covariance distribution for combo stats (via correlation.py)
  - Skew-aware game-day dispersion for single stats (via dispersion.py)
  - Structural book-beating edge scoring & coin-flip filtering (via edge_signals.py)
  - Containment-capped probability (via chance_cap.py)
  - GEMINI.md safety enforcement: display_gradable=True when SPORTS_UNLOCK_ALL_PROPS=1,
    while autobuild_eligible & stake_allowed remain False for unvalidated stats until
    they pass locked_forward.promotion_decision.

Flag-gated behind SPORTS_UNIVERSAL_PROJECTOR=1 (default OFF).
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional, Set, Tuple

from . import chance_cap, correlation, dispersion, edge_signals, prop_unlock

PROJECTOR_VERSION = "uproj-1"
_ON = ("1", "true", "yes", "on")


def enabled() -> bool:
    return os.environ.get("SPORTS_UNIVERSAL_PROJECTOR", "").strip().lower() in _ON


def project_prop(
    sport: str,
    stat: str,
    line: float,
    base_mean: Optional[float] = None,
    component_means: Optional[Dict[str, float]] = None,
    context: Optional[Dict[str, Any]] = None,
    validated_keys: Optional[Set[Tuple[str, str]]] = None,
) -> Dict[str, Any]:
    """Produce a complete bottom-up projection, probability, edge profile, and capability
    gate for ANY canonical player prop across all supported & extended leagues."""
    sp = (sport or "").strip().lower()
    st = (stat or "").strip().lower()
    ln = float(line)
    ctx = dict(context or {})

    # 1. Check capability & GEMINI.md safety rules
    cap = prop_unlock.classify_prop(sp, st, validated_keys=validated_keys)

    # 2. Combo prop path (covariance-adjusted joint model) vs single-stat path
    is_combo = (sp, st) in correlation.COMBO_COMPONENTS
    if is_combo:
        parts = correlation.COMBO_COMPONENTS[(sp, st)]
        if component_means and all(k in component_means for k in parts):
            comp_m = {k: float(component_means[k]) for k in parts}
        else:
            # Split base_mean (or line fallback) proportionally if component breakdown omitted
            ref = float(base_mean) if base_mean is not None else max(0.5, ln)
            comp_m = {k: ref / len(parts) for k in parts}
        raw_mean = sum(comp_m.values())
        # Apply edge/script/injury shift proportionally to components
        pre_edge = edge_signals.evaluate_edge(
            sport=sp, stat=st, line=ln, base_mean=raw_mean,
            calibrated_p_best=0.55, best_side="over", context=ctx,
        )
        scale = (pre_edge["adjusted_mean"] / raw_mean) if raw_mean > 0 else 1.0
        scaled_comp = {k: v * scale for k, v in comp_m.items()}
        joint = correlation.combo_joint_projection(sp, st, scaled_comp, line=ln)
        adj_mean = joint["projection_mean"]
        p_over_raw, p_under_raw, p_push = joint["p_over"], joint["p_under"], joint["p_push"]
        dist_name = "joint_covariance"
    else:
        raw_mean = float(base_mean) if base_mean is not None else max(0.25, ln)
        pre_edge = edge_signals.evaluate_edge(
            sport=sp, stat=st, line=ln, base_mean=raw_mean,
            calibrated_p_best=0.55, best_side="over", context=ctx,
        )
        adj_mean = pre_edge["adjusted_mean"]
        dist = dispersion.prob_over_under(mean=adj_mean, line=ln, sport=sp, stat=st)
        p_over_raw, p_under_raw, p_push = dist["p_over"], dist["p_under"], dist["p_push"]
        dist_name = dist["distribution"]

    # 3. Apply containment cap (T1.1) preserving p_push
    best_side = "over" if p_over_raw >= p_under_raw else "under"
    raw_best = p_over_raw if best_side == "over" else p_under_raw
    cal_res = chance_cap.calibrate(raw_best, sp, st, side=best_side, cap_min=0.15, cap_max=0.85)
    cal_best = float(cal_res["calibrated_chance"])
    # Reconcile unconditional probs with p_push preserved
    non_push = max(0.0, 1.0 - p_push)
    p_best_uncond = min(non_push, cal_best)
    p_other_uncond = max(0.0, non_push - p_best_uncond)
    p_over = p_best_uncond if best_side == "over" else p_other_uncond
    p_under = p_best_uncond if best_side == "under" else p_other_uncond

    # 4. Final edge profile & plain-English Why using calibrated chance
    edge = edge_signals.evaluate_edge(
        sport=sp, stat=st, line=ln, base_mean=raw_mean,
        calibrated_p_best=p_best_uncond, best_side=best_side, context=ctx,
    )

    return {
        "sport": sp,
        "stat": st,
        "line": ln,
        "projection_mean": round(adj_mean, 3),
        "p_over": round(p_over, 6),
        "p_under": round(p_under, 6),
        "p_push": round(p_push, 6),
        "best_side": best_side,
        "best_chance": round(p_best_uncond, 6),
        "distribution": dist_name,
        "recommended_tier": edge["recommended_tier"],
        "coin_flip": edge["coin_flip"],
        "edge_tags": edge["edge_tags"],
        "edge_score": edge["edge_score"],
        "why": edge["why"],
        "capability_status": cap["status"],
        "display_gradable": cap["display_gradable"],
        "autobuild_eligible": cap["autobuild_eligible"] and not edge["coin_flip"],
        "stake_allowed": cap["stake_allowed"] and not edge["coin_flip"],
        "research_only": cap["research_only"],
        "projector_version": PROJECTOR_VERSION,
        "calibration_version": cal_res["calibration_version"],
    }
