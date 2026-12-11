"""DOTA-CAL-1 (dota_protocol/CAL_PROTOCOL_1211.md): the cal-dota-1 calibration layer and its walk-forward check.

Pure: settled DOTA-REL-1 legs in (gradecore.dota_release.settle rows, exported by dota_cal_export.py), a report out. Rules 3-6
are scored by gradecore.dota_release.full_thresholds itself; nothing here restates a threshold. The report is evidence of
method "walk-forward historical": its schema is not the DOTA-REL-1 look schema, and gradecore.dota_policy never accepts it as
a release artifact.
"""
import hashlib
import json
import math
from datetime import timedelta
from pathlib import Path

import numpy as np

from . import dota_release, policy, scorecard

SCHEMA = "dota-cal-walkforward-1"
PROTOCOL = "DOTA-CAL-1"
METHOD = "walk-forward historical"
PROTOCOL_FILE = Path(__file__).resolve().parent / "dota_protocol" / "CAL_PROTOCOL_1211.md"
CANDIDATES = ("K0", "K1", "K2", "K3")
NAMES = {"K0": "identity", "K1": "shrink to 50%", "K2": "Platt", "K3": "Over/Under intercept"}
RESULT_LAG = timedelta(hours=8)          # a training leg's result counts as known 8 h after its scheduled start
MIN_TRAIN = 150                          # fewer decided training legs -> identity
HELD_OUT = dota_release.CT3_WINDOW       # last 300 decided legs
CLIP = 1e-3
A_RANGE, B_RANGE = (-2.0, 2.0), (0.0, 1.5)


PROTOCOL_SHA256 = "b12cbd4bdbdd3d11366ccf78f6d063276ca36ba4b1e2a752ab9bf580692cc93c"      # CAL_PROTOCOL_1211.md as registered (amendment 1), LF line endings


