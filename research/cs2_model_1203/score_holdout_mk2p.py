"""mk-2p PROSPECTIVE holdout scorer (CS2 model track; protocol PROTOCOL.md in this folder). Read-only, local files only.

Three commands:
  freeze  --picks P.jsonl.gz --forecasts F.jsonl.gz --out BUNDLE.jsonl.gz
          one row per line, exactly as /admin/picks.json and /admin/forecasts_page.json (no inputs) page them, pulled
          with a fixed cutoff id AFTER the holdout end + grace. Keeps the picks of canonical matches that start inside the
          holdout window and their forecasts, writes ONE deterministic bundle and prints its sha256 (record it).
  status  --frozen BUNDLE    counts only (matches / props / refusals) - never an error, hit, bias or chance metric.
  final   --frozen BUNDLE --repo <cs2_scout checkout> [--rerun]
          the ONE scoring look. Refuses before the stop rule is met (holdout end + grace), refuses a bundle built before
          that, verifies the frozen parameters (FROZEN_PARAMS_SHA) and every allowed model_version tag (perf.py /
          perf_live.py at the tag's commit byte-equal to the frozen hashes, no non-default grade env switch). Writes
          RESULT_mk2p.json (deterministic: no wall clock inside) and RECEIPT_mk2p.json (input / output sha256 values).
          A second `final` refuses; `final --rerun` is allowed only with the same bundle, parameters, allowlist and
          scorer, and must reproduce the same result sha256 (prints IDENTICAL, else exits 2).

Unit (same as development): distinct prop = (player_id, canonical match, stat, period); canonical match =
picks.result.hltv_match when present, else sorted(team, opponent) + earliest start date. Start of a match = the EARLIEST
listed match_start of any pick of that canonical match. Window: REGISTERED_AT < start <= REGISTERED_AT + holdout_days
(data cutoff; a later start is excluded). Lines: line_type standard on PrizePicks / Underdog (real offered lines only).
The forecast used for a prop = its LATEST forecast logged before the start (over all its lines / books; ties ->
PrizePicks); the prop is eligible only if THAT forecast is on the perf-2 route (forecasts.shadow lm0.live_source, else
old_spread.source), carries a market price (odds_source not null), and has an allowed model_version. Void excluded; push
kept for projection error, counted separately and excluded from side hit and calibration.
Clustering for every CI = canonical match (bootstrap, params bootstrap_draws, seed)."""
import argparse, gzip, hashlib, io, json, os, subprocess, sys
from datetime import datetime, timedelta, timezone

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import cr1   # noqa: E402
import mk2p  # noqa: E402

REGISTERED_AT = None        # ISO-8601 UTC, set ONCE by the main session at registration. Never edited after.
FROZEN_PARAMS_SHA = None    # sha256 of frozen_params_mk2p.json, set ONCE at registration. Never edited after.
PARAMS = os.path.join(HERE, "frozen_params_mk2p.json")
ALLOWLIST = os.path.join(HERE, "allowed_tags_mk2p.json")
RESULT = "RESULT_mk2p.json"
RECEIPT = "RECEIPT_mk2p.json"
nz = mk2p.nz


class Refused(SystemExit):
    pass


def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def ts(s):
    s = nz(s)
    if s is None:
        return None
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(timezone.utc)


def fnum(v):
    try:
        v = nz(v)
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def jload(v):
    v = nz(v)
    if v is None or isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return None


