"""Verified starter goals, separate from the regulation input to the model."""
from datetime import datetime
import os
import re

from . import expansion_context

STAT = "starter_goals_first_half"


def enabled():
    return os.getenv("SCOUT_SOCCER_FIRST_HALF_LOG", "1") == "1"


def _time(t):
    d = datetime.fromisoformat(t.replace("Z", "+00:00"))
    if not d.tzinfo:
        raise ValueError("unknown timezone")
    return d.timestamp()


def _count(v):
    return type(v) in (int, float) and 0 <= v <= 50 and v == int(v)


def games(offer, research, proof, now):
    """Use verified ESPN starters only. A regulation goal value is never a period result."""
    if not enabled() or not proof:
        return []
    try:
        ident, event = research["identity"], research["event"]
        binding = expansion_context.binding(offer)
        checked = _time(research["checked_at"])
        comp = ident["competition"]
        pattern = "soccer:espn:" + re.escape(comp) + ":[0-9]+:[0-9]+"
        rows = proof["rows"]
        if ((offer["sport"], offer["platform"], offer["scope"], offer["stat"]) !=
                ("soccer", "underdog", "first_half", "goals")
                or not binding or not binding == research["fixture_binding"] == proof["binding"]
                or research["component_model"] != "first_half_goals" or research["scope"] != "regulation"
                or research.get("games") or research.get("error") or "espn" in (research.get("ingest_ramp") or ())
                or proof["identity"] != ident or proof["at"] != research["checked_at"]
                or proof["source"] != "espn" or proof["stat"] != STAT or proof["scope"] != "first_half"
                or not re.fullmatch(pattern, ident["event_id"])
                or not re.fullmatch("soccer:player:espn:[0-9]+", ident["player_id"])
                or event["event_id"] != ident["event_id"] or event["status"] != "scheduled"
                or not checked <= now < min(_time(event["start"]), _time(offer["start"]))
                or not isinstance(rows, list) or not 0 < len(rows) <= 20):
            return []
        prior = research["model_games"]
        if not isinstance(prior, list) or not 0 < len(prior) <= 20:
            return []
        games_by_id = {g["event_id"]: g for g in prior}
        if len(games_by_id) != len(prior):
            return []
        log, seen, previous = [], {event["event_id"]}, checked
        for row in rows:
            if not isinstance(row, (tuple, list)) or len(row) not in (3, 6):
                return []
            eid, known, n = row[:3]
            base = games_by_id[eid]
            start = _time(base["date"])
            if (eid in seen or not re.fullmatch(pattern, eid)
                    or not start < previous or not start < _time(known) <= checked
                    or known != base["known_at"] or base["source"] != "espn" or base["sources"] != "espn:goals"
                    or base.get("competition") or base.get("zero_filled") or not base.get("opponent")
                    or base.get("scope", "regulation") != "regulation" or base.get("stat", "goals") != "goals"
                    or base.get("player_id", ident["player_id"]) != ident["player_id"]
                    or not _count(n) or not _count(base["value"]) or n > base["value"]):
                return []
            if len(row) != 3:
                # A later ESPN final can prove a half after an unchanged
                # regulation total was stored. Never date it to the first read.
                if os.getenv("SCOUT_SOCCER_STARTER_RECHECK", "1") != "1":
                    return []
                observed, stamp, total = row[3:]
                if (not _count(total) or total != base["value"]
                        or not _time(known) <= _time(observed) <= _time(stamp) <= now):
                    return []
                known = observed
            seen.add(eid)
            previous = start
            log.append(dict(event_id=eid, date=base["date"], known_at=known, source="espn", scope="first_half",
                            stat="goals", value=n, opponent=base["opponent"]))
        return log
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
        return []
