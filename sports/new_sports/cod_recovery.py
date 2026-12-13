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


def _cup_final(event, match):
    """Independent event and match pages must name the identical terminal round."""
    def terminal(r):
        bracket = r.get('round')
        return (isinstance(bracket, dict) and bracket.get('bracket_side') == 'grand_final'
                and bracket.get('stage') == 'playoffs' and bracket.get('name') == 'Grand Finals'
                and type(r.get('round_id')) is int and r['round_id'] == bracket.get('id')
                and r.get('is_tiebreaker') is False and r.get('winner_next_match_id', 0) is None
                and r.get('loser_next_match_id', 0) is None)
    return terminal(event) and terminal(match) and event['round_id'] == match['round_id']


def score_only(path, day, tournament, cursor, event, raw, at):
    """A published Challengers Cup series score is not a player box.

    Only for a *historical tournament rotation*. Require the event page
    and detail page to agree, an explicit empty games array and the source's
    bracket-game flag switched off. A live slate, orphan, missing field,
    wrong match, unparsed game or a missing correction is still an error.
    """
    import re
    from datetime import date, timedelta
    from . import history

    if not isinstance(tournament, dict) or cursor != f'event-{tournament.get("id")}':
        return None
    name = tournament.get("name")
    if (not isinstance(name, str) or not re.fullmatch(
            r"CDC (?:EMEA|North America|Asia Pacific|Latin America) Cup #[1-9][0-9]?", name)
            or tournament.get("enable_bracket_games") is not False):
        return None
    try:
        end = date.fromisoformat(tournament['end_date'])
        start = date.fromisoformat(tournament['start_date'])
        match = history.cod_page(raw)['initialMatchState']
        series = match['events']
        fields = ('id', 'event_id', 'best_of', 'team_1_id', 'team_2_id',
                  'team_1_score', 'team_2_score', 'winner_id')
        if (any(type(match[k]) is not int or type(event[k]) is not int
                or match[k] != event[k] for k in fields)
                or any(match[k] <= 0 for k in fields if not k.endswith('_score'))
                or any(series[k] != tournament[k] for k in ('id','name','season_id'))
                or series['enable_bracket_games'] is not False
                or tournament['id'] != match['event_id'] or match['best_of'] not in (5, 7)
                or match['games'] != [] or match['status'] != 'complete'
                or event['status'] != 'complete' or match['deleted_at'] is not None
                or event['deleted_at'] is not None or event['datetime'] != match['datetime']):
            return None
        when = datetime.fromisoformat(match['datetime'].replace('Z','+00:00'))
        checked = datetime.fromisoformat(at.replace('Z','+00:00'))
        if not when.tzinfo or not checked.tzinfo:
            return None
        # The North America finals can start on the next UTC day. Both
        # public pages must still agree on the exact timestamp.
        utc = when.astimezone(timezone.utc)
        local_day = (utc - timedelta(hours=7)).date() if name.startswith("CDC North America ") else utc.date()
        # A Latin America final can cross midnight UTC. Only extend the
        # tournament window for a separately corroborated terminal round.
        final = _cup_final(event, match)
        if name.startswith("CDC Latin America ") and final:
            local_day = (utc - timedelta(hours=3)).date()
        if (max(end, utc.date()) > min(day, checked.astimezone(timezone.utc).date()) - timedelta(days=7)
                or not (start <= utc.date() <= end or start <= local_day <= end)):
            return None
        teams = [match['team_1_id'], match['team_2_id']]
        scores = [match['team_1_score'], match['team_2_score']]
        win = match['best_of'] // 2 + 1
        # The Cup feed may label a terminal 4-win result as BO5, even on
        # both pages. Preserve the discrepancy as an unresolved source fact.
        # Do not silently infer BO7, write a box or assert a verified result.
        conflict = final and win == 3 and max(scores) == 4
        reported = max(scores)
        if (teams[0] == teams[1] or (reported != win and not conflict)
                or not 0 <= min(scores) < reported
                or match['winner_id'] != teams[scores.index(reported)]):
            return None
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return None
    mid = str(match['id'])
    if settle.event_rows(path, 'cod', 'cod:breakingpoint:' + mid, at):
        return None
    if conflict:
        return dict(event=mid, tournament=match['event_id'], teams=teams, reported_scores=scores,
                    declared_best_of=match['best_of'], start=match['datetime'], checked=at,
                    reason="series_format_conflict")
    return dict(event=mid, tournament=match['event_id'], teams=teams, scores=scores,
                start=match['datetime'], checked=at, reason="series_score_without_map_boxes")
