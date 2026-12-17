"""CS2 first-issue evidence for research. Never grades, refreshes or writes a cache."""
from datetime import date, datetime, timezone

VERSION = "cs2-roster-1"


def _key(x):
    return x.strip().casefold() if isinstance(x, str) else ""


def _time(x):
    value = datetime.fromisoformat(x.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("No lock timezone")
    return value


def _listing(rows, team, nick, observed):
    """An attributed name + team listing, not an identity-based IGL verdict."""
    same = [r for r in rows if _key(r.get("team")) == _key(team)]
    if len(same) != 1:
        return None
    r = same[0]
    if (r.get("team_match") is not True or _key(r.get("wiki")) != _key(nick) or not r.get("roles")
            or type(r.get("igl")) is not bool or not r.get("updated")):
        return None
    checked = date.fromisoformat(r["updated"])
    if not 0 <= (observed.date() - checked).days <= 2:
        return None
    return {"source": "player_roles", "wiki": r["wiki"], "checked_day": checked.isoformat(), "igl": r["igl"]}


def _rank(pb, gi, team, nick):
    """Confirm an observed roster hierarchy, never the expected starting lineup."""
    lineup = pb.get("lineup_check") or {}
    mates = pb.get("teammate_ratings") or {}
    def valid(x):
        return type(x) in (float, int) and 0 < x < float("inf")

    names = {_key(n) for n in mates}
    roster = [_key(n) for n in pb.get("roster") or []]
    rating = gi.get("rating")
    if (pb.get("roster_confirmed") is not True or gi.get("roster_confirmed") is not True
            or lineup.get("team_roster") != 5 or lineup.get("on_team_roster") is not True
            or lineup.get("last_lineup_overlap") != 5 or _key(pb.get("profile_team")) != _key(team)
            or _key(pb.get("current_team")) != _key(team) or len(roster) != 5 or set(roster) != names | {_key(nick)}
            or len(mates) != 4 or len(names) != 4 or "" in names or _key(nick) in names
            or names.intersection(_key(n) for n in pb.get("benched") or ())
            or not valid(rating) or not all(valid(v) for v in mates.values())
            or not isinstance(gi.get("teammate_ratings"), (list, tuple))
            or not all(valid(t) for t in gi["teammate_ratings"])
            or list(mates.values()) != list(gi["teammate_ratings"])):
        return None
    return 1 + sum(value > rating for value in mates.values())


def capture(res):
    """Snapshot what is independently observable now, before the pick log stamps the row.

    The cache's load time can be synthetic on retries; preserve source-day precision.
    Never backdate to a scheduled start or a historical player map.
    """
    pb = res.get("player_block") or {}
    gi = res.get("grader_inputs") or {}
    nm = res.get("next_match") or {}
    who = pb.get("player") or {}
    pid, nick = who.get("id"), who.get("nick")
    team = pb.get("playing_for") or res.get("team_hint") or pb.get("current_team")
    start = nm.get("start")
    if (pb.get("data_source") != "hltv" or type(pid) is not int or pid <= 0 or who.get("slug") != f"hltvp-{pid}"
            or not _key(nick) or not _key(team) or not start or _key(nick) in {_key(n) for n in pb.get("benched") or ()}):
        return None
    import roles
    rows = roles._HLTV["rows"].get(roles._norm(nick)) or ()
    observed = datetime.now(timezone.utc).replace(microsecond=0)
    if observed >= _time(start) or ((res.get("book") or {}).get("start") and observed >= _time(res["book"]["start"])):
        return None
    info = {"schema": VERSION, "player_id": pid, "team": team, "observed_at": observed.isoformat()}
    substitute = pb.get("standin_for")
    if substitute or gi.get("standin_for") or gi.get("is_standin") is True:
        if _key(substitute) == _key(team) == _key(gi.get("standin_for")):
            return dict(info, source="hltv_profile_roster", standin_for=team)
        return None
    rank = _rank(pb, gi, team, nick)
    if rank is not None:
        info.update(source="hltv_roster_last_five", roster_rank=rank)
    if _key(pb.get("profile_team")) == _key(team) and _key(pb.get("current_team")) == _key(team):
        listing = _listing(rows, team, nick, observed)
        if listing:
            info["listing"] = listing
    return info if rank is not None or "listing" in info else None

def for_log(res):
    """Add only to a private copy of the board quote saved with a changed forecast."""
    book = res.get("book") or {}
    if not book.get("market_id") or not isinstance(book.get("quote"), dict):
        return res
    observation = capture(res)
    if not observation:
        return res
    return dict(res, book=dict(book, quote=dict(book["quote"], roster_observation=observation)))
