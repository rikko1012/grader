"""cs2-balance-1220: candidate inputs for the history rows (evaluation A). Reads no outcome of the row itself: L10 / H-core come
from HLTV history strictly before the match day; MB-1's structure from the rows' cm-2 inputs (team rounds history, lambdas).

    python feats.py           -> DATA/feats_A.pkl  (one row per A row: matchid, playerid, l10, n10, hcore, nh, mb1 fields)"""
from __future__ import annotations

import os
import sys
import time

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cands  # noqa: E402
import data  # noqa: E402


def a_rows(S):
    """Evaluation A population: cm-2 lambda present and both Map 1 and Map 2 played (k1, k2 present; 'both' is computed by
    load_hist before masking)."""
    return S[S.lam.notna() & S.both].reset_index(drop=True)


def mb1_structure(A):
    """Per A row: mb1_def (5 + 5 A rows, the two teams each other's opponent), R12, S_own, S_opp, both-docked stratum."""
    A = A.copy()
    A["mb1_def"] = False
    for c in ("R12", "S_A", "S_B", "trpm_A", "trpm_B", "m_ratio_live"):
        A[c] = np.nan
    A["docked"] = ""
    g = A.groupby(["matchid", "teamid"])
    cnt = g.size()
    first = g.first()
    lam_sum = g.lam.sum()
    for m, sub in A.groupby("matchid").groups.items():
        teams = A.loc[sub, "teamid"].unique()
        if len(teams) != 2:
            continue
        ta, tb = int(teams[0]), int(teams[1])
        if cnt.get((m, ta), 0) != 5 or cnt.get((m, tb), 0) != 5:
            continue
        fa, fb = first.loc[(m, ta)], first.loc[(m, tb)]
        if int(fa.oppid) != tb or int(fb.oppid) != ta:
            continue
        pa, pb = cands.trpm(fa.t1r, fa.t1w), cands.trpm(fb.t1r, fb.t1w)
        R12 = pa + pb
        sa, sb = lam_sum.loc[(m, ta)], lam_sum.loc[(m, tb)]
        da, db = fa.dup, fb.dup          # D applied to team A's players = opponent B's refit D (cm-2 input dup)
        nd = int((da < 1) if np.isfinite(da) else 0) + int((db < 1) if np.isfinite(db) else 0)
        st = {2: "both", 1: "one", 0: "neither"}[nd]
        for i in sub:
            own = int(A.at[i, "teamid"]) == ta
            A.at[i, "mb1_def"] = True
            A.at[i, "R12"] = R12
            A.at[i, "S_A"] = sa if own else sb
            A.at[i, "S_B"] = sb if own else sa
            A.at[i, "trpm_A"] = pa if own else pb
            A.at[i, "trpm_B"] = pb if own else pa
            A.at[i, "docked"] = st
    return A


def main():
    t0 = time.time()
    S = data.load_hist(unmask=False)
    A = a_rows(S)
    print("A rows", len(A), A.split.value_counts().to_dict(), flush=True)
    A = mb1_structure(A)
    print("MB-1 defined rows", int(A.mb1_def.sum()), "matches", A[A.mb1_def].matchid.nunique(), time.time() - t0, flush=True)
    h = pd.read_pickle(os.path.join(data.DATA, "hist_maps.pkl"))
    H = cands.Hist(h)
    print("hist index", time.time() - t0, flush=True)
    l10, n10, hc, nh = [], [], [], []
    for i, (p, o, d, lan) in enumerate(zip(A.playerid.values, A.oppid.values, A.day.values, A.lan.values)):
        lan_ = None if lan is None or (isinstance(lan, float) and np.isnan(lan)) else bool(lan)
        a, n = H.l10([int(p)], int(d), lan_)
        b, m = H.hcore([int(p)], int(o), int(d))
        l10.append(a); n10.append(n); hc.append(b); nh.append(m)
        if i % 20000 == 0:
            print("feats", i, len(A), round(time.time() - t0), flush=True)
    A["l10"] = np.array(l10, dtype=float)
    A["n10"] = n10
    A["hcore"] = np.array(hc, dtype=float)
    A["nh"] = nh
    keep = ["matchid", "playerid", "teamid", "oppid", "day", "lan", "split", "lam", "hsr", "t1r", "t1w", "t2r", "t2w", "dup",
            "mb1_def", "R12", "S_A", "S_B", "trpm_A", "trpm_B", "docked", "l10", "n10", "hcore", "nh"]
    A[keep].to_pickle(os.path.join(data.DATA, "feats_A.pkl"))
    print("done", time.time() - t0, {"l10_def": float((A.n10 > 0).mean()), "hcore_def": float((A.nh > 0).mean())}, flush=True)


if __name__ == "__main__":
    main()
