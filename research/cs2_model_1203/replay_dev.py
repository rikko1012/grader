"""DEVELOPMENT ONLY pipeline check of score_holdout_mk2p.build/score on REAL export rows (snap_1128 raw pages; D2 and this
track already used this window). Fake 'registration' at the dev TEST split (2026-11-10). C is the all-dev fit, so this is
IN-SAMPLE: it checks the scorer reads the real export vocabulary and reproduces the development pipeline - it is not evidence."""
import glob, gzip, json, sys
from datetime import datetime, timezone
import score_holdout_mk2p as S
SNAP = "C:/Users/tikic/cs2_scout_ops/data/snap_1128/cs2/raw"
picks = [x for fn in sorted(glob.glob(f"{SNAP}/picks/page_*.json.gz")) for x in json.load(gzip.open(fn, "rt"))["rows"]]
need = set()
reg = datetime(2026, 11, 10, tzinfo=timezone.utc); end = datetime(2026, 11, 29, tzinfo=timezone.utc)
starts, key_of = S.match_starts(picks)
keep = [p for p in picks if key_of.get(int(p["id"])) and reg < starts[key_of[int(p["id"])]] <= end]
ids = {int(p["id"]) for p in keep}
fcs = []
for fn in sorted(glob.glob(f"{SNAP}/forecasts_recent/page_*.json.gz") + glob.glob(f"{SNAP}/forecasts_old/page_*.json.gz")):
    for x in json.load(gzip.open(fn, "rt"))["rows"]:
        if S.nz(x.get("pick_id")) is not None and int(x["pick_id"]) in ids:
            fcs.append(x)
P = json.load(open(S.PARAMS))
P["bootstrap_draws"] = 2000
verify = S.make_verifier("C:/Users/tikic/cs2_scout", P)     # the per-row version check of `final`, on real rows
rows, refused = S.build(keep, fcs, reg, end, P, verify)
out = {"DEVELOPMENT_ONLY_IN_SAMPLE": True, "n_picks": len(keep), "n_forecasts": len(fcs), "refused": refused,
       "n_props": len(rows), "n_matches": len({r["match"] for r in rows}),
       "by_scope": {s: sum(r["scope"] == s for r in rows) for s in ("1", "12", "123")}}
out["versions_checked"] = sorted([str(c)[:12], str(t), v or "ok"] for (c, t), v in verify.memo.items())
res = S.score(rows, P)
out["mk2p_paired_MAE"] = res["mk2p"]["projection"]["paired_MAE_diff_vs_live"]
out["placebo_paired_MAE"] = res["placebo"]["projection"]["paired_MAE_diff_vs_live"]
out["mk2p_paired_hit"] = res["mk2p"]["selection"]["paired_hit_diff_vs_live"]; out["flips"] = res["mk2p"]["selection"]["flips"]
out["live_hit"] = res["live"]["selection"]["side_hit_at_offered_line"]; out["n_push"] = res["n_push"]
out["cal_slope_live_vs_mk2p"] = [res["live"]["calibration"]["slope_raw_over_chance"], res["mk2p"]["calibration"]["slope_raw_over_chance"]]
out["pass_rule_if_this_were_a_holdout"] = res["pass_rule"]
json.dump(out, open("replay_dev.json", "w"), indent=1, sort_keys=True)
print(json.dumps(out, indent=1, sort_keys=True))
