"""Private prospective consistency test for raw sm-1 integer distributions.

The same fitted rate and rounding rules can yield lower tails at a higher
workload when the empirical ratio bin changes. Pool only along the workload
axis. This diagnostic has no role in selection, display or stake assignment.
"""

from __future__ import annotations

import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np

from forecast_feedback import opportunity as op
from . import dists, model


HERE = Path(__file__).resolve().parent
REG_FILE = HERE.parents[1] / "gradecore" / "COUNT_CONTINUITY_1214.json"
PROTOCOL = "47b923862e5e60658700074bf7089c1eb33bb4c3b7cae9e12c7407df0f466302"


def _checked(path, expected):
    payload = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError("unregistered distribution or protocol")
    return json.loads(payload)


PLAN = _checked(REG_FILE, PROTOCOL)
VERSION = op.version(PLAN["series"], __file__, REG_FILE, model.__file__, dists.__file__)


def _column(values):
    """PAVA, equal grid weights, O(grid points)."""
    values = np.asarray(values, float)
    if values.ndim != 1 or not len(values) or not np.isfinite(values).all():
        raise ValueError("expected a finite nonempty column")
    if np.all(values[:-1] <= values[1:]):
        return values
    sums, lens = [], []
    for value in values:
        sums.append(float(value))
        lens.append(1)
        while len(sums) > 1 and sums[-2] * lens[-1] > sums[-1] * lens[-2]:
            last, count = sums.pop(), lens.pop()
            sums[-1] += last
            lens[-1] += count
    return np.repeat(np.asarray(sums) / lens, lens)


def _ordered(pmf):
    if (
        pmf.ndim != 2
        or min(pmf.shape) < 2
        or not np.isfinite(pmf).all()
        or np.min(pmf) < 0
        or not np.allclose(pmf.sum(axis=1), 1.0, rtol=0, atol=1e-9)
    ):
        raise ValueError("invalid probability matrix")
    # Survival columns on the SAME grid preserve P(X>k) >= P(X>k+1).
    survival = np.empty((len(pmf), pmf.shape[1] + 1))
    survival[:, 0], survival[:, -1] = 1.0, 0.0
    tails = np.cumsum(pmf[:, ::-1], axis=1)[:, ::-1]
    for k in range(1, pmf.shape[1]):
        survival[:, k] = _column(tails[:, k])
    if np.min(np.diff(survival, axis=0)) < -1e-10:
        raise ArithmeticError("nonmonotone survival")
    mass = -np.diff(survival, axis=1)
    if np.min(mass) < -1e-10:
        raise ArithmeticError("threshold crossing")
    np.maximum(mass, 0.0, out=mass)
    mass /= mass.sum(axis=1, keepdims=True)
    mass.flags.writeable = False
    return mass


@lru_cache(maxsize=2)
def _art(sport):
    params = _checked(HERE / "artifacts" / f"sm1_{sport}.json", PLAN["artifact_sha256_lf"][sport])["markets"]
    return {stat: params[stat] for stat in PLAN["grids"][sport]}


def _raw(sport, stat, workload):
    spec = _art(sport)[stat]
    if spec["family"] != "ratio":
        raise ValueError("incompatible family")
    lo, ks = dists.grid(stat)
    par = spec["family_params"]["ratio"]
    # Reuse the ratios per bin. ratio_pmf otherwise recasts the full
    # empirical sample once for each grid point, duplicating those arrays.
    par = dict(par, ratios=[np.asarray(group) for group in par["ratios"]])
    mu = np.asarray(workload, float)
    pmf = model.ratio_pmf(mu, par, lo, ks)
    return dists.transform(pmf, lo, ks, mu, *spec["cal"])


@lru_cache(maxsize=5)
def table(sport, stat):
    step, upper = PLAN["grids"][sport][stat]
    # Integer quotients avoid floating-point drift at integer yard cuts.
    grid = np.arange(1, round(upper / step) + 1, dtype=float) / round(1 / step)
    return _ordered(np.vstack([_raw(sport, stat, grid[i : i + 48]) for i in range(0, len(grid), 48)]))


def distribution(sport, stat, point):
    step, upper = PLAN["grids"][sport][stat]
    if not op.number(point) or not step <= point <= upper:
        raise ValueError("outside registered grid")
    pos = point * round(1 / step) - 1
    i = math.floor(pos)
    a = table(sport, stat)
    w = pos - i
    return (1 - w) * a[i] + w * a[min(i + 1, len(a) - 1)]


def eligible(row, *, local=False):
    sport = row.get("sport")
    if (
        row.get("stat") not in PLAN["grids"].get(sport, {})
        or row.get("period") != "full_game"
        or row.get("environment") != "production"
        or row.get("first_observation") is not True
        or row.get("promotional") is not False
        or row.get("protocol") != op.PROTOCOL
        or row.get("protocol_id") != "opportunity-1214-v1"
        or (
            row.get("variant") != "standard"
            and (row.get("platform"), row.get("variant")) != ("underdog", "balanced")
        )
        or sorted(row.get("sides_offered") or ()) != ["over", "under"]
        or set(row.get("flags") or ()) & {"non_production", "nonstandard_offer", "one_sided_offer"}
        or not all(row.get(k) for k in op.IDENTITY + ("baseline_forecast_id", "version", "candidate_version"))
        or not op.number(row.get("line"))
    ):
        return False
    try:
        issue = op.ts(row["issued"])
        pregame = min(op.ts(row["start"]), op.ts(row["lock"]))
        return max(
            op.ts(row[k]) for k in ("known", "baseline_at", "forecast_at", "input_cutoff")
        ) <= issue < pregame and (local or issue > op.ts(PLAN["registered"]))
    except (ValueError, KeyError, TypeError, OverflowError):
        return False


def valid(p):
    return op.number(p) and 0 <= p <= 1


def _probabilities(pmf, lo, line):
    over, under, push = dists.line_probs(pmf, lo, line)
    if not all(valid(v) for v in (over, under, push)) or over + under <= 1e-12:
        return None
    return over / (over + under), push


def predict(row, *, local=False):
    """One private annotation or None outside study. Never change the receipt."""
    if not eligible(row, local=local):
        return None
    sport, stat = row["sport"], row["stat"]
    meta = {"model": VERSION, "protocol": PROTOCOL}
    if row["version"] != PLAN["base"][sport]:
        return dict(meta, missing="changed_control")
    raw, push = row.get("raw_baseline_over"), row.get("raw_baseline_push")
    if not valid(raw) or not valid(push) or push >= 1:
        return dict(meta, missing="invalid_control")
    point, line = row.get("baseline"), row["line"]
    step, upper = PLAN["grids"][sport][stat]
    if not op.number(point) or not step <= point <= upper:
        return dict(meta, missing="outside_grid")
    lo, _ = dists.grid(stat)
    control = _probabilities(_raw(sport, stat, [point])[0], lo, line)
    if control is None or max(abs(control[0] - raw), abs(control[1] - push)) > 1e-6:
        return dict(meta, missing="control_mismatch")
    pair = _probabilities(distribution(sport, stat, point), lo, line)
    if pair is None:
        return dict(meta, missing="degenerate")
    return dict(meta, over=pair[0], push=pair[1])
