"""cs2-balance-1220 step 4 (PREREG section 9): the single scoring run. Unmasks, scores A (TRAIN for reference, VALID, TEST, the
H-core sub-block) and B (real-line holdout) with the TRAIN fit in fit_choice.json (sha256 checked against fit_choice.sha256), applies
the frozen gates (section 7) and writes results.json and RESULTS.md.

Bootstrap: match-grouped (HLTV match id in A, canonical match in B), 2,000 resamples, clusters sorted, percentile 95% intervals.
For each population a fresh numpy.random.default_rng(20261220) draws the 2,000 cluster resamples ONCE; every metric of that population
(all candidates, all sides) is computed on the same draws (paired). One-sided p (A) = share of draws with dMAE >= 0; (B) = share of
draws with hit difference <= 0. A p of 0 means no draw reached the null side (p < 1/2000); Holm (family of 3: MB-1, F-L10, H-core)
is applied to it as 0."""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from collections import Counter

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cands  # noqa: E402
import data  # noqa: E402
import fit as fitmod  # noqa: E402
import sides  # noqa: E402

SEED, NB = 20261220, 2000
FAM = ("MB-1", "F-L10", "H-core")
CANDS = ("MB-1", "L0", "F-L10", "H-core")


class Boot:
    def __init__(self, clusters):
        u, inv = np.unique(np.asarray(clusters), return_inverse=True)
        self.inv, self.nc = inv, len(u)
        rng = np.random.default_rng(SEED)
        self.idx = rng.integers(0, self.nc, (NB, self.nc))
        self.cnt_all = np.bincount(inv, minlength=self.nc).astype(float)

    def sums(self, v, mask=None):
        v = np.asarray(v, float)
        if mask is not None:
            v = np.where(mask, v, 0.0)
        return np.bincount(self.inv, weights=v, minlength=self.nc)

    def ratio(self, num, den):
        """point, lo, hi and the draws of sum(num)/sum(den) (num, den per row)."""
        sn, sd = self.sums(num), self.sums(den)
        pt = sn.sum() / sd.sum() if sd.sum() else float("nan")
        bn, bd = sn[self.idx].sum(1), sd[self.idx].sum(1)
        with np.errstate(invalid="ignore", divide="ignore"):
            dr = bn / bd
        return pt, float(np.nanpercentile(dr, 2.5)), float(np.nanpercentile(dr, 97.5)), dr

    def mean(self, v, mask=None):
        m = np.ones(len(v), bool) if mask is None else np.asarray(mask, bool)
        return self.ratio(np.where(m, v, 0.0), m.astype(float))


def ci(t):
    return {"est": float(t[0]), "lo": t[1], "hi": t[2]}


def holm(ps):
    """ps: {name: p} -> adjusted {name: p} (step-down, monotone)."""
    items = sorted(ps.items(), key=lambda kv: kv[1])
    m = len(items)
    out, run = {}, 0.0
    for i, (k, p) in enumerate(items):
        run = max(run, min(1.0, (m - i) * p))
        out[k] = run
    return out


# ------------------------------------------------------------------------------------------------ A
def cand_lam(F, name, fc):
    if name == "live":
        return F.lam.to_numpy()
    if name == "MB-1":
        return fitmod.mb1_lam(F, fc["MB-1"]["kappa"], fc["MB-1"]["alpha"])
    if name == "L0":
        return np.where(F.mb1_def, F.lam * fc["L0"]["g"], F.lam)
    tau = fc[name]["tau"]
    tau = math.inf if tau == "inf" else float(tau)
    x, n = ("l10", "n10") if name == "F-L10" else ("hcore", "nh")
    return fitmod.blend_lam(F, x, n, tau)


def defined(F, name):
    if name in ("MB-1", "L0"):
        return F.mb1_def.to_numpy()
    return (F.n10 > 0).to_numpy() if name == "F-L10" else (F.nh > 0).to_numpy()


def score_A(F, fc, label):
    y = F.y.to_numpy()
    lam0 = F.lam.to_numpy()
    bt = Boot(F.matchid.values)
    hsm = F.hs12.notna().to_numpy()
    hs = F.hs12.fillna(0).to_numpy()
    lp0 = cands.kills_logp(y, lam0)
    out = {"rows": int(len(F)), "matches": int(F.matchid.nunique()), "live_mae": float(np.abs(y - lam0).mean()),
           "live_mean_signed_error": ci(bt.mean(y - lam0)), "live_logscore": float(lp0.mean()),
           "live_hs_mae": float(np.abs(hs - lam0 * F.hsr.to_numpy())[hsm].mean()) if hsm.any() else None, "cands": {}}
    for name in CANDS:
        lam = cand_lam(F, name, fc)
        dm = np.abs(y - lam) - np.abs(y - lam0)
        t = bt.mean(dm)
        p = float((t[3] >= 0).mean())
        dfn = defined(F, name)
        lp = cands.kills_logp(y, lam)
        hsd = np.abs(hs - lam * F.hsr.to_numpy()) - np.abs(hs - lam0 * F.hsr.to_numpy())
        out["cands"][name] = {
            "defined_rows": int(dfn.sum()), "defined_share": float(dfn.mean()), "mae": float(np.abs(y - lam).mean()),
            "dMAE": ci(t), "p_one_sided": p, "dMAE_defined_rows": ci(bt.mean(dm, dfn)) if dfn.any() else None,
            "dLogScore": ci(bt.mean(lp - lp0)), "mean_signed_error": ci(bt.mean(y - lam)),
            "dHS_MAE": ci(bt.mean(hsd, hsm)) if hsm.any() else None}
    return out


