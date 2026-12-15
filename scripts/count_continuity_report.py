"""Reports on verified pregame count-distribution trials. No promotion path.

The normal report uses annotations already inside the server's sealed receipt.
The earlier local study has its own seal. Require an authentic original receipt,
a matching SHA256 and a sighting after that LATER seal before scoring it.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from forecast_feedback import opportunity as op
from scripts import probability_report as score
from sports.model import count_continuity as cc

MANIFEST = Path(__file__).resolve().parents[1] / "gradecore" / "COUNT_LOCK_1214.json"


def _side(p):
    return 1 if p > 0.5 else -1 if p < 0.5 else 0


def _group(entries):
    pairs = []
    missing, outcomes = Counter(), Counter()
    n_moved = 0
    events = set()
    days = set()
    for row, annotation, result in entries:
        events.add(row["event"])
        days.add(op.iso(op.ts(row["issued"]))[:10])
        if (
            annotation.get("model") != cc.VERSION
            or annotation.get("protocol") != cc.PROTOCOL
            or (
                row["version"] != cc.PLAN["base"][row["sport"]]
                and annotation.get("missing") != "changed_control"
            )
        ):
            raise ValueError("unregistered count diagnostic")
        why = annotation.get("missing")
        if why:
            if "over" in annotation or "push" in annotation:
                raise ValueError("abstention cannot carry a forecast")
            missing[why] += 1
        try:
            control = score._read(row, "baseline")
        except ValueError:
            control = None
        if control is None:
            outcomes["no_control"] += 1
            continue
        candidate = (
            control
            if why
            else score._read(
                dict(
                    line=row["line"], raw_test_over=annotation.get("over"), raw_test_push=annotation.get("push")
                ),
                "test",
            )
        )
        if candidate is None:
            raise ValueError("invalid count diagnostic")
        if not result:
            outcomes["unresolved"] += 1
        elif result.get("verified") is not True:
            outcomes["timing_unverified"] += 1
        elif result["status"] == "void":
            outcomes["void"] += 1
        elif result["status"] == "played" and op.number(result["actual"]):
            diff = result["actual"] - row["line"]
            outcomes["push" if diff == 0 else "decided"] += 1
            pairs.append((row["event"], diff, control, candidate))
            n_moved += int(diff != 0 and _side(control[0]) != _side(candidate[0]))
        else:
            raise ValueError("unverified outcome")
    result = score._score(pairs)
    result.update(
        offers=len(entries),
        offer_events=len(events),
        issue_days=len(days),
        abstentions=dict(missing),
        decided_side_changes=n_moved,
        outcomes=dict(outcomes),
        raw_only=True,
        automatic_release=False,
    )
    return result


def summarize(entries):
    """Entries must already be verified, de-duplicated and grouped by the main reader."""
    groups = defaultdict(list)
    missing = Counter()
    for row, result in entries:
        item = row.get("count_continuity")
        if item is None:
            if "count_continuity_error" in row:
                missing["recorder_error"] += 1
            elif cc.eligible(row):
                missing["not_captured"] += 1
            continue
        if not cc.eligible(row) or "count_continuity_error" in row:
            raise ValueError("invalid count diagnostic receipt")
        key = tuple(row[k] for k in op.GROUP) + (item["model"],)
        groups[key].append((row, item, result))
    return {
        "uncaptured": dict(missing),
        "automatic_release": False,
        "cohorts": [dict(identity=list(key), **_group(values)) for key, values in sorted(groups.items())],
    }


def local_report(seal_file, pages_by_sport, *, now):
    """Local lock only. Do not recreate forecasts from results or count them in server cohorts."""
    from scripts import opportunity_report as rp

    stamp = json.loads(MANIFEST.read_bytes())
    data = Path(seal_file).read_bytes()
    if hashlib.sha256(data).hexdigest() != stamp["private_file_sha256"]:
        raise ValueError("changed local observations")
    locked = json.loads(data)
    seal = op.ts(locked["sealed"])
    if (
        not op.ts(cc.PLAN["registered"]) < seal <= now
        or len(locked["observations"]) != stamp["observations"]
        or any(locked[k] != stamp[k] for k in ("protocol", "model", "sealed"))
        or locked["protocol"] != cc.PROTOCOL
        or locked["model"] != cc.VERSION
    ):
        raise ValueError("local lock does not match registration")
    records = {}
    for sport, pages in pages_by_sport.items():
        if pages[0]["sport"] != sport or pages[0]["basis"] != "production":
            raise ValueError("wrong study")
        for f in sorted(rp._verify(pages, now), key=lambda rec: (op.ts(rec["sealed"]), rec["seq"])):
            row = f["row"]
            if cc.eligible(row, local=True) and op.ts(f["sealed"]) <= seal:
                records.setdefault(op.identity(row).hex(), f)
    seen, results, groups = set(), {}, defaultdict(list)
    absent = Counter()
    for item in locked["observations"]:
        key = item["key"]
        if key in seen:
            raise ValueError("repeated local observation")
        seen.add(key)
        f = records.get(key)
        if not f:
            absent[item["sport"]] += 1
            continue
        row = f["row"]
        if (
            item["receipt"] != op.digest(row)
            or item["source_batch"] != f["digest"]
            or item["seq"] != f["seq"]
            or item["original"] != f["sealed"]
            or min(op.ts(row["start"]), op.ts(row["lock"])) <= seal + 90
            or item["over"] != row["raw_baseline_over"]
            or item["push"] != row["raw_baseline_push"]
        ):
            raise ValueError("mismatched local forecast")
        result = rp._result(f, now)
        if result and result.get("verified"):
            act = result["actual_start"]
            live = act.get("first_live_observed_at")
            latest = op.ts(act["not_started_seen_at"])
            if latest <= seal or (live and op.ts(live) <= latest):
                result = dict(result, verified=False)
            if result["status"] == "played":
                stat_key = tuple(row[k] for k in op.IDENTITY[:6])
                if results.setdefault(stat_key, result["actual"]) != result["actual"]:
                    raise ValueError("conflicting results")
        group = tuple(row[k] for k in op.GROUP) + (item["prediction"]["model"],)
        groups[group].append((row, item["prediction"], result))
    return dict(
        automatic_release=False,
        scope="local_pregame_lock",
        registered=cc.PLAN["registered"],
        sealed=locked["sealed"],
        observations=len(seen),
        absent=dict(absent),
        cohorts=[dict(identity=list(k), **_group(v)) for k, v in sorted(groups.items())],
    )
