"""CS2 settlement identity for a player/stat group containing a pending platform rule.

No I/O. Never synthesize an outcome from another book's price, stat, or void.
A historical unresolved marker by itself is not a live rule hold.
"""

from __future__ import annotations

import json
import math

import platform_rules


def _get(row, key):
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return None


def _note(note):
    if isinstance(note, dict) and isinstance(note.get("rule"), str) and note["rule"].strip():
        return note
    return {"rule": "unreadable_pending_note"}


def pending(row):
    """The active platform note on an open pick, accepting both SQLite and decoded records."""
    if _get(row, "status") != "open":
        return None
    direct = _get(row, "rule_pending")
    if direct is not None:
        return _note(direct)
    saved = _get(row, "result")
    if isinstance(saved, str):
        if "rule_pending" not in saved:
            return None
        try:
            saved = json.loads(saved)
        except ValueError:
            return {"rule": "unreadable_pending_note"}
    note = saved.get("rule_pending") if isinstance(saved, dict) else None
    if note is None:
        return None
    return _note(note)


def conflicting_forfeit(previous, platform, count, state):
    """A partial forfeit already on file needs compatible map evidence before ordinary rule adjudication."""
    if not previous or previous.get("rule") not in ("forfeit_in_scope", "forfeit_outside_scope"):
        return False
    if not platform or previous.get("platform") != platform or not count or not state or not state[0]:
        return True
    current = platform_rules.forfeited_numbers(count, state[0], state[2])
    saved = previous.get("forfeited_maps")
    return not current or (saved is not None and sorted(current) != saved)


def _token(value, book):
    if type(value) not in (int, str):
        return None
    key = str(value).strip()
    if book == "prizepicks" and key.startswith("pp:"):
        key = key[3:]
    if not key or key.lower() in ("none", "null", "unknown", "?", "0") or key.startswith("pp:"):
        return None
    return key


def _line(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def for_leg(group, leg):
    """Within a pre-matched player, event, stat and scope, require the exact native offer on a conflict."""
    if not any(pending(r) for r in group):
        return group
    book = leg.get("book") or leg.get("platform")
    if book not in ("prizepicks", "underdog") or any(
        leg.get(k) not in (None, book) for k in ("book", "platform")
    ):
        return []
    keys = {_token(leg[k], book) for k in ("market_id", "row_id", "offer_id") if leg.get(k) is not None}
    line = leg.get("line")
    if len(keys) != 1 or None in keys or not _line(line):
        return []
    key = keys.pop()
    matches = []
    for row in group:
        if (
            row.get("book") != book
            or _token(row.get("market_id"), book) != key
            or not _line(row.get("line"))
            or row["line"] != line
        ):
            continue
        if any(
            leg.get(k) not in (None, row.get("line_type") or "standard") for k in ("line_type", "market_type")
        ):
            continue
        if leg.get("pick_id") is not None and row.get("id") != leg["pick_id"]:
            continue
        matches.append(row)
    return matches if len(matches) == 1 and not pending(matches[0]) else []
