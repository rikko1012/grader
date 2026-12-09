"""Scorer for proj-upgrade-1209 (frozen with PREREG.md). Usage:
    python -B score.py fit           # FIT window only (w selection + development evidence); TEST stays masked
    python -B score.py test          # TEST window, w frozen from the FIT run's output (fit_choice.json)
"""
import json
import os
import sys

sys.dont_write_bytecode = True
import numpy as np  # noqa: E402
import pu_data as P  # noqa: E402
import cands as C  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
B = 2000
SEED = 20261209
ELIGIBLE = {"SH": ("kills", "SHp"), "HK": ("hs", "HKp")}
DIAG = {"TT": ("kills", None)}
W_GRID = (0.5, 1.0)
SPLIT_HALF = "2026-12-01"


def won(side, r):
    return (side == "More" and r["actual"] > r["line"]) or (side == "Less" and r["actual"] < r["line"])


def boot(rows, f):
    """match-clustered bootstrap of mean(f(row)) -> (point, lo95, hi95, one-sided p of <= 0)"""
    by = {}
    for r in rows:
        by.setdefault(r["match"], []).append(f(r))
    keys = sorted(by)
    sums = np.array([sum(by[k]) for k in keys], float)
    ns = np.array([len(by[k]) for k in keys], float)
    pt = sums.sum() / ns.sum()
    rng = np.random.default_rng(SEED)
    idx = rng.integers(0, len(keys), size=(B, len(keys)))
    d = sums[idx].sum(1) / ns[idx].sum(1)
    return pt, float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5)), float((d <= 0).mean())


def evaluate(pop, cand, key, w):
    """paired evaluation on the prop's full graded population; rows without the candidate keep the live side."""
    sides = {}
    for r in pop:
        c = cand.get(r["id"], {}).get(key)
        sides[r["id"]] = C.cand_side(r, C.blend(r["lam"], c, w)) if c is not None else r["pick"]
    live_hit = [won(r["pick"], r) for r in pop]
    cand_hit = [won(sides[r["id"]], r) for r in pop]
    n = len(pop)
    pt, lo, hi, p = boot(pop, lambda r: float(won(sides[r["id"]], r)) - float(won(r["pick"], r)))

    def side_rate(sidefn, s):
        xs = [won(sidefn(r), r) for r in pop if sidefn(r) == s]
        return (100 * sum(xs) / len(xs) if xs else float("nan")), len(xs)
    lo_o, n_lo = side_rate(lambda r: r["pick"], "More")
    lo_u, n_lu = side_rate(lambda r: r["pick"], "Less")
    co_o, n_co = side_rate(lambda r: sides[r["id"]], "More")
    co_u, n_cu = side_rate(lambda r: sides[r["id"]], "Less")
    flips = [r for r in pop if sides[r["id"]] != r["pick"]]
    halves = {}
    for h, sel in (("H1", lambda r: r["day"] < SPLIT_HALF), ("H2", lambda r: r["day"] >= SPLIT_HALF)):
        sub = [r for r in pop if sel(r)]
        if sub:
            halves[h] = round(100 * (sum(won(sides[r["id"]], r) for r in sub) - sum(won(r["pick"], r) for r in sub)) / len(sub), 2)
    staked = [r for r in pop if r["units"] > 0]
    st = boot(staked, lambda r: float(won(sides[r["id"]], r)) - float(won(r["pick"], r))) if staked else None
    covered = [r for r in pop if key in cand.get(r["id"], {})]
    mae = None
    if covered:
        lam_c = {r["id"]: C.blend(r["lam"], cand[r["id"]][key], w) for r in covered}
        mae = {"rows": len(covered),
               "live": round(float(np.mean([abs(r["lam"] - r["actual"]) for r in covered])), 3),
               "cand": round(float(np.mean([abs(lam_c[r["id"]] - r["actual"]) for r in covered])), 3),
               "line": round(float(np.mean([abs(r["line"] - r["actual"]) for r in covered])), 3)}
        md = boot(covered, lambda r: abs(lam_c[r["id"]] - r["actual"]) - abs(r["lam"] - r["actual"]))
        mae["cand_minus_live"] = [round(md[0], 3), round(md[1], 3), round(md[2], 3)]
    return {
        "key": key, "w": w, "graded": n, "matches": len({r["match"] for r in pop}), "covered": len(covered),
        "live_hit": round(100 * sum(live_hit) / n, 2), "cand_hit": round(100 * sum(cand_hit) / n, 2),
        "diff_pts": round(100 * pt, 2), "ci95": [round(100 * lo, 2), round(100 * hi, 2)], "p_one_sided": round(p, 4),
        "live_over": [round(lo_o, 2), n_lo], "live_under": [round(lo_u, 2), n_lu],
        "cand_over": [round(co_o, 2), n_co], "cand_under": [round(co_u, 2), n_cu],
        "live_over_share": round(100 * n_lo / n, 1), "cand_over_share": round(100 * n_co / n, 1),
        "flips": len(flips), "flip_to_over": sum(1 for r in flips if sides[r["id"]] == "More"),
        "flips_live_hit": round(100 * sum(won(r["pick"], r) for r in flips) / len(flips), 2) if flips else None,
        "flips_cand_hit": round(100 * sum(won(sides[r["id"]], r) for r in flips) / len(flips), 2) if flips else None,
        "halves_diff_pts": halves,
        "staked": None if st is None else {"rows": len(staked), "diff_pts": round(100 * st[0], 2),
                                           "ci95": [round(100 * st[1], 2), round(100 * st[2], 2)]},
        "mae_covered": mae,
    }


