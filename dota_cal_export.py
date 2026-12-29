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

import dota_cal_evidence as evidence
from gradecore import dota_release

FIELDS = ("forecast_id", "cohort", "model_version", "platform", "event_id", "player_id", "stat", "scope", "line",
          "offered_sides", "made_at", "start_at", "series_id", "dltv_player_id", "p_over", "p_under", "p_push", "p_void",
          "c1_mean", "maps", "listing", "status", "status_detail", "state", "actual", "match_key", "break_even", "side", "p",
          "p_c1", "p_team", "team", "p_over_decided", "line_kind")
MAX_LEGS = 20000


def read_rows(path):
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def cohort_legs(rows, cohort, *, receipts=None):
    rows = [r for r in rows if dota_release._valid(r)]
    legs, excl = dota_release.select([r for r in rows if r.get("kind") != "forecast" or r.get("cohort") == cohort])
    settled = dota_release.settle(legs, rows)
    pool = {id(x) for x in dota_release.pooled(settled)}
    out = [{**{k: x.get(k) for k in FIELDS}, "pooled": id(x) in pool} for x in settled]
    if receipts is not None:
        for row, selected in zip(out, settled):
            if selected.get("source") == "forecasts.db":
                row["receipt"] = evidence.receipt(selected, receipts)
    out.sort(key=lambda x: (dota_release.ts(x["made_at"]), x["forecast_id"]))
    return out, excl


def export(rows, cohort=None):
    cohorts = sorted({r.get("cohort") for r in rows if r.get("kind") == "forecast" and r.get("cohort")})
    if cohort:
        cohorts = [c for c in cohorts if c == cohort]
    doc = {"schema": "dota-cal-legs-1", "generated_at": datetime.now(timezone.utc).isoformat(), "cohorts": {}}
    receipts = evidence.receipt_index(rows)
    for c in cohorts:
        legs, excl = cohort_legs(rows, c, receipts=receipts)
        doc["cohorts"][c] = {"legs": legs[:MAX_LEGS], "truncated": len(legs) > MAX_LEGS, "selection_exclusions": excl,
                             "decided_pooled": sum(1 for x in legs if x["pooled"] and x["status"] in ("win", "loss"))}
        item = doc["cohorts"][c]
        if any(x.get("receipt") for x in item["legs"]):
            item["receipt_digest"] = evidence.cohort_digest(doc["generated_at"], c, item)
    return doc


def _payload(doc, limit):
    """A large optional audit must not cause the existing saved export to disappear."""
    def encode():
        return json.dumps(doc, allow_nan=False, default=str, separators=(",", ":"))
    value = encode()
    if len(value) > limit:  # json.dumps emits ASCII by default
        for item in doc["cohorts"].values():
            item.pop("receipt_digest", None)
            for row in item["legs"]:
                row.pop("receipt", None)
        value = encode()
    return value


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
    from dota_cal_run import MAX_BYTES
    tmp.write_bytes(_payload(doc, MAX_BYTES).encode("utf-8"))
    os.replace(tmp, out)
    print(json.dumps({c: {"legs": len(v["legs"]), "decided_pooled": v["decided_pooled"]} for c, v in doc["cohorts"].items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