def rd(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def registration(reg=None, params_sha=None):
    reg = REGISTERED_AT if reg is None else reg
    want = FROZEN_PARAMS_SHA if params_sha is None else params_sha
    if reg is None or want is None:
        raise Refused("REFUSED: REGISTERED_AT / FROZEN_PARAMS_SHA unset - mk-2p is not registered; nothing is scored.")
    got = sha_file(PARAMS)
    if got != want:
        raise Refused(f"REFUSED: frozen_params_mk2p.json sha256 {got} != FROZEN_PARAMS_SHA {want}")
    P = json.load(open(PARAMS, encoding="utf-8"))
    r = ts(reg)
    return r, r + timedelta(days=P["holdout_days"]), P, got


def canon_key(p, start_date):
    res = jload(p.get("result"))
    if isinstance(res, dict) and nz(res.get("hltv_match")):
        return f"hltv:{res['hltv_match']}"
    teams = sorted(str(nz(x) or "").strip().lower() for x in (p.get("team"), p.get("opponent")))
    return "pair:" + "|".join(teams) + "|" + start_date


def match_starts(picks):
    """canonical match -> earliest listed start. Pair keys use the pick's own start date first, then are merged on
    the earliest start (a later listing can never move a match later)."""
    starts, key_of = {}, {}
    for p in picks:
        t = ts(p.get("match_start"))
        if t is None:
            continue
        k = canon_key(p, t.date().isoformat())
        key_of[int(p["id"])] = k
        starts[k] = min(starts.get(k, t), t)
    return starts, key_of


# ------------------------------------------------------------------------------------------------------------- freeze
def freeze(picks_path, fc_path, out, reg, end, now=None):
    picks = sorted(rd(picks_path), key=lambda p: int(p["id"]))
    starts, key_of = match_starts(picks)
    inwin = {k for k, t in starts.items() if reg < t <= end}
    kp = [p for p in picks if key_of.get(int(p["id"])) in inwin]
    pids = {int(p["id"]) for p in kp}
    fc = sorted((f for f in rd(fc_path) if nz(f.get("pick_id")) is not None and int(f["pick_id"]) in pids),
                key=lambda f: int(f["id"]))
    meta = {"kind": "mk2p-frozen-bundle", "built_at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
            "registered_at": reg.isoformat(), "window_end": end.isoformat(),
            "source_sha256": {"picks": sha_file(picks_path), "forecasts": sha_file(fc_path)},
            "n_picks": len(kp), "n_forecasts": len(fc), "n_matches": len(inwin)}
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as g:
        g.write((json.dumps({"meta": meta}, sort_keys=True) + "\n").encode())
        for p in kp:
            g.write((json.dumps({"pick": p}, sort_keys=True) + "\n").encode())
        for f in fc:
            g.write((json.dumps({"forecast": f}, sort_keys=True) + "\n").encode())
    with open(out, "wb") as f:
        f.write(buf.getvalue())
    return sha_file(out), meta


def read_bundle(path):
    meta, picks, fcs = None, [], []
    for x in rd(path):
        if "meta" in x:
            meta = x["meta"]
        elif "pick" in x:
            picks.append(x["pick"])
        elif "forecast" in x:
            fcs.append(x["forecast"])
    if not meta or meta.get("kind") != "mk2p-frozen-bundle":
        raise Refused("REFUSED: not an mk-2p frozen bundle")
    return meta, picks, fcs


# ------------------------------------------------------------------------------------------------------------- build
def route_of(f):
    sh = jload(f.get("shadow"))
    if isinstance(sh, dict):
        lm0, old = sh.get("lm0"), sh.get("old_spread")
        src = (lm0 or {}).get("live_source") if isinstance(lm0, dict) else None
        if src is None and isinstance(old, dict):
            src = old.get("source")
        return src
    return nz(f.get("shadow_lm0_source")) or nz(f.get("shadow_old_spread_source"))   # snapshot-style reduced rows


def build(picks, fcs, reg, end, P, allowed):
    starts, key_of = match_starts(picks)
    pick_by = {int(p["id"]): p for p in picks}
    refused = {k: 0 for k in ("start_outside_window", "not_standard_pp_ud", "void_or_unsettled", "no_pregame_forecast",
                              "latest_forecast_not_perf2", "latest_forecast_no_market", "model_version_not_allowed")}
    by_tag = {}
    cand = {}
    for f in fcs:
        p = pick_by.get(int(f["pick_id"]))
        k = key_of.get(int(f["pick_id"]))
        if p is None or k is None:
            continue
        start = starts[k]
        la = ts(f.get("logged_at"))
        if la is None or la >= start:
            continue                                     # not pregame: never usable
        key = (str(nz(p.get("player_id")) or p.get("player")), k, p.get("prop"), str(nz(p.get("scope")) or "12"))
        rank = (la, p.get("book") == "prizepicks", int(f["id"]))
        if key not in cand or rank > cand[key][0]:
            cand[key] = (rank, f, p, start)
    # every prop that had any pick in the window (for the no-pregame-forecast count)
    allkeys = {(str(nz(p.get("player_id")) or p.get("player")), key_of[int(p["id"])], p.get("prop"), str(nz(p.get("scope")) or "12"))
               for p in picks if int(p["id"]) in key_of}
    refused["no_pregame_forecast"] = len(allkeys - set(cand))
    rows = []
    kills_lam = {}
    for key, (_, f, p, start) in cand.items():
        if not (reg < start <= end):
            refused["start_outside_window"] += 1; continue
        if p.get("line_type") != P["line_type"] or p.get("book") not in P["books"]:
            refused["not_standard_pp_ud"] += 1; continue
        act = fnum(p.get("actual"))
        if p.get("status") not in ("settled", "push") or act is None:
            refused["void_or_unsettled"] += 1; continue
        if route_of(f) != P["route"]:
            refused["latest_forecast_not_perf2"] += 1; continue
        if not mk2p.market_present(f.get("odds_source"), f.get("p_win")):
            refused["latest_forecast_no_market"] += 1; continue
        tag = nz(f.get("model_version"))
        if tag not in allowed:
            refused["model_version_not_allowed"] += 1; by_tag[str(tag)] = by_tag.get(str(tag), 0) + 1; continue
        pr = jload(f.get("probs_raw"))
        line = float(nz(f.get("line")) if nz(f.get("line")) is not None else p["line"])
        lam = float(f["lambda"])
        outcome = "push" if act == line else ("over" if act > line else "under")
        rows.append(dict(key="|".join(key), match=key[1], player=key[0], stat=key[2], scope=key[3], line=line, lam=lam,
                         actual=act, outcome=outcome, p_win=float(f["p_win"]), team=p.get("team"), tag=tag,
                         live_side={"More": "over", "Less": "under"}.get(nz(f.get("pick"))),
                         live_pc=(pr["over"] / (pr["over"] + pr["under"]) if isinstance(pr, dict) and pr.get("over") is not None
                                  and (pr["over"] + pr["under"]) > 0 else None),
                         start=start.isoformat()))
        if key[2] == "kills":
            kills_lam[(key[0], key[1], key[3])] = lam
    for r in rows:                                       # HS chance needs the same player's kills projection (as development)
        r["lam_kills"] = kills_lam.get((r["player"], r["match"], r["scope"])) if r["stat"] == "hs" else None
    rows.sort(key=lambda r: r["key"])
    refused["model_version_not_allowed_by_tag"] = dict(sorted(by_tag.items()))
    return rows, refused


# ------------------------------------------------------------------------------------------------------------- score
class Boot:
    def __init__(self, events, B, seed):
        self.u, self.idx = np.unique(np.asarray(events), return_inverse=True)
        rng = np.random.default_rng(seed)
        self.W = np.stack([np.bincount(rng.integers(0, len(self.u), len(self.u)), minlength=len(self.u)) for _ in range(B)])[:, self.idx]

    def mean(self, x, m=None):
        x = np.asarray(x, float); m = np.isfinite(x) if m is None else (m & np.isfinite(x))
        xs = np.where(m, x, 0.0); ms = m.astype(float)
        pt = xs.sum() / max(ms.sum(), 1e-12)
        vals = (self.W @ xs) / np.maximum(self.W @ ms, 1e-12)
        return [round(float(pt), 6), round(float(np.quantile(vals, .025)), 6), round(float(np.quantile(vals, .975)), 6)]


def logit_slope(p, y):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4); y = np.asarray(y, float)
    x = np.log(p / (1 - p)); a, b = 0.0, 1.0
    for _ in range(25):
        mu = 1 / (1 + np.exp(-(a + b * x))); v = mu * (1 - mu)
        g0, g1 = (y - mu).sum(), ((y - mu) * x).sum(); h00, h01, h11 = v.sum(), (v * x).sum(), (v * x * x).sum()
        det = h00 * h11 - h01 * h01
        if not np.isfinite(det) or abs(det) < 1e-12:
            return None
        a, b = a + (h11 * g0 - h01 * g1) / det, b + (-h01 * g0 + h00 * g1) / det
    return round(float(b), 6) if np.isfinite(b) else None


