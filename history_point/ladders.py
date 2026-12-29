"""Price-independent PP offer groups shared by the two services.

The list of standard offers is unchanged. One stat-period request can supply
all the historical scores for a ladder, but no line owns any other line's ID,
grade, entry economics, offered sides or survival across refreshes.
"""
import math
import os
from collections import Counter


TYPES = ("goblin", "demon")
LIMIT = 24_000
MAX_GROUPS = 8_000
MAX_RUNGS = 96
TIP_DELAY = 20 * 60  # Only short, whole-minute pregame shifts on a proven identical fixture.


def enabled():
    return os.environ.get("SCOUT_PP_LADDERS", "1").strip().lower() not in ("0", "off", "no", "false")


def identity(row):
    # Native IDs *and* player metadata, scope, combo and event clock must agree.
    return (*row[1:11], *row[14:])


def current_clock(entry, row, now, *, group=False):
    """Validate shortened PP rows at both ends of the private inventory wire."""
    size, offset = (11, 0) if group else (15, 1)
    if len(row) not in (size, size + 1):
        return False
    caps = entry.get("prior_locks", {})
    if not isinstance(caps, dict) or not isinstance(row[offset + 1], str):
        return False
    if row[offset + 1] not in caps:
        return len(row) == size
    proof = caps[row[offset + 1]]
    start = row[offset]
    if (not isinstance(proof, list) or len(proof) != 2 or not _number(start)
            or not all(type(t) is int and t > 0 and t % 60 == 0 for t in proof)
            or not 0 < proof[1] - proof[0] <= TIP_DELAY or not entry["at"] <= now < proof[0]):
        return False
    # The only accepted start that differs from this game is the independently
    # verified early NBA single, exactly ten minutes before the fixture.
    if start != proof[1] and not (entry.get("league") == "nba" and start + 600 == proof[1]
                                  and row[offset + 9] in ("full_game", "q1") and row[size - 1] == 0):
        return False
    if start <= proof[0]:
        return len(row) == size
    return len(row) == size + 1 and type(row[-1]) is int and row[-1] == proof[0]


def pack(offers, originals):
    """Compact side codes are only used on the private wire. No price guesses."""
    seen = Counter(r[0] for r in originals)
    seen.update(r[0] for _, r in offers)
    groups = {}
    for kind, r in offers:
        if seen[r[0]] != 1 or len(r) != 15 or kind not in TYPES:
            continue
        mask = (1 if r[12] is True else 0) | (2 if r[13] is True else 0)
        if mask:
            groups.setdefault(identity(r), []).append([r[0], kind, r[11], mask])
    if len(groups) > MAX_GROUPS or len(offers) > LIMIT:
        raise ValueError("ladder capacity")
    return [[list(k), sorted(values, key=lambda x: (x[2], x[1], x[0]))]
            for k, values in groups.items() if len(values) <= MAX_RUNGS]


def _number(n):
    return type(n) in (int, float) and math.isfinite(n)


def _text(s):
    return (isinstance(s, str) and 0 < len(s) <= 160 and s.strip() == s
            and "\n" not in s and "\r" not in s and "\0" not in s and "|" not in s)


def unpack(entry, now):
    """Authoritative standard rows stay separate. Discard all conflicting identities."""
    groups = entry.get("ladders")
    if (not enabled() or not isinstance(groups, list) or not 0 < len(groups) <= MAX_GROUPS
            or entry.get("book") != "prizepicks" or entry.get("league") not in ("nba", "nfl")
            or entry.get("v") != 1 or not _number(entry.get("at")) or entry["at"] > now):
        return
    counts = Counter(r[0] for r in entry["rows"] if isinstance(r, list) and r and _text(r[0]))
    clean = {}
    n = 0
    for item in groups:
        if not isinstance(item, list) or len(item) != 2:
            continue
        ident, quotes = item
        if not isinstance(quotes, list) or not 0 < len(quotes) <= MAX_RUNGS:
            continue
        n += len(quotes)
        if n > LIMIT:
            return
        for q in quotes:
            if isinstance(q, list) and q and _text(q[0]):
                counts[q[0]] += 1
        if (not isinstance(ident, list) or not current_clock(entry, ident, now, group=True)
                or not _number(ident[0]) or ident[0] <= now
                or not all(_text(v) for v in (*ident[1:6], *ident[7:10]))
                or not (_text(ident[6]) or ident[6] == "")
                or ident[9] not in ("q1", "q2", "q3", "q4", "first_half", "second_half", "full_game")
                or type(ident[10]) is not int or ident[10] not in (0, 1)):
            continue
        key = tuple(ident)
        clean[key] = quotes if key not in clean else None
    for key, values in clean.items():
        offer_keys = set()
        rows = []
        for q in values or ():
            if (not isinstance(q, list) or len(q) != 4 or not _text(q[0]) or counts[q[0]] != 1
                    or q[1] not in TYPES or not _number(q[2]) or abs(q[2]) > 1_000_000
                    or type(q[3]) is not int or q[3] not in (1, 2, 3)):
                continue
            rid, kind, line, mask = q
            tag = kind, line
            # Two revisions of the same choice cannot pick a winner by file order.
            if tag in offer_keys:
                rows = [pair for pair in rows if (pair[0], pair[1][11]) != tag]
                continue
            offer_keys.add(tag)
            rows.append((kind, [rid, *key[:10], line, True if mask & 1 else None,
                                True if mask & 2 else None, *key[10:]]))
        if rows:
            yield key, rows


def representative(rows):
    """An actual offered line. Two-way first, then hardest Goblin or easiest Demon.

    Only used when no ordinary line exists. Never used for inferring a main
    line, a payout, a forecast, or the book's view.
    """
    return min(rows, key=lambda pair: (not (pair[1][12] and pair[1][13]), pair[0] != "goblin",
                                      -pair[1][11] if pair[0] == "goblin" else pair[1][11], pair[1][0]))


def additional(entry, now):
    """One historical research request per player/stat/period even without a main line."""
    if not entry.get("ladders"):
        return
    primary = {identity(r) for r in entry["rows"] if isinstance(r, list) and current_clock(entry, r, now)}
    for key, rows in unpack(entry, now):
        if key not in primary:
            yield representative(rows)[1]
