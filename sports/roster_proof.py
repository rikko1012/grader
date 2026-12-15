"""One bounded receipt per ESPN team for resolver identity during a failed read."""

from datetime import timedelta

from . import cache, identity
from .contracts import parse_utc

BUCKET = "espn:roster-ids-1215"
LIFETIME = 12 * 3600
MAX_PLAYERS = 256


class CachedRoster(dict):
    """Raw cache reads have already been accounted for by the loader."""

    held = None


def _complete(doc, size):
    if any(doc.get(k) for k in ("partial", "isPartial", "truncated", "hasMore", "next", "error", "errors")):
        return False
    if doc.get("pageCount", 1) != 1 or doc.get("pageIndex", 1) != 1:
        return False
    if doc.get("pagination") or doc.get("total_pages", 1) != 1 or doc.get("current_page", 1) != 1:
        return False
    if any(doc.get(k, size) != size for k in ("count", "total", "totalCount")):
        return False
    links = doc.get("links", {})
    if isinstance(links, dict):
        return not any(links.get(k) for k in ("next", "prev", "previous"))
    return isinstance(links, list) and all(
        isinstance(link, dict)
        and isinstance(link.get("rel", []), (list, str))
        and not any(k in (link.get("rel") or []) for k in ("next", "prev", "previous"))
        for link in links
    )


def members(body, league, team_id):
    """Check the endpoint identity, grouped and flat athlete rows, and pagination before trusting any IDs."""
    if not isinstance(body, dict):
        return None
    team = body.get("team", {})
    if not isinstance(team, dict) or str(team.get("id", team_id)) != str(team_id):
        return None
    groups = body.get("athletes")
    if not isinstance(groups, list) or not groups or len(groups) > MAX_PLAYERS:
        return None
    ids = set()
    for group in groups:
        if not isinstance(group, dict):
            return None
        rows = group.get("items", [group])
        if not isinstance(rows, list) or len(rows) > MAX_PLAYERS or not _complete(group, len(rows)):
            return None
        for a in rows:
            if (
                not isinstance(a, dict)
                or not isinstance(a.get("displayName"), str)
                or not a["displayName"].strip()
            ):
                return None
            aid = str(a.get("id") or "")
            if not aid.isdigit() or len(aid) > 20 or aid in ids or len(ids) >= MAX_PLAYERS:
                return None
            ids.add(aid)
    if not ids or not _complete(body, len(ids)) or not _complete(team, len(ids)):
        return None
    return sorted(identity.player_id(league, aid) for aid in ids)


def remember(body, league, team_id, at, accepted=True):
    if accepted and isinstance(body, CachedRoster):
        return
    ids = members(body, league, team_id) if accepted else None
    # A partial response supersedes any previous proof. Never union team lists.
    key = identity.team_id(league, team_id)
    cache.put(BUCKET, key, {"team": key, "at": at, "ids": ids} if ids else {})


def read(key, now):
    proof = cache.get(BUCKET, key, LIFETIME)
    if not isinstance(proof, dict) or proof.get("team") != key:
        return None, ()
    at, ids = proof.get("at"), proof.get("ids")
    if not isinstance(at, str) or not isinstance(ids, list) or not 0 < len(ids) <= MAX_PLAYERS:
        return None, ()
    if not all(isinstance(pid, str) for pid in ids) or ids != sorted(set(ids)):
        return None, ()
    try:
        age = parse_utc(now) - parse_utc(at)
    except (ValueError, TypeError, OverflowError):
        return None, ()
    if not timedelta() <= age <= timedelta(seconds=LIFETIME):
        return None, ()
    # The collectors share the raw cache. A newer response or interrupted
    # write must never let a conflicting team list through on a held refresh.
    league, sep, tid = key.partition(":team:espn:")
    if not sep or not tid:
        return None, ()
    current = cache.get("espn:roster", f"{league}:{tid}", LIFETIME)
    if current is not None and members(current, league, tid) != ids:
        return None, ()
    return at, ids
