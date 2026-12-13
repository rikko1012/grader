"""CoD result recovery. A missing correction page cannot block the rest of the slate."""

from datetime import datetime, timezone
from . import settle


def already_complete(path, match):
    """Prove that ALL maps, eight starters each, are on file for this exact result.

    A previously seen event id alone proves nothing. Do not stamp the source checked
    time or invent a result. The next rotation still revisits the correction page.
    """
    mid = str(match.get("id", ""))
    scores = [match.get("team_1_score"), match.get("team_2_score")]
    teams = {match.get("team_1_id"), match.get("team_2_id")}
    if (not path.is_file() or not mid.isdigit() or not isinstance(match.get("datetime"), str)
            or not all(type(n) is int and 0 <= n <= 5 for n in scores)
            or scores[0] == scores[1] or len(teams) != 2 or not all(teams)
            or match.get("status") != "complete"):
        return False
    n = sum(scores)
    eid = "cod:breakingpoint:" + mid
    if not 1 <= n <= 9:
        return False
    rows = settle.event_rows(path, "cod", eid, datetime.now(timezone.utc).isoformat())
    if len(rows) != n*8:
        return False
    def clock(value):
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if d.tzinfo is None:
            raise ValueError("missing timezone")
        return d.astimezone(timezone.utc)
    rosters = {(i, t): set() for i in range(1, n+1) for t in teams}
    try:
        for r in rows:
            k = r["context"]["map_position"], r["team"]
            if (k not in rosters or r["scope"] != f"map{k[0]}" or r["event_id"] != eid
                    or r["source"] != "breakingpoint" or not r["context"]["completed"]
                    or r["opponent"] not in teams - {r["team"]} or not r["context"].get("title_id")
                    or clock(r["start"]) != clock(match["datetime"]) or r["stats"].get("kills") is None):
                return False
            rosters[k].add(r["player_id"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    return all(len(v)==4 for v in rosters.values()) and all(
        len(set().union(*(rosters[i,t] for t in teams)))==8 for i in range(1,n+1)
    )


def _signature(event):
    """Small, comparable identity of the completed result on the current index."""
    return [event.get(k) for k in (
        "id", "status", "datetime", "team_1_id", "team_2_id", "team_1_score",
        "team_2_score", "winner_id", "title_id", "best_of", "event_id", "updated_at"
    )]


def remember(event, checked_at):
    return {"result": _signature(event), "checked": checked_at}


def correction_age(path, event, last, at):
    """Reuse only a previously verified *detail*, never a cursor by itself.

    The checked time in the history store must still agree with the saved
    clock. A missing page, incomplete box, or different series score never
    gets a fresh timestamp. Revisit at least hourly on a healthy source.
    """
    from contextlib import closing
    import sqlite3

    mid = str(event.get("id", ""))
    if not isinstance(last, dict) or last.get("result") != _signature(event):
        return None
    try:
        start = datetime.fromisoformat(event["datetime"].replace("Z","+00:00"))
        checked = datetime.fromisoformat(last["checked"].replace("Z","+00:00"))
        age = (at - checked).total_seconds()
        if not (0 <= age < 21600 and (checked - start).total_seconds() >= 86400):
            return None
        if (not mid.isdigit() or not path.is_file()
                or not already_complete(path, event)):
            return None
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=0.25)) as db:
            receipt = db.execute("SELECT checked_at,player_rows,problem FROM coverage WHERE source_event=?",
                                 (mid,)).fetchone()
        expected = 8 * (event["team_1_score"] + event["team_2_score"])
        return age if receipt == (last["checked"], expected, None) else None
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError, sqlite3.Error):
        return None
