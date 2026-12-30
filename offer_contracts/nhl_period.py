"""Exact PrizePicks 1P research. Independent of forecast and settlement contracts."""

import re

from . import new_sports_prices as wire


LABELS = {"shots_on_goal": "Shots On Goal", "goals": "Goals", "assists": "Assists", "points": "Points"}
ROLES = {"F": ("C", "L", "R"), "D": ("D",)}
NUMBER = re.compile(r"[1-9][0-9]{0,19}")
OFFICIAL = re.compile(r"nhl:nhl:[1-9][0-9]{0,19}")
PROVIDER = re.compile(r"nhl:prizepicks:[1-9][0-9]{0,19}")
FIELDS = ("player_id", "event_id", "stat", "scope", "games", "verified_splits")
BAD = (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError)


def eligible(o):
    """Only the four exact one-sided markets from the validated NHL1P capture."""
    try:
        return (o.get("sport") == "nhl" and o.get("platform") == wire.PP and o.get("scope") == "first_period"
                and o.get("role") in ROLES and o["stat"] in LABELS and o["label"] == LABELS[o["stat"]]
                and o["variant"] in ("goblin", "demon") and set(o["sides"]) == {"over"}
                and wire.valid(o) and o["line"] > 0 and wire.periods_on()
                and all(PROVIDER.fullmatch(o[k]) for k in ("event_id", "player_id"))
                and bool(NUMBER.fullmatch(o["offer_id"])))
    except BAD:
        return False


def _valid(o, event, player, evidence, at):
    role, team, other, start, game_seen, player_seen = evidence
    return (all(OFFICIAL.fullmatch(i) for i in (event, player))
            and role in ROLES[o["role"]] and str(team) != str(other)
            and all(NUMBER.fullmatch(str(i)) for i in (team, other))
            and wire.ts(start) == wire.ts(o["start"]) > at
            and all(0 <= at - wire.ts(t) <= 21600 for t in (game_seen, player_seen)))


def target(o, proof, checked):
    """A provider's duration-specific player ID must resolve on its own."""
    try:
        link = proof["proof"]
        evidence = [proof["role"], proof["team_id"], proof["opponent_id"], proof["source_start"],
                    link["event_observed_at"], link["player_observed_at"]]
        at = wire.ts(checked)
        if (eligible(o) and proof["resolved"] is True and proof["source"] == proof["sport"] == "nhl"
                and proof["checked_at"] == checked and wire.ts(o["observed_at"]) <= at
                and link["provider_event_id"] == o["event_id"] and link["provider_player_id"] == o["player_id"]
                and _valid(o, proof["event_id"], proof["player_id"], evidence, at)):
            return evidence
    except BAD:
        pass


def source_end(log):
    """Six hours from the older of the two readings behind the identity: their own times, never the time of a pass."""
    return min(wire.ts(t) for t in log["nhl_1p"][1][4:6]) + 21600


def seal(o, log, checked, evidence):
    # Retain the original evidence clock across an identical price renewal.
    return wire.digest(["nhl.pp.1p.1", wire.pack(o), checked, evidence, [log[k] for k in FIELDS]])


def checked(o, log, evaluated):
    try:
        seal_id, evidence = log["nhl_1p"]
        at = wire.ts(evaluated)
        if (not eligible(o) or set(log) != {*FIELDS, "nhl_1p"} or log["verified_splits"] is not True
                or (log["stat"], log["scope"]) != (o["stat"], o["scope"])
                or not _valid(o, log["event_id"], log["player_id"], evidence, at)
                or not isinstance(log["games"], list) or not 0 < len(log["games"]) <= 20
                or seal_id != seal(o, log, evaluated, evidence)):
            return False
        seen = {log["event_id"]}
        for eid, start, opponent, count in log["games"]:
            date = wire.ts(start)
            if (not OFFICIAL.fullmatch(eid) or eid in seen or date >= at or not NUMBER.fullmatch(str(opponent))
                    or type(count) is not int or count < 0):
                return False
            seen.add(eid)
            at = date
        return True
    except BAD:
        return False