def chance(r, x):
    if r["stat"] == "kills":
        return cr1.p_over("kills", r["scope"], x, r["line"])
    if r["lam_kills"]:
        return cr1.p_over("hs", r["scope"], x, r["line"], r["lam_kills"] * x / r["lam"], r["lam"] / r["lam_kills"])
    return None


def score(rows, P):
    C = P["C"]; bt = Boot([r["match"] for r in rows], P["bootstrap_draws"], P["seed"])
    act = np.array([r["actual"] for r in rows]); lam = np.array([r["lam"] for r in rows]); line = np.array([r["line"] for r in rows])
    push = np.array([r["outcome"] == "push" for r in rows])
    over = np.where(push, np.nan, np.array([float(r["outcome"] == "over") for r in rows]))
    arms = {"live": lam, "mk2p": np.array([mk2p.adjust(r["lam"], r["p_win"], C) for r in rows]),
            "placebo": np.array([mk2p.placebo(r["lam"], r["p_win"], C, r["match"], r["team"]) for r in rows])}
    live_hit = np.array([np.nan if r["outcome"] == "push" or r["live_side"] is None else float(r["live_side"] == r["outcome"]) for r in rows])
    out = {"n_props": len(rows), "n_matches": len({r["match"] for r in rows}), "n_push": int(push.sum()),
           "by_stat": {s: sum(r["stat"] == s for r in rows) for s in ("kills", "hs")},
           "by_scope": {s: sum(r["scope"] == s for r in rows) for s in ("1", "12", "123")},
           "by_model_version": {t: sum(r["tag"] == t for r in rows) for t in sorted({r["tag"] for r in rows})}}
    for k, l2 in arms.items():
        side = [r["live_side"] if k == "live" else cr1.side_after(r["live_side"], r["lam"], x, r["line"]) for r, x in zip(rows, l2)]
        hit = np.array([np.nan if r["outcome"] == "push" or s is None else float(s == r["outcome"]) for r, s in zip(rows, side)])
        o = {"projection": {"bias_lam_minus_actual": bt.mean(l2 - act), "MAE": bt.mean(np.abs(l2 - act)),
                            "MAE_minus_book_line_MAE": bt.mean(np.abs(l2 - act) - np.abs(line - act))},
             "selection": {"side_hit_at_offered_line": bt.mean(hit), "n_side_scored": int(np.isfinite(hit).sum()),
                           "pushes_excluded": int(push.sum())}}
        if k != "live":
            o["projection"]["paired_MAE_diff_vs_live"] = bt.mean(np.abs(l2 - act) - np.abs(lam - act))
            o["projection"]["paired_sqerr_diff_vs_live"] = bt.mean((l2 - act) ** 2 - (lam - act) ** 2)
            o["selection"]["paired_hit_diff_vs_live"] = bt.mean(hit - live_hit, np.isfinite(hit) & np.isfinite(live_hit))
            fl = np.array([s != r["live_side"] for r, s in zip(rows, side)])
            o["selection"]["flips"] = int(fl.sum())
            o["selection"]["flips_hit"] = round(float(np.nanmean(hit[fl])), 6) if np.isfinite(hit[fl]).any() else None
            o["selection"]["flips_live_hit"] = round(float(np.nanmean(live_hit[fl])), 6) if np.isfinite(live_hit[fl]).any() else None
        pc = np.array([np.nan if r["live_pc"] is None else r["live_pc"] for r in rows]) if k == "live" else \
            np.array([np.nan if (c := chance(r, x)) is None else c for r, x in zip(rows, l2)])
        m = np.isfinite(pc) & np.isfinite(over)
        o["calibration"] = {"slope_raw_over_chance": logit_slope(pc[m], over[m]) if m.sum() >= 100 else None, "n": int(m.sum()),
                            "brier": bt.mean((pc - over) ** 2, m),
                            "mean_chance_minus_over_rate": bt.mean(pc - over, m)}
        o["payout_SIMULATED"] = {"even_money_units_per_100_props_SIMULATED": round(200 * o["selection"]["side_hit_at_offered_line"][0] - 100, 4),
                                 "pickem_break_even_per_leg_2pick_power_3x": 0.5774}
        out[k] = o
    c, pl = out["mk2p"], out["placebo"]
    out["pass_rule"] = {
        "P1_mk2p_paired_MAE_upper_CI_below_0": c["projection"]["paired_MAE_diff_vs_live"][2] < 0,
        "P2_side_noninferior_lower_CI_above_margin": c["selection"]["paired_hit_diff_vs_live"][1] > P["p2_noninferiority_margin"],
        "P2_min_flips": c["selection"]["flips"] >= P["p2_min_flips"],
        "P3_placebo_does_not_pass_P1": not (pl["projection"]["paired_MAE_diff_vs_live"][2] < 0)}
    out["pass_rule"]["PASS"] = all(out["pass_rule"].values())
    return out


