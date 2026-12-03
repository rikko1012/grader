"""Re-plan after the review - applies REPLAN_RULE.md (sha256 in REPLAN_RULE.sha256, written before this ran).
DEVELOPMENT ONLY (snap_1128; D2 already used this window). Output: replan_dev.json, replan_dev.out.txt"""
import json, math
from datetime import date
import numpy as np
import devlib as L
import cr1

OUT = "C:/Users/tikic/cs2_scout_ops/logs/model_1203/cs2"
rows, _ = L.load()
for r in rows:
    have_ids = r.get("opp_id") is not None and r.get("team_id") is not None
    r["d"] = cr1.direction(r.get("own_rank"), r.get("opp_rank"), have_ids, r.get("rank_stale_days") is not None)
    r["mkt"] = r.get("odds_source") is not None and r.get("p_win") is not None
    r["e"] = min(max(r["actual"] / r["lam"] - 1, -1.0), 2.0) if r["lam"] and r["lam"] > 0 else None
P = [r for r in rows if r["src"] == cr1.ROUTE and r["e"] is not None]
fit = [r for r in P if r["half"] == "early"]; test = [r for r in P if r["half"] == "late"]
f3 = lambda t: "-" if t is None else f"{t[0]:+.4f} [{t[1]:+.4f}, {t[2]:+.4f}]"
rep = {"DEVELOPMENT_ONLY": True, "rule": "REPLAN_RULE.md", "n_perf2": len(P), "n_fit": len(fit), "n_test": len(test)}
lines = []


def ols(S, cols):
    X = np.column_stack([np.ones(len(S))] + [np.array([c(r) for r in S], float) for c in cols]); y = np.array([r["e"] for r in S])
    return np.linalg.lstsq(X, y, rcond=None)[0]


def ols_boot(S, cols, k):
    """match-clustered bootstrap CI of coefficient k (weighted normal equations per draw)."""
    X = np.column_stack([np.ones(len(S))] + [np.array([c(r) for r in S], float) for c in cols]); y = np.array([r["e"] for r in S])
    bt = L.Boot([r["event"] for r in S], B=2000)
    pt = float(np.linalg.lstsq(X, y, rcond=None)[0][k]); vals = []
    for W in bt.weights():
        for w in W.astype(float):
            XtW = X.T * w
            vals.append(np.linalg.solve(XtW @ X, XtW @ y)[k])
    return [pt, float(np.quantile(vals, .025)), float(np.quantile(vals, .975))]


# ---- rule 1: O1 partial effect given the market (perf-2 rows with a market price, all dev) ----
M = [r for r in P if r["mkt"]]
b_d_alone = ols_boot(M, [lambda r: r["d"]], 1)
b_d_given = ols_boot(M, [lambda r: r["d"], lambda r: r["p_win"] - 0.5], 1)
c_given = ols_boot(M, [lambda r: r["d"], lambda r: r["p_win"] - 0.5], 2)
corr = float(np.corrcoef([r["d"] for r in M], [r["p_win"] for r in M])[0, 1])
rep["O1_partial"] = {"n_rows": len(M), "n_matches": len({r["event"] for r in M}), "B_d_alone": b_d_alone,
                     "B_d_given_market": b_d_given, "C_market_given_d": c_given, "corr_d_pwin": corr}
lines.append(f"O1 partial (perf-2 rows with a market, all dev; {len(M)} props / {rep['O1_partial']['n_matches']} matches): "
             f"B(d alone) {f3(b_d_alone)}  B(d | market) {f3(b_d_given)}  C(market | d) {f3(c_given)}  corr {corr:.2f}")


def power(S, lam2):
    D = {}
    for r, x in zip(S, lam2):
        D.setdefault(r["event"], [0.0, 0])
        D[r["event"]][0] += abs(x - r["actual"]) - abs(r["lam"] - r["actual"]); D[r["event"]][1] += 1
    dm = np.array([v[0] for v in D.values()]); nm = np.array([v[1] for v in D.values()])
    delta = dm.sum() / nm.sum(); nbar = nm.mean(); sd = float(np.std(dm - delta * nm, ddof=1))
    need = math.ceil(((1.96 + 0.84) * sd / (abs(delta) * nbar)) ** 2) if delta else None
    return {"effect": float(delta), "props_per_match": float(nbar), "sd_match": sd, "matches_80pct": need}


def reach(S):
    days = (max(date.fromisoformat(r["start"][:10]) for r in S) - date.fromisoformat(L.SPLIT)).days + 1
    per_day = len({r["event"] for r in S}) / days
    return {"test_days": days, "matches_per_day": per_day, "R_180d": per_day * 180}


def paired(S, lam2):
    bt = L.Boot([r["event"] for r in S], B=2000); act = np.array([r["actual"] for r in S]); lam = np.array([r["lam"] for r in S])
    allm = np.ones(len(S), bool)
    return bt.run(L.wmean(np.abs(np.asarray(lam2) - act) - np.abs(lam - act), allm))


