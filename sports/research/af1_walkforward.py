"""af-1: NFL vacated-opportunity factor (sports/research/af1_vacated_PREREG.md) - A14 harness, frozen before scoring.

usage: python -m sports.research.af1_walkforward <history_ds1.db> [out.json]

Research only: nothing here is imported by the live service and nothing changes a grade.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from ..model import datasets, dists, evaluate, featurize, forward, model, study
from ..model.shadow import _ref_lines
from .wx3_walkforward import SEASONS, cluster_boot, fit_arm, holm

RESULTS = Path(__file__).resolve().parent / "results" / "af1_nfl.json"
HALF = 4.0
ROT_GAMES = 3
TESTS = [("af.vac_car", "rush_att", +1), ("af.vac_car", "rush_yds", +1), ("af.vac_tgt", "rec", +1),
         ("af.vac_tgt", "rec_yds", +1), ("af.qb_out", "pass_yds", 0)]


def add_features(df):
    """af.vac_car / af.vac_tgt / af.qb_out per row (PREREG 2) from played rows only; prior games only."""
    n = len(df)
    team, gid, pid = (np.asarray(df[c]) for c in ("team", "game_id", "player_id"))
    ts = np.asarray(df["ts"], float)
    car, tgt, pa = (np.nan_to_num(np.asarray(df[c], float)) for c in ("carries", "targets", "pass_att"))
    is_up = np.asarray(df["is_up"], float) == 1 if "is_up" in df else np.zeros(n, bool)
    by = {}
    for i in range(n):
        if not is_up[i]:
            by.setdefault((team[i], gid[i]), []).append(i)
    games = sorted(by, key=lambda k: (k[0], ts[by[k][0]], k[1]))
    dec = 0.5 ** (1.0 / HALF)
    vc, vt, qo = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.nan)
    cur, k, last, S, W = None, 0, {}, {}, {}
    for tm, g in games:
        if tm != cur:
            cur, k, last, S, W = tm, 0, {}, {}, {}
        rows = by[(tm, g)]
        here = {pid[i] for i in rows}

        def ew(p):
            w = W.get(p, 0.0)
            return S[p] / w if w > 0 else np.zeros(3)
        rot = [p for p, lk in last.items() if k - lk <= ROT_GAMES]
        absent = [p for p in rot if p not in here]
        vals = {p: ew(p) for p in set(rot) | here}
        nonqb = {p for p, v in vals.items() if v[2] < 5.0}
        a_car = sum(vals[p][0] for p in absent if p in nonqb)
        a_tgt = sum(vals[p][1] for p in absent if p in nonqb)
        h_car = sum(vals[p][0] for p in here if p in nonqb)
        h_tgt = sum(vals[p][1] for p in here if p in nonqb)
        qbs = [(vals[p][2], p) for p in set(rot) | here if vals[p][2] >= 20.0]
        q_out = 0.0
        if qbs:
            top = max(qbs, key=lambda z: (z[0], str(z[1])))[1]
            q_out = float(top not in here)
        x_car = a_car / (a_car + h_car) if a_car + h_car > 0 else np.nan
        x_tgt = a_tgt / (a_tgt + h_tgt) if a_tgt + h_tgt > 0 else np.nan
        for i in rows:
            vc[i], vt[i] = x_car, x_tgt
            qo[i] = 0.0 if (qbs and pid[i] == max(qbs, key=lambda z: (z[0], str(z[1])))[1]) else q_out
        if k == 0:                                     # a team's first game: no prior roster -> unknown
            for i in rows:
                vc[i] = vt[i] = qo[i] = np.nan
        for i in rows:
            p = pid[i]
            S[p] = S.get(p, np.zeros(3)) * dec + np.array([car[i], tgt[i], pa[i]])
            W[p] = W.get(p, 0.0) * dec + 1.0
            last[p] = k
        k += 1
    df["F_af.vac_car"], df["F_af.vac_tgt"], df["F_af.qb_out"] = vc, vt, qo


def main(argv):
    db = argv[0]
    out = Path(argv[1]) if len(argv) > 1 else RESULTS
    hcon = datasets.connect(db, read_only=True)
    sm1 = forward.load_artifact("nfl")
    frames = {}
    res = {"register": "sports/research/af1_vacated_PREREG.md", "sm1": sm1["sha"], "history": Path(db).name, "tests": {}}
    for feat, mk, sign in TESTS:
        a1 = sm1["markets"][mk]
        hl = tuple(a1["half_lives"])
        if hl not in frames:
            frames.clear()
            df = study._nfl_fill(featurize.nfl_frame(hcon, h_opp=hl[0]))
            add_features(df)
            frames[hl] = df
        df = frames[hl]
        base_feats = list(a1["features"])
        el = model.eligible(df, mk) & np.isfinite(df.f(f"y_{mk}"))
        start = np.asarray(df["start_utc"]).astype(str)
        season = np.asarray(df["season"]).astype(int)
        regular = np.asarray(df["season_type"]).astype(str) == "regular"
        lo, ks = dists.grid(mk)
        D, LL, G, NZ, HB, HC, folds = [], [], [], [], [], [], {}
        for S in SEASONS:
            te_m = el & (season == S) & regular
            if not te_m.any():
                continue
            first = min(start[te_m])
            tr_m = el & (start < first)
            tr, te = study.sub(df, tr_m), study.sub(df, te_m)
            _, pb, mub = fit_arm(mk, hl, a1["family"], base_feats, tr, te)
            fc, pc, muc = fit_arm(mk, hl, a1["family"], base_feats + [feat], tr, te)
            y = np.asarray(te[f"y_{mk}"], float)
            lref = _ref_lines(df, mk, np.flatnonzero(te_m))
            sb, sc = evaluate.scores(pb, lo, y, mub, lref), evaluate.scores(pc, lo, y, muc, lref)
            d = sc["crps"] - sb["crps"]
            ll = sc["logloss_ref"] - sb["logloss_ref"]
            games = np.asarray(te["game_id"]).astype(str)
            x = np.asarray(te["F_" + feat], float)
            nz = np.isfinite(x) & (x > 0)
            hit_b = ((sb["p_over_ref"] > 0.5) == (sb["hit_ref"] == 1)).astype(float)
            hit_c = ((sc["p_over_ref"] > 0.5) == (sc["hit_ref"] == 1)).astype(float)
            ci = 1 + sum(1 + int(fc.stats[c]["ind"]) for c in ["F_" + b for b in base_feats])
            folds[str(S)] = {"train_rows": int(tr_m.sum()), "test_rows": int(te_m.sum()),
                             "test_games": int(len(np.unique(games))), "rows_feature_nonzero": int(nz.sum()),
                             "crps_diff": float(np.nanmean(d)), "logloss_ref_diff": float(np.nanmean(ll)),
                             "beta_std": float(fc.beta[ci]),
                             "crps_diff_nonzero_rows": float(np.nanmean(d[nz])) if nz.any() else None}
            print(f"{feat} {mk} {S}: {folds[str(S)]}", flush=True)
            for acc, v in ((D, d), (LL, ll), (G, games), (NZ, nz), (HB, hit_b), (HC, hit_c)):
                acc.append(v)
        D, LL, G, NZ, HB, HC = map(np.concatenate, (D, LL, G, NZ, HB, HC))
        m, ci95, p_lo = cluster_boot(D, G)
        mnz, cinz, _ = cluster_boot(D[NZ], G[NZ]) if NZ.any() else (None, None, None)
        hd, hci, _ = cluster_boot(HC - HB, G)
        hdn, hcin, _ = cluster_boot((HC - HB)[NZ], G[NZ]) if NZ.any() else (None, None, None)
        betas = [f["beta_std"] for f in folds.values()]
        sign_ok = all(b * sign > 0 for b in betas) if sign else (all(b > 0 for b in betas) or all(b < 0 for b in betas))
        res["tests"][f"{feat}|{mk}"] = {
            "feature": feat, "market": mk, "hypothesised_sign": sign, "folds": folds,
            "pooled_crps_diff": m, "ci95_game": ci95, "p_one_sided": p_lo,
            "pooled_logloss_ref_diff": float(np.nanmean(LL)),
            "folds_crps_better": int(sum(f["crps_diff"] < 0 for f in folds.values())),
            "sign_ok_every_fold": bool(sign_ok), "nonzero_rows": int(NZ.sum()),
            "crps_diff_nonzero_rows": mnz, "ci95_nonzero_rows": cinz,
            "ref_hit_base": float(HB.mean()), "ref_hit_cand": float(HC.mean()), "ref_hit_diff": hd, "ref_hit_ci": hci,
            "ref_hit_diff_nonzero_rows": hdn, "ref_hit_ci_nonzero_rows": hcin}
    keys = list(res["tests"])
    adj = holm(np.array([res["tests"][k]["p_one_sided"] for k in keys]))
    for k, a in zip(keys, adj):
        t = res["tests"][k]
        t["p_holm"] = float(a)
        crit = {"a_holm_p_below_0_05": bool(a < 0.05), "b_logloss_not_worse": t["pooled_logloss_ref_diff"] <= 0,
                "c_better_in_3_of_4_folds": t["folds_crps_better"] >= 3, "d_sign_every_fold": t["sign_ok_every_fold"]}
        t["criteria"], t["passed"] = crit, bool(all(crit.values()))
    out.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    for k in keys:
        t = res["tests"][k]
        print(f"{k:22s} crps {t['pooled_crps_diff']:+.4f} {t['ci95_game']} p_holm {t['p_holm']:.3f} "
              f"ll {t['pooled_logloss_ref_diff']:+.5f} folds {t['folds_crps_better']}/4 sign {t['sign_ok_every_fold']} "
              f"hit {t['ref_hit_diff']:+.4f} {t['ref_hit_ci']} nz {t['nonzero_rows']} -> {'PASS' if t['passed'] else 'fail'}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
