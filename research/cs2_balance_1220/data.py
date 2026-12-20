"""cs2-balance-1220 data (PREREG sections 3-5). History build (evaluation A) and real-line holdout (evaluation B), with outcome
masking: outcome fields are dropped from VALID / TEST / holdout rows unless unmask=True (only score.py passes it, step 4).

    python data.py build      # history: extended extract + cm-2 rebuild through 2026-12-18 -> DATA/hist_rows.pkl, DATA/hist_maps.pkl
                              # + R2 overlap / rebuild checks -> checks_r2.json (no outcome is read: R2 compares projections and
                              # the raw rows of the overlap window, which are history, not scored outcomes)
Raw inputs live in DATA (outside the repo); their sha256 go to DATA.md."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "research", "proj_cs2_full_2026_11_05"))

import cm1  # noqa: E402
import cm2  # noqa: E402

FULL = "C:/Users/tikic/cs2_scout_ops/data/cs2_full"
DATA = "C:/Users/tikic/cs2_scout_ops/data/cs2_balance_1220"
LOCAL_END = date(2026, 11, 5).toordinal()
EXT_FROM = date(2026, 11, 6).toordinal()
HIST_END = date(2026, 12, 18)
A_FROM = date(2025, 11, 1).toordinal()
TRAIN_END = date(2026, 6, 30).toordinal()
VALID_END = date(2026, 9, 30).toordinal()
TEST_END = date(2026, 12, 18).toordinal()
SUB_FROM = date(2026, 11, 6).toordinal()
WINDOWS = [("2026-10-06", "2026-11-05"), ("2026-11-06", "2026-12-06"), ("2026-12-07", "2026-12-18")]
OUTCOME_A = ("y", "hs12", "k1", "k2")


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def split_of(day):
    if day <= TRAIN_END:
        return "TRAIN"
    if day <= VALID_END:
        return "VALID"
    if day <= TEST_END:
        return "TEST"
    return "OUT"


# ------------------------------------------------------------------------------------------------ history
COLS = ["matchid", "date", "lan", "number", "playerid", "teamid", "oppid", "k", "hs", "team_rounds", "opp_rounds"]


def load_local():
    pm = pd.read_csv(os.path.join(FULL, "work", "player_map.csv.gz"), low_memory=False,
                     usecols=["matchid", "date", "lan", "number", "playerid", "teamid", "oppid", "k", "hs", "team_rounds", "opp_rounds"])
    pm["lan"] = pm["lan"].map(lambda v: None if pd.isna(v) else (str(v) in ("True", "true", "1", "1.0")))
    pm["date"] = pm["date"].astype(str).str[:10]
    return pm[COLS]


def export_path(a, b):
    return os.path.join(DATA, "hltv", f"hltv_export_{a}_{b}.json.gz")


def load_export(windows=WINDOWS):
    out = []
    for a, b in windows:
        with gzip.open(export_path(a, b), "rt", encoding="utf-8") as f:
            j = json.load(f)
        c = {n: i for i, n in enumerate(j["cols"])}
        for r in j["rows"]:
            out.append((r[c["match"]], str(r[c["date"]])[:10], r[c["lan"]], r[c["map_no"]], r[c["player"]], r[c["team"]], r[c["opp"]],
                        r[c["k"]], r[c["hs"]], r[c["own"]], r[c["opp_score"]]))
    df = pd.DataFrame(out, columns=COLS)
    return df.drop_duplicates(["matchid", "number", "playerid"])


def history():
    loc = load_local()
    loc["day"] = pd.to_datetime(loc["date"]).map(lambda d: d.toordinal())
    ext = load_export(WINDOWS[1:])
    ext["day"] = pd.to_datetime(ext["date"]).map(lambda d: d.toordinal())
    h = pd.concat([loc[loc.day <= LOCAL_END], ext[ext.day >= EXT_FROM]], ignore_index=True)
    h = h.sort_values(["day", "matchid", "number", "playerid"], kind="mergesort").reset_index(drop=True)
    return h


def r2_overlap():
    """Local extract vs /admin/hltv_export on 2026-10-06..2026-11-05, keyed (match, map number, player, kills, HS)."""
    loc = load_local()
    loc = loc[(loc.date >= "2026-10-06") & (loc.date <= "2026-11-05")]
    ex = load_export(WINDOWS[:1])

    def keys(df):
        return set(zip(df.matchid.astype(int), df.number.astype(int), df.playerid.astype(int),
                       df.k.map(lambda v: None if pd.isna(v) else int(v)), df.hs.map(lambda v: None if pd.isna(v) else int(v))))
    kl, ke = keys(loc), keys(ex)
    ml = {(a, b) for a, b, *_ in kl}
    me = {(a, b) for a, b, *_ in ke}
    return {"local_rows": len(kl), "export_rows": len(ke), "local_in_export": len(kl & ke) / max(len(kl), 1),
            "export_in_local": len(kl & ke) / max(len(ke), 1), "local_maps": len(ml), "export_maps": len(me),
            "maps_both": len(ml & me), "pass_99": (len(kl & ke) / max(len(kl), 1)) >= 0.99}


def cm2_tables(h):
    x = h[h.day >= cm1.DATA_START.toordinal()]
    rows = [(int(m), str(dt)[:10], lan, int(n), int(p), int(t), int(o), int(k), None if pd.isna(hs) else int(hs), int(a), int(b))
            for m, dt, lan, n, p, t, o, k, hs, a, b in zip(x.matchid, x.date, x.lan, x.number, x.playerid, x.teamid, x.oppid,
                                                           x.k.fillna(-1), x.hs, x.team_rounds.fillna(0), x.opp_rounds.fillna(0))]
    # k missing: -1 makes cm2.clean_rows drop the map as invalid (the extract's own rule drops it as incomplete too)
    return cm2.build_tables(rows, built_at=HIST_END.isoformat() + "T23:59:59+00:00", through=HIST_END)


def series(h):
    """(matchid, playerid) rows with Map 1 / Map 2 kills and HS (hs_ok as features.load_maps) and context."""
    x = h[h.number.isin([1, 2])].copy()
    x["hs_ok"] = x.hs.notna() & ~((x.hs == 0) & (x.k >= 12))
    piv = x.pivot_table(index=["matchid", "playerid"], columns="number", values=["k", "hs"], aggfunc="first")
    piv.columns = [f"{a}{int(b)}" for a, b in piv.columns]
    ok = x.pivot_table(index=["matchid", "playerid"], columns="number", values="hs_ok", aggfunc="first")
    ok.columns = [f"ok{int(b)}" for b in ok.columns]
    piv = piv.join(ok).reset_index()
    for c in ("k1", "k2", "hs1", "hs2"):
        if c not in piv:
            piv[c] = np.nan
    for c in ("ok1", "ok2"):
        piv[c] = piv[c].fillna(False).astype(bool) if c in piv else False
    out = piv[["matchid", "playerid", "k1", "k2"]].copy()
    out["y"] = piv.k1 + piv.k2
    out["hs12"] = (piv.hs1 + piv.hs2).where(piv.ok1 & piv.ok2)
    meta = (h.sort_values("number").groupby(["matchid", "playerid"])
            .agg(teamid=("teamid", "first"), oppid=("oppid", "first"), day=("day", "first"), lan=("lan", "first")).reset_index())
    out = out.merge(meta, on=["matchid", "playerid"], how="left")
    return out


def cm2_rows(S, t):
    n = len(S)
    res = {k: np.full(n, np.nan) for k in ("lam", "hsr", "t1r", "t1w", "t2r", "t2w", "dup")}
    why = [""] * n
    for i, (p, tm, o, day, lan) in enumerate(zip(S.playerid, S.teamid, S.oppid, S.day, S.lan)):
        lan_ = None if lan is None or (isinstance(lan, float) and math.isnan(lan)) else bool(lan)
        if lan_ is None:
            why[i] = "env unknown"
            continue
        r = cm2.projection(t, [int(p)], int(tm), int(o), int(day), lan_)
        if r.get("ineligible"):
            why[i] = r["ineligible"]
            continue
        s = r["inputs"]
        res["lam"][i] = r["lambda"]
        res["hsr"][i] = cm1.hs_ratio(s)
        for k in ("t1r", "t1w", "t2r", "t2w"):
            res[k][i] = s[k]
        res["dup"][i] = s["dup"] if s["dup"] is not None else np.nan
        if i % 20000 == 0:
            print("cm2 rows", i, n, flush=True)
    for k, v in res.items():
        S[k] = v
    S["cm2_why"] = why
    return S


def build():
    h = history()
    h.to_pickle(os.path.join(DATA, "hist_maps.pkl"))
    print("history rows", len(h), "days", date.fromordinal(int(h.day.min())), date.fromordinal(int(h.day.max())), flush=True)
    r2o = r2_overlap()
    print("R2 overlap", r2o, flush=True)
    t = cm2_tables(h)
    print("cm2 tables", t["meta"]["rows"], t["meta"]["n_refits"], t["meta"]["tables_sha"], flush=True)
    S = series(h)
    S = S[(S.day >= A_FROM) & (S.day <= TEST_END)].reset_index(drop=True)
    S = cm2_rows(S, t)
    S["split"] = S.day.map(split_of)
    S.to_pickle(os.path.join(DATA, "hist_rows.pkl"))
    # R2 rebuild: rebuilt lam vs baseline.pkl on shared rows (2025-11-01 .. 2026-11-05)
    B = pd.read_pickle(os.path.join(FULL, "proj_full", "baseline.pkl"))[["matchid", "playerid", "cm2_lam12"]]
    j = S[["matchid", "playerid", "lam"]].merge(B, on=["matchid", "playerid"])
    both = j.dropna(subset=["lam", "cm2_lam12"])
    d = (both.lam - both.cm2_lam12).abs()
    r2b = {"shared_rows": int(len(j)), "both_with_lambda": int(len(both)), "within_0.05": float((d <= 0.05).mean()),
           "max_abs_diff": float(d.max()), "median_abs_diff": float(d.median()),
           "lam_only_rebuilt": int((j.lam.notna() & j.cm2_lam12.isna()).sum()), "lam_only_baseline": int((j.lam.isna() & j.cm2_lam12.notna()).sum()),
           "pass_99": bool((d <= 0.05).mean() >= 0.99)}
    print("R2 rebuild", r2b, flush=True)
    meta = {"tables_meta": {k: v for k, v in t["meta"].items() if k not in ("excluded_maps",)}, "excluded_maps": t["meta"].get("excluded_maps"),
            "r2_overlap": r2o, "r2_rebuild": r2b, "hist_rows": int(len(h)), "series_rows": int(len(S)),
            "series_with_lam": int(S.lam.notna().sum())}
    json.dump(meta, open(os.path.join(HERE, "checks_r2.json"), "w"), indent=1, default=str)


def load_hist(unmask=False):
    S = pd.read_pickle(os.path.join(DATA, "hist_rows.pkl"))
    S["both"] = S.k1.notna() & S.k2.notna()          # population filter (both maps played), kept before masking
    if not unmask:
        m = S.split != "TRAIN"
        for c in OUTCOME_A:
            S.loc[m, c] = np.nan
    return S


# ------------------------------------------------------------------------------------------------ real-line holdout (B)
HOLD_FROM = "2026-11-09T00:00:00+00:00"
HOLD_TO = "2026-12-19T00:00:00+00:00"
BOOKS = ("prizepicks", "underdog")
OUTCOME_B = ("actual", "actual_maps", "hit", "result", "settled_at", "closing_line", "clv", "is_push", "won", "y", "hs12")


def _j(x, d=None):
    if isinstance(x, (dict, list)):
        return x
    if isinstance(x, str) and x:
        try:
            return json.loads(x)
        except ValueError:
            return d
    return d


def ts(s):
    s = str(s).replace("Z", "+00:00").replace(" ", "T")
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _rgz(p):
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def picks_raw():
    d = os.path.join(DATA, "picks")
    seen = {}
    for f in sorted(os.listdir(d)):
        if f.endswith(".json.gz"):
            for r in _rgz(os.path.join(d, f))["picks"]:
                seen[r["id"]] = r
    return [seen[k] for k in sorted(seen)]


def first_forecasts():
    d = os.path.join(DATA, "finputs")
    out = {}
    for f in sorted(os.listdir(d)):
        if f.endswith(".json.gz"):
            for r in _rgz(os.path.join(d, f))["rows"]:
                if r.get("kind") == "first" and r.get("pick_id") is not None:
                    pid = r["pick_id"]
                    if pid not in out or r["id"] < out[pid]["id"]:
                        out[pid] = r
    return out


def canon_map(rr):
    """Canonical match + start per pick id (research/proj_upgrade_2026_12_09/pu_data.py rule): result.hltv_match, else an
    hltv-<id> slug, else the slug's single hltv id; start = the most common listed start of the canonical match."""
    hm, slug_ids = {}, {}
    for r in rr:
        h = (_j(r.get("result"), {}) or {}).get("hltv_match")
        hm[r["id"]] = h
        if h:
            slug_ids.setdefault(r["match_slug"], set()).add(str(h))

    def canon(r):
        h = hm[r["id"]]
        slug = r["match_slug"] or ""
        if h:
            return f"hltv:{h}"
        if slug.startswith("hltv-") and slug[5:].isdigit():
            return f"hltv:{slug[5:]}"
        ids = slug_ids.get(slug) or ()
        return f"hltv:{next(iter(ids))}" if len(ids) == 1 else f"slug:{slug}"
    seen = {}
    cm = {}
    for r in rr:
        m = canon(r)
        cm[r["id"]] = m
        t = ts(r["match_start"])
        d = seen.setdefault(m, {})
        d[t] = d.get(t, 0) + 1
    mstart = {m: iso(sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]) for m, d in seen.items()}
    return cm, mstart


