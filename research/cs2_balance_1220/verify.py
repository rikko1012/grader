"""cs2-balance-1220 adversarial verification (VERIFY.md). Read-only: reads the saved pulls / pickles in the ops data folder and the
committed fit_choice.json; never calls score.py, never writes into the data folder, no admin pulls. Independent re-implementations
(raw picks / forecasts loader, hits, MB-1 pools, L10, A-side MB-1 structure, sides, flips, bootstrap) - only the canonical-match rule
(data.canon_map, the PREREG-cited pu_data rule), perf.hs_pmf / perf.kills_pmf (the live functions) and h2h_core pure rules are reused.

    python verify.py OUT.json             # main recompute
    python verify.py --checks OUT.json    # raw-board recount, R1-R3 re-derived, artifact check, untimed MB-1"""
from __future__ import annotations

import bisect
import gzip
import json
import math
import os
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)
import perf  # noqa: E402
import h2h_core  # noqa: E402
import data as D  # noqa: E402   (only canon_map is reused)

DATA = "C:/Users/tikic/cs2_scout_ops/data/cs2_balance_1220"
C = 1.4756515691194962
FC = json.load(open(os.path.join(HERE, "fit_choice.json")))
OUT = {}


def ts(s):
    s = str(s).replace("Z", "+00:00").replace(" ", "T")
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def num(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def jl(x):
    if isinstance(x, (dict, list)):
        return x
    try:
        return json.loads(x) if x else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------ raw loads (own code)
def load_picks():
    seen = {}
    for f in sorted(os.listdir(os.path.join(DATA, "picks"))):
        if f.endswith(".json.gz"):
            with gzip.open(os.path.join(DATA, "picks", f), "rt", encoding="utf-8") as fh:
                for r in json.load(fh)["picks"]:
                    seen[int(r["id"])] = r
    return [seen[k] for k in sorted(seen) if k <= 53085]


def load_first():
    out, maxid = {}, 0
    for f in sorted(os.listdir(os.path.join(DATA, "finputs"))):
        if f.endswith(".json.gz"):
            with gzip.open(os.path.join(DATA, "finputs", f), "rt", encoding="utf-8") as fh:
                for r in json.load(fh)["rows"]:
                    maxid = max(maxid, int(r["id"]))
                    if r.get("kind") == "first" and r.get("pick_id") is not None:
                        p = int(r["pick_id"])
                        if p not in out or int(r["id"]) < int(out[p]["id"]):
                            out[p] = r
    return out, maxid


def perf_of(fc):
    pf = ((fc or {}).get("inputs") or {}).get("perf") or {}
    c2 = pf.get("cm2_live") or {}
    ci = c2.get("inputs") or {}
    return {"version": pf.get("version"), "cm2_lam": c2.get("lambda"), "hpk": pf.get("hs_per_kill"), "lam_k": pf.get("lambda_kills"),
            "pids": tuple(int(x) for x in (pf.get("hltv_player_ids") or [])), "opp_id": pf.get("hltv_opp_team"),
            "day": ci.get("day"), "lan": ci.get("lan"), "cin": ci}


# ------------------------------------------------------------------------------------------------ B population + outcomes
def population(rr, fcs):
    cm, mstart = D.canon_map(rr)
    rows, pool, cnt = [], [], Counter()
    lo, hi = ts("2026-11-09T00:00:00Z"), ts("2026-12-19T00:00:00Z")
    for r in rr:
        if r.get("prop") not in ("kills", "hs") or str(r.get("scope") or "12") != "12":
            continue
        st = ts(mstart[cm[r["id"]]])
        if not (lo <= st < hi):
            continue
        fc = fcs.get(int(r["id"]))
        pf = perf_of(fc) if fc else None
        test = str(r.get("test"))
        if pf and pf["version"] == "perf-cm2" and test != "1" and pf["cm2_lam"] is not None:
            pool.append({"pid": int(r["id"]), "match": cm[r["id"]], "logged": ts(r["logged_at"]), "pids": pf["pids"],
                         "team": str(r.get("team") or "").strip().lower(), "lam": float(pf["cm2_lam"])})
        if str(r.get("on_board")) not in ("1", "2") or r.get("book") not in ("prizepicks", "underdog") or test == "1":
            continue
        if r.get("line_type") != "standard":
            continue
        cnt["window"] += 1
        if not fc:
            cnt["no_fc"] += 1; continue
        if pf["version"] != "perf-cm2":
            cnt["route_" + str(pf["version"])] += 1; continue
        if ts(r["logged_at"]) >= ts(r["match_start"]):
            cnt["after_start"] += 1; continue
        act = num(r.get("actual"))
        if r.get("status") != "settled" or act is None:
            cnt["status_" + str(r.get("status"))] += 1; continue
        line = float(r["line"])
        if act == line:
            cnt["push"] += 1; continue
        if r.get("pick") not in ("More", "Less"):
            cnt["nopick"] += 1; continue
        rows.append({"id": int(r["id"]), "match": cm[r["id"]], "book": r["book"], "prop": r["prop"], "line": line, "pick": r["pick"],
                     "actual": act, "hit_saved": r.get("hit"), "logged": ts(r["logged_at"]), "fc_logged": fc.get("logged_at"),
                     "fc_id": int(fc["id"]), "lam_pick": num(r.get("lambda")), "regrades": r.get("regrades"),
                     "first_logged_at": r.get("first_logged_at"), "player": r.get("player"),
                     "team": str(r.get("team") or "").strip().lower(), "opp": str(r.get("opponent") or "").strip().lower(),
                     "result": jl(r.get("result")), **pf})
    return rows, pool, cnt


def pools(rows, pool, timed=True):
    by = defaultdict(list)
    for p in pool:
        by[p["match"]].append(p)
    for m in by:
        by[m].sort(key=lambda p: (p["logged"], p["pid"]))
    out = {}
    for r in rows:
        last = {}
        for p in by.get(r["match"], []):
            if timed and p["logged"] > r["logged"]:
                break
            if p["pids"]:
                last[p["pids"]] = p
        a = [p["lam"] for p in last.values() if p["team"] and p["team"] == r["team"]]
        b = [p["lam"] for p in last.values() if p["team"] and p["team"] == r["opp"]]
        out[r["id"]] = (len(a), len(b), sum(a), sum(b))
    return out


# ------------------------------------------------------------------------------------------------ L10 (own code)
class L10:
    def __init__(self, h):
        x = h[h.number.isin([1, 2])]
        g = x.groupby(["playerid", "matchid"]).agg(n=("number", "nunique"), k=("k", "sum"), day=("day", "min"), lan=("lan", "first"))
        g = g[g.n == 2].reset_index()
        self.s = {}
        for p, sub in g.groupby("playerid"):
            sub = sub.sort_values(["day", "matchid"])
            self.s[int(p)] = (sub.day.to_numpy(), sub.matchid.to_numpy(), sub.k.to_numpy(float), sub.lan.to_numpy())
        self.match_day = h.groupby("matchid").day.min().to_dict()

    def series(self, pids, day):
        seen, out = set(), []
        for p in pids:
            v = self.s.get(int(p))
            if v is None:
                continue
            d, m, k, lan = v
            i0, i1 = np.searchsorted(d, day - 365, "left"), np.searchsorted(d, day, "left")
            for j in range(i0, i1):
                if m[j] not in seen:
                    seen.add(m[j])
                    out.append((int(d[j]), int(m[j]), float(k[j]), None if lan[j] is None else bool(lan[j])))
        return out

    def l10(self, pids, day, lan):
        s = self.series(pids, day)
        if lan is not None:
            e = [v for v in s if v[3] is not None and v[3] == bool(lan)]
            if len(e) >= 5:
                s = e
        s = sorted(s, key=lambda v: (v[0], v[1]), reverse=True)[:10]
        return (sum(v[2] for v in s) / len(s), len(s), [v[1] for v in s]) if s else (None, 0, [])


# ------------------------------------------------------------------------------------------------ sides
_HS = {}


def side(prop, lam, hpk, line):
    if prop == "kills":
        return "More" if lam > line else "Less" if lam < line else None
    key = (round(lam, 9), round(hpk, 9), line)
    if key not in _HS:
        pmf = perf.hs_pmf(lam, "12", hpk, 100.0, c=C)
        o = sum(p for y, p in pmf.items() if y > line)
        u = sum(p for y, p in pmf.items() if y < line)
        _HS[key] = "More" if o > u else "Less" if u > o else None
    return _HS[key]


def boot(clusters, v, mask=None, nb=2000, seed=7):
    """match-grouped percentile CI of mean(v[mask]) (own seed, own code)."""
    u, inv = np.unique(np.asarray(clusters), return_inverse=True)
    m = np.ones(len(v), bool) if mask is None else np.asarray(mask, bool)
    sn = np.bincount(inv, weights=np.where(m, v, 0.0), minlength=len(u))
    sd = np.bincount(inv, weights=m.astype(float), minlength=len(u))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(u), (nb, len(u)))
    with np.errstate(invalid="ignore"):
        dr = sn[idx].sum(1) / sd[idx].sum(1)
    return [float(sn.sum() / sd.sum()), float(np.nanpercentile(dr, 2.5)), float(np.nanpercentile(dr, 97.5)), float((dr <= 0).mean())]