def protocol_sha256():
    """sha256 of the protocol file with LF line endings (a CRLF checkout hashes the same)."""
    return hashlib.sha256(PROTOCOL_FILE.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


# ------------------------------------------------------------------------------------------------ calibrators
def _logit(p):
    p = np.clip(np.asarray(p, float), CLIP, 1 - CLIP)
    return np.log(p / (1 - p))


def _sig(x):
    return 1.0 / (1.0 + np.exp(-np.asarray(x, float)))


def apply(kind, params, po):
    """Calibrated decided chance of the Over for engine chance(s) po."""
    po = np.asarray(po, float)
    if kind == "K0" or params is None:
        out = po
    elif kind == "K1":
        out = 0.5 + params["s"] * (po - 0.5)
    elif kind == "K2":
        out = _sig(params["a"] + params["b"] * _logit(po))
    elif kind == "K3":
        out = _sig(params["a"] + _logit(po))
    else:
        raise ValueError(f"unknown candidate {kind}")
    return float(out) if out.ndim == 0 else out


def _nll(p, y):
    p = np.clip(p, scorecard.EPS, 1 - scorecard.EPS)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def _golden(f, lo, hi, it=60):
    g = (math.sqrt(5) - 1) / 2
    a, b = lo, hi
    c, d = b - g * (b - a), a + g * (b - a)
    fc, fd = f(c), f(d)
    for _ in range(it):
        if fc <= fd:
            b, d, fd = d, c, fc
            c = b - g * (b - a)
            fc = f(c)
        else:
            a, c, fc = c, d, fd
            d = a + g * (b - a)
            fd = f(d)
    x = (a + b) / 2
    # bounded: compare with the ends so a clamped optimum is found exactly
    return min((lo, x, hi), key=f)


def fit(kind, po, y):
    """Maximum-likelihood parameters (clamped as registered) on decided training legs; None for K0 / too few legs."""
    po, y = np.asarray(po, float), np.asarray(y, float)
    if kind == "K0" or len(po) < MIN_TRAIN:
        return None
    if kind == "K1":
        return {"s": round(_golden(lambda s: _nll(apply("K1", {"s": s}, po), y), 0.0, 1.0), 6)}
    if kind == "K3":
        return {"a": round(_golden(lambda a: _nll(apply("K3", {"a": a}, po), y), *A_RANGE), 6)}
    if kind == "K2":
        x = _logit(po)
        a, b = 0.0, 1.0
        for _ in range(50):                                  # logistic regression y ~ a + b x (Newton / IRLS)
            p = _sig(a + b * x)
            w = np.clip(p * (1 - p), 1e-9, None)
            g = np.array([np.sum(y - p), np.sum((y - p) * x)])
            h = np.array([[np.sum(w), np.sum(w * x)], [np.sum(w * x), np.sum(w * x * x)]]) + 1e-9 * np.eye(2)
            step = np.linalg.solve(h, g)
            a, b = a + step[0], b + step[1]
            if not (np.isfinite(a) and np.isfinite(b)) or abs(a) > 50 or abs(b) > 50:
                break
            if np.max(np.abs(step)) < 1e-10:
                break
        if not (np.isfinite(a) and np.isfinite(b)):
            a, b = 0.0, 1.0
        if not (A_RANGE[0] <= a <= A_RANGE[1] and B_RANGE[0] <= b <= B_RANGE[1]):
            # the unconstrained optimum lies outside the registered box: best point on the box (b clamped, a refitted;
            # a clamped, b refitted), whichever has the lower log loss
            cands = []
            bc = min(max(b, B_RANGE[0]), B_RANGE[1])
            cands.append((_golden(lambda a_: _nll(apply("K2", {"a": a_, "b": bc}, po), y), *A_RANGE), bc))
            ac = min(max(a, A_RANGE[0]), A_RANGE[1])
            cands.append((ac, _golden(lambda b_: _nll(apply("K2", {"a": ac, "b": b_}, po), y), *B_RANGE)))
            a, b = min(cands, key=lambda c: _nll(apply("K2", {"a": c[0], "b": c[1]}, po), y))
        return {"a": round(float(a), 6), "b": round(float(b), 6)}
    raise ValueError(f"unknown candidate {kind}")


# ------------------------------------------------------------------------------------------------ legs
def _over_outcome(leg):
    """1 / 0 when the actual is above / below the line on a decided leg, else None."""
    if leg.get("status") not in ("win", "loss") or not isinstance(leg.get("actual"), (int, float)):
        return None
    line = float(leg["line"])
    return None if leg["actual"] == line else (1.0 if leg["actual"] > line else 0.0)


def recalibrated(leg, kind, params):
    """The leg as the calibrated engine would have picked and scored it: side re-chosen by the shared policy."""
    po = leg.get("p_over_decided")
    if po is None:
        return dict(leg)
    q = apply(kind, params, po)
    sides = dota_release._sides(leg)
    side = policy.grade_offer(q, 1 - q, sides, leg["platform"])["chosen_side"]
    out = {**leg, "p_over_engine": po, "p_over_decided": q, "side": side, "p": None if side is None else (q if side == "over" else 1 - q),
           "calibration": {"candidate": kind, "params": params}}
    y = _over_outcome(leg)
    if y is not None and side is not None:
        out["status"] = out["status_detail"] = "win" if (y == 1.0) == (side == "over") else "loss"
    if isinstance(leg.get("c1_mean"), (int, float)) and side is not None:
        c1 = dota_release.poisson_at_line(leg["c1_mean"], float(leg["line"]))
        o, u = dota_release.decided_chances(c1[0], c1[1])
        out["p_c1"] = None if o is None else (o if side == "over" else u)
    t = leg.get("team") or None
    td = dota_release.decided_chances(t["p_over"], t["p_under"]) if t else (None, None)
    out["p_team"] = None if side is None or td[0] is None else (td[0] if side == "over" else td[1])
    return out


def walk_forward(legs, kind, lag=RESULT_LAG):
    """Each leg recalibrated with parameters fitted only on legs whose result was known before its made_at.
    -> (legs out, [params per leg])."""
    train = sorted((x for x in legs if _over_outcome(x) is not None and x.get("p_over_decided") is not None),
                   key=lambda x: dota_release.ts(x["start_at"]))
    known_at = [dota_release.ts(x["start_at"]) + lag for x in train]
    po = np.array([x["p_over_decided"] for x in train], float)
    y = np.array([_over_outcome(x) for x in train], float)
    cache, out, used = {}, [], []
    for leg in legs:
        made = dota_release.ts(leg["made_at"])
        k = sum(1 for t in known_at if t <= made)          # train is sorted by known time: a prefix
        if k not in cache:
            cache[k] = fit(kind, po[:k], y[:k])
        out.append(recalibrated(leg, kind, cache[k]))
        used.append({"n_train": k, "params": cache[k]})
    return out, used


def _ll_picked(legs):
    d = [x for x in legs if x["status"] in ("win", "loss") and x.get("p") is not None]
    if not d:
        return None
    return _nll(np.array([x["p"] for x in d]), np.array([1.0 if x["status"] == "win" else 0.0 for x in d]))


def _summary(legs):
    d = [x for x in legs if x["status"] in ("win", "loss")]
    sc = scorecard.score([{"p": x["p"], "status": x["status"], "match_key": x["match_key"]} for x in d])
    ev, lo, hi = scorecard.ev_ci([x for x in d if x.get("break_even")]) if d else (None, None, None)
    return {"n": sc.get("n", 0), "matches": sc.get("matches"), "stated": sc.get("stated"), "hit": sc.get("hit_rate"),
            "gap": sc.get("gap"), "hit_ci": sc.get("hit_ci"), "ev": ev, "ev_ci": None if lo is None else [lo, hi],
            "log_loss": sc.get("log_loss")}


def _breakdown(legs):
    out = {"pooled": _summary(legs)}
    for side in ("over", "under"):
        out[side] = _summary([x for x in legs if x.get("side") == side])
    for kind, test in (("two_sided", lambda x: len(dota_release._sides(x)) == 2), ("one_sided", lambda x: len(dota_release._sides(x)) == 1)):
        out[kind] = _summary([x for x in legs if test(x)])
        for side in ("over", "under"):
            out[f"{kind}|{side}"] = _summary([x for x in legs if test(x) and x.get("side") == side])
    for plat in sorted({x["platform"] for x in legs}):
        out["platform:" + plat] = _summary([x for x in legs if x["platform"] == plat])
        for side in ("over", "under"):
            out[f"platform:{plat}|{side}"] = _summary([x for x in legs if x["platform"] == plat and x.get("side") == side])
    return out


def _rules(held):
    rows = []
    dota_release.full_thresholds(rows, [x for x in held if x["status"] in ("win", "loss")])
    return rows


def digest(doc):
    body = {k: v for k, v in doc.items() if k != "digest"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str).encode()).hexdigest()


