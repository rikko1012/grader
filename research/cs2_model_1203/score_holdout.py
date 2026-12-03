"""cr-1 PROSPECTIVE holdout scorer (CS2 model track; protocol PROTOCOL.md in this folder). Read-only, local files only.

It refuses to run until REGISTERED_AT is set (registration is done by the main session once capture is live), and it
never scores a prop whose game started at or before REGISTERED_AT.

Inputs (all pulled with PAGED admin exports only, saved as .jsonl.gz, one JSON object per line):
  --capture    /admin/cr1_capture.json?after=<id>&limit=2000 rows      (cr1_capture.db, flag CS2_CR1_CAPTURE)
  --picks      /admin/picks.json?after=<id>&limit=1000&cutoff=<id> rows (settlement: actual, status, book, line_type, result)
  --forecasts  /admin/forecasts_page.json?after=<id>&limit=2000&cutoff=<id> rows (no inputs; pick, p_more, probs_raw)

Unit (same as development, build_dev.py): distinct prop = (player_id, canonical match, stat, period); canonical match =
picks.result.hltv_match when present, else sorted(team, opponent) + match_start date. Standard lines on PrizePicks /
Underdog, settled with a numeric actual (void excluded; push kept for error, excluded from side hit). The forecast used is
the LAST captured forecast of that prop that is pregame and on the perf-2 route; start = the EARLIEST listed start of
any pick of the canonical match; pregame = capture.logged_at < start, capture.read_at < start and (when a snap_date is
present) snap_date < match day. A captured row with no team ids, no snapshot or a failed rank read is KEPT with d = 0
(as in development) and counted under kept_with_d0. If the prop has that on several lines/books, the latest one is kept
(ties -> prizepicks). Fixed sample at the stop: matches starting before REGISTERED_AT + 120 days, then the first 300 by
start; scoring waits SETTLE_GRACE_DAYS after the 300th match's start (or after day 120) so earlier games can settle. Clustering for every CI = canonical match (2,000 bootstrap draws, seed 20261203).

usage: python score_holdout.py --capture cap.jsonl.gz --picks picks.jsonl.gz --forecasts fc.jsonl.gz [--out result.json]
"""
import argparse, gzip, json, math, sys
from datetime import datetime, timedelta, timezone

import numpy as np

sys.path.insert(0, "C:/Users/tikic/cs2_scout_ops/logs/model_1203/cs2")
import cr1  # noqa: E402

REGISTERED_AT = None            # ISO-8601 UTC, set ONCE by the main session at registration (capture live). Never edited after.
B_FROZEN = 0.0235               # frozen_constants.json cr1_B (0.023455) rounded; dev fit Oct 11 - Nov 28
C_REF_MARKET = 0.188            # reference arm only (no pass weight): lam x (1 + C (p_win - 0.5)) where a market exists
MIN_MATCHES, MIN_PROPS = 150, 2000
MAX_MATCHES, MAX_DAYS = 300, 120
SETTLE_GRACE_DAYS = 3        # either stop is scored 3 days after it (300th match's start / day 120) so its games can settle
SEED = 20261203


def ts(s):
    if s is None:
        return None
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(timezone.utc)


