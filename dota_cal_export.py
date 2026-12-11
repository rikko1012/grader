"""DOTA-CAL-1 legs export (gradecore/dota_protocol/CAL_PROTOCOL_1211.md). Owner tools only; never a member request.

python -m dota_cal_export --rows rows.jsonl --out legs.json [--cohort ID]

Turns the DOTA-REL-1 release rows (dota_release_export) into the settled, pooled legs of each cohort, exactly as
gradecore.dota_release.select + settle + pooled build them, and writes them as one compact JSON file (about 1,000 legs,
not the ~31k raw rows). It never calls dota_release.run or evaluate_cohort: no look is spent, no look file or ledger is read
or written, and nothing here grades.
"""
import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from gradecore import dota_release

FIELDS = ("forecast_id", "cohort", "model_version", "platform", "event_id", "player_id", "stat", "scope", "line",
          "offered_sides", "made_at", "start_at", "series_id", "dltv_player_id", "p_over", "p_under", "p_push", "p_void",
          "c1_mean", "maps", "listing", "status", "status_detail", "state", "actual", "match_key", "break_even", "side", "p",
          "p_c1", "p_team", "team", "p_over_decided", "line_kind")
MAX_LEGS = 20000


def read_rows(path):
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def cohort_legs(rows, cohort):
    rows = [r for r in rows if dota_release._valid(r)]
    legs, excl = dota_release.select([r for r in rows if r.get("kind") != "forecast" or r.get("cohort") == cohort])
    settled = dota_release.settle(legs, rows)
    pool = {id(x) for x in dota_release.pooled(settled)}
    out = [{**{k: x.get(k) for k in FIELDS}, "pooled": id(x) in pool} for x in settled]
    out.sort(key=lambda x: (dota_release.ts(x["made_at"]), x["forecast_id"]))
    return out, excl


def export(rows, cohort=None):
    cohorts = sorted({r.get("cohort") for r in rows if r.get("kind") == "forecast" and r.get("cohort")})
    if cohort:
        cohorts = [c for c in cohorts if c == cohort]
    doc = {"schema": "dota-cal-legs-1", "generated_at": datetime.now(timezone.utc).isoformat(), "cohorts": {}}
    for c in cohorts:
        legs, excl = cohort_legs(rows, c)
        doc["cohorts"][c] = {"legs": legs[:MAX_LEGS], "truncated": len(legs) > MAX_LEGS, "selection_exclusions": excl,
                             "decided_pooled": sum(1 for x in legs if x["pooled"] and x["status"] in ("win", "loss"))}
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser(prog="dota_cal_export")
    ap.add_argument("--rows", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cohort")
    a = ap.parse_args(argv)
    doc = export(read_rows(a.rows), a.cohort)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(out) + ".tmp")
    tmp.write_text(json.dumps(doc, allow_nan=False, default=str), encoding="utf-8")
    os.replace(tmp, out)
    print(json.dumps({c: {"legs": len(v["legs"]), "decided_pooled": v["decided_pooled"]} for c, v in doc["cohorts"].items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
