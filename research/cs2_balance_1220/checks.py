"""cs2-balance-1220 step 2 (PREREG section 2): reconstruction checks R1, R3, R4 on the real-line holdout (R2 is in data.py build /
checks_r2.json). Outcomes stay masked (data.holdout(unmask=False)). Also builds the holdout candidate inputs (MB-1 ten-lambda pools,
L10, H-core) -> DATA/hold_feats.pkl, and counts (no outcome) the side recompute agreement, the cm-2 table variants by week and the
candidates' coverage. Writes checks.json."""
from __future__ import annotations

import json
import math
import os
import sys
from collections import Counter, defaultdict
from datetime import date

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cands  # noqa: E402
import cm2  # noqa: E402
import data  # noqa: E402
import sides  # noqa: E402

FIT = cm2.FIT


def replay_lambda(x):
    eta = FIT["intercept"] + sum(b * (v - m) / sd for b, v, m, sd in zip(FIT["coef"], x, FIT["mean"], FIT["std"]))
    return math.exp(eta)


def mb1_pool(rows, pool, timed=True):
    """Per scored row: the ten-lambda pool at its logged_at (latest first-grade cm-2 lambda per HLTV player id, team from the
    row's team). -> dict id -> (nA, nB, S_A, S_B)."""
    by_m = defaultdict(list)
    for p in pool:
        by_m[p["match"]].append(p)
    for m in by_m:
        by_m[m].sort(key=lambda p: (p["logged_at"], p["pick_id"]))
    out = {}
    for r in rows:
        latest = {}
        for p in by_m.get(r["match"], []):
            if timed and p["logged_at"] > r["logged_at"]:
                break
            if not p["pids"]:
                continue
            latest[p["pids"]] = p
        # PREREG section 5: "the team comes from the row's team" - the pick rows' team strings (normalised case / spaces);
        # side B = the scored row's listed opponent
        tk = lambda s: str(s or "").strip().lower()
        A = [p["cm2_lam"] for p in latest.values() if tk(p["team"]) and tk(p["team"]) == tk(r["team"])]
        B = [p["cm2_lam"] for p in latest.values() if tk(p["team"]) and tk(p["team"]) == tk(r["opponent"])]
        out[r["id"]] = (len(A), len(B), float(sum(A)), float(sum(B)))
    return out