def rd(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def canon(p):
    res = p.get("result")
    if isinstance(res, str):
        try:
            res = json.loads(res)
        except ValueError:
            res = None
    if isinstance(res, dict) and res.get("hltv_match"):
        return f"hltv:{res['hltv_match']}"
    teams = sorted(str(x or "").strip().lower() for x in (p.get("team"), p.get("opponent")))
    return "pair:" + "|".join(teams) + "|" + str(p.get("match_start"))[:10]


def fnum(v):
    try:
        return None if v in (None, "", "None") else float(v)
    except (TypeError, ValueError):
        return None


class Boot:
    def __init__(self, events, B=2000, seed=SEED):
        self.u, self.idx = np.unique(np.asarray(events), return_inverse=True)
        rng = np.random.default_rng(seed)
        self.draws = [np.bincount(rng.integers(0, len(self.u), len(self.u)), minlength=len(self.u)) for _ in range(B)]

    def mean(self, x, m=None):
        x = np.asarray(x, float); m = np.isfinite(x) if m is None else (m & np.isfinite(x))
        xs = np.where(m, x, 0.0); ms = m.astype(float)
        pt = xs.sum() / max(ms.sum(), 1e-9)
        vals = []
        for c in self.draws:
            w = c[self.idx]
            vals.append((w * xs).sum() / max((w * ms).sum(), 1e-9))
        return [float(pt), float(np.quantile(vals, .025)), float(np.quantile(vals, .975))]

    def diff(self, x, m1, m2):
        x = np.asarray(x, float); f = np.isfinite(x); xs = np.where(f, x, 0.0)
        a, b = (m1 & f).astype(float), (m2 & f).astype(float)
        g = lambda w: (w * xs * a).sum() / max((w * a).sum(), 1e-9) - (w * xs * b).sum() / max((w * b).sum(), 1e-9)
        vals = [g(c[self.idx]) for c in self.draws]
        return [float(g(np.ones(len(x)))), float(np.quantile(vals, .025)), float(np.quantile(vals, .975))]


def logit_slope(p, y):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4); y = np.asarray(y, float)
    x = np.log(p / (1 - p)); a, b = 0.0, 1.0
    for _ in range(25):
        mu = 1 / (1 + np.exp(-(a + b * x))); v = mu * (1 - mu)
        g0, g1 = (y - mu).sum(), ((y - mu) * x).sum(); h00, h01, h11 = v.sum(), (v * x).sum(), (v * x * x).sum()
        det = h00 * h11 - h01 * h01
        if not np.isfinite(det) or abs(det) < 1e-12:
            return None                 # no spread in the chances (e.g. all 0.5): slope undefined
        a, b = a + (h11 * g0 - h01 * g1) / det, b + (-h01 * g0 + h00 * g1) / det
    return float(b) if np.isfinite(b) else None


def build(cap_path, picks_path, fc_path, reg):
    picks = {}
    cstart = {}                                  # canonical match -> EARLIEST listed start of any of its picks
    for p in rd(picks_path):
        picks[int(p["id"])] = p
        t = ts(p.get("match_start"))
        if t is not None:
            k = canon(p)
            cstart[k] = min(cstart.get(k, t), t)
    fcs = {}
    for f in rd(fc_path):
        fcs[int(f["id"])] = f
    refused = {"game_started_at_or_before_registration": 0, "capture_not_pregame": 0, "not_perf2_route": 0,
               "no_pick_or_forecast_row": 0, "not_standard_pp_ud": 0, "not_settled": 0}
    kept_d0 = {"no_team_ids": 0, "no_snapshot_or_rank_read_failed": 0}
    best = {}
    for c in rd(cap_path):
        p = picks.get(int(c.get("pick_id") or -1)); f = fcs.get(int(c.get("forecast_id") or -1))
        if p is None or f is None:
            refused["no_pick_or_forecast_row"] += 1; continue
        start = cstart.get(canon(p))
        if start is None or start <= reg:
            refused["game_started_at_or_before_registration"] += 1; continue
        la, ra = ts(c.get("logged_at")), ts(c.get("read_at"))
        if la is None or ra is None or la >= start or ra >= start or (
                c.get("snap_date") is not None and c["snap_date"] >= start.date().isoformat()):
            refused["capture_not_pregame"] += 1; continue
        if c.get("source") != cr1.ROUTE:
            refused["not_perf2_route"] += 1; continue
        if p.get("line_type") != "standard" or p.get("book") not in ("prizepicks", "underdog"):
            refused["not_standard_pp_ud"] += 1; continue
        act = fnum(p.get("actual"))
        if p.get("status") not in ("settled", "push") or act is None:
            refused["not_settled"] += 1; continue
        key = (str(p.get("player_id")), canon(p), p.get("prop"), str(p.get("scope") or "12"))
        rank = (la, p.get("book") == "prizepicks")
        if key not in best or rank > best[key][0]:
            best[key] = (rank, c, p, f, act, start)
    rows = []
    for key, (_, c, p, f, act, start) in best.items():
        line = float(p["line"]); lam = float(c["lambda"])
        rec = json.loads(c["rec"]) if isinstance(c.get("rec"), str) else (c.get("rec") or {})
        have_ids = c.get("team_id") is not None and c.get("opp_id") is not None
        have_snap = c.get("snap_date") is not None
        if not have_ids:
            kept_d0["no_team_ids"] += 1                       # same as development: d = 0, projection unchanged
        elif not have_snap:
            kept_d0["no_snapshot_or_rank_read_failed"] += 1
        d = cr1.direction(c.get("own_rank"), c.get("opp_rank"), have_ids, have_snap)
        pr = json.loads(f["probs_raw"]) if isinstance(f.get("probs_raw"), str) and f["probs_raw"] not in ("", "None") else None
        live_side = {"More": "over", "Less": "under"}.get(f.get("pick"))
        outcome = "push" if act == line else ("over" if act > line else "under")
        rows.append(dict(match=key[1], stat=key[2], scope=key[3], line=line, lam=lam, actual=act, d=d, outcome=outcome,
                         live_side=live_side, p_win=fnum(c.get("p_win")), team=p.get("team"),
                         live_pc=(pr["over"] / (pr["over"] + pr["under"]) if pr and pr.get("over") is not None and pr["over"] + pr["under"] > 0 else None),
                         lam_kills=fnum(rec.get("lambda_kills")), hs_per_kill=fnum(rec.get("hs_per_kill")), start=start.isoformat()))
    refused["kept_with_d0"] = kept_d0
    return rows, refused