def _perf_fields(fc):
    pf = ((fc or {}).get("inputs") or {}).get("perf") or {}
    c2 = pf.get("cm2_live") or {}
    ci = c2.get("inputs") or {}
    rs = pf.get("round_share") or {}
    return {"version": pf.get("version"), "lam_row": pf.get("lambda"), "lam_k": pf.get("lambda_kills"), "hpk": pf.get("hs_per_kill"),
            "cm2_lam": c2.get("lambda"), "cm2_model": c2.get("model"), "tables_sha": c2.get("tables_sha"), "artifact_sha": c2.get("artifact_sha"),
            "features": c2.get("features"), "cin": ci or None, "pids": [int(x) for x in (pf.get("hltv_player_ids") or [])],
            "opp_id": pf.get("hltv_opp_team"), "team_id": rs.get("team_id"), "rs_opp_id": rs.get("opp_id"),
            "day": ci.get("day"), "lan": ci.get("lan")}


def holdout(unmask=False):
    """(rows, pool, counts). rows = the PREREG section 5 population (scored rows), pool = every first-grade perf-cm2 kills / HS
    Maps 1-2 forecast of a non-test pick (any book, any line type, any status) for MB-1's ten lambdas. Outcome fields only when
    unmask=True; the population filter (settled, numeric actual, not a push) is applied before masking."""
    rr = picks_raw()
    rr = [r for r in rr if r["id"] <= 53085]
    fcs = first_forecasts()
    cm, mstart = canon_map(rr)
    counts = {"picks_rows": len(rr), "first_forecasts": len(fcs)}
    rows, pool, cnt = [], [], {}

    def c(k):
        cnt[k] = cnt.get(k, 0) + 1
    for r in rr:
        if r.get("prop") not in ("kills", "hs") or str(r.get("scope") or "12") != "12":
            continue
        st = mstart[cm[r["id"]]]
        if not (HOLD_FROM <= st < HOLD_TO):
            continue
        fc = fcs.get(r["id"])
        pf = _perf_fields(fc) if fc else None
        if pf and pf["version"] == "perf-cm2" and r.get("test") != 1 and pf["cm2_lam"] is not None:
            pool.append({"pick_id": r["id"], "match": cm[r["id"]], "logged_at": iso(ts(r["logged_at"])), "prop": r["prop"],
                         "book": r.get("book"), "pids": tuple(pf["pids"]), "team_id": pf["team_id"], "opp_id": pf["opp_id"],
                         "team": r.get("team"), "cm2_lam": pf["cm2_lam"]})
        # scored population
        if r.get("on_board") not in (1, 2) or r.get("book") not in BOOKS or r.get("test") == 1:
            continue
        if r.get("line_type") != "standard":
            continue
        c("board_standard_kh12_window")
        if fc is None:
            c("no_first_forecast"); continue
        if pf["version"] != "perf-cm2":
            c("route_" + str(pf["version"])); continue
        if ts(r["logged_at"]) >= ts(r["match_start"]):
            c("logged_after_start"); continue
        c("perf_cm2_before_start")
        act = r.get("actual")
        settled = r.get("status") == "settled" and isinstance(act, (int, float))
        if not settled:
            c("status_" + str(r.get("status"))); continue
        if float(act) == float(r["line"]):
            c("push"); continue
        if r.get("pick") not in ("More", "Less"):
            c("no_pick"); continue
        c("scored")
        row = {"id": r["id"], "match": cm[r["id"]], "match_start": st, "logged_at": iso(ts(r["logged_at"])), "book": r["book"],
               "prop": r["prop"], "line": float(r["line"]), "pick": r["pick"], "p_pick": r.get("p_pick"), "p_more": r.get("p_more"),
               "player": r.get("player"), "team": r.get("team"), "opponent": r.get("opponent"), "lam_pick": r.get("lambda"),
               "recent_avg": ((fc.get("inputs") or {}).get("recent_avg")), "recent_n": ((fc.get("inputs") or {}).get("recent_n")),
               "fc_id": fc["id"], **pf}
        if unmask:
            row["actual"] = float(act)
            row["hit"] = r.get("hit")
        rows.append(row)
    counts.update(cnt)
    counts["pool"] = len(pool)
    return rows, pool, counts


if __name__ == "__main__":
    {"build": build}[sys.argv[1]]()
