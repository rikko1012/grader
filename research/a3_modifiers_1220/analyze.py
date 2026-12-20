"""A3(c) frozen check (cs2_scout_ops/logs/upgrade_1220/a3_modifiers/PREREG.md). usage: python analyze.py <pull dir> -> JSON."""
import json
import math
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from gradecore import payouts  # noqa: E402

D = Path(sys.argv[1])
picks = {r["id"]: r for r in map(json.loads, open(D / "picks.jsonl", encoding="utf-8"))}
first = {r["pick_id"]: r for r in map(json.loads, open(D / "first_quotes.jsonl", encoding="utf-8"))}
B = 2000
SQ = math.sqrt(3.5)


def boot(rows, f, seed=1220):
    by = defaultdict(list)
    for r in rows:
        by[r["match_slug"]].append(r)
    keys = list(by)
    rnd = random.Random(seed)
    vals = []
    for _ in range(B):
        s = [x for k in (rnd.choice(keys) for _ in keys) for x in by[k]]
        vals.append(f(s))
    vals.sort()
    return round(vals[int(.025 * B)], 4), round(vals[int(.975 * B) - 1], 4)


def summary(rows, ret=None, be=None):
    if not rows:
        return {"n": 0}
    wr = lambda s: sum(r["hit"] for r in s) / len(s)
    out = {"n": len(rows), "matches": len({r["match_slug"] for r in rows}), "win_rate": round(wr(rows), 4),
           "win_rate_ci": boot(rows, wr), "mean_stated": round(sum(r["p"] for r in rows) / len(rows), 4),
           "over": sum(r["side"] == "over" for r in rows), "under": sum(r["side"] == "under" for r in rows)}
    if ret:
        mr = lambda s: sum(ret(r) for r in s) / len(s)
        out.update(mean_return=round(mr(rows), 4), mean_return_ci=boot(rows, mr))
    if be:
        out["mean_break_even"] = round(sum(be(r) for r in rows) / len(rows), 4)
    return out


pop, skipped = [], Counter()
for pid, p in picks.items():
    q = first.get(pid)
    if p.get("test") not in (0, 2):
        skipped["test"] += 1; continue
    if p.get("status") != "settled" or p.get("hit") not in (0, 1):
        skipped["not settled win/loss"] += 1; continue
    if p.get("book") not in ("prizepicks", "underdog"):
        skipped["book"] += 1; continue
    if not q or not q.get("has_quote"):
        skipped["no first-forecast quote"] += 1; continue
    side = {"More": "over", "Less": "under"}.get(q.get("pick") or p.get("pick"))
    pp = q.get("p_pick") if q.get("p_pick") is not None else p.get("p_pick")
    if side is None or pp is None:
        skipped["no side"] += 1; continue
    lt = (q.get("feed_odds_type") or p.get("line_type") or "standard").lower()
    m = q.get("payout_" + side)
    if p["book"] == "underdog":
        grp = "ud_standard" if (m is None or abs(float(m) - 1.0) < 1e-9) else "ud_modified"
    else:
        grp = lt if lt in ("goblin", "demon") else "pp_standard"
    pop.append({"pid": pid, "match_slug": p["match_slug"], "hit": p["hit"], "side": side, "p": float(pp), "grp": grp,
                "m": float(m) if m is not None else None, "book": p["book"], "lettered": float(pp) >= 0.55, "prop": p.get("prop"),
                "logged": p.get("match_start")})

out = {"population": len(pop), "skipped": dict(skipped), "groups": {}}
for g in ("pp_standard", "ud_standard", "ud_modified", "goblin", "demon"):
    rows = [r for r in pop if r["grp"] == g]
    out["groups"][g] = {"all": summary(rows), "lettered": summary([r for r in rows if r["lettered"]])}

# review M3 (report only, frozen groups unchanged): ud_standard includes picks whose first quote saved NO multiplier on the
# picked side; they are counted here so "saved at 1.0x" is never claimed for them
nom = [r for r in pop if r["book"] == "underdog" and r["m"] is None]
out["ud_standard_no_multiplier_saved"] = {"all": summary(nom), "lettered": summary([r for r in nom if r["lettered"]])}

# R1 on lettered UD modified picks
ud = [r for r in pop if r["grp"] == "ud_modified" and r["lettered"]]
for r in ud:
    r["be"] = payouts.modifier_break_even(2, r["m"])
ret = lambda r: (SQ * r["m"] - 1.0) if r["hit"] else -1.0
removed = [r for r in ud if r["p"] < r["be"]]
kept = [r for r in ud if r["p"] >= r["be"]]
out["R1"] = {"lettered_ud_modified": summary(ud, ret, lambda r: r["be"]),
             "removed": summary(removed, ret, lambda r: r["be"]), "kept": summary(kept, ret, lambda r: r["be"]),
             "multipliers_on_picked_side": dict(Counter(round(r["m"], 2) for r in ud).most_common(12))}
rm = out["R1"]["removed"]
c1 = rm.get("n", 0) >= 60 and rm.get("matches", 0) >= 30
c2 = bool(rm.get("mean_return_ci")) and rm["mean_return_ci"][1] < 0
c3 = rm.get("n", 0) > 0 and rm["win_rate"] < rm["mean_break_even"]
out["R1"]["pass"] = {"1_sample": c1, "2_return_ci_below_0": c2, "3_win_rate_below_break_even": c3, "PASS": c1 and c2 and c3}
print(json.dumps(out, indent=1))
