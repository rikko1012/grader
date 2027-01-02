"""Display-only 1P shot history for forwards listed by UD without a full-game offer.

Both sources must have independently resolved the same official NHL schedule
and roster during this analysis. The only transferable data are game facts.
A matching name, position, price, or ID from a single app is insufficient.
"""
import os
import re

from . import new_sports_prices as wire, nhl_period, nhl_position

TAG = "nhl.ud.sog.peer.1"
# A full slate had 23 of these offers and 16 places, so the same seven never showed their games. The reader takes MAX_PEERS
# whatever the sender's switch says; the website must run this before the worker sends more than 16.
MAX_PEERS = 32
ROOM_SWITCH = "SPORTS_NHL_PEER_ROOM_0102"         # "0" on the worker = 16 as before
LIFE_SWITCH = "SCOUT_NHL_PEER_LIFE_0102"          # "0" on either service = 180 s there, as before
BAD = (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError, OSError)
ID = re.compile(r"nhl:underdog:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


def room():
    return MAX_PEERS if os.getenv(ROOM_SWITCH, "1") != "0" else 16


def life():
    """The same life as the PrizePicks first-period proof it is shown with (wire.PROOF_LIFE): one late pass may not blank it."""
    return wire.PROOF_LIFE if wire.proof_on() and os.getenv(LIFE_SWITCH, "1") != "0" else wire.ANALYSIS_LIFE


def authority(row, proof, at):
    """The same official schedule and roster clocks apply to either display proof."""
    o, q, source = row["offer"], row["quote"], proof["proof"]
    if (proof["resolved"] is not True or proof["sport"] != "nhl" or proof["source"] != "nhl"
            or proof["checked_at"] != at or q["evaluated_at"] != at or source.get("roster_basis")
            or source["provider_player_id"] != o["player_id"] or source["provider_event_id"] != o["event_id"]):
        return
    evidence = [proof["role"], proof["team_id"], proof["opponent_id"], proof["source_start"],
                source["event_observed_at"], source["player_observed_at"]]
    return [at, o["observed_at"], q["expires_at"], proof["event_id"], proof["player_id"], evidence]


def packet(row, proof, at):
    """Called only after source identity, unique roster and parser revision checks."""
    facts = authority(row, proof, at)
    if not facts:
        return
    payload = [wire.digest([TAG, nhl_position._terms(row), facts]), facts]
    if read(dict(row, nhl_peer=payload), wire.ts(at)):
        return payload


def read(row, now):
    """Bind the original evidence and terms through a price renewal. Never extend the deadline."""
    try:
        seal, facts = row["nhl_peer"]
        if "link" not in row and "nhl_position_form" not in row:
            proof = verify_authority(row, facts, now)
            if proof and seal == wire.digest([TAG, nhl_position._terms(row), facts]):
                return proof
    except BAD:
        return


def verify_authority(row, facts, now):
    """Validate a 1P offer. Callers must also verify their own seal, link and witnesses."""
    try:
        at, seen, expiry, event, player, evidence = facts
        role, club, rival, start, game_seen, skater_seen = evidence
        o, q = row["offer"], row["quote"]
        checked, first = wire.ts(at), wire.ts(seen)
        stop = min(checked + life(), first + wire.LIFE, wire.ts(expiry), wire.ts(q["expires_at"]),
                   wire.ts(start), wire.ts(game_seen) + 21600, wire.ts(skater_seen) + 21600)
        if (not first <= checked <= wire.ts(q["evaluated_at"]) <= now < stop
                or not first <= wire.ts(o["observed_at"]) <= wire.ts(q["evaluated_at"])
                or any(wire.ts(t) > checked for t in (game_seen, skater_seen))
                or not all(nhl_period.OFFICIAL.fullmatch(i) for i in (event, player))
                or not all(type(i) is int and i > 0 for i in (club, rival)) or club == rival
                or start != o["start"] or role not in nhl_position.ROLES.values()
                or o["role"] not in nhl_position.ROLES or role == nhl_position.ROLES[o["role"]]
                or not ID.fullmatch(o["player_id"]) or not re.fullmatch(r"nhl:underdog:[1-9][0-9]*", o["event_id"])
                or not o["player"] or not o["team"] or not o["opponent"] or o["team"] == o["opponent"]
                or not isinstance(o["teams"], list) or sorted(o["teams"]) != sorted((o["team"], o["opponent"]))
                or o["sport"] != "nhl" or o["platform"] != wire.UD or o["variant"] != "standard"
                or o["stat"] != "shots_on_goal" or o["scope"] != "first_period"
                or o["label"] != "1st Period Shots on Goal" or o["line"] != .5 or set(o["sides"]) != {"over"}
                or q["fresh"] is not True or q.get("missing_reason") or q["observed_at"] != o["observed_at"]
                or row["row_id"] != wire.rid(o) or row["no_forecast"] != "line_not_graded"
                or any(k in row for k in ("forecast", "identity", "join", "research_log", "source_lock",
                                         "inferred_roster", "price_ladder_only"))):
            return
        return (event, player), evidence, at, stop
    except BAD:
        return


def checked(row, peer, now):
    """Recheck both active rows. Retain no book line, projection, odds or side from the peer."""
    try:
        ids, evidence, at, stop = read(row, now)
        o, other, log, q = row["offer"], peer["offer"], peer["research_log"], peer["quote"]
        if (peer.get("source_lock") or not peer.get("price_ladder_only") or q["fresh"] is not True
                or q.get("missing_reason") or at != q["evaluated_at"] or q["observed_at"] != other["observed_at"]
                or not 0 <= now - wire.ts(other["observed_at"]) < wire.LIFE
                or other["role"] != "F" or other["teams"] != o["teams"]
                or any(o[k] != other[k] for k in ("player", "team", "opponent", "start", "scope", "stat"))
                or ids != (log["event_id"], log["player_id"]) or log["nhl_1p"][1] != evidence
                or not nhl_period.checked(other, log, at)
                or any(g[3] > 200 for g in log["games"])):
            return
        stop = min(stop, peer["period_until"], wire.ts(q["expires_at"]), wire.ts(other["observed_at"]) + wire.LIFE)
        if now < stop:
            data = {k: log[k] for k in ("event_id", "player_id", "stat", "scope", "games")}
            return data, stop, wire.digest([row["nhl_peer"][0], log["nhl_1p"][0], stop])
    except BAD:
        return
