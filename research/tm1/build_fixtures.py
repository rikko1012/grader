"""tm-1 fixtures from the HLTV full extract (cs2_scout_ops/data/cs2_full/hltv, 2026-11-05): the rows two_map_history._SQL returns,
rebuilt from the CSV tables (same joins, same columns, same order). Output:
- tests/fixtures/tmh_hltv_rows_284.json: player 284, the last 12 months to 2026-11-05 (first 15 columns must equal the old fixture);
- tests/fixtures/tmh_forfeits_extract.json: every BO3-shaped series (2-0 / 2-1, format bo3 or NULL) with forfeited_maps > 0, the
  rows of one player per series (the lowest HLTV player id), any date;
- tests/fixtures/tmh_positions_extract.json (r5b): map-position cases - every 20th completed 2-1 BO3 (format bo3 or NULL, no
  forfeit, match_maps 1..3) of the 12 months to 2026-11-05 by HLTV match id, the rows of one player per series (the lowest id),
  so every pair sits at maps 1 + 2, 1 + 3 and 2 + 3 across real series.
Run: python research/tm1/build_fixtures.py [extract dir]"""
import collections
import csv
import gzip
import json
import sys
from pathlib import Path

D = Path(sys.argv[1] if len(sys.argv) > 1 else "C:/Users/tikic/cs2_scout_ops/data/cs2_full/hltv")
OUT = Path(__file__).resolve().parents[2] / "tests" / "fixtures"


def rd(n):
    return csv.DictReader(gzip.open(D / f"{n}.csv.gz", "rt", encoding="utf-8"))


def i(v):
    return int(v) if v not in ("", None) else None


mo = {i(r["matchid"]): r for r in rd("match_overview")}
maps = {i(r["mapid"]): r["name"] for r in rd("maps")}
teams = {i(r["teamid"]): r["name"] for r in rd("teams")}
fmt = {i(r["matchid"]): (r["format"] or None) for r in rd("scrape_queue")}
mm = collections.defaultdict(dict)                    # matchid -> mapid -> (number, mapstatsid)
nums = collections.defaultdict(list)
for r in rd("match_maps"):
    mm[i(r["matchid"])][i(r["mapid"])] = (i(r["number"]), i(r["mapstatsid"]))
    nums[i(r["matchid"])].append(i(r["number"]))
sc = collections.defaultdict(list)                    # (matchid, mapid) -> [(teamid, score)] for sideid 0
for r in rd("matches"):
    if r["sideid"] == "0":
        sc[(i(r["matchid"]), i(r["mapid"]))].append((i(r["teamid"]), i(r["score"])))
veto = collections.defaultdict(list)
for r in rd("map_vetoes"):
    if r["action"] in ("picked", "leftover"):
        veto[i(r["matchid"])].append((i(r["step"]), maps.get(i(r["mapid"]))))
hs = {}
for r in rd("map_headshots"):
    hs[(i(r["mapstatsid"]), i(r["playerid"]))] = i(r["hs"])


def bo3_ff(m):
    s = [x for _, x in sc.get((m, 0), []) if x is not None]
    r = mo.get(m)
    return (r is not None and r["source"] == "hltv" and r["forfeited_maps"] not in ("", "0") and len(s) == 2 and max(s) == 2
            and min(s) <= 1 and fmt.get(m) in ("bo3", None))


ff_ids = {m for m in mo if bo3_ff(m)}


def bo3_21(m):
    s = [x for _, x in sc.get((m, 0), []) if x is not None]
    r = mo.get(m)
    return (r is not None and r["source"] == "hltv" and r["forfeited_maps"] == "0" and sorted(s) == [1, 2]
            and fmt.get(m) in ("bo3", None) and sorted(nums[m]) == [1, 2, 3] and r["date"] >= "2025-11-05")


pos_ids = set(sorted(m for m in mo if bo3_21(m))[::20])
want_284, since = 284, "2025-11-05"
ps_rows = collections.defaultdict(list)               # matchid -> player rows (mapid <> 0, sideid 0)
for r in rd("player_stats"):
    if r["sideid"] != "0" or r["mapid"] == "0":
        continue
    m = i(r["matchid"])
    if m in ff_ids or m in pos_ids or i(r["playerid"]) == want_284:
        ps_rows[m].append(r)


def sql_rows(m, pid):
    o = mo[m]
    out = []
    for r in ps_rows[m]:
        if i(r["playerid"]) != pid:
            continue
        mid, tid = i(r["mapid"]), i(r["teamid"])
        num, msid = mm[m].get(mid, (None, None))
        own = [s for t, s in sc.get((m, mid), []) if t == tid] or [None]
        opp = [s for t, s in sc.get((m, mid), []) if t != tid] or [None]
        sown = [s for t, s in sc.get((m, 0), []) if t == tid] or [None]
        sopp = [(t, s) for t, s in sc.get((m, 0), []) if t != tid] or [(None, None)]
        v = [n for _, n in sorted(veto.get(m, []))] or None
        for a in own:
            for b in opp:
                for c in sown:
                    for t, d in sopp:
                        out.append([m, o["date"], num, maps.get(mid), i(r["k"]), i(r["d"]), hs.get((msid, pid)) if msid else None, a, b,
                                    teams.get(t), c, d, fmt.get(m), i(o["forfeited_maps"]), sorted(nums[m]) or None, v])
    return out


def order(rows):
    return sorted(rows, key=lambda r: (r[1], r[0], r[2] if r[2] is not None else 99), reverse=False)


rows284 = [r for m in ps_rows for r in sql_rows(m, want_284) if mo[m]["date"] >= since and mo[m]["source"] == "hltv"]
rows284.sort(key=lambda r: (r[2] if r[2] is not None else 10 ** 6))
rows284.sort(key=lambda r: (r[1], r[0]), reverse=True)
old = json.loads((OUT / "tmh_hltv_rows_284.json").read_text())
assert [r[:15] for r in rows284] == [r[:15] for r in old["rows"]], "the 15 original columns differ from the old fixture"
(OUT / "tmh_hltv_rows_284.json").write_text(json.dumps({"hltv_id": 284, "today": "2026-11-05", "rows": rows284}))
ff = []
for m in sorted(ff_ids):
    pids = sorted({i(r["playerid"]) for r in ps_rows[m]})
    if pids:
        ff.extend(sql_rows(m, pids[0]))
ff.sort(key=lambda r: (r[2] if r[2] is not None else 10 ** 6))
ff.sort(key=lambda r: (r[1], r[0]), reverse=True)
(OUT / "tmh_forfeits_extract.json").write_text(json.dumps({"source": "HLTV full extract 2026-11-05", "series": len(ff_ids), "rows": ff}))
pos = []
for m in sorted(pos_ids):
    pids = sorted({i(r["playerid"]) for r in ps_rows[m]})
    if pids:
        pos.extend(sql_rows(m, pids[0]))
pos.sort(key=lambda r: (r[2] if r[2] is not None else 10 ** 6))
pos.sort(key=lambda r: (r[1], r[0]), reverse=True)
(OUT / "tmh_positions_extract.json").write_text(json.dumps({"source": "HLTV full extract 2026-11-05", "series": len(pos_ids), "rows": pos}))
print("positions: 2-1 BO3s", len(pos_ids), "rows", len(pos))
print("284 rows", len(rows284), "old", len(old["rows"]), "| forfeited BO3s", len(ff_ids), "rows", len(ff))
