"""Absence and incomplete evidence are different states for the CS2 pick log.

Pure policy for deferring a read. No authority to settle a line, infer a
forfeit or alter a recorded result.
"""

from __future__ import annotations


def lookup_failed(reason):
    """Canonical lookups include team prefixes and joined relist diagnostics."""
    text = str(reason or "").casefold()
    return any(
        marker in text
        for marker in ("identity unavailable", "schedule unavailable", "teams unavailable", "error:")
    )


def stale_identity(info):
    """matchid retains old, nominally 'ok' tables when the latest read fails."""
    for source in ("teams", "schedule", "finished"):
        state = info.get(source) or {}
        if state.get("error") or (state.get("ok") is False and (info.get("teams") or {}).get("rows")):
            return True
    return False


def schedule_rows(response):
    """Only a successfully decoded schedule can rule out a match."""
    rows = response.get("results") if isinstance(response, dict) else None
    if isinstance(rows, (list, tuple)) and all(
        isinstance(item, dict) and item.get("slug") for item in rows
    ):
        return rows
    return None


def has_overview(cur, mid):
    """Match existence is independent of nullable forfeited_maps or player results.

    Read by exact id only. A failed read must propagate, never indicate absence.
    """
    cur.execute("SELECT 1 FROM match_overview WHERE matchid = %s", (mid,))
    return cur.fetchone() is not None


def can_age_void(result):
    """Only true absence or an independently proven two-map format may age out."""
    if result.get("status") == "wait":
        return result.get("confirmed_bo2") is True
    return (
        result.get("status") == "none"
        and not result.get("known_match")
        and not lookup_failed(result.get("reason"))
    )


def definite_bo1(match):
    """A truncated games list is not a format declaration."""
    games = match.get("games") or []
    return (
        type(match.get("bo_type")) is int
        and match["bo_type"] == 1
        and len(games) == 1
        and games[0].get("number") == 1
        and games[0].get("state") == "done"
    )