def evaluate(legs, cohort, generated_at, after=None):
    """legs: settled, pooled DOTA-REL-1 legs of one cohort. after: ISO time; legs starting at or after it are also reported
    apart (the first legs no earlier look scored). -> the DOTA-CAL-1 report."""
    legs = sorted((x for x in legs if x.get("cohort", cohort) == cohort),
                  key=lambda x: (dota_release.ts(x["made_at"]), x["forecast_id"]))
    decided_ids = [x["forecast_id"] for x in legs if x["status"] in ("win", "loss")]
    held_ids = set(decided_ids[-HELD_OUT:])
    dev_ids = set(decided_ids[:-HELD_OUT]) if len(decided_ids) > HELD_OUT else set()
    per = {}
    for kind in CANDIDATES:
        wf, used = walk_forward(legs, kind)
        dev = [x for x in wf if x["forecast_id"] in dev_ids]
        held = [x for x in wf if x["forecast_id"] in held_ids]
        per[kind] = {"name": NAMES[kind], "dev_log_loss": _ll_picked(dev), "dev_n": len(dev),
                     "held_out": _breakdown(held), "rules_3_6": _rules(held) if held else [],
                     "n_train_range_held_out": [min((u["n_train"] for u, x in zip(used, legs) if x["forecast_id"] in held_ids), default=0),
                                                max((u["n_train"] for u, x in zip(used, legs) if x["forecast_id"] in held_ids), default=0)],
                     "params_last_held_out": next((u["params"] for u, x in reversed(list(zip(used, legs))) if x["forecast_id"] in held_ids), None)}
        if after:
            late = [x for x in wf if x["status"] in ("win", "loss") and dota_release.ts(x["start_at"]) >= dota_release.ts(after)]
            per[kind]["after"] = _breakdown(late) if late else {"pooled": {"n": 0}}
    scored = [k for k in CANDIDATES if per[k]["dev_log_loss"] is not None]
    chosen = min(scored, key=lambda k: (per[k]["dev_log_loss"], k)) if scored else None
    rules = per[chosen]["rules_3_6"] if chosen else []
    passed = bool(chosen) and len(held_ids) >= HELD_OUT and len(rules) == 4 and all(r["pass"] for r in rules)
    tr = [x for x in legs if _over_outcome(x) is not None and x.get("p_over_decided") is not None]
    final = fit(chosen, [x["p_over_decided"] for x in tr], [_over_outcome(x) for x in tr]) if chosen else None
    if protocol_sha256() != PROTOCOL_SHA256:
        raise ValueError("CAL_PROTOCOL_1211.md differs from the registered protocol")
    doc = {"schema": SCHEMA, "protocol": PROTOCOL, "protocol_sha256": PROTOCOL_SHA256, "method": METHOD,
           "kind": "walkforward", "generated_at": generated_at,
           "cohort": {"base": cohort, "id": f"{cohort}+cal-dota-1"},
           "note": "Walk-forward historical evidence on legs DOTA-REL-1 look 1 already scored: not untouched, never a "
                   "prospective look. dota_policy never reads this as a release artifact.",
           "split": {"legs": len(legs), "decided": len(decided_ids), "development": len(dev_ids), "held_out": len(held_ids),
                     "result_lag_hours": RESULT_LAG.total_seconds() / 3600, "min_train": MIN_TRAIN},
           "candidates": per, "chosen": chosen,
           "final_params": {"candidate": chosen, "params": final, "n_train": len(tr)},
           "verdict": "walkforward_pass" if passed else "walkforward_not_passed",
           "failing_rules": [{"id": r["id"], "rule": r["rule"], "value": r["value"]} for r in rules if not r["pass"]],
           "release_allowed": False}
    doc["digest"] = digest(doc)
    return doc