def strata_A(F, fc):
    """MB-1-defined TEST matches by docked stratum and by quintile of (S_A + S_B) / (kappa R12): mean signed error per player row
    and per match total (10 players), live / MB-1 / L0."""
    D = F[F.mb1_def].copy()
    kappa = fc["MB-1"]["kappa"]
    D["lam_mb1"] = fitmod.mb1_lam(D, kappa, fc["MB-1"]["alpha"])
    D["lam_l0"] = D.lam * fc["L0"]["g"]
    D["ratio"] = (D.S_A + D.S_B) / (kappa * D.R12)
    q = D.groupby("matchid").ratio.first()
    qq = pd.qcut(q, 5, labels=False, duplicates="drop")
    D["q"] = D.matchid.map(qq)
    out = {}
    for key, grp in (("docked", "docked"), ("quintile", "q")):
        out[key] = {}
        for val, s in D.groupby(grp):
            bt = Boot(s.matchid.values)
            M = s.groupby("matchid").agg(y=("y", "sum"), live=("lam", "sum"), mb1=("lam_mb1", "sum"), l0=("lam_l0", "sum"))
            btm = Boot(M.index.values)
            ent = {"rows": int(len(s)), "matches": int(len(M))}
            if grp == "q":
                ent["ratio_range"] = [float(s.ratio.min()), float(s.ratio.max())]
            for nm, col in (("live", "lam"), ("MB-1", "lam_mb1"), ("L0", "lam_l0")):
                ent[nm] = {"per_row": ci(bt.mean((s.y - s[col]).to_numpy())),
                           "per_match_total": ci(btm.mean((M.y - M[{"lam": "live", "lam_mb1": "mb1", "lam_l0": "l0"}[col]]).to_numpy()))}
            out[key][str(val)] = ent
    return out


# ------------------------------------------------------------------------------------------------ B
def hold_lams(R, fc):
    lam0 = R.cm2_lam.to_numpy()
    out = {"live": lam0}
    m = fc["MB-1"]["kappa"] * R.R12 / (R.S_A + R.S_B)
    out["MB-1"] = np.where(R.mb1_def, lam0 * m.to_numpy() ** fc["MB-1"]["alpha"], lam0)
    out["L0"] = np.where(R.mb1_def, lam0 * fc["L0"]["g"], lam0)
    for name, x, n in (("F-L10", "l10", "n10"), ("H-core", "hcore", "nh")):
        tau = fc[name]["tau"]
        tau = math.inf if tau == "inf" else float(tau)
        if math.isinf(tau):
            out[name] = lam0
        else:
            nn = R[n].to_numpy().astype(float)
            xx = R[x].to_numpy().astype(float)
            out[name] = np.where(nn > 0, lam0 + nn / (nn + tau) * (np.nan_to_num(xx) - lam0), lam0)
    return out