def truncate(rows, reg):
    """The fixed sample: matches starting before REGISTERED_AT + MAX_DAYS, then the first MAX_MATCHES of them by start
    (ties by match key). A later run therefore cannot change the sample."""
    starts = {}
    for r in rows:
        starts[r["match"]] = min(starts.get(r["match"], r["start"]), r["start"])
    lim = (reg + timedelta(days=MAX_DAYS)).isoformat()
    keep = sorted((s, m) for m, s in starts.items() if s < lim)[:MAX_MATCHES]
    keep = {m for _, m in keep}
    return [r for r in rows if r["match"] in keep]


def score(rows):
    ev = [r["match"] for r in rows]; bt = Boot(ev)
    act = np.array([r["actual"] for r in rows]); lam = np.array([r["lam"] for r in rows]); line = np.array([r["line"] for r in rows])
    d = np.array([r["d"] for r in rows])
    arms = {"live": lam, "cr1": lam * (1 + B_FROZEN * d),
            "placebo": lam * (1 + B_FROZEN * np.array([cr1.placebo_sign(r["match"], r["team"]) for r in rows]) * np.abs(d)),
            "ref_market": np.array([r["lam"] * (1 + C_REF_MARKET * (r["p_win"] - 0.5)) if r["p_win"] is not None else r["lam"] for r in rows])}
    live_hit = np.array([np.nan if r["outcome"] == "push" or r["live_side"] is None else float(r["live_side"] == r["outcome"]) for r in rows])
    over = np.array([np.nan if r["outcome"] == "push" else float(r["outcome"] == "over") for r in rows])
    out = {"n_props": len(rows), "n_matches": len(set(ev)), "n_d_nonzero": int((d != 0).sum()),
           "n_fav": int((d == 1).sum()), "n_dog": int((d == -1).sum()),
           "by_stat": {s: sum(r["stat"] == s for r in rows) for s in ("kills", "hs")},
           "by_scope": {s: sum(r["scope"] == s for r in rows) for s in ("1", "12", "123")}}
    for k, l2 in arms.items():
        side = [r["live_side"] if k == "live" else cr1.side_after(r["live_side"], r["lam"], x, r["line"]) for r, x in zip(rows, l2)]
        hit = np.array([np.nan if r["outcome"] == "push" or s is None else float(s == r["outcome"]) for r, s in zip(rows, side)])
        o = {"projection": {"bias_lam_minus_actual": bt.mean(l2 - act), "MAE": bt.mean(np.abs(l2 - act)),
                            "MAE_minus_book_line_MAE": bt.mean(np.abs(l2 - act) - np.abs(line - act)),
                            "fav_minus_dog_bias": bt.diff(l2 - act, d == 1, d == -1)},
             "side": {"hit_at_offered_line": bt.mean(hit), "n": int(np.isfinite(hit).sum())}}
        if k != "live":
            o["projection"]["paired_MAE_diff_vs_live"] = bt.mean(np.abs(l2 - act) - np.abs(lam - act))
            o["projection"]["paired_sqerr_diff_vs_live"] = bt.mean((l2 - act) ** 2 - (lam - act) ** 2)
            o["side"]["paired_hit_diff_vs_live"] = bt.mean(hit - live_hit)
            fl = np.array([s != r["live_side"] for r, s in zip(rows, side)])
            o["side"]["flips"] = int(fl.sum())
            o["side"]["flips_hit"] = float(np.nanmean(hit[fl])) if fl.any() else None
        if k == "live":
            pc = np.array([np.nan if r["live_pc"] is None else r["live_pc"] for r in rows])
        else:
            pc = np.array([np.nan if (c := (cr1.p_over("kills", r["scope"], x, r["line"]) if r["stat"] == "kills" else
                                         (cr1.p_over("hs", r["scope"], x, r["line"], r["lam_kills"] * x / r["lam"], r["hs_per_kill"])
                                          if r["lam_kills"] and r["hs_per_kill"] else None))) is None else c for r, x in zip(rows, l2)])
        m = np.isfinite(pc) & np.isfinite(over)
        o["calibration"] = {"slope": logit_slope(pc[m], over[m]) if m.sum() >= 100 else None, "n": int(m.sum())}
        o["payout_simulated"] = {"even_money_units_per_100_props_SIMULATED": 200 * o["side"]["hit_at_offered_line"][0] - 100,
                                 "pickem_break_even_per_leg_2pick_power_3x": 0.5774}
        out[k] = o
    # PASS RULE (PROTOCOL.md s.4), decided before registration
    c, pl, lv = out["cr1"], out["placebo"], out["live"]
    out["pass_rule"] = {
        "P1_cr1_paired_MAE_upper_CI_below_0": c["projection"]["paired_MAE_diff_vs_live"][2] < 0,
        "P2_cr1_side_hit_not_lower_point": c["side"]["paired_hit_diff_vs_live"][0] >= 0,
        "P3_placebo_does_not_pass_P1": not (pl["projection"]["paired_MAE_diff_vs_live"][2] < 0),
        "P4_live_fav_minus_dog_gap_negative_point": lv["projection"]["fav_minus_dog_bias"][0] < 0}
    out["pass_rule"]["PASS"] = all(out["pass_rule"].values())
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--capture", required=True); ap.add_argument("--picks", required=True); ap.add_argument("--forecasts", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    if REGISTERED_AT is None:
        raise SystemExit("REFUSED: REGISTERED_AT is None - cr-1 is not registered yet; nothing is scored.")
    reg = ts(REGISTERED_AT)
    rows, refused = build(a.capture, a.picks, a.forecasts, reg)
    assert all(ts(r["start"]) > reg for r in rows), "a row whose game started at/before registration reached scoring"
    now = datetime.now(timezone.utc)
    rows = truncate(rows, reg)
    nm = len({r["match"] for r in rows})
    last = max((ts(r["start"]) for r in rows), default=None)       # start of the last kept match (the 300th at the stop)
    status = {"registered_at": REGISTERED_AT, "scored_at": now.isoformat(timespec="seconds"), "matches": nm, "props": len(rows),
              "refused_rows": refused, "min_size": [MIN_MATCHES, MIN_PROPS], "stop_at": [MAX_MATCHES, MAX_DAYS]}
    days = (now - reg).total_seconds() / 86400
    full = nm >= MAX_MATCHES and last is not None and now >= last + timedelta(days=SETTLE_GRACE_DAYS)
    if not full and days < MAX_DAYS + SETTLE_GRACE_DAYS:
        status["decision"] = f"NOT DUE: stopping rule = first of {MAX_MATCHES} matches or {MAX_DAYS} days ({nm} matches, {days:.1f} days)"
    elif nm < MIN_MATCHES or len(rows) < MIN_PROPS:
        status["decision"] = "UNDERPOWERED at the stop: no conclusion (below the minimum holdout size)"
    else:
        status["result"] = score(rows)
        status["decision"] = ("PASS (candidate for an owner preview; not a promotion)" if status["result"]["pass_rule"]["PASS"]
                              else "NO DEMONSTRATED INCREMENTAL VALUE IN THIS TESTED SAMPLE")
    txt = json.dumps(status, indent=1, default=str)
    if a.out:
        open(a.out, "w").write(txt)
    print(txt)


if __name__ == "__main__":
    main()
