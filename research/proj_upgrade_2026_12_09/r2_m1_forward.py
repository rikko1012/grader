"""Forward review of round-9 R2_m1_0u (Map 1 staked -> 0U), registered 2026-11-21 (FACTOR_AUDIT round 9: "forward review at
>= 100 staked Map 1 lines over >= 5 matches"). Uses the FROZEN rule file (sha256 checked) and the frozen round-1/2 judge helpers
(audit_1121 holdout/cs2/score.py: scored / pops / summ / boot_delta, imported unchanged). Forward rows = unit_main built from the
2026-12-09 picks pull (same definition: first grade per line_key player_id|prop|scope|canonical match|line, earliest across
books; standard PP/UD board lines, not hidden BO3.gg route, first graded before start), canonical start >= 2026-11-22
(after round 9's holdout, which ended Nov 21). Usage: python -B r2_m1_forward.py counts | score
"""
import hashlib
import importlib.util
import json
import sys

sys.dont_write_bytecode = True
import pandas as pd  # noqa: E402
import pu_data as P  # noqa: E402

A = "C:/Users/tikic/cs2_scout_ops/logs/audit_1121"
RULE = A + "/round2/cs2/frozen/R2_m1_0u.py"
JUDGE = A + "/holdout/cs2/score.py"
FWD_FROM = "2026-11-22"


def _mod(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def frozen_sha():
    for ln in open(A + "/round2/cs2/FREEZE.sha256"):
        if "R2_m1_0u" in ln:
            return ln.split()[0]


def unit_main(unmask):
    rows = [r for r in P.load(unmask=unmask) if r["line_type"] == "standard" and r["day"] >= FWD_FROM]
    best = {}
    for r in rows:
        k = "|".join((str(r["player_id"] or r["pkey"]), r["prop"], r["scope"], r["match"], f"{r['line']:g}"))
        if k not in best or (r["logged_at"], r["id"]) < (best[k]["logged_at"], best[k]["id"]):
            best[k] = r
    out = []
    for r in best.values():
        st = r["status"]
        y_status = "push" if (st == "push" or (st == "settled" and r.get("actual") is not None and r["actual"] == r["line"])) else st
        hit = r.get("hit")
        out.append({"id": str(r["id"]), "day": r["day"], "match": r["match"], "scope": r["scope"], "prop": r["prop"],
                    "side": "over" if r["pick"] == "More" else "under", "units": str(r["units"]), "p_pick": str(r["p_pick"]),
                    "y_status": y_status, "y_hit": (str(int(hit)) if y_status == "settled" and hit in (0, 1) else ""),
                    "fresh_after_kills_study": "True", "era": r["model_version"] or ""})
    return pd.DataFrame(out)


def main(mode):
    assert sha(RULE) == frozen_sha(), "R2_m1_0u.py differs from its freeze"
    rule = _mod(RULE, "R2_m1_0u")
    um = unit_main(unmask=(mode == "score"))
    um["units_f"] = pd.to_numeric(um.units)
    st = um[um.units_f > 0]
    m1 = st[st.scope == "1"]
    print(json.dumps({"forward_from": FWD_FROM, "unit_main": len(um), "staked": len(st), "staked_map1": len(m1),
                      "staked_map1_matches": int(m1.match.nunique()), "days": int(um.day.nunique()),
                      "floor_met": bool(len(m1) >= 100 and m1.match.nunique() >= 5)}))
    if mode != "score":
        return
    J = _mod(JUDGE, "judge1")
    recs = um.to_dict("records")
    res = [rule.rule(r) for r in recs]
    base = pd.DataFrame({"new_side": um.side, "demoted": False, "new_stake": um.units_f}, index=um.index)
    cand = pd.DataFrame({"new_side": [x["side"] for x in res], "demoted": [bool(x["gated"]) for x in res],
                         "new_stake": [float(x["stake"]) for x in res]}, index=um.index)
    B, S = J.scored(um, base), J.scored(um, cand)
    bp, cp = J.pops(um, base), J.pops(um, cand)
    out = {}
    for pn in ("STAKED", "ALL"):
        e = {"base": J.summ(B, bp[pn]), "cand": J.summ(S, cp[pn])}
        comb = pd.concat([B.assign(_set=0)[bp[pn]], S.assign(_set=1)[cp[pn]]])
        e["day"] = J.boot_delta(comb, comb._set == 0, comb._set == 1, "day")
        e["match"] = J.boot_delta(comb, comb._set == 0, comb._set == 1, "match")
        gone = bp[pn] & ~cp[pn]
        e["gated_out"] = J.summ(B, gone) if gone.any() else None
        out[pn] = e
    s = out["STAKED"]
    gates = {
        "1_holm_p_lt_0.05_and_delta_gt_0_or_2_fewer_bad_days": bool((s["day"]["p"] < 0.05 and s["day"]["delta"] > 0) or
                                                                     (s["base"]["bad_days"] - s["cand"]["bad_days"] >= 2 and s["day"]["delta"] >= 0)),
        "2_volume_ge_60pct": bool(s["cand"]["per_day"] >= 0.6 * s["base"]["per_day"]),
        "3_over_share_not_3pts_lower": bool(s["cand"]["over_share"] >= s["base"]["over_share"] - 0.03),
    }
    out["gates"] = gates
    out["pass"] = all(gates.values())
    json.dump(out, open("r2_m1_forward_results.json", "w"), indent=1, default=str)
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main(sys.argv[1])