def score_B(R, fc):
    lams = hold_lams(R, fc)
    hpk = R.hpk.fillna(0.5).to_numpy()
    line = R.line.to_numpy()
    act = R.actual.to_numpy()
    prop = R.prop.to_numpy()
    saved = R.pick.to_numpy()
    rs = np.array([sides.side(p, l, h, ln) for p, l, h, ln in zip(prop, lams["live"], hpk, line)], dtype=object)
    over_won = act > line

    def hits(picks):
        return np.where(picks == "More", over_won, ~over_won).astype(float)
    h0 = hits(saved)
    bt = Boot(R.match.values)
    isk = prop == "kills"
    out = {"rows": int(len(R)), "matches": int(R.match.nunique()), "rows_by_stat": {"kills": int(isk.sum()), "hs": int((~isk).sum())},
           "saved_vs_recomputed_disagree": {"kills": int(((saved != rs) & isk).sum()), "hs": int(((saved != rs) & ~isk).sum())},
           "live": {}, "cands": {}}

    def block(picks, h):
        ov = picks == "More"
        d = {"n": int(len(h)), "W": int(h.sum()), "L": int(len(h) - h.sum()), "hit": ci(bt.mean(h)),
             "over_picks": {"n": int(ov.sum()), "W": int(h[ov].sum()), "L": int(ov.sum() - h[ov].sum()), "hit": ci(bt.mean(h, ov)) if ov.any() else None},
             "under_picks": {"n": int((~ov).sum()), "W": int(h[~ov].sum()), "L": int((~ov).sum() - h[~ov].sum()), "hit": ci(bt.mean(h, ~ov)) if (~ov).any() else None},
             "over_share": float(ov.mean()), "by_stat": {}}
        for nm, msk in (("kills", isk), ("hs", ~isk)):
            o2 = ov & msk
            u2 = ~ov & msk
            d["by_stat"][nm] = {"n": int(msk.sum()), "W": int(h[msk].sum()), "L": int(msk.sum() - h[msk].sum()), "hit": ci(bt.mean(h, msk)),
                                "over_picks": {"n": int(o2.sum()), "W": int(h[o2].sum()), "L": int(o2.sum() - h[o2].sum())},
                                "under_picks": {"n": int(u2.sum()), "W": int(h[u2].sum()), "L": int(u2.sum() - h[u2].sum())},
                                "over_share": float(ov[msk].mean())}
        return d

    def calib(lam_v, picks, h):
        ch = np.array([sides.chance(p, l, hh, ln, pk) for p, l, hh, ln, pk in zip(prop, lam_v, hpk, line, picks)])
        bands = {"50-55": (ch < 0.55), "55-60": (ch >= 0.55) & (ch < 0.60), "60+": ch >= 0.60}
        return {b: {"n": int(m.sum()), "stated": float(ch[m].mean()) if m.any() else None, "hit": float(h[m].mean()) if m.any() else None,
                    "stated_minus_hit": float(ch[m].mean() - h[m].mean()) if m.any() else None} for b, m in bands.items()}
    out["live"] = block(saved, h0)
    out["live"]["calibration"] = calib(lams["live"], saved, h0)
    out["live"]["calibration_saved_p_pick"] = {
        b: {"n": int(m.sum()), "stated": float(R.p_pick.to_numpy()[m].mean()) if m.any() else None, "hit": float(h0[m].mean()) if m.any() else None}
        for b, m in {"50-55": R.p_pick.to_numpy() < 0.55, "55-60": (R.p_pick.to_numpy() >= 0.55) & (R.p_pick.to_numpy() < 0.60),
                     "60+": R.p_pick.to_numpy() >= 0.60}.items()}
    for name in CANDS:
        lam = lams[name]
        cs = np.array([sides.side(p, l, h, ln) for p, l, h, ln in zip(prop, lam, hpk, line)], dtype=object)
        flip = (rs != None) & (saved == rs) & (cs != None) & (cs != rs)  # noqa: E711
        picks = np.where(flip, cs, saved)
        h = hits(picks)
        d = block(picks, h)
        diff = bt.mean(h - h0)
        d["diff"] = ci(diff)
        d["p_one_sided"] = float((diff[3] <= 0).mean())
        d["diff_by_stat"] = {nm: ci(bt.mean(h - h0, msk)) for nm, msk in (("kills", isk), ("hs", ~isk))}
        dfn = (R.mb1_def.to_numpy() if name in ("MB-1", "L0") else (R.n10 > 0).to_numpy() if name == "F-L10" else (R.nh > 0).to_numpy())
        d["defined_share"] = {"kills": float(dfn[isk].mean()), "hs": float(dfn[~isk].mean())}
        d["flips"] = {"n": int(flip.sum()), "matches": int(R.match[flip].nunique()), "kills": int((flip & isk).sum()), "hs": int((flip & ~isk).sum()),
                      "to_over": int((flip & (picks == "More")).sum()), "to_under": int((flip & (picks == "Less")).sum()),
                      "live_hit_on_flipped": float(h0[flip].mean()) if flip.any() else None,
                      "cand_hit_on_flipped": float(h[flip].mean()) if flip.any() else None,
                      "live_W_L_on_flipped": [int(h0[flip].sum()), int(flip.sum() - h0[flip].sum())],
                      "cand_W_L_on_flipped": [int(h[flip].sum()), int(flip.sum() - h[flip].sum())]}
        d["calibration"] = calib(lam, picks, h)
        d["mean_lambda_shift"] = float(np.mean(lam - lams["live"]))
        out["cands"][name] = d
    return out


