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


def _lower_final(event, match):
    """Verify that an elimination final feeds a *different* grand final."""
    def agrees(row):
        phase = row.get("round")
        target = row.get("winner_next_match_id")
        return (isinstance(phase, dict) and phase.get("stage") == "playoffs"
                and phase.get("bracket_side") == "elimination"
                and phase.get("name") == "Elimination Finals"
                and type(row.get("round_id")) is int and row["round_id"] == phase.get("id")
                and row.get("is_tiebreaker") is False and row.get("loser_next_match_id", 0) is None
                and type(target) is int and target > 0 and target != row["id"])
    return (agrees(event) and agrees(match) and event["round_id"] == match["round_id"]
            and event["winner_next_match_id"] == match["winner_next_match_id"])


def _stage_two(tournament, event, match):
    # These are the actual two source spellings. No substring, region, or
    # tournament-type fallback. Any other event still requires a player box.
    named = {190: "CDC North America Elite Stage 2 Qualifer", 191: "CDC EMEA Elite Stage 2 Qualifer"}
    if (type(tournament.get("id")) is not int or tournament["id"] not in named
            or tournament["name"] != named[tournament["id"]] or tournament.get("season_id") != 2026
            or tournament.get("start_date") != "2026-02-28" or tournament.get("end_date") != "2026-03-01"
            or match.get("best_of") != 5 or not isinstance(match.get("round"), dict)):
        return False
    return (match["round"].get("stage") == "playoffs" and match.get("is_tiebreaker") is False
            and type(match.get("round_id")) is int and match["round_id"] == match["round"].get("id")
            and all(event.get(field) == match.get(field) for field in
                    ("round", "round_id", "is_tiebreaker", "winner_next_match_id", "loser_next_match_id")))


def _winter_bracket(tournament, event, match):
    """Historical brackets with team scores but no published map results.

    Do not infer a missing player box from a tournament label alone. Match
    both round records, explicit advancement links and the calendar window.
    """
    verified = {
        181: ("CDC Dallas Open", "2026-01-30", "2026-02-01", (3, 5)),
        208: ("COD CLASH 1", "2026-01-24", "2026-01-26", (3,)),
    }
    key = tournament.get("id")
    if type(key) is not int or key not in verified or tournament.get("season_id") != 2026:
        return False
    name, start, end, formats = verified[key]
    if (tournament["name"], tournament["start_date"], tournament["end_date"]) != (name, start, end):
        return False
    phase = match["round"]
    if (not isinstance(phase, dict) or phase["stage"] != "playoffs"
            or match["is_tiebreaker"] is not False or type(match["round_id"]) is not int
            or match["round_id"] <= 0 or phase["id"] != match["round_id"]
            or any(event[k] != match[k] for k in ("round", "round_id", "is_tiebreaker",
                                                  "winner_next_match_id", "loser_next_match_id"))):
        return False
    if key == 208 and match["best_of"] == 7:
        return _cup_final(event, match)
    return phase["bracket_side"] in ("elimination", "winners") and match["best_of"] in formats


def score_only(path, day, tournament, cursor, event, raw, at):
    """A published tournament series score is not a player box.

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
    if not isinstance(name, str) or tournament.get("enable_bracket_games") is not False:
        return None
    cup = re.fullmatch(r"CDC (?:EMEA|North America|Asia Pacific|Latin America) Cup #[1-9][0-9]?", name)
    try:
        end = date.fromisoformat(tournament['end_date'])
        start = date.fromisoformat(tournament['start_date'])
        match = history.cod_page(raw)['initialMatchState']
        winter = not cup and _winter_bracket(tournament, event, match)
        if not (cup or winter or _stage_two(tournament, event, match)):
            return None
        series = match['events']
        fields = ('id', 'event_id', 'best_of', 'team_1_id', 'team_2_id',
                  'team_1_score', 'team_2_score', 'winner_id')
        if (any(type(match[k]) is not int or type(event[k]) is not int
                or match[k] != event[k] for k in fields)
                or any(match[k] <= 0 for k in fields if not k.endswith('_score'))
                or any(series[k] != tournament[k] for k in ('id','name','season_id'))
                or series['enable_bracket_games'] is not False
                or tournament['id'] != match['event_id'] or (not winter and match['best_of'] not in (5, 7))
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
        if name.startswith("CDC Latin America ") and (final or _lower_final(event, match)):
            local_day = (utc - timedelta(hours=3)).date()
        if (max(end, utc.date()) > min(day, checked.astimezone(timezone.utc).date()) - timedelta(days=7)
                or not (start <= utc.date() <= end or start <= local_day <= end)):
            return None
        teams = [match['team_1_id'], match['team_2_id']]
        scores = [match['team_1_score'], match['team_2_score']]
        win = match['best_of'] // 2 + 1
        # Terminal 4 wins in a listed BO5 or 5 in an Asia Pacific BO7.
        # Keep this conflict as raw evidence only. Never infer a new best-of.
        conflict = bool(cup and final and max(scores) == win + 1
                        and (win == 3 or name.startswith("CDC Asia Pacific ")))
        # The two pages agree on 1-0 for a listed BO7 final. Keep this
        # contradiction in the evidence ledger only. Never infer a walkover.
        if (winter and match['event_id'] == 208 and final and win == 4
                and sorted(scores) == [0, 1]):
            conflict = True
        reported = max(scores)
        if (teams[0] == teams[1] or (reported != win and not conflict)
                or not 0 <= min(scores) < reported or match['winner_id'] not in teams):
            return None
        winner_conflict = match['winner_id'] != teams[scores.index(reported)]
        if winner_conflict and not winter:
            return None
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return None
    mid = str(match['id'])
    if settle.event_rows(path, 'cod', 'cod:breakingpoint:' + mid, at):
        return None
    if winner_conflict:
        return dict(event=mid, tournament=match['event_id'], teams=teams, reported_scores=scores,
                    declared_best_of=match['best_of'], reported_winner=match['winner_id'],
                    start=match['datetime'], checked=at, reason="series_winner_conflict")
    if conflict:
        return dict(event=mid, tournament=match['event_id'], teams=teams, reported_scores=scores,
                    declared_best_of=match['best_of'], start=match['datetime'], checked=at,
                    reason="series_format_conflict")
    return dict(event=mid, tournament=match['event_id'], teams=teams, scores=scores,
                start=match['datetime'], checked=at, reason="series_score_without_map_boxes")
