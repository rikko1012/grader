"""Audit 2026-11-28 before/after count for the default-off CS2 hold switches, from saved forecasts only (read-only).

Input: one or more JSON pages of /admin/forecasts_page.json?inputs=1 (bounded keyset pages, saved locally first).
Reports how many saved forecasts each switch would have HELD instead of published:
  CS2_NO_LEGACY=1  - forecasts graded on the old pipeline (no performance-model projection in the saved inputs: inputs.perf
                     missing or carrying an error). Transient HLTV failures are never logged as forecasts, so every such
                     row is a non-transient legacy grade.
  CM2_MAX_AGE_H    - needs the cm-2 tables' build time, which the forecast does not save (only tables_sha); reported as
                     the number of perf-cm2 forecasts per tables_sha so a stale table set can be spotted.

usage: python scripts/audit1128_hold_replay.py page1.json [page2.json ...]
"""
import collections
import json
import sys

CM2 = ("perf-cm2", "perf-cm3")                     # cm-2 projections (perf-cm3 = the same with a chance step)


def classify(row):
    inp = row.get("inputs") or {}
    pf = inp.get("perf") if isinstance(inp, dict) else None
    if not isinstance(pf, dict) or pf.get("error") or not pf.get("version"):
        return "legacy", (pf or {}).get("error") if isinstance(pf, dict) else "no performance-model input"
    return pf.get("version"), ((pf.get("cm2_live") or {}).get("tables_sha") if pf.get("version") in CM2 else None)


def main(paths):
    n, by, legacy_why, staked, tables = 0, collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter()
    first = last = None
    for p in paths:
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
        for r in d.get("rows") or []:
            n += 1
            first = r["logged_at"] if first is None or r["logged_at"] < first else first
            last = r["logged_at"] if last is None or r["logged_at"] > last else last
            v, extra = classify(r)
            by[v] += 1
            if v == "legacy":
                legacy_why[str(extra)[:90]] += 1
                staked["legacy staked (units > 0)"] += int((r.get("units") or 0) > 0)
            elif v in CM2:
                tables[extra] += 1
    print(json.dumps({"forecasts": n, "logged_from": first, "logged_to": last, "by_projection": dict(by.most_common()),
                      "CS2_NO_LEGACY_would_hold": by["legacy"], **staked, "legacy_reasons": dict(legacy_why.most_common(15)),
                      "perf_cm2_by_tables_sha": dict(tables.most_common())}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
