"""cs2-balance-1220 step 3 (PREREG section 9): fit on TRAIN only (2025-11-01 .. 2026-06-30). Reads the masked loader: VALID /
TEST outcomes are NaN here. Writes fit_choice.json (kappa, alpha, g, tau per candidate, TRAIN MAEs over each grid)."""
from __future__ import annotations

import json
import math
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cands  # noqa: E402
import data  # noqa: E402


def frame(unmask=False):
    F = pd.read_pickle(os.path.join(data.DATA, "feats_A.pkl"))
    S = data.load_hist(unmask=unmask)[["matchid", "playerid", "y", "hs12"]]
    return F.merge(S, on=["matchid", "playerid"], how="left", validate="one_to_one")


def mb1_lam(F, kappa, alpha):
    m = kappa * F.R12 / (F.S_A + F.S_B)
    return np.where(F.mb1_def, F.lam * m ** alpha, F.lam)


def blend_lam(F, x, n, tau):
    if math.isinf(tau):
        return F.lam.to_numpy()
    w = F[n] / (F[n] + tau)
    out = F.lam + w * (F[x] - F.lam)
    return np.where(F[n] > 0, out, F.lam)


def main():
    F = frame(unmask=False)
    T = F[F.split == "TRAIN"]
    assert T.y.notna().all() and F[F.split != "TRAIN"].y.isna().all(), "masking broken"
    out = {"train_rows": int(len(T)), "train_matches": int(T.matchid.nunique()), "live_train_mae": float(np.abs(T.y - T.lam).mean())}
    # MB-1: kappa over TRAIN MB-1-defined matches
    D = T[T.mb1_def]
    per = D.groupby("matchid").agg(Y=("y", "sum"), R12=("R12", "first"))
    kappa = float(per.Y.sum() / per.R12.sum())
    grid = {}
    for a in cands.ALPHAS:
        grid[str(a)] = float(np.abs(T.y - mb1_lam(T, kappa, a)).mean())
    best = min(cands.ALPHAS, key=lambda a: (round(grid[str(a)], 12), a))      # tie -> smaller alpha
    g = float(D.y.sum() / D.lam.sum())
    l0 = np.where(T.mb1_def, T.lam * g, T.lam)
    out["MB-1"] = {"kappa": kappa, "alpha": best, "train_mae_by_alpha": grid, "train_matches_defined": int(len(per)),
                   "train_rows_defined": int(len(D))}
    out["L0"] = {"g": g, "train_mae": float(np.abs(T.y - l0).mean())}
    for name, x, n in (("F-L10", "l10", "n10"), ("H-core", "hcore", "nh")):
        gr = {}
        for tau in cands.TAUS:
            gr["inf" if math.isinf(tau) else str(tau)] = float(np.abs(T.y - blend_lam(T, x, n, tau)).mean())
        key = lambda tau: (round(gr["inf" if math.isinf(tau) else str(tau)], 12), -tau)      # tie -> larger tau
        bt = min(cands.TAUS, key=key)
        out[name] = {"tau": "inf" if math.isinf(bt) else bt, "train_mae_by_tau": gr,
                     "train_rows_defined": int((T[n] > 0).sum())}
    json.dump(out, open(os.path.join(HERE, "fit_choice.json"), "w"), indent=1)
    print(json.dumps({k: (v if not isinstance(v, dict) else {kk: vv for kk, vv in v.items() if "by" not in kk}) for k, v in out.items()}, indent=1))


if __name__ == "__main__":
    main()
