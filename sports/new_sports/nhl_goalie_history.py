"""Optional historical goalie evidence from this collection pass only.

Keep results in a separate context field. Never modify stat targets, the
participation fields used in settlement, or the observation clock. Missing
decisions include relief appearances and do not mean a loss.
"""
from datetime import datetime
import re


def _count(x):
    return type(x) is int and x >= 0


def _time(stamp):
    value = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError
    return value


def _summary_starts(summary, event):
    if summary is None:
        return {}
    records = summary["data"]
    if not isinstance(records, list) or not _count(summary["total"]) or summary["total"] != len(records):
        raise ValueError
    starts = {}
    for game in records:
        if game.get("gameId") != event or not _count(game.get("gameId")):
            continue
        pid, flag = game["playerId"], game.get("gamesStarted")
        if not _count(pid) or not pid or pid in starts or (flag is not None and (not _count(flag) or flag > 1)):
            raise ValueError
        starts[pid] = (flag, game.get("teamId"))
    return starts


def _proof(rows, box, summary):
    event = box["id"]
    if (box["gameState"] not in ("FINAL", "OFF") or not _count(event) or not event
            or box.get("limitedScoring") is not False or box.get("gameScheduleState") != "OK"):
        return {}
    home, away = box["homeTeam"], box["awayTeam"]
    if (any(not _count(t["id"]) or not t["id"] or not _count(t["score"]) for t in (home, away))
            or home["id"] == away["id"] or home["score"] == away["score"]):
        return {}
    start = _time(box["startTimeUTC"])
    by_id = {r["player_id"]: r for r in rows}
    if len(by_id) != len(rows):
        return {}
    summary_starts = _summary_starts(summary, event)
    evidence, decisions, seen = {}, {}, set()
    for side, team, opponent in (("homeTeam", home, away), ("awayTeam", away, home)):
        members = box["playerByGameStats"][side]
        goalies = members["goalies"]
        if not isinstance(goalies, list) or not goalies:
            return {}
        for group in ("goalies", "forwards", "defense"):
            for player in members.get(group, []):
                pid = player["playerId"]
                if not _count(pid) or not pid or pid in seen:
                    return {}
                seen.add(pid)

        # An incomplete box without starter flags can still have a usable
        # official per-game report. Never substitute ice time or list order.
        flags = [g.get("starter") for g in goalies]
        complete = all(type(f) is bool for f in flags) and sum(flags) == 1
        conflict = any(f is not None for f in flags) and not complete
        labels, starters = {}, {}
        for goalie in goalies:
            pid = goalie["playerId"]
            key = f"nhl:nhl:{pid}"
            toi = goalie["toi"]
            if goalie.get("position") != "G" or not re.fullmatch(r"[0-9]{1,3}:[0-5][0-9]", toi):
                return {}
            flag, club = summary_starts.get(pid, (None, None))
            if club is not None and (not _count(club) or club != team["id"]):
                conflict = True
            if complete and flag is not None and goalie["starter"] != bool(flag):
                conflict = True
            if complete or flag is not None:
                starters[key] = bool(flag) if flag is not None else goalie["starter"]
            tag = goalie.get("decision")
            mm, ss = map(int, toi.split(":"))
            if key not in by_id:
                if mm or ss or tag is not None or starters.get(key):
                    return {}
                continue
            row = by_id[key]
            c, stats = row["context"], row["stats"]
            if (row["sport"] != "nhl" or row["source"] != "nhl" or row["scope"] != "full_game"
                    or row["event_id"] != f"nhl:nhl:{event}" or row["team"] != team["id"]
                    or row["opponent"] != opponent["id"] or row["start"] != box["startTimeUTC"]
                    or row["known_at"] != row["observed_at"] or _time(row["known_at"]) <= start
                    or c.get("completed") is not True or c["role"] != "goalie" or c["position"] != "G"
                    or stats["minutes"] <= 0 or stats["minutes"] != mm + ss / 60
                    or any(not _count(goalie[src]) or goalie[src] != stats[dst]
                       for src, dst in (("saves", "saves"), ("goalsAgainst", "goals_allowed"),
                                        ("shotsAgainst", "shots_against")))
                    or stats["saves"] + stats["goals_allowed"] != stats["shots_against"]):
                return {}
            evidence[key] = {}
            if tag is not None:
                if tag not in ("W", "L") or tag in decisions or (tag == "W") != (team["score"] > opponent["score"]):
                    return {}
                decisions[tag] = key
            if flag is not None:
                if (c.get("goalie_started_source") != "NHL goalie/summary.gamesStarted"
                        or c.get("goalie_started") is not bool(flag)):
                    conflict = True
                labels[key] = "NHL goalie/summary.gamesStarted"
            elif c.get("goalie_started_source") == "NHL goalie/summary.gamesStarted":
                conflict = True
            elif complete:
                labels[key] = "NHL boxscore.starter"
        if not conflict and sum(starters.values()) <= 1:
            for key, source in labels.items():
                evidence[key].update(started=starters[key], started_source=source)
    if set(decisions) == {"W", "L"}:
        for tag, key in decisions.items():
            evidence[key].update(decision=tag, decision_source="NHL boxscore.decision")
    return evidence


def attach(rows, box, summary):
    """Bind final evidence after the normal summary join, before store.append."""
    try:
        proof = _proof(rows, box, summary)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return rows
    return [dict(r, context=dict(r["context"], goalie_history=proof[r["player_id"]]))
            if proof.get(r["player_id"]) else r for r in rows]
