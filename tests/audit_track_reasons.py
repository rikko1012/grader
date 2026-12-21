"""Aggregate reasons only for synthetic load audits. Never log members or their slips."""
from collections import Counter
import gzip
import json
import threading
import zlib

# Accept only known enumerated codes. Unknown labels and payload text never become keys.
_REASONS = frozenset("""
    board_failed retry gone moved side stale not_gradable duplicate_tracked
    conflict_tracked start_unknown locked forecast_old display_mismatch
    forecast_mismatch check_unavailable bad_track too_few too_many team
    same_player same_event correlation unavailable invalid entry_type
    offer_changed not_offered role_change_hold unpriced no_forecast
""".split())


def _codes(data, encoding):
    try:
        doc = json.loads(gzip.decompress(data) if encoding.lower() == "gzip" else data)
    except (ValueError, EOFError, OSError, zlib.error, TypeError, UnicodeError):
        return {"unreadable"}
    if not isinstance(doc, dict):
        return {"unreadable"}
    reasons = set()
    for group in ("legs", "entries"):
        rows = doc.get(group)
        if not isinstance(rows, dict):
            continue
        for row in rows.values():
            issues = row.get("problems") if isinstance(row, dict) else None
            if not isinstance(issues, list):
                continue
            for issue in issues:
                code = issue.get("code") if isinstance(issue, dict) else None
                reasons.add(code if isinstance(code, str) and code in _REASONS else "other")
    return reasons or {"other"}


class TrackRefusals:
    """Count each non-success once per sport and once per distinct reason, even on a two-leg slip."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sports = Counter()
        self._causes = Counter()

    def note(self, body, status, data, encoding):
        if status == 200:
            return
        legs = body.get("legs") if isinstance(body, dict) else None
        leg = legs[0] if isinstance(legs, list) and legs else None
        sport = leg.get("sport", "cs2") if isinstance(leg, dict) else None
        if sport not in ("nba", "nfl", "cs2", "lol"):
            sport = "other"
        codes = _codes(data, encoding)
        with self._lock:
            self._sports[sport] += 1
            self._causes.update(f"{sport}/{code}" for code in codes)

    def summary(self):
        with self._lock:
            return {"by_sport": dict(self._sports), "by_reason": dict(self._causes)}
