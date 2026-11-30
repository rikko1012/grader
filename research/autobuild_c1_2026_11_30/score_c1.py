"""Score candidate c1 (slip_rank_c1.py) against the live research rank (slip_quality.ranked_chance) on a CHRONOLOGICAL holdout of
already-settled real-line Auto-build legs. Frozen with PREREG_C1.md before it was run; any change is a new run with a new hash.

usage: python -I research/autobuild_c1_2026_11_30/score_c1.py <rows.jsonl.gz> <out.json>
  rows.jsonl.gz: C:/Users/tikic/cs2_scout_ops/data/snap_1128/autobuild/rows.jsonl.gz (cutoff 2026-11-29T00:00Z, MANIFEST.json there).

Design (PREREG_C1.md):
  population   population == "generated" (autobuild_log: every distinct slip the server generated), sport nba / nfl (primary),
               tennis / soccer reported separately when they reach 100 decided legs; dup_of empty; p_side a number in (0, 1).
  outcome      final_outcome hit = 1, miss = 0; push / void / unresolved / pending / unlinked are out (counted).
  one row/prop (sport, event_id, player_key, stat, period, line, side_shown), the earliest made_at kept.
  split        legs sorted by start_effective; T = the start of the leg at the 60th percentile (outcome-blind). Train = start <
               T - 12 h; holdout = start >= T. Legs in the 12 h embargo are dropped.
  bands        per sport, slip_quality.SPORT_BANDS fitted on the TRAIN legs only (n = decided, observed = hit rate), k = PRIOR_K:
               the table both ranks read, so neither sees a holdout result.
  ranks        live = slip_quality.ranked_chance(sport, stat, side, p, p_push, True, table)[0]; c1 = slip_rank_c1.rank_p(...).
  metrics      on the holdout, NBA + NFL pooled (primary) and per sport:
               (1) PRIMARY AUC(c1) - AUC(live) (Mann-Whitney, ties averaged);
               (2) Brier(c1) - Brier(live);
               (3) hit rate of the top half by c1 minus the top half by live (within sport, ties broken by p then key).
               95% CIs by a match-grouped bootstrap (resample event_ids with replacement, 2000 draws, seed 20261130).
  decision     c1 is reported as better only if the AUC CI is above 0 AND the Brier CI is at or below 0. Nothing is promoted either
               way (owner decision); the selection limit is stated: every leg here was chosen by the live rank.
"""
import gzip
import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import slip_quality as sq  # noqa: E402
import slip_rank_c1 as c1  # noqa: E402

PRIMARY = ("nba", "nfl")
SECONDARY = ("tennis", "soccer")
SEED, DRAWS, EMBARGO_H, SPLIT_Q = 20261130, 2000, 12, 0.60