def main():
    rows, pool, counts = data.holdout(unmask=False)
    res = {"population_counts": counts, "scored_rows": len(rows), "pool": len(pool)}
    # ---------------- R1
    fail = Counter()
    keep = []
    for r in rows:
        bad = []
        x = r["features"]
        if not x or len(x) != 14 or r["cm2_lam"] is None:
            bad.append("missing")
        else:
            lam = replay_lambda(x)
            if abs(lam - r["cm2_lam"]) > 1e-6 * r["cm2_lam"]:
                bad.append("replay")
            if r["prop"] == "kills" and (r["lam_row"] is None or abs(r["lam_row"] - r["cm2_lam"]) > 0.01):
                bad.append("kills_row_lambda")
            if r["prop"] == "hs" and (r["lam_k"] is None or abs(r["lam_k"] - r["cm2_lam"]) > 0.01):
                bad.append("hs_lambda_kills")
            if r["prop"] == "hs" and r["hpk"] is None:
                bad.append("hs_per_kill")
        if bad:
            for b in bad:
                fail[b] += 1
            continue
        keep.append(r)
    res["R1"] = {"rows": len(rows), "fail_rows": len(rows) - len(keep), "fail_share": (len(rows) - len(keep)) / max(len(rows), 1),
                 "fail_reasons": dict(fail), "pass": (len(rows) - len(keep)) / max(len(rows), 1) <= 0.01}
    rows = keep
    # ---------------- table variants by week (reported, never a filter)
    tv = Counter((r["match_start"][:10], r["cm2_model"], r["tables_sha"]) for r in rows)
    wk = defaultdict(Counter)
    for (d, mdl, sha), n in tv.items():
        w = date.fromisoformat(d)
        wk[date.fromordinal(w.toordinal() - w.weekday()).isoformat()][f"{mdl}"] += n
    res["cm2_model_by_week"] = {k: dict(v) for k, v in sorted(wk.items())}
    res["tables_sha_distinct"] = len({r["tables_sha"] for r in rows})
    # ---------------- R3 offline vs saved (kills rows)
    h = pd.read_pickle(os.path.join(data.DATA, "hist_maps.pkl"))
    t = data.cm2_tables(h)
    diffs, inel = [], Counter()
    for r in rows:
        r["off_lam"] = None
        if r["prop"] != "kills":
            continue
        if not r["pids"] or r["team_id"] is None or r["opp_id"] is None or r["day"] is None or r["lan"] is None:
            inel["ids_missing"] += 1
            continue
        o = cm2.projection(t, r["pids"], int(r["team_id"]), int(r["opp_id"]), int(r["day"]), bool(r["lan"]))
        if o.get("ineligible"):
            inel[o["ineligible"]] += 1
            continue
        r["off_lam"] = o["lambda"]
        diffs.append(abs(o["lambda"] - r["cm2_lam"]))
    nk = sum(1 for r in rows if r["prop"] == "kills")
    d = np.array(diffs)
    within = float((d <= 0.5).sum() / max(nk, 1))
    res["R3"] = {"kills_rows": nk, "offline_computed": len(diffs), "offline_ineligible": dict(inel), "within_0.5_of_all_kills_rows": within,
                 "within_0.5_of_computed": float((d <= 0.5).mean()) if len(d) else None, "median_abs_diff": float(np.median(d)) if len(d) else None,
                 "p90_abs_diff": float(np.percentile(d, 90)) if len(d) else None, "pass": within >= 0.90}
    # R3 by week
    byw = defaultdict(list)
    for r in rows:
        if r["prop"] == "kills" and r.get("off_lam") is not None:
            w = date.fromisoformat(r["match_start"][:10])
            byw[date.fromordinal(w.toordinal() - w.weekday()).isoformat()].append(abs(r["off_lam"] - r["cm2_lam"]) <= 0.5)
    res["R3"]["within_by_week"] = {k: [len(v), float(np.mean(v))] for k, v in sorted(byw.items())}
    # ---------------- candidate inputs on the holdout
    H = cands.Hist(h)
    pools = mb1_pool(rows, pool)
    pools_u = mb1_pool(rows, pool, timed=False)      # EXPLORATORY only (not the PREREG rule): every board player of the match
    feats = []
    for r in rows:
        nA, nB, sA, sB = pools[r["id"]]
        ci = r["cin"] or {}
        trA = cands.trpm(ci.get("t1r", 0.0), ci.get("t1w", 0.0))
        trB = cands.trpm(ci.get("t2r", 0.0), ci.get("t2w", 0.0))
        lan = None if r["lan"] is None else bool(r["lan"])
        if r["pids"] and r["day"] is not None:
            l10, n10 = H.l10(r["pids"], int(r["day"]), lan)
            hc, nh = H.hcore(r["pids"], int(r["opp_id"]), int(r["day"])) if r["opp_id"] is not None else (None, 0)
        else:
            l10, n10, hc, nh = None, 0, None, 0
        live_side = sides.side(r["prop"], r["cm2_lam"], r["hpk"] or 0.5, r["line"])
        feats.append({"id": r["id"], "match": r["match"], "prop": r["prop"], "nA": nA, "nB": nB, "S_A": sA, "S_B": sB,
                      "mb1_def": nA == 5 and nB == 5,
                      "x_nA": pools_u[r["id"]][0], "x_nB": pools_u[r["id"]][1], "x_S_A": pools_u[r["id"]][2], "x_S_B": pools_u[r["id"]][3],
                      "x_mb1_def": pools_u[r["id"]][0] == 5 and pools_u[r["id"]][1] == 5, "R12": trA + trB, "l10": l10, "n10": n10, "hcore": hc, "nh": nh,
                      "live_side_recomputed": live_side, "saved_pick": r["pick"], "dup": ci.get("dup")})
    F = pd.DataFrame(feats)
    R = pd.DataFrame([{k: v for k, v in r.items() if k not in ("features", "cin")} for r in rows])
    R = R.merge(F.drop(columns=["match", "prop"]), on="id")
    R.to_pickle(os.path.join(data.DATA, "hold_feats.pkl"))
    # ---------------- R4 (reported only): offline L10 vs the card's saved last-10 (kills rows, recent_n == 10)
    k = R[(R.prop == "kills") & (R.recent_n == 10) & R.recent_avg.notna() & R.l10.notna()]
    res["R4"] = {"rows": int(len(k)), "within_0.5": float(((k.l10 - k.recent_avg).abs() <= 0.5).mean()) if len(k) else None,
                 "median_abs_diff": float((k.l10 - k.recent_avg).abs().median()) if len(k) else None,
                 "before_2026-12-05": float(((k[k.match_start < "2026-12-05"].l10 - k[k.match_start < "2026-12-05"].recent_avg).abs() <= 0.5).mean()) if len(k) else None,
                 "from_2026-12-05": float(((k[k.match_start >= "2026-12-05"].l10 - k[k.match_start >= "2026-12-05"].recent_avg).abs() <= 0.5).mean()) if len(k) else None}
    # ---------------- side recompute agreement (no outcome)
    agree = {}
    for prop in ("kills", "hs"):
        s = R[R.prop == prop]
        agree[prop] = {"rows": int(len(s)), "saved_equals_recomputed": int((s.saved_pick == s.live_side_recomputed).sum()),
                       "disagree": int((s.saved_pick != s.live_side_recomputed).sum())}
    res["side_recompute"] = agree
    # ---------------- coverage
    cov = {}
    for prop in ("kills", "hs"):
        s = R[R.prop == prop]
        cov[prop] = {"rows": int(len(s)), "matches": int(s.match.nunique()), "MB-1": float(s.mb1_def.mean()),
                     "F-L10": float((s.n10 > 0).mean()), "H-core": float((s.nh > 0).mean())}
    res["coverage"] = cov
    res["team_ids_per_match"] = dict(Counter(len({p["team_id"] for p in pool if p["match"] == m}) for m in {p["match"] for p in pool}))
    res["rows_team_id_missing"] = int(R.team_id.isna().sum())
    json.dump(res, open(os.path.join(HERE, "checks.json"), "w"), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
