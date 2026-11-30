"""NBA assists concentration on the current pool (one production board read), with the branch's own slip_quality."""
import collections
import json
import sys
from datetime import datetime, timezone

W = str(__import__("pathlib").Path(__file__).resolve().parents[2])
sys.path.insert(0, W)
import slip_quality as sq  # noqa: E402
import slip_rank_c1 as c1  # noqa: E402

board = json.load(open(sys.argv[1], encoding="utf-8"))
results = json.load(open(sys.argv[2], encoding="utf-8"))
recs = board["records"]
now = datetime.now(timezone.utc)
table = {"k": sq.PRIOR_K, "sport_bands": {"nba": sq.sport_bands_from_results(results)}}
out = {"board_at": board.get("board_at"), "records": len(recs), "read_at": now.isoformat(timespec="seconds"),
       "bands": [(b["name"], b["n"], round(b["observed"], 4)) for b in table["sport_bands"]["nba"]]}
ex = collections.defaultdict(collections.Counter)
for r in recs:
    if r["offer"]["platform"] not in sq.PLATFORMS:
        continue
    try:
        e = sq.exclusion(r, now, board.get("feeds") or {}, True)
    except Exception:
        e = "invalid"
    ex[r["market"]["stat"]][e or "IN POOL"] += 1
out["pickem_rows_by_stat"] = {k: dict(v) for k, v in sorted(ex.items(), key=lambda t: -sum(t[1].values()))}
legs, why = sq.pool(recs, now=now, feeds={"nba": board.get("feeds") or {}}, research_ok=True, table=table)
out["pool_excluded"] = why
for book, et in (("prizepicks", "power"), ("underdog", "standard")):
    C = [l for l in legs if l["book"] == book and sq.line_ok(l, "no_goblins")]
    d = {"eligible": len(C), "by_stat": dict(collections.Counter(l["stat"] for l in C).most_common()),
         "stated_chance_by_stat": {s: [round(min(l["p"] for l in C if l["stat"] == s), 3), round(max(l["p"] for l in C if l["stat"] == s), 3)]
                                   for s in {l["stat"] for l in C}}}
    b = sq.build(legs, {"platform": book, "entry_type": et, "count": 8, "size": 2, "lines": "no_goblins"})
    d["default_batch_legs_by_stat"] = dict(collections.Counter(l["stat"] for s in b["slips"] for l in s["legs"]).most_common())
    d["default_batch_slips"] = len(b["slips"])
    # the same pool ranked by c1 (shadow, for information: the live rank is unchanged)
    alt = [dict(l, rank_p=c1.rank_p("nba", l["p"], l["p_push"], table)) for l in legs]
    alt.sort(key=lambda l: (-l["rank_p"], -l["p"], l["key"]))
    seen = {}
    for l in alt:
        seen[l["book"]] = seen.get(l["book"], 0) + 1
        l["rank"] = seen[l["book"]]
    b2 = sq.build(alt, {"platform": book, "entry_type": et, "count": 8, "size": 2, "lines": "no_goblins"})
    d["c1_shadow_batch_legs_by_stat"] = dict(collections.Counter(l["stat"] for s in b2["slips"] for l in s["legs"]).most_common())
    d["top10_live"] = [(l["stat"], l["side"], round(l["p"], 3), round(l["rank_p"], 4)) for l in [x for x in legs if x["book"] == book and sq.line_ok(x, "no_goblins")][:10]]
    out[book] = d
json.dump(out, open(sys.argv[3], "w", encoding="utf-8"), indent=1)
print(json.dumps(out, indent=1)[:6000])