def _t(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def load(path):
    out, why = [], {}
    seen = {}
    for line in gzip.open(path, "rt", encoding="utf-8"):
        r = json.loads(line)
        if r.get("population") != "generated" or r.get("sport") not in PRIMARY + SECONDARY or r.get("dup_of"):
            continue
        res = r.get("final_outcome")
        if res not in ("hit", "miss"):
            why[res] = why.get(res, 0) + 1
            continue
        p = r.get("p_side")
        if not isinstance(p, (int, float)) or isinstance(p, bool) or not 0 < p < 1 or not r.get("start_effective"):
            why["no_chance_or_start"] = why.get("no_chance_or_start", 0) + 1
            continue
        k = (r["sport"], r.get("event_id"), r.get("player_key"), r.get("stat"), r.get("period"), r.get("line"), r.get("side_shown"))
        x = {"key": "|".join(map(str, k)), "sport": r["sport"], "event": str(r.get("event_id")), "stat": r.get("stat"), "side": r.get("side_shown"),
             "p": float(p), "p_push": r.get("fc_p_push") or 0.0, "y": 1 if res == "hit" else 0, "start": _t(r["start_effective"]), "made": r.get("made_at") or ""}
        if k not in seen or x["made"] < seen[k]["made"]:
            seen[k] = x
    out = list(seen.values())
    out.sort(key=lambda x: (x["start"], x["key"]))
    return out, why


def bands(train, sport):
    rows = [x for x in train if x["sport"] == sport]
    out = []
    for lo, hi, name in sq.SPORT_BANDS:
        b = [x["y"] for x in rows if lo <= x["p"] < hi]
        if b:
            out.append({"lo": lo, "hi": hi, "name": name, "n": len(b), "observed": sum(b) / len(b), "printed": None})
    return out


def auc(scores, ys):
    pos = [s for s, y in zip(scores, ys) if y]
    neg = [s for s, y in zip(scores, ys) if not y]
    if not pos or not neg:
        return None
    order = sorted(range(len(scores)), key=lambda i: scores[i])
    ranks = [0.0] * len(scores)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and scores[order[j + 1]] == scores[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    rp = sum(r for r, y in zip(ranks, ys) if y)
    return (rp - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def brier(scores, ys):
    return sum((s - y) ** 2 for s, y in zip(scores, ys)) / len(ys)


def top_half(rows, field):
    out = []
    for sp in sorted({x["sport"] for x in rows}):
        g = sorted([x for x in rows if x["sport"] == sp], key=lambda x: (-x[field], -x["p"], x["key"]))
        out += g[: len(g) // 2]
    return sum(x["y"] for x in out) / len(out) if out else None


def metrics(rows):
    ys = [x["y"] for x in rows]
    a1, a0 = auc([x["c1"] for x in rows], ys), auc([x["live"] for x in rows], ys)
    t1, t0 = top_half(rows, "c1"), top_half(rows, "live")
    return {"n": len(rows), "matches": len({(x["sport"], x["event"]) for x in rows}), "hit_rate": sum(ys) / len(ys) if ys else None,
            "auc_c1": a1, "auc_live": a0, "auc_diff": None if a1 is None or a0 is None else a1 - a0,
            "brier_c1": brier([x["c1"] for x in rows], ys) if rows else None, "brier_live": brier([x["live"] for x in rows], ys) if rows else None,
            "brier_diff": (brier([x["c1"] for x in rows], ys) - brier([x["live"] for x in rows], ys)) if rows else None,
            "top_half_c1": t1, "top_half_live": t0, "top_half_diff": None if t1 is None or t0 is None else t1 - t0,
            "rank_order_changes": sum(1 for x in rows if x["c1"] != x["live"])}


def boot(rows, field):
    by = {}
    for x in rows:
        by.setdefault((x["sport"], x["event"]), []).append(x)
    keys = sorted(by)
    rnd, vals = random.Random(SEED), []
    for _ in range(DRAWS):
        s = [x for k in (rnd.choice(keys) for _ in keys) for x in by[k]]
        v = metrics(s)[field]
        if v is not None:
            vals.append(v)
    vals.sort()
    return [vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals)) - 1]] if vals else None


def main(src, dst):
    legs, out_counts = load(src)
    T = legs[int(SPLIT_Q * (len(legs) - 1))]["start"]
    train = [x for x in legs if x["start"] < T - timedelta(hours=EMBARGO_H)]
    hold = [x for x in legs if x["start"] >= T]
    table = {"k": sq.PRIOR_K, "sport_bands": {sp: bands(train, sp) for sp in PRIMARY + SECONDARY}}
    for x in hold:
        x["live"] = sq.ranked_chance(x["sport"], x["stat"], x["side"], x["p"], x["p_push"], True, table)[0]
        if x["sport"] in sq.EXPANSION_SPORTS and 0 < (x["p_push"] or 0) < 1:
            x["live"] *= 1 - x["p_push"]
        x["c1"] = c1.rank_p(x["sport"], x["p"], x["p_push"], table)
    res = {"source": str(src), "split_at": T.isoformat(), "embargo_h": EMBARGO_H, "excluded_outcomes": out_counts,
           "counts": {"deduped_decided": len(legs), "train": len(train), "holdout": len(hold), "embargoed": len(legs) - len(train) - len(hold)},
           "train_by_sport": {sp: sum(1 for x in train if x["sport"] == sp) for sp in PRIMARY + SECONDARY},
           "bands_from_train": table["sport_bands"], "groups": {}}
    groups = {"primary_nba_nfl": [x for x in hold if x["sport"] in PRIMARY]}
    for sp in PRIMARY + SECONDARY:
        g = [x for x in hold if x["sport"] == sp]
        if sp in PRIMARY or len(g) >= 100:
            groups[sp] = g
    for name, g in groups.items():
        m = metrics(g) if g else {"n": 0}
        if g:
            for f in ("auc_diff", "brier_diff", "top_half_diff"):
                m[f + "_ci95"] = boot(g, f)
        res["groups"][name] = m
    p = res["groups"].get("primary_nba_nfl") or {}
    a, b = p.get("auc_diff_ci95"), p.get("brier_diff_ci95")
    res["decision"] = ("c1 better on the pre-registered rule" if a and b and a[0] > 0 and b[1] <= 0 else
                       "not shown better: the pre-registered rule is not met") + "; nothing is promoted (owner decision)"
    res["selection_limit"] = "every leg was chosen by the live rank (generated slips), so the holdout covers the range the live rank already favoured"
    Path(dst).write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("split_at", "counts", "decision")}, default=str))
    for name, m in res["groups"].items():
        print(name, json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in m.items()}, default=str))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
