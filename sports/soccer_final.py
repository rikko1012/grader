"""Soccer final-summary confirmation. No page retention or score/line inference."""

from .contracts import StatObservation, parse_utc

# A new final stays urgent only inside the correction window. Afterwards it
# uses its competition's normal schedule. All attempts still consume the
# original request budget and per-provider cooldowns.
WINDOW_H = 72


def recent(match, now):
    try:
        return (
            match.get("status") == "final"
            and 0 <= (now - parse_utc(match["start"])).total_seconds() <= WINDOW_H * 3600
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def cooldown(match):
    n = match.get("summary_empty_runs", 0)
    return 1800 * (2 ** min(3, max(0, n - 1))) if type(n) is int else 1800


def inspect(body, match, records):
    """The scoreboard and summary finish independently. Check exact pairing before saving a final.

    A summary can have full rosters and still have no final box. Commit valid
    partial stats under their original contract, but do not declare the box
    checked until there are genuine played outcomes from each team.
    """
    try:
        sport, source, comp, eid, contest = match["event_id"].split(":")
        h = body["header"]
        (game,) = h["competitions"]
        teams = [p["id"] for p in match["participants"]]
        expected = {"soccer:team:espn:" + str(x["id"]) for x in game["competitors"]}
        if (
            (sport, source, comp) != ("soccer", "espn", match["competition"])
            or h["league"]["slug"] != comp
            or str(h["id"]) != eid
            or str(game["id"]) != contest
            or not (eid.isdigit() and contest.isdigit())
            or len(teams) != 2
            or len(expected) != 2
            or len(game["competitors"]) != 2
            or set(teams) != expected
            or not all(t.removeprefix("soccer:team:espn:").isdigit() for t in teams)
        ):
            raise ValueError("final identity mismatch")
        # A corrected kickoff can legitimately differ from the schedule.
        # Identity is the event/contest pair plus both clubs, not just a date.
        eligible = {}
        players = {}
        for roster in body.get("rosters") or []:
            team = "soccer:team:espn:" + str(roster["team"]["id"])
            if team not in expected:
                raise ValueError("foreign roster")
            for item in roster.get("roster") or []:
                pid = (item.get("athlete") or {}).get("id")
                if not pid:
                    continue
                p = "soccer:player:espn:" + str(pid)
                if players.setdefault(p, team) != team:
                    raise ValueError("two teams for player")
        for r in records:
            if not isinstance(r, StatObservation):
                continue
            if r.event_id != match["event_id"] or r.source != "espn" or str(r.source_ref) != eid:
                raise ValueError("foreign stat")
            if (
                r.participation == "played"
                and r.final is True
                and r.value is not None
                and r.participant_id in players
                and not r.validate()
            ):
                eligible[r.participant_id] = players[r.participant_id]
        return set(eligible.values()) == expected, len(eligible)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        raise ValueError("invalid final summary") from exc


def stamp(match, at, complete):
    """Only called after persistence. A no-op or declined write must leave the retry due."""
    match["summary_checked_at"] = at
    if complete is False:
        match["summary_status"] = "pending_box"
        n = match.get("summary_empty_runs", 0)
        match["summary_empty_runs"] = min(4, 1 + max(0, n)) if type(n) is int else 1
    else:
        match["summary_status"] = match.get("status")
        match.pop("summary_empty_runs", None)
