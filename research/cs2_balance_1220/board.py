"""cs2-balance-1220: MB-1's effect on the current CS2 board if it were on (read-only, no grade changes). Uses the TRAIN fit
(fit_choice.json). Board: /api/upgrade/board?sport=cs2 'records' (saved by this script). Each Maps 1-2 kills / HS record's saved cm-2
kills lambda, HS per kill, team rounds history and team ids come from the newest saved forecast of the same player / stat / line /
match (forecasts_page inputs=1 over the newest forecast ids). MB-1 is defined for a match when 5 + 5 board players carry a cm-2 lambda.

    python board.py   -> board_effect.json"""
from __future__ import annotations

import json
import math
import os
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cands  # noqa: E402
import data  # noqa: E402
import pull  # noqa: E402
import sides  # noqa: E402

OUT = os.path.join(data.DATA, "board")


def fetch():
    os.makedirs(OUT, exist_ok=True)
    b = pull.get("/api/upgrade/board?sport=cs2")
    pull.wgz(os.path.join(OUT, "board.json.gz"), b)
    pull.health()
    top = pull.get("/admin/forecasts_page.json?after=0&limit=1&compact=1")["cutoff_id"]
    pull.health()
    fc = []
    after = top - 4000
    while after < top:
        j = pull.get(f"/admin/forecasts_page.json?after={after}&cutoff={top}&limit=500&inputs=1")
        fc += [pull.slim(r) for r in j["rows"]]
        pull.health()
        if j["done"] or not j["rows"]:
            break
        after = j["next_after"]
    pk = []
    after = 53085
    while True:
        j = pull.get(f"/admin/picks.json?after={after}&limit=1000")
        pk += [{k: r.get(k) for k in ("id", "player", "slug", "prop", "scope", "line", "line_type", "match_slug", "team", "opponent",
                                       "book", "match_start")} for r in j["picks"]]
        pull.health()
        if j["done"] or not j["picks"]:
            break
        after = j["next_after"]
    pull.wgz(os.path.join(OUT, "fc_newest.json.gz"), {"rows": fc, "cutoff": top})
    pull.wgz(os.path.join(OUT, "picks_new.json.gz"), {"rows": pk})


def main():
    if not os.path.exists(os.path.join(OUT, "picks_new.json.gz")):
        fetch()
    fcj = json.load(open(os.path.join(HERE, "fit_choice.json")))
    kappa, alpha = fcj["MB-1"]["kappa"], fcj["MB-1"]["alpha"]
    b = pull.rgz(os.path.join(OUT, "board.json.gz"))
    fc = pull.rgz(os.path.join(OUT, "fc_newest.json.gz"))["rows"]
    pk = {r["id"]: r for r in pull.rgz(os.path.join(OUT, "picks_new.json.gz"))["rows"]}
    for r in data.picks_raw():
        pk.setdefault(r["id"], {k: r.get(k) for k in ("id", "player", "slug", "prop", "scope", "line", "line_type", "match_slug", "team",
                                                      "opponent", "book", "match_start")})
    # newest forecast per (player slug, prop, line)
    best = {}
    for f in sorted(fc, key=lambda f: f["id"]):
        p = pk.get(f["pick_id"])
        if not p or str(p.get("scope") or "12") != "12" or p.get("prop") not in ("kills", "hs"):
            continue
        pf = data._perf_fields(f)
        if pf["version"] != "perf-cm2" or pf["cm2_lam"] is None:
            continue
        key = (str(p.get("slug") or p.get("player") or "").lower(), p["prop"], float(p["line"]))
        best[key] = dict(pf, line=float(p["line"]), prop=p["prop"], forecast_id=f["id"], logged_at=f["logged_at"])
    recs = [r for r in b["records"] if r["market"]["period"] == "maps12" and r["market"]["stat"] in ("kills", "hs")]
    rows = []
    miss = 0
    for r in recs:
        key = (str(r["player"]["key"]).lower(), r["market"]["stat"], float(r["offer"]["line"]))
        f = best.get(key)
        side = (r.get("scout") or {}).get("side")
        rows.append({"rec": r, "f": f, "side": side})
        if f is None:
            miss += 1
    # MB-1 per match: board players' cm-2 lambdas by team id (dedupe by HLTV ids)
    byev = defaultdict(dict)
    for x in rows:
        f = x["f"]
        if f and f["pids"]:
            byev[x["rec"]["event"]["id"]][tuple(f["pids"])] = f
    res_rows = []
    cnt = Counter()
    for x in rows:
        r, f = x["rec"], x["f"]
        before = x["side"]
        cnt["before_" + str(before)] += 1
        after = before
        info = {"key": r["key"], "player": r["player"]["name"], "match": r["event"]["label"], "stat": r["market"]["stat"],
                "line": r["offer"]["line"], "platform": r["offer"]["platform"], "side_now": before, "projection_now": r["scout"].get("projection")}
        if f is not None:
            pl = byev[r["event"]["id"]].values()
            A = [p["cm2_lam"] for p in pl if p["team_id"] is not None and p["team_id"] == f["team_id"]]
            B = [p["cm2_lam"] for p in pl if p["team_id"] is not None and p["team_id"] == f["opp_id"]]
            ci = f["cin"] or {}
            R12 = cands.trpm(ci.get("t1r", 0.0), ci.get("t1w", 0.0)) + cands.trpm(ci.get("t2r", 0.0), ci.get("t2w", 0.0))
            info.update(nA=len(A), nB=len(B), cm2_lam=f["cm2_lam"])
            if len(A) == 5 and len(B) == 5:
                m = kappa * R12 / (sum(A) + sum(B))
                lam2 = f["cm2_lam"] * m ** alpha
                hpk = f["hpk"] or 0.5
                rs = sides.side(r["market"]["stat"], f["cm2_lam"], hpk, float(r["offer"]["line"]))
                cs = sides.side(r["market"]["stat"], lam2, hpk, float(r["offer"]["line"]))
                info.update(mb1_def=True, m=m, match_total_live=sum(A) + sum(B), match_total_target=kappa * R12, cm2_lam_mb1=lam2,
                            side_recomputed=rs, side_mb1=cs)
                code = {"More": "over", "Less": "under"}
                if rs is not None and cs is not None and cs != rs and before == code[rs]:
                    after = code[cs]
                    cnt["flip_to_" + after] += 1
            else:
                info["mb1_def"] = False
        info["side_mb1_on"] = after
        cnt["after_" + str(after)] += 1
        res_rows.append(info)
    out = {"board_at": b.get("board_at"), "maps12_kills_hs_records": len(recs), "all_records": len(b["records"]),
           "records_without_saved_forecast": miss, "mb1_defined_records": sum(1 for x in res_rows if x.get("mb1_def")),
           "kappa": kappa, "alpha": alpha, "counts": dict(cnt),
           "matches": {ev: {"players": len(v), "teams": dict(Counter(p["team_id"] for p in v.values()))} for ev, v in byev.items()},
           "rows": res_rows}
    json.dump(out, open(os.path.join(HERE, "board_effect.json"), "w"), indent=1, default=str)
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=1, default=str))


if __name__ == "__main__":
    main()
