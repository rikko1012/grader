"""PG-01. Audit owner's saved member board/card responses locally, without querying the site.
Input file per sport or a bundle with board, card and optional capture time. No tokens, profile,
player names or complete source payloads in the output. Counts are about the captured responses.
"""

import argparse
from collections import Counter
import gzip
import hashlib
import json
import math
from pathlib import Path


def _nonnegative(v):
    if type(v) not in (float, int) or not math.isfinite(v) or v < 0:
        return None
    return v


def stage(row):
    sc = row.get("scout") or {}
    if sc.get("projection") is not None or row.get("dota_estimate"):
        return "projected"
    if row.get("point_estimate"):
        return "form_only"
    return "no_estimate"


def key(r):
    offer = r.get("offer") or {}
    return r.get("sport"), offer.get("platform"), offer.get("offer_id"), offer.get("revision")


def trace(row):
    sc = row.get("scout") or {}
    shown = _nonnegative(sc.get("units"))
    model = _nonnegative(sc.get("units_model"))
    letter = sc.get("grade")
    blocked = bool(
        sc.get("hold") or sc.get("letter_held") or sc.get("side_unavailable") or row.get("research_only")
    )
    side = sc.get("side")
    offer = row.get("offer") or {}
    available = side in ("over", "under") and (offer.get(side) or {}).get("offered") is True
    return dict(
        offer_sha256=hashlib.sha256(json.dumps(key(row), ensure_ascii=True).encode()).hexdigest(),
        grade=letter,
        side=side,
        model_units=model,
        shown_units=shown,
        model_explicit="units_model" in sc,
        positive=bool(shown),
        available=available,
        blocked=blocked,
        projected=stage(row),
        slip_allowed=row.get("slip_ok"),
        stake_conflict=bool(
            shown and (blocked or not available or ("units_model" in sc and (model is None or shown > model)))
        ),
    )


def audit(bundle):
    board = bundle.get("board", bundle)
    rows = board["records"]
    counts = Counter()
    examples = {}
    seen = set()
    selected = (bundle.get("card") or {}).get("record")
    paired = None
    for row in rows:
        seen.add(key(row))
        sc = row.get("scout") or {}
        t = trace(row)
        counts["rows"] += 1
        counts[t["projected"]] += 1
        counts["lettered"] += int(t["grade"] in ("A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-"))
        counts["history"] += int(bool((row.get("history") or {}).get("l10")))
        counts["positive"] += int(t["positive"])
        counts["model_zero_positive"] += int(t["positive"] and t["model_units"] == 0)
        counts["no_explicit_model"] += int(t["positive"] and not t["model_explicit"])
        if t["stake_conflict"]:
            counts["conflicts"] += 1
            examples.setdefault("conflict", t)
        if sc.get("hold"):
            counts["held"] += 1
            examples.setdefault("hold", t)
        if t["slip_allowed"] is True:
            counts["slip_flag"] += 1
            counts["slip_flag_zero"] += int(t["model_units"] == 0)
        if selected and key(selected) == key(row):
            paired = {"board": t, "card": trace(selected), "same": t == trace(selected)}
    counts["duplicates"] = len(rows) - len(seen)
    assert sum(counts[k] for k in ["projected", "form_only", "no_estimate"]) == counts["rows"]
    return {
        "sport": board.get("sport") or (rows[0].get("sport") if rows else None),
        "captured_at": bundle.get("stamp"),
        "counts": dict(counts),
        "sample": trace(rows[0]) if rows else None,
        "exceptions": examples,
        "card": paired,
        "card_unmatched": bool(selected and not paired),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("files", type=Path, nargs="+")
    opts = p.parse_args()
    for path in opts.files:
        with (gzip.open if path.suffix == ".gz" else open)(path, "rt", encoding="utf-8") as fh:
            print(json.dumps(audit(json.load(fh)), sort_keys=True))


if __name__ == "__main__":
    main()
