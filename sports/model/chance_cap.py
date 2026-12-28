"""T1.1 + T7.1: Side-symmetric calibration and containment cap layer for NBA/NFL stated probabilities.

Flag-gated behind SPORTS_CHANCE_CAP (default OFF: unset / "0" reproduces prior numbers byte-identically).
When enabled, applies optional per-(sport, stat, side) Platt calibration fitted on a held-out window and
clamps conditional stated probabilities into [cap_min, cap_max] (default [0.15, 0.85]) while preserving
p_push mass so p_over + p_under + p_push == 1.0.
"""
from __future__ import annotations

import math
import os

VERSION = "cap-cal-1"
DEFAULT_MIN = 0.15
DEFAULT_MAX = 0.85
EPS = 1e-6


def enabled(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get("SPORTS_CHANCE_CAP") or "").strip().lower() in ("1", "true", "on", "yes")


def bounds(env=None) -> tuple[float, float]:
    env = os.environ if env is None else env
    lo, hi = DEFAULT_MIN, DEFAULT_MAX
    try:
        if env.get("SPORTS_CHANCE_CAP_MIN"):
            lo = float(env["SPORTS_CHANCE_CAP_MIN"])
    except (TypeError, ValueError):
        pass
    try:
        if env.get("SPORTS_CHANCE_CAP_MAX"):
            hi = float(env["SPORTS_CHANCE_CAP_MAX"])
    except (TypeError, ValueError):
        pass
    lo = max(0.01, min(0.49, lo))
    hi = max(0.51, min(0.99, hi))
    return lo, hi


def _logit(p: float) -> float:
    p = max(EPS, min(1.0 - EPS, float(p)))
    return math.log(p / (1.0 - p))


def _sigmoid(z: float) -> float:
    if z >= 0:
        ez = math.exp(-z)
        return 1.0 / (1.0 + ez)
    ez = math.exp(z)
    return ez / (1.0 + ez)


def fit_platt_per_side(rows, *, min_n: int = 20) -> dict:
    """Fit separate Platt (a, b) parameters on settled rows for Over and Under sides.

    Each row: {"side": "over"|"under", "raw_chance": float (0..1), "hit": 0|1 (pushes excluded)}.
    Returns {"over": {"a": float, "b": float, "n": int}, "under": {...}} using Newton-Raphson logistic fit.
    """
    out = {}
    for side in ("over", "under"):
        pts = [(r["raw_chance"], int(r["hit"])) for r in rows
               if r.get("side") == side and r.get("hit") in (0, 1)
               and isinstance(r.get("raw_chance"), (int, float)) and 0.0 < r["raw_chance"] < 1.0]
        if len(pts) < min_n:
            continue
        xs = [_logit(p) for p, _ in pts]
        ys = [y for _, y in pts]
        a, b = 0.0, 1.0
        for _ in range(30):
            g0 = g1 = h00 = h01 = h11 = 0.0
            for x, y in zip(xs, ys):
                q = _sigmoid(a + b * x)
                w = max(1e-6, q * (1.0 - q))
                g0 += (y - q)
                g1 += (y - q) * x
                h00 += w
                h01 += w * x
                h11 += w * x * x
            # L2 ridge regularization for numerical stability
            h00 += 1e-2
            h11 += 1e-2
            det = h00 * h11 - h01 * h01
            if abs(det) < 1e-12:
                break
            da = (h11 * g0 - h01 * g1) / det
            db = (-h01 * g0 + h00 * g1) / det
            a += da
            b = max(0.05, min(3.0, b + db))
            if abs(da) < 1e-6 and abs(db) < 1e-6:
                break
        out[side] = {"a": round(a, 6), "b": round(b, 6), "n": len(pts)}
    return out


def calibrate(raw_chance: float, sport: str, stat: str, market_type: str = "standard", *,
              side: str = "over", params: dict | None = None,
              cap_min: float = DEFAULT_MIN, cap_max: float = DEFAULT_MAX,
              version: str = VERSION) -> dict:
    """Apply optional per-(sport, stat, side) calibration and enforce [cap_min, cap_max] containment."""
    raw = max(EPS, min(1.0 - EPS, float(raw_chance)))
    p = raw
    cal_v = version
    if isinstance(params, dict):
        spec = params.get((sport, stat, side)) or params.get(f"{sport}:{stat}:{side}") or params.get(side)
        if isinstance(spec, dict) and "a" in spec and "b" in spec:
            p = _sigmoid(float(spec["a"]) + float(spec["b"]) * _logit(raw))
            cal_v = str(spec.get("version") or f"{version}-platt")
    clamped = max(cap_min, min(cap_max, p))
    return {
        "raw_chance": round(raw, 6),
        "calibrated_chance": round(clamped, 6),
        "calibration_version": cal_v,
        "capped": abs(clamped - p) > 1e-9,
        "sport": sport,
        "stat": stat,
        "side": side,
        "market_type": market_type,
    }


def apply_to_view(league: str, stat: str, po: float, pu: float, pp: float | None,
                  ca: dict | None = None, *, env=None, params: dict | None = None) -> dict | None:
    """Wrap an existing board_view calibration dict (or raw sm-1 po/pu/pp) with the containment cap.

    Returns None when SPORTS_CHANCE_CAP is off (leaving existing behavior byte-identical).
    """
    if not enabled(env):
        return ca
    lo, hi = bounds(env)
    src_po = ca["po"] if isinstance(ca, dict) and ca.get("po") is not None else po
    src_pu = ca["pu"] if isinstance(ca, dict) and ca.get("pu") is not None else pu
    src_pp = ca.get("pp", pp) if isinstance(ca, dict) else pp
    if src_po is None or src_pu is None:
        return ca
    push = max(0.0, min(0.5, float(src_pp or 0.0)))
    tot = float(src_po) + float(src_pu)
    if tot <= 0:
        return ca
    cond_over = float(src_po) / tot
    side = "over" if cond_over >= 0.5 else "under"
    raw_side = cond_over if side == "over" else 1.0 - cond_over
    res = calibrate(raw_side, league, stat, side=side, params=params, cap_min=lo, cap_max=hi)
    cal_side = res["calibrated_chance"]
    cal_over = cal_side if side == "over" else 1.0 - cal_side
    new_po = round((1.0 - push) * cal_over, 6)
    new_pu = round((1.0 - push) * (1.0 - cal_over), 6)
    base = dict(ca) if isinstance(ca, dict) else {"raw": {"po": po, "pu": pu, "pp": pp}}
    base.update({
        "po": new_po,
        "pu": new_pu,
        "pp": round(push, 6),
        "raw_chance": res["raw_chance"],
        "calibrated_chance": res["calibrated_chance"],
        "calibration_version": (f"{ca.get('v')}+{res['calibration_version']}" if isinstance(ca, dict) and ca.get("v") else res["calibration_version"]),
        "capped": res["capped"],
        "v": (f"{ca.get('v')}+{res['calibration_version']}" if isinstance(ca, dict) and ca.get("v") else res["calibration_version"]),
    })
    return base