# ------------------------------------------------------------------------------------------------------------- commands
def allowed_tags(repo, P):
    """Allowed model_version tags. Each entry {tag, commit, env_switches_non_default: []} is VERIFIED here: perf.py and
    perf_live.py at that commit must hash to the frozen values and no grade env switch may be non-default."""
    entries = json.load(open(ALLOWLIST, encoding="utf-8"))
    if not entries:
        raise Refused("REFUSED: allowed_tags_mk2p.json is empty (the registration tag is added at registration)")
    out = set()
    for e in entries:
        if e.get("env_switches_non_default"):
            raise Refused(f"REFUSED: allowlist tag {e.get('tag')} runs with non-default grade env switches")
        for fn, want in (("perf.py", P["perf_py_sha256"]), ("perf_live.py", P["perf_live_py_sha256"])):
            blob = subprocess.run(["git", "-C", repo, "show", f"{e['commit']}:{fn}"], capture_output=True, check=True).stdout
            if hashlib.sha256(blob).hexdigest() != want:
                raise Refused(f"REFUSED: {fn} at {e['commit']} (tag {e['tag']}) differs from the frozen hash")
        out.add(e["tag"])
    return out


def cmd_status(a, reg=None, params_sha=None):
    r, end, P, _ = registration(reg, params_sha)
    meta, picks, fcs = read_bundle(a.frozen)
    rows, refused = build(picks, fcs, r, end, P, {nz(f.get("model_version")) for f in fcs})
    st = {"decision": "STATUS ONLY - counts, no outcome metric", "window": [r.isoformat(), end.isoformat()],
          "eligible_props_any_tag": len(rows), "eligible_matches_any_tag": len({x["match"] for x in rows}),
          "by_model_version": {t: sum(x["tag"] == t for x in rows) for t in sorted({x["tag"] for x in rows})},
          "refused": {k: v for k, v in refused.items() if k != "model_version_not_allowed_by_tag"}}
    print(json.dumps(st, indent=1, sort_keys=True))
    return st


