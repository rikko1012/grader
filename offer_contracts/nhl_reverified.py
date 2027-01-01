"""Display-only NHL games independently reverified for a pending Underdog price.

The worker supplies today's resolved event and roster plus completed skater
games. There is no input for a forecast, an old join, or an earlier game log.
"""
import hashlib
import json
import math
import os
import re

from . import new_sports_prices as wire, nhl_peer, nhl_period


SWITCH = "SPORTS_NHL_REVERIFIED_0101"
FIELD = "nhl_reverified_games"
LIMIT = 64
_TAG = "nhl.ud.reverified.1"
_LABELS = {"goals": "Anytime Goalscorer", "shots_on_goal": "Shots on Goal", "points": "Points",
           "assists": "Assists", "blocked_shots": "Blocked Shots"}
_ROLES = {"D": "D", "C": "C", "LW": "L", "RW": "R"}
_OFFER = frozenset((*wire.OFFER, "sport", "platform", "sides", "observed_at"))
_SOURCE = {"provider_event_id", "provider_player_id", "event_observed_at", "player_observed_at"}
_PROOF = {"resolved", "sport", "source", "checked_at", "proof", "role", "team_id", "opponent_id",
          "event_id", "player_id", "source_start"}
_QUOTE = {"observed_at", "evaluated_at", "expires_at", "age_s", "fresh", "missing_reason"}
_BAD = (KeyError, TypeError, AttributeError, ValueError, OverflowError, OSError, IndexError)


def enabled():
    return os.getenv(SWITCH, "1") == "1"


def _price(o):
    # Mirror underdog.parse. The member offer omits identity_status. The seal
    # below ALSO binds opponent_name, intentionally outside the parser revision.
    if (set(o) != _OFFER or o["sport"] != "nhl" or o["platform"] != wire.UD
            or o["scope"] != "full_game" or o["variant"] != "standard" or not wire.valid(o)
            or _LABELS[o["stat"]] != o["label"] or o["role"] not in _ROLES
            or not nhl_peer.ID.fullmatch(o["player_id"]) or not re.fullmatch(r"nhl:underdog:[1-9][0-9]*", o["event_id"])
            or o["match"] != " @ ".join(o["teams"]) or not o["team_name"] or o["line"] <= 0
            or not isinstance(o["sides"], dict) or not 0 < len(o["sides"]) <= 2
            or set(o["sides"]) - {"over", "under"}):
        return False
    for name in (o["team_name"], o["opponent_name"]):
        if name is not None and (not isinstance(name, str) or not 0 < len(name) <= 160 or name.strip() != name):
            return False
    for side in o["sides"].values():
        if (not isinstance(side, dict) or set(side) - {"multiplier", "option_id", "display_decimal_price"}
                or not wire.number(side["multiplier"]) or side["multiplier"] <= 0):
            return False
        price, option = side.get("display_decimal_price"), side.get("option_id")
        if ((price is not None and (not wire.number(price) or price <= 0))
                or (option is not None and (type(option) not in (str, int) or not 0 < len(str(option)) <= 160))):
            return False
    payload = {k: v for k, v in o.items() if k not in ("observed_at", "revision", "opponent_name")}
    payload["identity_status"] = "provider_only"
    return o["revision"] == hashlib.sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _verify(o, facts, games, at):
    checked, first, event, player, role, team, opponent, start, event_seen, player_seen = facts
    when, seen = wire.ts(checked), wire.ts(first)
    if (checked != at or not at.endswith(("Z", "+00:00")) or not _price(o) or role != _ROLES[o["role"]]
            or not all(nhl_period.OFFICIAL.fullmatch(i) for i in (event, player)) or event == player
            or not all(type(i) is int and i > 0 for i in (team, opponent)) or team == opponent
            or wire.ts(start) != wire.ts(o["start"]) or not seen <= when
            or max(wire.ts(event_seen), wire.ts(player_seen)) > when
            or not isinstance(games, list) or not 1 <= len(games) <= 20):
        return
    until = min(when + wire.ANALYSIS_LIFE, seen + wire.LIFE, wire.ts(start),
                min(wire.ts(event_seen), wire.ts(player_seen)) + 21600)
    if when >= until:
        return
    prior, used = seen, {event}
    for game in games:
        if not isinstance(game, list) or len(game) != 4:
            return
        key, date, rival, value = game
        instant = wire.ts(date)
        if (not nhl_period.OFFICIAL.fullmatch(key) or key in used or instant >= prior
                or type(rival) is not int or rival <= 0
                or type(value) not in (int, float) or not 0 <= value <= 200 or int(value) != value):
            return
        prior = instant
        used.add(key)
    return until, wire.digest([_TAG, dict(o, observed_at=first), facts, games])


def issue(offer, at, proof, games):
    """Seal only a fresh official resolution against this raw provider offer."""
    try:
        if (not enabled() or offer.get("identity_status", "provider_only") != "provider_only"
                or set(offer) - _OFFER - {"identity_status", "source_updated_at"}
                or set(proof) != _PROOF or proof["resolved"] is not True or proof["sport"] != "nhl" or proof["source"] != "nhl"
                or proof["checked_at"] != at or set(proof["proof"]) != _SOURCE):
            return
        link = proof["proof"]
        if link["provider_event_id"] != offer["event_id"] or link["provider_player_id"] != offer["player_id"]:
            return
        o = {k: offer.get(k) for k in _OFFER}
        facts = [at, o["observed_at"], proof["event_id"], proof["player_id"], proof["role"],
                 proof["team_id"], proof["opponent_id"], proof["source_start"],
                 link["event_observed_at"], link["player_observed_at"]]
        result = _verify(o, facts, games, at)
        if result:
            return [result[1], facts, games]
    except _BAD:
        return


def checked(row, packet, at, feed_at, now):
    """Return a private game log, hard stop and cache stamp. Never enrich a joined row."""
    try:
        if (not enabled() or type(now) not in (int, float) or not math.isfinite(now)
                or set(row) != {"row_id", "offer", "quote", "no_forecast"} or row["no_forecast"] != "no_forecast"
                or not isinstance(packet, list) or len(packet) != 3):
            return
        seal, facts, games = packet
        o, q = row["offer"], row["quote"]
        if (not isinstance(facts, list) or len(facts) != 10 or row["row_id"] != wire.rid(o)
                or set(q) != _QUOTE or q["fresh"] is not True or q["missing_reason"] != "refresh_pending"
                or q["observed_at"] != o["observed_at"] or wire.ts(feed_at) != wire.ts(o["observed_at"])):
            return
        seen, evaluated, expiry = wire.ts(feed_at), wire.ts(q["evaluated_at"]), wire.ts(q["expires_at"])
        if (not wire.ts(facts[1]) <= seen <= evaluated <= now < expiry <= min(seen + wire.LIFE, wire.ts(o["start"]))
                or not wire.ts(at) <= evaluated or not wire.number(q["age_s"]) or q["age_s"] < 0
                or abs(q["age_s"] - (evaluated - seen)) > .051):
            return
        result = _verify(o, facts, games, at)
        if not result:
            return
        until, stamp = result
        until = min(until, expiry)
        if seal == stamp and now < until:
            return ({"event_id": facts[2], "player_id": facts[3], "stat": o["stat"], "scope": o["scope"],
                     "games": games}, until, wire.digest([stamp, until]))
    except _BAD:
        return
