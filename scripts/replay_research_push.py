"""Replay of sp-1 (slip_quality.research_push_on, default ON since 2026-12-20, rollback SLIP_RESEARCH_PUSH=0): how many NBA / NFL pool legs and generated
slips move when a whole-number line's push chance is taken off the ranked chance. Read-only, no network.

usage: python scripts/replay_research_push.py <board.json> [<board.json> ...]
  each file: an /api/upgrade/board?sport=nba|nfl answer ({"records": [...], "feeds": {...}}) saved by the owner.
Prints per sport: pool legs, legs with a push chance, the largest rank_p change, and how many of an 8 x 4-pick PrizePicks / Underdog
batch's slips differ (legs or order) between off and on."""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import slip_quality as sq  # noqa: E402


def legs_of(doc, on):
    os.environ["SLIP_RESEARCH_PUSH"] = "1" if on else "0"
    legs, _ = sq.pool(doc.get("records") or [], now=datetime.now(timezone.utc), feeds={doc.get("sport"): doc.get("feeds") or {}},
                      research_ok=True, table=None)
    return legs


def main(paths):
    for path in paths:
        doc = json.load(open(path, encoding="utf-8"))
        off, on = legs_of(doc, False), legs_of(doc, True)
        by = {l["key"]: l for l in off}
        pushy = [l for l in on if l["p_push"]]
        gap = max((by[l["key"]]["rank_p"] - l["rank_p"] for l in on if l["key"] in by), default=0.0)
        print(f"{path}: sport={doc.get('sport')} pool legs={len(off)} with push chance={len(pushy)} largest rank_p drop={gap:.4f}")
        for platform, et in (("prizepicks", "power"), ("underdog", "standard")):
            o = {"platform": platform, "entry_type": et, "count": 8, "size": 4, "mix": "any", "lines": sq.LINE_RULE_DEFAULT}
            a = [[l["key"] for l in s["legs"]] for s in sq.build(off, o)["slips"]]
            b = [[l["key"] for l in s["legs"]] for s in sq.build(on, o)["slips"]]
            moved = sum(1 for i in range(max(len(a), len(b))) if (a[i] if i < len(a) else None) != (b[i] if i < len(b) else None))
            print(f"  {platform}: slips off={len(a)} on={len(b)} differing={moved}")
    os.environ.pop("SLIP_RESEARCH_PUSH", None)


if __name__ == "__main__":
    main(sys.argv[1:])