def cmd_final(a, now=None, reg=None, params_sha=None):
    r, end, P, psha = registration(reg, params_sha)
    now = now or datetime.now(timezone.utc)
    due = end + timedelta(days=P["settle_grace_days"])
    if now < due:
        raise Refused(f"NOT DUE: the one scoring look is at {due.isoformat()} (holdout end + grace); nothing is scored.")
    meta, picks, fcs = read_bundle(a.frozen)
    if ts(meta["built_at"]) < due or meta["registered_at"] != r.isoformat() or meta["window_end"] != end.isoformat():
        raise Refused("REFUSED: the bundle was built before the stop rule was met, or for another window")
    allowed = allowed_tags(a.repo, P)
    shas = {"bundle": sha_file(a.frozen), "params": psha, "allowlist": sha_file(ALLOWLIST),
            "scorer": sha_file(os.path.abspath(__file__)), "candidate": sha_file(os.path.join(HERE, "mk2p.py")),
            "cr1_helpers": sha_file(os.path.join(HERE, "cr1.py")), "perf_frozen": sha_file(os.path.join(HERE, "perf_frozen_86ed0d9b.py"))}
    rec_path = os.path.join(a.out_dir, RECEIPT)
    if os.path.exists(rec_path):
        old = json.load(open(rec_path, encoding="utf-8"))
        if not a.rerun:
            raise Refused(f"REFUSED: already scored once (receipt {rec_path}); only `final --rerun` with the same inputs is allowed")
        if old["inputs_sha256"] != shas:
            raise Refused("REFUSED: --rerun needs the same bundle, parameters, allowlist and code as the first look")
    rows, refused = build(picks, fcs, r, end, P, allowed)
    res = {"candidate": P["version"], "window": [r.isoformat(), end.isoformat()], "refused": refused,
           "n_props": len(rows), "n_matches": len({x["match"] for x in rows}), "min_size": [P["min_matches"], P["min_props"]]}
    if res["n_matches"] < P["min_matches"] or res["n_props"] < P["min_props"]:
        res["decision"] = "UNDERPOWERED at the stop: no conclusion (below the minimum holdout size)"
    else:
        res["result"] = score(rows, P)
        res["decision"] = ("PASS on the registered rule (candidate for an owner preview; not a promotion, and not the "
                           "owner's hit-rate acceptance bar)" if res["result"]["pass_rule"]["PASS"]
                           else "NO DEMONSTRATED INCREMENTAL VALUE IN THIS TESTED SAMPLE")
    txt = json.dumps(res, indent=1, sort_keys=True)
    out_sha = hashlib.sha256(txt.encode()).hexdigest()
    if os.path.exists(rec_path):
        same = old["result_sha256"] == out_sha
        print(txt)
        print("RERUN:", "IDENTICAL" if same else "MISMATCH", out_sha)
        if not same:
            raise SystemExit(2)
        return res
    with open(os.path.join(a.out_dir, RESULT), "w", encoding="utf-8", newline="\n") as f:
        f.write(txt)
    json.dump({"scored_at": now.isoformat(timespec="seconds"), "inputs_sha256": shas, "result_sha256": out_sha,
               "registered_at": r.isoformat()}, open(rec_path, "w", encoding="utf-8", newline="\n"), indent=1, sort_keys=True)
    print(txt)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("freeze"); f.add_argument("--picks", required=True); f.add_argument("--forecasts", required=True)
    f.add_argument("--out", required=True)
    s = sub.add_parser("status"); s.add_argument("--frozen", required=True)
    g = sub.add_parser("final"); g.add_argument("--frozen", required=True); g.add_argument("--repo", required=True)
    g.add_argument("--rerun", action="store_true"); g.add_argument("--out-dir", dest="out_dir", default=HERE)
    a = ap.parse_args(argv)
    if a.cmd == "freeze":
        r, end, _, _ = registration()
        sha, meta = freeze(a.picks, a.forecasts, a.out, r, end)
        print(json.dumps({"bundle_sha256": sha, "meta": meta}, indent=1))
    elif a.cmd == "status":
        cmd_status(a)
    else:
        cmd_final(a)


if __name__ == "__main__":
    main()
