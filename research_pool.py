"""A filtered view only narrows the normal Auto-build pool.

Member input conveys identifiers of offers on the screen, never leg data. A
reused app row after a move, read change or reversal cannot enter the batch.
The server retains no list of submitted lines or saved filter changes.
Generated legs follow the existing anonymous Auto-build recording policy.
"""
import hashlib
import json
import math
import os
import re

MAX_ROWS = 1500
MAX_BYTES = 128 * 1024
TEXT = re.compile(r"[^\x00-\x1f\x7f]{1,180}")


def enabled():
    return os.environ.get("SCOUT_RESEARCH_1220") != "0" and os.environ.get("SCOUT_WB_PRESET_BUILD") != "0"


def parse(body, options):
    if type(body) is not dict or set(body) != {"rows"}:
        return None
    rows = body["rows"]
    if type(rows) is not list or not 1 <= len(rows) <= MAX_ROWS:
        return None
    allowed, seen = set(options["sports"]), set()
    for row in rows:
        if type(row) is not list or len(row) != 6:
            return None
        sport, rid, rev, read, side, line = row
        if not all(isinstance(k, str) and TEXT.fullmatch(k) for k in (sport, rid, rev, read, side)):
            return None
        if sport not in allowed or side not in ("over", "under") or (sport, rid) in seen:
            return None
        if type(line) not in (float, int) or not -100000 < line < 100000 or not math.isfinite(line):
            return None
        seen.add((sport, rid))
    if {sport for sport, _ in seen} != allowed:
        return None
    return frozenset(tuple(r[:-1])+(float(r[-1]),) for r in rows)


def fingerprint(rows):
    return hashlib.sha256(json.dumps(sorted(rows), separators=(",", ":")).encode()).digest()


def accepts(rows, book, leg):
    return (leg["book"] == book and
            (leg["sport"], leg["row_id"], leg.get("revision"), leg.get("read_rev"),
             leg["side"], leg["line"]) in rows)