# ------------------------------------------------------------------------------------------------ gates
def gates(A, B, fc):
    pA = holm({n: A["TEST"]["cands"][n]["p_one_sided"] for n in FAM})
    pB = holm({n: B["cands"][n]["p_one_sided"] for n in FAM})
    out = {}
    for n in FAM:
        T, V = A["TEST"]["cands"][n], A["VALID"]["cands"][n]
        b = B["cands"][n]
        g = {}
        g["A1"] = T["dMAE"]["hi"] < 0 and pA[n] < 0.05
        g["A2"] = V["dMAE"]["est"] < 0
        g["A3"] = T["dLogScore"]["est"] >= 0
        g["A4"] = abs(T["mean_signed_error"]["est"]) <= abs(A["TEST"]["live_mean_signed_error"]["est"]) + 0.10
        if n == "H-core":
            g["A5"] = A["TEST_SUB"]["cands"][n]["dMAE"]["est"] < 0
        b0 = (b["defined_share"]["kills"] >= 0.5 and b["defined_share"]["hs"] >= 0.5 and b["flips"]["n"] >= 30 and b["flips"]["matches"] >= 10)
        g["B0"] = b0
        d = b["diff"]
        g["B1"] = b0 and ((d["est"] > 0 and d["lo"] > 0 and pB[n] < 0.05) or (d["est"] >= 0 and d["lo"] >= -0.01))
        lv = B["live"]
        g["B2"] = b0 and (b["over_picks"]["hit"] is not None and lv["over_picks"]["hit"] is not None
                          and b["over_picks"]["hit"]["est"] >= lv["over_picks"]["hit"]["est"]
                          and b["under_picks"]["hit"]["est"] >= lv["under_picks"]["hit"]["est"])
        g["B3"] = b0 and abs(b["over_share"] - 0.5) <= abs(lv["over_share"] - 0.5) + 0.03
        g["B4"] = b0 and b["diff_by_stat"]["kills"]["est"] >= -0.005 and b["diff_by_stat"]["hs"]["est"] >= -0.005
        if n == "MB-1":
            g["C1"] = (T["mae"] < A["TEST"]["cands"]["L0"]["mae"]) and (b["diff"]["est"] >= B["cands"]["L0"]["diff"]["est"])
        out[n] = {"gates": g, "pass": all(g.values()), "holm_p_A1": pA[n], "holm_p_B1a": pB[n]}
    return out


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def main():
    fpath = os.path.join(HERE, "fit_choice.json")
    want = open(os.path.join(HERE, "fit_choice.sha256")).read().split()[0]
    if sha(fpath) != want:
        raise SystemExit("fit_choice.json differs from its committed sha256")
    fc = json.load(open(fpath))
    marker = os.path.join(data.DATA, "score_ran.marker")
    if os.path.exists(marker) and "--again" not in sys.argv:
        raise SystemExit("score.py already ran once (PREREG section 9)")
    open(marker, "w").write("ran\n")
    F = fitmod.frame(unmask=True)
    A = {}
    for lab, msk in (("TRAIN", F.split == "TRAIN"), ("VALID", F.split == "VALID"), ("TEST", F.split == "TEST"),
                     ("TEST_SUB", (F.split == "TEST") & (F.day >= data.SUB_FROM))):
        A[lab] = score_A(F[msk].reset_index(drop=True), fc, lab)
        print("A", lab, A[lab]["rows"], flush=True)
    A["TEST_strata_MB1"] = strata_A(F[F.split == "TEST"].reset_index(drop=True), fc)
    R = pd.read_pickle(os.path.join(data.DATA, "hold_feats.pkl"))
    rows, pool, counts = data.holdout(unmask=True)
    act = pd.DataFrame([{"id": r["id"], "actual": r["actual"]} for r in rows])
    R = R.merge(act, on="id", how="left", validate="one_to_one")
    assert R.actual.notna().all()
    B = score_B(R, fc)
    print("B", B["rows"], flush=True)
    G = gates(A, B, fc)
    # EXPLORATORY (not a PREREG rule, never gating): MB-1 / L0 with every board player of the match in the pool (no logged_at limit)
    Rx = R.copy()
    Rx["mb1_def"], Rx["S_A"], Rx["S_B"] = Rx.x_mb1_def, Rx.x_S_A, Rx.x_S_B
    Bx = score_B(Rx, fc)
    Bx = {"note": "exploratory: MB-1 pool = all first-grade board lambdas of the match, not only those logged by the row's time",
          "rows": Bx["rows"], "live": {k: Bx["live"][k] for k in ("hit", "over_picks", "under_picks", "over_share")},
          "cands": {k: Bx["cands"][k] for k in ("MB-1", "L0")}}
    res = {"fit_choice": fc, "fit_choice_sha256": want, "A": A, "B": B, "B_exploratory_mb1_untimed": Bx, "verdict": G,
           "checks": json.load(open(os.path.join(HERE, "checks.json"))), "checks_r2": json.load(open(os.path.join(HERE, "checks_r2.json")))}
    json.dump(res, open(os.path.join(HERE, "results.json"), "w"), indent=1, default=str)
    print(json.dumps(G, indent=1))


if __name__ == "__main__":
    main()