def side_view(S, lam2):
    side = [cr1.side_after(r["side_model"], r["lam"], x, r["line"]) for r, x in zip(S, lam2)]
    hit = np.array([np.nan if r["outcome"] == "push" else float(s == r["outcome"]) for r, s in zip(S, side)])
    live = np.array([np.nan if r["outcome"] == "push" else float(r["side_model"] == r["outcome"]) for r in S])
    m = np.isfinite(hit) & np.isfinite(live)
    bt = L.Boot([r["event"] for r in S], B=2000)
    fl = np.array([s != r["side_model"] for r, s in zip(S, side)])
    return {"paired_hit_diff": bt.run(L.wmean(hit - live, m)), "flips": int(fl.sum()),
            "flips_hit": float(np.nanmean(hit[fl])) if fl.any() else None}


# O1 power on its own eligible TEST population (B fitted on the fit window, as s3)
B1 = cr1.fit_b(fit)[0]
o1_lam = [r["lam"] * (1 + B1 * r["d"]) for r in test]
rep["O1_test"] = {"B_fit": B1, "power": power(test, o1_lam), "reach": reach(test),
                  "power_map1": power([r for r in test if r["scope"] == "1"], [x for r, x in zip(test, o1_lam) if r["scope"] == "1"])}
lines.append(f"O1 TEST: B {B1:.4f} power {rep['O1_test']['power']} reach {rep['O1_test']['reach']} Map1 {rep['O1_test']['power_map1']}")
o1_drop_partial = b_d_given[1] <= 0 <= b_d_given[2]
o1_drop_power = (rep["O1_test"]["power"]["matches_80pct"] or 10 ** 9) > rep["O1_test"]["reach"]["R_180d"]
rep["O1_decision"] = {"dropped_rule1_partial_CI_includes_0": o1_drop_partial, "dropped_rule1_power": o1_drop_power,
                      "DROPPED": o1_drop_partial or o1_drop_power}

# ---- rule 2: O2 market multiplier on perf-2 ----
fitM = [r for r in fit if r["mkt"]]; testM = [r for r in test if r["mkt"]]
xs = np.array([r["p_win"] - 0.5 for r in fitM]); es = np.array([r["e"] for r in fitM])
C = float(((xs - xs.mean()) * (es - es.mean())).sum() / ((xs - xs.mean()) ** 2).sum())
o2 = [r["lam"] * (1 + C * (r["p_win"] - 0.5)) for r in testM]
pl = [r["lam"] * (1 + C * cr1.placebo_sign(r["event"], r.get("team")) * abs(r["p_win"] - 0.5)) for r in testM]
a = paired(testM, o2); c = paired(testM, pl); pw = power(testM, o2); R2 = reach(testM)
rep["O2_test"] = {"C_fit": C, "n_fit": len(fitM), "n_test_props": len(testM), "n_test_matches": len({r["event"] for r in testM}),
                  "paired_MAE": a, "placebo_paired_MAE": c, "power": pw, "reach": R2, "side": side_view(testM, o2)}
T1 = [(r, x) for r, x in zip(testM, o2) if r["scope"] == "1"]
if len(T1) >= 60:
    rep["O2_test"]["map1"] = {"n": len(T1), "paired_MAE": paired([t[0] for t in T1], [t[1] for t in T1]),
                              "power": power([t[0] for t in T1], [t[1] for t in T1])}
ok_a = a[0] < 0; ok_b = (pw["matches_80pct"] or 10 ** 9) <= R2["R_180d"]; ok_c = not (c[0] < a[0])
rep["O2_decision"] = {"a_point_below_0": ok_a, "b_power_within_reach": ok_b, "c_placebo_not_better": ok_c,
                      "REGISTRABLE": ok_a and ok_b and ok_c}
if rep["O2_decision"]["REGISTRABLE"]:
    allM = [r for r in P if r["mkt"]]
    xa = np.array([r["p_win"] - 0.5 for r in allM]); ea = np.array([r["e"] for r in allM])
    rep["O2_decision"]["C_frozen_all_dev"] = float(((xa - xa.mean()) * (ea - ea.mean())).sum() / ((xa - xa.mean()) ** 2).sum())
rep["DECISION"] = ("O2 registrable" if rep["O2_decision"]["REGISTRABLE"] else
                   ("O3 drop - no registrable candidate" if rep["O1_decision"]["DROPPED"] else "O1 kept"))
lines.append(f"O2 TEST: C {C:.4f} (fit {len(fitM)}) props {len(testM)} matches {rep['O2_test']['n_test_matches']} "
             f"dMAE {f3(a)} placebo {f3(c)} power {pw} reach {R2} side {rep['O2_test']['side']} map1 {rep['O2_test'].get('map1')}")
lines.append(f"O1 decision {rep['O1_decision']}  O2 decision {rep['O2_decision']}  => {rep['DECISION']}")
json.dump(rep, open(f"{OUT}/replan_dev.json", "w"), indent=1)
open(f"{OUT}/replan_dev.out.txt", "w").write("DEVELOPMENT ONLY - rule REPLAN_RULE.md (hashed before this ran)\n" + "\n".join(lines) + "\n")
print("\n".join(lines))