def pop_of(rows, split, prop):
    return [r for r in P.graded(rows) if r["split"] == split and r["prop"] == prop]


def main(mode):
    rows = P.load(unmask=(mode == "test"))
    cand = C.compute(rows)
    out = {"mode": mode, "raw_sha": P.RAW_SHA, "results": {}}
    if mode == "fit":
        choice = {}
        for key, (prop, plc) in {**ELIGIBLE, **DIAG}.items():
            pop = pop_of(rows, "FIT", prop)
            res = [evaluate(pop, cand, key, w) for w in W_GRID]
            best = max(res, key=lambda x: (x["diff_pts"], x["w"]))       # ties -> the larger w (fewer free choices)
            choice[key] = best["w"]
            out["results"][key] = res
            if plc:
                out["results"][plc] = [evaluate(pop, cand, plc, w) for w in W_GRID]
        out["choice"] = choice
        json.dump(choice, open(os.path.join(HERE, "fit_choice.json"), "w"), indent=1)
    else:
        choice = json.load(open(os.path.join(HERE, "fit_choice.json")))
        for key, (prop, plc) in {**ELIGIBLE, **DIAG}.items():
            pop = pop_of(rows, "TEST", prop)
            out["results"][key] = evaluate(pop, cand, key, choice[key])
            out["results"][key + "_w1"] = evaluate(pop, cand, key, 1.0)
            if plc:
                out["results"][plc] = evaluate(pop, cand, plc, choice[key])
        # Holm over the eligible family
        ps = sorted((out["results"][k]["p_one_sided"], k) for k in ELIGIBLE)
        holm, m = {}, len(ps)
        for i, (p, k) in enumerate(ps):
            holm[k] = min(1.0, max([(m - j) * ps[j][0] for j in range(i + 1)]))
        out["holm_p"] = holm
        verdict = {}
        fit = json.load(open(os.path.join(HERE, "results_fit.json")))["results"]
        for k, (prop, plc) in ELIGIBLE.items():
            r, pl = out["results"][k], out["results"][plc]
            fit_at_w = next(x for x in fit[k] if x["w"] == choice[k])
            gates = {
                "G0_fit_diff_gt_0": fit_at_w["diff_pts"] > 0,
                "G1_ci_above_0": r["ci95"][0] > 0,
                "G2_holm_p_lt_0.05": holm[k] < 0.05,
                "G3_over_hit_not_lower": r["cand_over"][0] >= r["live_over"][0],
                "G3_under_hit_not_lower": r["cand_under"][0] >= r["live_under"][0],
                "G4_graded_unchanged": True,
                "G5_over_share_within_3": abs(r["cand_over_share"] - 50) <= abs(r["live_over_share"] - 50) + 3,
                "G6_both_halves_ge_0": all(v >= 0 for v in r["halves_diff_pts"].values()),
                "G7_beats_placebo": r["diff_pts"] > pl["diff_pts"],
            }
            gates = {g: bool(v) for g, v in gates.items()}   # post-freeze fix: numpy bool -> JSON (serialization only)
            verdict[k] = {"pass": all(gates.values()), "gates": gates}
        out["verdict"] = verdict
    path = os.path.join(HERE, f"results_{mode}.json")
    json.dump(out, open(path, "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
