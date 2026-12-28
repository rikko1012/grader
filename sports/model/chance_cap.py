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
    if not math.isfinite(lo) or not math.isfinite(hi):
        return DEFAULT_MIN, DEFAULT_MAX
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
    rows = list(rows)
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
            a, b = float(spec["a"]), float(spec["b"])
            if not math.isfinite(a) or not math.isfinite(b) or b <= 0:
                raise ValueError("invalid Platt calibration")
            p = _sigmoid(a + b * _logit(raw))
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
    """Preserve the original view (including None) unless an eligible chance changes."""
    if not enabled(env) or league not in ("nba", "nfl"):
        return ca
    prior = ca or {}
    over, under, push = prior.get("po", po), prior.get("pu", pu), prior.get("pp", pp)
    if push is None:
        push = 0.0
    for x in (over, under, push):
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 <= x <= 1:
            return ca
    total = over + under
    if total <= 0 or push >= 1 or abs(total + push - 1) > 1e-5:
        return ca
    # Apply the more conservative bound on both sides. Never add stake or
    # overwrite upstream provenance just because the containment flag is set.
    lo, hi = bounds(env)
    ceiling = min(hi, 1 - lo)
    side = "over" if over >= under else "under"
    raw = max(over, under) / total
    if not params and raw <= ceiling + 1e-12:
        return ca
    res = calibrate(raw, league, stat, side=side, params=params,
                    cap_min=1 - ceiling, cap_max=ceiling)
    chance = res["calibrated_chance"]
    if not math.isfinite(chance) or chance < 0.5 or abs(chance - raw) < 1e-9:
        return ca
    new_po = (1 - push) * (chance if side == "over" else 1 - chance)
    version = res["calibration_version"]
    if ceiling != DEFAULT_MAX:
        version += f":max={ceiling!r}"
    if prior.get("v"):
        version = f"{prior['v']}+{version}"
    return {**prior, "po": new_po, "pu": (1 - push) - new_po, "pp": push,
            "raw": prior.get("raw", [po, pu, pp]), "raw_chance": res["raw_chance"],
            "calibrated_chance": chance, "calibration_version": version,
            "capped": res["capped"], "v": version}