def wl(h, mask):
    return [int(h[mask].sum()), int(mask.sum() - h[mask].sum())]


def main():
    out_path = sys.argv[1]
    # ---------------- B
    rr = load_picks()
    fcs, max_fc = load_first()
    rows, pool, cnt = population(rr, fcs)
    OUT["B_population"] = {"counts": dict(cnt), "scored": len(rows), "max_forecast_id_in_pull": max_fc,
                           "max_fc_id_used": max(r["fc_id"] for r in rows)}
    HF = pd.read_pickle(os.path.join(DATA, "hold_feats.pkl"))
    ids_mine, ids_theirs = {r["id"] for r in rows}, set(HF.id.astype(int))
    OUT["B_population"]["id_sets_equal"] = ids_mine == ids_theirs
    OUT["B_population"]["only_mine"], OUT["B_population"]["only_theirs"] = len(ids_mine - ids_theirs), len(ids_theirs - ids_mine)
    R = pd.DataFrame(rows).sort_values("id").reset_index(drop=True)
    HF = HF.set_index("id").loc[R.id].reset_index()
    # outcome join: own hit vs saved hit; actual vs HLTV history
    over_won = (R.actual > R.line).to_numpy()
    h0 = np.where(R.pick == "More", over_won, ~over_won).astype(float)
    hs = R.hit_saved.map(lambda v: None if v in (None, "None", "") else int(float(v)))
    OUT["B_outcome"] = {"saved_hit_present": int(hs.notna().sum()), "own_hit_vs_saved_mismatch": int(((hs.notna()) & (hs != h0)).sum())}
    h = pd.read_pickle(os.path.join(DATA, "hist_maps.pkl"))
    k12 = h[h.number.isin([1, 2])].groupby(["matchid", "playerid"]).agg(k=("k", "sum"), hs=("hs", "sum"), n=("number", "nunique"))
    k12 = k12[k12.n == 2]
    kd = k12.to_dict("index")
    chk = Counter()
    for r in R.itertuples():
        if not str(r.match).startswith("hltv:") or not r.pids:
            chk["no_id"] += 1; continue
        mid = int(str(r.match)[5:])
        got = [kd.get((mid, p)) for p in r.pids]
        got = [g for g in got if g]
        if not got:
            chk["not_in_history"] += 1; continue
        v = got[0]["k" if r.prop == "kills" else "hs"]
        chk["match" if abs(v - r.actual) < 1e-9 else "differ"] += 1
        if abs(v - r.actual) >= 1e-9 and ((v > r.line) != (r.actual > r.line)):
            chk["differ_and_side_changes"] += 1
    OUT["B_outcome"]["actual_vs_hltv_history"] = dict(chk)
    # first-grade integrity
    lp = R.lam_pick.to_numpy(float)
    OUT["B_first_grade"] = {
        "lam_pick_vs_cm2_lam_absdiff_gt_0.01": int((np.abs(lp - R.cm2_lam.to_numpy(float)) > 0.011).sum()) if R.prop.eq("kills").any() else None,
        "kills_rows_lam_pick_mismatch": int(((np.abs(lp - R.cm2_lam.to_numpy(float)) > 0.011) & (R.prop == "kills")).sum()),
        "pick_logged_minus_fc_logged_abs_gt_120s": int(sum(abs((r.logged - ts(r.fc_logged)).total_seconds()) > 120 for r in R.itertuples())),
        "regraded_rows": int(sum(1 for v in R.regrades if num(v) and num(v) > 0)),
        "first_logged_at_set": int(sum(1 for v in R.first_logged_at if v not in (None, "None", ""))),
    }
    # duplicates
    dup_key = R.groupby(["match", "player", "prop", "book"]).size()
    OUT["B_duplicates"] = {"rows": len(R), "distinct_match_player_prop_book": int(len(dup_key)), "keys_with_2plus_rows": int((dup_key > 1).sum()),
                           "distinct_match_player_prop": int(R.groupby(["match", "player", "prop"]).ngroups),
                           "canonical_slug_keys": int(R.match.str.startswith("slug:").sum())}
    # MB-1 pool (own), compare
    pt, pu = pools(rows, pool, True), pools(rows, pool, False)
    R["nA"] = R.id.map(lambda i: pt[i][0]); R["nB"] = R.id.map(lambda i: pt[i][1])
    R["S_A"] = R.id.map(lambda i: pt[i][2]); R["S_B"] = R.id.map(lambda i: pt[i][3])
    R["mb1_def"] = (R.nA == 5) & (R.nB == 5)
    R["x_def"] = R.id.map(lambda i: pu[i][0] == 5 and pu[i][1] == 5)
    R["R12"] = [((c.get("t1r") or 0) + 217.4) / ((c.get("t1w") or 0) + 10) + ((c.get("t2r") or 0) + 217.4) / ((c.get("t2w") or 0) + 10)
                for c in R.cin.map(lambda c: c or {})]
    OUT["B_mb1_pool_vs_theirs"] = {"mb1_def_equal": int((R.mb1_def.to_numpy() == HF.mb1_def.to_numpy()).sum()),
                                   "S_equal": int((np.isclose(R.S_A, HF.S_A) & np.isclose(R.S_B, HF.S_B)).sum()),
                                   "R12_equal": int(np.isclose(R.R12, HF.R12).sum()),
                                   "defined_kills": float(R.mb1_def[R.prop == "kills"].mean()), "defined_hs": float(R.mb1_def[R.prop == "hs"].mean()),
                                   "untimed_defined_kills": float(R.x_def[R.prop == "kills"].mean()), "untimed_defined_hs": float(R.x_def[R.prop == "hs"].mean())}
    # L10 (own), compare + leakage
    L = L10(h)
    l10, n10, leak, lagdays = [], [], Counter(), []
    for r in R.itertuples():
        if not r.pids or r.day is None or pd.isna(r.day):
            l10.append(np.nan); n10.append(0); continue
        lan = None if r.lan is None or (isinstance(r.lan, float) and math.isnan(r.lan)) else bool(r.lan)
        a, n, used = L.l10(r.pids, int(r.day), lan)
        l10.append(np.nan if a is None else a); n10.append(n)
        if str(r.match).startswith("hltv:"):
            mid = int(str(r.match)[5:])
            if mid in used:
                leak["own_match_in_L10"] += 1
            md = L.match_day.get(mid)
            if md is not None:
                lagdays.append(md - int(r.day))
        lg = (int(r.day) - date.fromisoformat(r.logged.date().isoformat()).toordinal())
        leak["day_after_logged_date"] += int(lg > 0)
    R["l10"], R["n10"] = l10, n10
    ld = Counter(lagdays)
    OUT["B_L10"] = {"n10_equal": int((R.n10.to_numpy() == HF.n10.to_numpy()).sum()),
                    "l10_equal": int((np.isclose(R.l10.fillna(-1), HF.l10.fillna(-1))).sum()), "rows": len(R),
                    "leak": dict(leak), "hltv_match_day_minus_saved_day": {str(k): v for k, v in sorted(ld.items())}}
    # H-core: leakage spot check on all rows with nh > 0 is covered by construction; recompute meetings' dates for 400 rows
    rng = np.random.default_rng(11)
    samp = rng.choice(np.where(HF.nh.to_numpy() > 0)[0], 400, replace=False)
    hc_bad = Counter()
    team_rows = h.groupby(["matchid", "teamid"]).playerid.apply(lambda s: sorted(set(s))).to_dict()
    tm = h.groupby(["teamid", "matchid"]).day.min().reset_index().sort_values(["teamid", "day", "matchid"])
    tser = {int(t): list(zip(g.day, g.matchid)) for t, g in tm.groupby("teamid")}
    pmaps = h.groupby(["matchid", "teamid", "playerid"]).size().to_dict()
    pser = h.groupby(["playerid", "matchid"]).agg(day=("day", "min"), t=("teamid", "first")).reset_index().sort_values(["playerid", "day", "matchid"])
    pserd = {int(p): list(zip(g.day, g.matchid, g.t)) for p, g in pser.groupby("playerid")}
    for i in samp:
        r = R.iloc[i]
        day, opp = int(r.day), int(r.opp_id)
        v = [w for w in tser.get(opp, []) if w[0] < day]
        if not v:
            hc_bad["no_opp_series"] += 1; continue
        d0, m0 = max(v)
        if d0 < day - 60:
            hc_bad["stale"] += 1; continue
        rows0 = sorted(((p, pmaps[(m0, opp, p)]) for p in team_rows[(m0, opp)]), key=lambda x: (-x[1], x[0]))
        five = [p for p, _ in rows0[:5]] if len(rows0) >= 5 else None
        if not five:
            hc_bad["no_five"] += 1; continue
        moved = 0
        for p in five:
            s = [w for w in pserd.get(p, []) if w[0] < day]
            if s:
                dn, mn, tn = max(s)
                if int(tn) != opp and (dn, mn) > (d0, m0):
                    moved += 1
        if moved >= 3:
            hc_bad["core_dissolved"] += 1; continue
        # meetings: his usable series before the day where >= 3 of the five played on a side other than his own
        mk = []
        for d, m, k, lan in L.series(r.pids, day):
            my_t = {PM_TEAM[(m, int(p))] for p in r.pids if (m, int(p)) in PM_TEAM}
            for t in [tt for tt in OPP_INDEX.get(m, []) if tt not in my_t]:
                if len(set(five) & set(team_rows[(m, t)])) >= 3:
                    mk.append((d, m, k))
                    break
        if any(d >= day for d, m, k in mk):
            hc_bad["meeting_on_or_after_day"] += 1
        if str(r.match).startswith("hltv:") and int(str(r.match)[5:]) in {m for d, m, k in mk}:
            hc_bad["own_match_in_meetings"] += 1
        n_h = len(mk)
        Hm = sum(k for d, m, k in mk) / n_h if n_h else None
        ok = n_h == int(HF.nh.iloc[i]) and (Hm is not None and abs(Hm - float(HF.hcore.iloc[i])) < 1e-9)
        hc_bad["match" if ok else "differ"] += 1
    OUT["B_Hcore_spot400"] = dict(hc_bad)
    # ---------------- candidate lambdas, sides, flips, W-L
    lam0 = R.cm2_lam.to_numpy(float)
    hpk = R.hpk.map(lambda v: 0.5 if v is None or pd.isna(v) else float(v)).to_numpy()
    line, prop, saved = R.line.to_numpy(), R.prop.to_numpy(), R.pick.to_numpy()
    m = FC["MB-1"]["kappa"] * R.R12.to_numpy() / (R.S_A + R.S_B).replace(0, np.nan).to_numpy()
    lams = {"MB-1": np.where(R.mb1_def, lam0 * np.nan_to_num(m, nan=1.0) ** FC["MB-1"]["alpha"], lam0),
            "L0": np.where(R.mb1_def, lam0 * FC["L0"]["g"], lam0)}
    t = float(FC["F-L10"]["tau"]); n = R.n10.to_numpy(float)
    lams["F-L10"] = np.where(n > 0, lam0 + n / (n + t) * (R.l10.fillna(0).to_numpy() - lam0), lam0)
    t = float(FC["H-core"]["tau"]); n = HF.nh.to_numpy(float)
    lams["H-core"] = np.where(n > 0, lam0 + n / (n + t) * (HF.hcore.fillna(0).to_numpy() - lam0), lam0)
    rs = np.array([side(p, l, k, ln) for p, l, k, ln in zip(prop, lam0, hpk, line)], dtype=object)
    isk, ov0 = prop == "kills", saved == "More"
    clus = R.match.to_numpy()
    res = {"live": {"W_L": wl(h0, np.ones(len(h0), bool)), "over": wl(h0, ov0), "under": wl(h0, ~ov0), "over_share": float(ov0.mean()),
                    "hit": boot(clus, h0), "over_hit": boot(clus, h0, ov0), "under_hit": boot(clus, h0, ~ov0),
                    "kills": wl(h0, isk), "hs": wl(h0, ~isk), "saved_ne_recomputed": int((saved != rs).sum())}}
    for name, lam in lams.items():
        cs = np.array([side(p, l, k, ln) for p, l, k, ln in zip(prop, lam, hpk, line)], dtype=object)
        flip = (saved == rs) & (cs != None) & (cs != rs)  # noqa: E711
        pk = np.where(flip, cs, saved)
        hh = np.where(pk == "More", over_won, ~over_won).astype(float)
        ov = pk == "More"
        d = hh - h0
        res[name] = {"W_L": wl(hh, np.ones(len(hh), bool)), "over": wl(hh, ov), "under": wl(hh, ~ov), "over_share": float(ov.mean()),
                     "over_hit": float(hh[ov].mean()), "under_hit": float(hh[~ov].mean()),
                     "diff": boot(clus, d), "diff_kills": boot(clus, d, isk), "diff_hs": boot(clus, d, ~isk),
                     "flips": int(flip.sum()), "flip_matches": int(len(set(clus[flip]))), "to_over": int((flip & ov).sum()),
                     "flipped_live_WL": wl(h0, flip), "flipped_cand_WL": wl(hh, flip),
                     "defined_kills": float((R.mb1_def if name in ("MB-1", "L0") else (R.n10 > 0) if name == "F-L10" else (HF.nh > 0))[isk].mean()),
                     "defined_hs": float((R.mb1_def if name in ("MB-1", "L0") else (R.n10 > 0) if name == "F-L10" else (HF.nh > 0))[~isk].mean())}
    OUT["B_scores"] = res
    # exploratory: one row per (match, player, prop) - first logged
    first = R.sort_values(["logged", "id"]).drop_duplicates(["match", "player", "prop"]).index.to_numpy()
    ex = {}
    for name, lam in lams.items():
        cs = np.array([side(p, l, k, ln) for p, l, k, ln in zip(prop[first], lam[first], hpk[first], line[first])], dtype=object)
        flip = (saved[first] == rs[first]) & (cs != None) & (cs != rs[first])  # noqa: E711
        pk = np.where(flip, cs, saved[first])
        hh = np.where(pk == "More", over_won[first], ~over_won[first]).astype(float)
        ex[name] = boot(clus[first], hh - h0[first])
    ex["rows"] = int(len(first)); ex["live_hit"] = float(h0[first].mean())
    OUT["B_exploratory_one_row_per_match_player_prop"] = ex
    # ---------------- A (own MB-1 structure from hist_rows; fit recompute; dMAE)
    S = pd.read_pickle(os.path.join(DATA, "hist_rows.pkl"))
    A = S[S.lam.notna() & S.k1.notna() & S.k2.notna()].reset_index(drop=True)
    F = pd.read_pickle(os.path.join(DATA, "feats_A.pkl"))
    A = A.merge(F[["matchid", "playerid", "l10", "n10", "hcore", "nh", "mb1_def", "R12", "S_A", "S_B"]].rename(
        columns={"mb1_def": "f_def", "R12": "f_R12", "S_A": "f_SA", "S_B": "f_SB"}), on=["matchid", "playerid"], how="left", validate="one_to_one")
    A["y"] = A.k1 + A.k2
    g = A.groupby(["matchid", "teamid"])
    tc = g.size().rename("n").reset_index()
    ts_ = g.agg(S=("lam", "sum"), opp=("oppid", "first"), r=("t1r", "first"), w=("t1w", "first"),
                r2=("t2r", "first"), w2=("t2w", "first")).reset_index().merge(tc, on=["matchid", "teamid"])
    mt = ts_.groupby("matchid")
    ok = mt.filter(lambda x: len(x) == 2 and (x.n == 5).all() and x.opp.iloc[0] == x.teamid.iloc[1] and x.opp.iloc[1] == x.teamid.iloc[0])
    ok = ok.copy()
    ok["trpm"] = (ok.r + 217.4) / (ok.w + 10)
    ok["trpm_opp_via_t2"] = (ok.r2 + 217.4) / (ok.w2 + 10)
    tot = ok.groupby("matchid").agg(R12=("trpm", "sum"), ST=("S", "sum"))
    opp_tr = ok.set_index(["matchid", "teamid"]).trpm
    ok["trpm_opp"] = [opp_tr[(mm, o)] for mm, o in zip(ok.matchid, ok.opp)]
    A = A.merge(tot, left_on="matchid", right_index=True, how="left")
    A["def"] = A.R12.notna()
    OUT["A_struct"] = {"rows": int(len(A)), "def_equal": int((A["def"] == A.f_def).sum()),
                       "R12_equal": int(np.isclose(A.R12.fillna(-1), A.f_R12.fillna(-1)).sum()),
                       "Ssum_equal": int(np.isclose(A.ST.fillna(-1), (A.f_SA + A.f_SB).fillna(-1)).sum()),
                       "t2_vs_opp_t1_trpm_max_absdiff": float((ok.trpm_opp_via_t2 - ok.trpm_opp).abs().max())}
    T = A[A.split == "TRAIN"]
    Dm = T[T["def"]]
    per = Dm.groupby("matchid").agg(Y=("y", "sum"), R=("R12", "first"))
    kappa = per.Y.sum() / per.R.sum()
    gg = Dm.y.sum() / Dm.lam.sum()

    def mb(X, a, k=kappa):
        return np.where(X["def"], X.lam * (k * X.R12 / X.ST) ** a, X.lam)

    def bl(X, x, nn, tau):
        if math.isinf(tau):
            return X.lam.to_numpy()
        return np.where(X[nn] > 0, X.lam + X[nn] / (X[nn] + tau) * (X[x].fillna(0) - X.lam), X.lam)
    agrid = {a: float(np.abs(T.y - mb(T, a)).mean()) for a in [round(0.1 * i, 1) for i in range(11)]}
    taus = [1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, math.inf]
    fgrid = {tau: float(np.abs(T.y - bl(T, "l10", "n10", tau)).mean()) for tau in taus}
    hgrid = {tau: float(np.abs(T.y - bl(T, "hcore", "nh", tau)).mean()) for tau in taus}
    OUT["A_fit_recompute"] = {"kappa": float(kappa), "g": float(gg), "alpha": min(agrid, key=lambda a: (round(agrid[a], 12), a)),
                              "tau_FL10": min(taus, key=lambda t: (round(fgrid[t], 12), -t)),
                              "tau_Hcore": min(taus, key=lambda t: (round(hgrid[t], 12), -t)), "train_rows": int(len(T))}
    a_ = FC["MB-1"]["alpha"]; tf = float(FC["F-L10"]["tau"]); th = float(FC["H-core"]["tau"])
    sub = {}
    for lab, X in (("VALID", A[A.split == "VALID"]), ("TEST", A[A.split == "TEST"]),
                   ("TEST_SUB", A[(A.split == "TEST") & (A.day >= date(2026, 11, 6).toordinal())])):
        y, l0 = X.y.to_numpy(), X.lam.to_numpy()
        e0 = np.abs(y - l0)
        cl = {"MB-1": mb(X, a_, FC["MB-1"]["kappa"]), "L0": np.where(X["def"], X.lam * FC["L0"]["g"], X.lam),
              "F-L10": bl(X, "l10", "n10", tf), "H-core": bl(X, "hcore", "nh", th)}
        ent = {"rows": int(len(X)), "matches": int(X.matchid.nunique()), "live_mae": float(e0.mean())}
        for nm, lc in cl.items():
            dm = np.abs(y - lc) - e0
            lp = np.array([math.log(max(perf.kills_pmf(float(l), "12", c=C).get(int(yy), 0.0), 1e-12)) for l, yy in zip(lc[:3000], y[:3000])])
            lp0 = np.array([math.log(max(perf.kills_pmf(float(l), "12", c=C).get(int(yy), 0.0), 1e-12)) for l, yy in zip(l0[:3000], y[:3000])])
            ent[nm] = {"dMAE": boot(X.matchid.to_numpy(), dm), "mae": float(np.abs(y - lc).mean()),
                       "dLogScore_first3000_perf_kills_pmf": float((lp - lp0).mean()), "mse": float((y - lc).mean())}
        ent["live_mse"] = float((y - l0).mean())
        sub[lab] = ent
    OUT["A_scores"] = sub
    # independent L10 on a 2,000-row TEST sample
    TT = A[A.split == "TEST"]
    smp = TT.sample(2000, random_state=5)
    eq = 0
    for r in smp.itertuples():
        lan = None if r.lan is None or (isinstance(r.lan, float) and math.isnan(r.lan)) else bool(r.lan)
        a, n, used = L.l10([int(r.playerid)], int(r.day), lan)
        if r.matchid in used:
            OUT.setdefault("A_L10_leak", 0)
            OUT["A_L10_leak"] += 1
        eq += int(n == r.n10 and (n == 0 or abs(a - r.l10) < 1e-9))
    OUT["A_L10_sample2000_equal"] = eq
    json.dump(OUT, open(out_path, "w"), indent=1, default=str)
    print(json.dumps(OUT, indent=1, default=str))


