"""How well are members' questions to the Genie understood? Scores tests/fixtures/genie_questions.json (92 ways members ask).

  python scripts/genie_ai_check.py --rules        today's keyword rules (free, no key)
  python scripts/genie_ai_check.py                Gemini, with GEMINI_API_KEY (and GEMINI_MODEL) from the environment: 92 paid calls,
                                                  about 3 US cents at the December 2026 price of gemini-3.5-flash-lite

A question is right when every topic a careful person would choose is there and nothing that does not belong. "main topic" asks only
whether the most important one is there. The keyword rules never read a side. The key is never printed.
"""
import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import genie_ai  # noqa: E402
import workspace_genie as genie  # noqa: E402

QUESTIONS = ROOT / "tests" / "fixtures" / "genie_questions.json"


def questions():
    return json.loads(QUESTIONS.read_text(encoding="utf-8"))["questions"]


def right(want, got):
    """got: the topics chosen, [] = nothing we hold."""
    return set(want["topics"]) <= set(got) <= set(want["topics"]) | set(want["also"]) and bool(got) == bool(want["topics"])


def score(rows):
    """rows: [(question, topics, side)] -> the counts. side is None where none was read."""
    out = {"asked": len(rows), "right": 0, "main_topic": 0, "side": 0, "by_kind": {}}
    for want, got, side in rows:
        ok = right(want, got)
        out["right"] += ok
        out["main_topic"] += (want["topics"][0] in got) if want["topics"] else not got
        out["side"] += side == want["side"]
        k = out["by_kind"].setdefault(want["kind"], [0, 0])
        k[0] += ok
        k[1] += 1
    return out


def by_rules(rows):
    return [(r, genie.topics_of(r["q"]), None) for r in rows]


def by_model(rows, wait_s):
    out, kinds = [], Counter()
    for r in rows:
        kind, got, took = genie_ai.ask(r["q"])
        if kind == "http_429":
            print("  asked to wait, one more try in 30 s")
            time.sleep(30)
            kind, got, took = genie_ai.ask(r["q"])
        kinds[kind] += 1
        # no usable answer: the member would get the keyword rules, so that is what counts
        topics, side = (got["topics"], got["side"]) if isinstance(got, dict) else ([], None) if got else (genie.topics_of(r["q"]), None)
        out.append((r, topics, side))
        time.sleep(wait_s)
    print("calls:", dict(kinds))
    return out


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--rules", action="store_true", help="score the keyword rules, no call")
    a.add_argument("--wait", type=float, default=0.3, help="seconds between calls")
    a.add_argument("--misses", action="store_true", help="list every question that was not right")
    arg, rows = a.parse_args(argv), questions()
    if arg.rules:
        name, got = "keyword rules", by_rules(rows)
    else:
        os.environ["SCOUT_GENIE"] = "1"
        if not genie_ai.active():
            print("GEMINI_API_KEY is missing or not usable (or SCOUT_GENIE_AI is 0).")
            return 2
        name, got = genie_ai.model(), by_model(rows, arg.wait)
    s = score(got)
    print(f"{name}: {s['right']} of {s['asked']} right, main topic {s['main_topic']}" + ("" if arg.rules else f", side {s['side']}"))
    for kind, (ok, n) in s["by_kind"].items():
        print(f"  {kind:9} {ok} of {n}")
    if arg.misses:
        for want, topics, side in got:
            if not right(want, topics):
                print(f"  {want['q']!r}: wanted {want['topics'] or 'nothing'}, got {topics or 'nothing'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