def main(argv=None):
    """python -m gradecore.dota_cal --legs legs_latest.json --out report.json [--cohort ID] [--after ISO]"""
    import argparse
    from datetime import datetime, timezone
    ap = argparse.ArgumentParser(prog="gradecore.dota_cal")
    ap.add_argument("--legs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cohort")
    ap.add_argument("--after")
    a = ap.parse_args(argv)
    src = json.loads(Path(a.legs).read_text(encoding="utf-8"))
    cohorts = src.get("cohorts") or {}
    cohort = a.cohort or (next(iter(cohorts)) if len(cohorts) == 1 else None)
    if cohort not in cohorts:
        raise SystemExit(f"choose --cohort from {sorted(cohorts)}")
    legs = [x for x in cohorts[cohort]["legs"] if x.get("pooled")]
    doc = evaluate(legs, cohort, datetime.now(timezone.utc).isoformat(), after=a.after)
    out = Path(a.out)
    if out.exists():
        raise SystemExit(f"{out} exists: a report is never overwritten")
    out.write_text(json.dumps(doc, indent=1, allow_nan=False, default=str), encoding="utf-8")
    c = doc["candidates"][doc["chosen"]] if doc["chosen"] else {}
    print(json.dumps({"verdict": doc["verdict"], "chosen": doc["chosen"], "final_params": doc["final_params"],
                      "rules": [(r["id"], r["pass"]) for r in c.get("rules_3_6", [])]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