def checks_mode(out_path):
    """python verify.py --checks OUT.json: raw-board recount, R1 / R2 / R3 re-derived, artifact / model check, untimed MB-1 score."""
    import cm2
    o = {}
    # board recount from the raw board pull (not board_effect.json)
    with gzip.open(os.path.join(DATA, "board", "board.json.gz"), "rt", encoding="utf-8") as fh:
        b = json.load(fh)
    recs = [r for r in b["records"] if r["market"]["period"] == "maps12" and r["market"]["stat"] in ("kills", "hs")]
    over = sorted((r["event"]["label"], r["player"]["name"], r["market"]["stat"], r["offer"]["line"], r["offer"]["platform"])
                  for r in recs if (r.get("scout") or {}).get("side") == "over")
    o["board_raw"] = {"board_at": b["board_at"], "records": len(recs), "sides": dict(Counter((r.get("scout") or {}).get("side") for r in recs)),
                      "over": over}
    eff = json.load(open(os.path.join(HERE, "board_effect.json")))
    o["board_raw"]["over_keys_equal_board_effect"] = sorted(
        (r["match"], r["player"], r["stat"], r["line"], r["platform"]) for r in eff["rows"] if r["side_now"] == "over") == over
    # R1 / artifact
    rr = load_picks()
    fcs, _ = load_first()
    rows, pool, _ = population(rr, fcs)
    fit = cm2.FIT
    bad, arts, mdl = Counter(), Counter(), Counter()
    for r in rows:
        pf = ((fcs[r["id"]].get("inputs") or {}).get("perf") or {})
        c2 = pf.get("cm2_live") or {}
        x = c2.get("features")
        arts[c2.get("artifact_sha")] += 1
        mdl[c2.get("model")] += 1
        if not x or len(x) != 14:
            bad["missing"] += 1; continue
        lam = math.exp(fit["intercept"] + sum(bb * (v - m) / sd for bb, v, m, sd in zip(fit["coef"], x, fit["mean"], fit["std"])))
        if abs(lam - c2["lambda"]) > 1e-6 * c2["lambda"]:
            bad["replay"] += 1
        if r["prop"] == "hs" and (pf.get("lambda_kills") is None or abs(pf["lambda_kills"] - c2["lambda"]) > 0.01):
            bad["hs_lambda_kills"] += 1
        if r["prop"] == "kills" and (pf.get("lambda") is None or abs(pf["lambda"] - c2["lambda"]) > 0.01):
            bad["kills_lambda"] += 1
    o["R1"] = {"rows": len(rows), "fail": dict(bad), "artifact_sha": dict(arts), "cm2_model": dict(mdl)}
    # R2 rebuild vs baseline.pkl
    S = pd.read_pickle(os.path.join(DATA, "hist_rows.pkl"))
    Bp = pd.read_pickle("C:/Users/tikic/cs2_scout_ops/data/cs2_full/proj_full/baseline.pkl")[["matchid", "playerid", "cm2_lam12"]]
    j = S[["matchid", "playerid", "lam"]].merge(Bp, on=["matchid", "playerid"]).dropna(subset=["lam", "cm2_lam12"])
    d = (j.lam - j.cm2_lam12).abs()
    o["R2_rebuild"] = {"rows": int(len(j)), "within_0.05": float((d <= 0.05).mean()), "max": float(d.max())}
    # R3: fresh table build from hist_maps (the live cm2.build_tables code) and fresh projections for kills rows
    h = pd.read_pickle(os.path.join(DATA, "hist_maps.pkl"))
    t = D.cm2_tables(h)
    diffs, miss = [], Counter()
    nk = 0
    for r in rows:
        if r["prop"] != "kills":
            continue
        nk += 1
        pf = ((fcs[r["id"]].get("inputs") or {}).get("perf") or {})
        rs = pf.get("round_share") or {}
        tid, oid = rs.get("team_id"), pf.get("hltv_opp_team")
        if not r["pids"] or tid is None or oid is None or r["day"] is None or r["lan"] is None:
            miss["ids_missing"] += 1; continue
        q = cm2.projection(t, list(r["pids"]), int(tid), int(oid), int(r["day"]), bool(r["lan"]))
        if q.get("ineligible"):
            miss[q["ineligible"]] += 1; continue
        diffs.append(abs(q["lambda"] - r["cm2_lam"]))
    d = np.array(diffs)
    o["R3"] = {"kills_rows": nk, "computed": len(d), "missing": dict(miss), "within_0.5_all": float((d <= 0.5).sum() / nk),
               "within_0.5_computed": float((d <= 0.5).mean()), "median": float(np.median(d))}
    # untimed MB-1 (exploratory in RESULTS) with my own pool
    R = pd.DataFrame(rows).sort_values("id").reset_index(drop=True)
    pu = pools(rows, pool, False)
    R["S"] = R.id.map(lambda i: pu[i][2] + pu[i][3])
    R["def"] = R.id.map(lambda i: pu[i][0] == 5 and pu[i][1] == 5)
    R12 = np.array([((c.get("t1r") or 0) + 217.4) / ((c.get("t1w") or 0) + 10) + ((c.get("t2r") or 0) + 217.4) / ((c.get("t2w") or 0) + 10)
                    for c in R.cin.map(lambda c: c or {})])
    lam0 = R.cm2_lam.to_numpy(float)
    mm = FC["MB-1"]["kappa"] * R12 / R.S.replace(0, np.nan).to_numpy()
    lam = np.where(R["def"], lam0 * np.nan_to_num(mm, nan=1.0) ** FC["MB-1"]["alpha"], lam0)
    hpk = R.hpk.map(lambda v: 0.5 if v is None or pd.isna(v) else float(v)).to_numpy()
    prop, line, saved = R.prop.to_numpy(), R.line.to_numpy(), R.pick.to_numpy()
    rs_ = np.array([side(p, l, k, ln) for p, l, k, ln in zip(prop, lam0, hpk, line)], dtype=object)
    cs = np.array([side(p, l, k, ln) for p, l, k, ln in zip(prop, lam, hpk, line)], dtype=object)
    flip = (saved == rs_) & (cs != None) & (cs != rs_)  # noqa: E711
    pk = np.where(flip, cs, saved)
    ow = (R.actual > R.line).to_numpy()
    h0 = np.where(saved == "More", ow, ~ow).astype(float)
    hh = np.where(pk == "More", ow, ~ow).astype(float)
    o["MB1_untimed_exploratory"] = {"defined_kills": float(R["def"][prop == "kills"].mean()), "defined_hs": float(R["def"][prop == "hs"].mean()),
                                    "W_L": wl(hh, np.ones(len(hh), bool)), "diff": boot(R.match.to_numpy(), hh - h0), "flips": int(flip.sum()),
                                    "to_over": int((flip & (pk == "More")).sum()), "flipped_live_WL": wl(h0, flip), "flipped_cand_WL": wl(hh, flip)}
    json.dump(o, open(out_path, "w"), indent=1, default=str)
    print(json.dumps(o, indent=1, default=str))


OPP_INDEX, PM_TEAM = {}, {}

if __name__ == "__main__" and sys.argv[1] == "--checks":
    checks_mode(sys.argv[2])
    sys.exit(0)

if __name__ == "__main__":
    hh = pd.read_pickle(os.path.join(DATA, "hist_maps.pkl"))
    for mm, t in hh.groupby(["matchid", "teamid"]).size().index:
        OPP_INDEX.setdefault(int(mm), []).append(int(t))
    for (mm, p), t in hh.groupby(["matchid", "playerid"]).teamid.first().items():
        PM_TEAM[(int(mm), int(p))] = int(t)
    del hh
    main()
