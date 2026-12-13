"""PG-02 local comparison on trusted saved member exports. Never posts, writes to the site or freezes a pick.

python -m scripts.grading_decisions --compare evidence/*.gz
All surfaces except the paired card are policy replays unless a captured result is present.
"""

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from gradecore.decision_view import compare, surface
from gradecore.entry_price import finite
from scripts.grading_baseline import key


def replay(bundle):
    board = bundle.get("board", bundle)
    stamp = bundle.get("stamp")
    if not finite(stamp):
        raise ValueError("capture time required")
    counts = Counter()
    holds = Counter()
    primary = Counter()
    caps = Counter()
    paired = None
    card = (bundle.get("card") or {}).get("record")
    examples = {}
    for r in board["records"]:
        s = r.get("scout") or {}
        u = s.get("units")
        model = s.get("units_model", u)
        positive = finite(u) and u > 0
        legacy = positive and (not finite(model) or model <= 0)
        d = compare(r, stamp)
        counts["total"] += 1
        counts["positive"] += int(positive)
        counts["no_model_approval"] += int(legacy)
        counts["floor_removed"] += int(legacy and model == 0)
        counts["other_positive"] += int(positive and not legacy)
        counts["needs_entry_evidence"] += int(positive and not d.eligible and not legacy)
        counts["after_all_guards"] += int(d.eligible)
        counts["unavailable"] += int(not d.available)
        for a in ("board", "card", "ladder", "other_book", "manual", "generated", "alert", "slip", "potd"):
            w = surface(d, a)
            if (d.reasons or not d.available or model == 0) and (w["units_final"] or w["eligible"]):
                raise ValueError((d.decision_id, d.version, a, w["units_final"]))
            if a == "manual" and w["research"]:
                counts["manual_review_only"] += 1
        if d.reasons:
            holds.update(d.reasons)
            primary[d.reasons[0]] += 1
        if positive:
            reason = "model_zero" if legacy else ("entry_or_evidence" if d.reasons else "approved")
            caps[reason] += 1
            examples.setdefault(reason, d.decision_id)
        if card and key(card) == key(r):
            c = compare(card, stamp)
            paired = dict(
                same_id=c.decision_id == d.decision_id,
                same_amount=c.final == d.final,
                same_source_units=(card.get("scout") or {}).get("units") == u,
            )
    assert sum(caps.values()) == counts["positive"]
    assert sum(primary.values()) + counts["after_all_guards"] == counts["total"]
    return dict(
        counts=dict(counts),
        paired_card=paired,
        blocking_reasons=dict(holds),
        first_reason=dict(primary),
        positive_reconciliation=dict(caps),
        traces=examples,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", action="store_true", required=True)
    parser.add_argument("files", type=Path, nargs="+")
    for path in parser.parse_args().files:
        with (gzip.open if path.suffix == ".gz" else open)(path, "rt", encoding="utf-8") as fh:
            bundle = json.load(fh)
        print(
            json.dumps({"sport": bundle.get("board", bundle).get("sport"), **replay(bundle)}, sort_keys=True)
        )


if __name__ == "__main__":
    main()
