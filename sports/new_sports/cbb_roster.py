"""CBB only. Independently corroborate a missing Jr. (or Sr./II/III/IV/V) in the Underdog feed.

Do not strip names globally. Bind the official surname to one unique jersey,
role and scheduled game. No extra network requests or change to quote hashes.
"""
import hashlib
import json
import os
import re
from collections import Counter

# sweep-1220 NS-3: Underdog also drops Sr. and roman-numeral suffixes (Bruce
# Branch III, Isaac Williams IV). The same jersey, tip, matchup, role and
# single-alias proof applies. SPORTS_CBB_SUFFIX_NUMBERS=0 restores Jr. only.
_JR = (" Jr.",)
_SUFFIXES = (" Jr.", " Sr.", " II", " III", " IV", " V")


def suffixes():
    return _SUFFIXES if os.environ.get("SPORTS_CBB_SUFFIX_NUMBERS", "1") == "1" else _JR


def _number(value):
    # Keep 0 and 00 distinct. Do not coerce missing values to zero.
    return isinstance(value, str) and bool(re.fullmatch(r'(?:00|0|[1-9]\d?)', value, re.ASCII))


def unique_provider_numbers(players):
    counts = Counter((p["team_id"], p["jersey_number"]) for p in players
                     if isinstance(p.get("team_id"), str) and _number(p.get("jersey_number")))
    return {pair for pair, n in counts.items() if n == 1}


def provider_number(player, appearance, teams, unique):
    """An appearance alone cannot vouch for the player's current team."""
    value = player.get("jersey_number")
    if (_number(value) and isinstance(player.get("team_id"), str)
            and (player["team_id"], value) in unique
            and len(teams) == 2 and all(teams) and teams[0] != teams[1]
            and player.get("team_id") == appearance.get("team_id") in teams
            and player.get("id") == appearance.get("player_id")
            and player.get("position_name") in ("G", "F", "C")
            and player.get("first_name") and player.get("last_name")):
        return value
    return None


def official_numbers(athletes):
    """Keep the number only for a unique active roster member with a verified full name."""
    numbers = Counter(p["jersey"] for p in athletes if _number(p.get("jersey")))
    endings = suffixes()
    result = {}
    for p in athletes:
        number = p.get("jersey")
        if not _number(number) or numbers[number] != 1:
            continue
        name = p.get("displayName")
        status = p.get("status")
        if (isinstance(name, str) and name.endswith(endings) and p.get("fullName") == name
                and p.get("firstName") and p.get("lastName")
                and name == f"{p['firstName']} {p['lastName']}"
                and isinstance(status, dict) and status.get("type") == "active"):
            result[(str(p.get("id")), name)] = number
    return result


def proven(offer, event, index, candidate, sets, owners):
    """Stricter than the ordinary exact-name path. Require the same tip and full matchup."""
    if os.environ.get("SPORTS_CBB_ROSTER_NUMBERS", "1") != "1":
        return False
    number = offer.get("cbb_number")
    if (not _number(number) or (candidate.get("context") or {}).get("cbb_number") != number
            or offer.get("sport") != "cbb" or offer.get("platform") != "underdog"
            or event.get("source") != "espn" or event.get("start") != offer.get("start")
            or candidate.get("roster_basis") or candidate.get("sport") != "cbb"
            or not re.fullmatch(r"cbb:espn:[1-9][0-9]*", str(event.get("id")))
            or not re.fullmatch(r"cbb:espn:[1-9][0-9]*", str(candidate.get("id")))
            or not re.fullmatch(r"cbb:underdog:[1-9][0-9]*", str(offer.get("event_id")))
            or not re.fullmatch(r"cbb:underdog:[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",
                                str(offer.get("player_id")))):
        return False
    name = offer.get("player")
    if (not isinstance(name, str) or len(name.split()) < 2
            or candidate.get("name") not in {name + s for s in suffixes()}
            or candidate.get("aliases") != [candidate["name"]]
            or offer.get("role") not in ("G", "F", "C") or candidate.get("role") != offer["role"]):
        return False
    from .identity import key
    ordered = offer.get("teams") or []
    if (len(ordered) != 2 or ordered[1-index] != offer.get("team")
            or ordered[index] != offer.get("opponent") or key(ordered[0]) == key(ordered[1])
            or offer.get("match") != f"{ordered[0]} @ {ordered[1]}"):
        return False
    # ESPN lists the home team first. Both provider codes must be known,
    # including verified aliases (e.g. BAMA = ALA). Reject a second owner.
    for i, team in enumerate(event["teams"]):
        full = offer.get("team_name" if i == index else "opponent_name")
        aliases = team.get("aliases") or []
        tag = key(ordered[1-i])
        if (not tag or tag not in sets[i] or tag in sets[1-i] or not full
                or len(aliases) < 2 or full != aliases[1] or key(full) in sets[1-i]
                or any(owners.get(v, set()) - {str(team["id"])} for v in (tag, key(full)))):
            return False
    return True


def bound(offer, proof):
    """A later snapshot that drops or changes jersey evidence cannot reuse this join."""
    if "cbb_number" not in proof:
        return True
    return (os.environ.get("SPORTS_CBB_ROSTER_NUMBERS", "1") == "1"
            and _number(proof["cbb_number"]) and proof["cbb_number"] == offer.get("cbb_number")
            and proof.get("cbb_opponent") == offer.get("opponent_name"))


def binding(offer, row, *, numbered):
    """Bind a worker-verified match without publishing jersey data or changing quote hashes.

    The proof digest already covers the official team IDs. Omit price fields so
    the same evidence can authorize a history-only refresh on a changed line.
    """
    identity = row["identity"]
    fields = [offer.get(k) for k in (
        "sport", "platform", "offer_id", "event_id", "player_id", "player", "role", "start",
        "team", "team_name", "opponent", "opponent_name", "teams", "match")]
    fields.append(row["forecast"].get("id"))
    fields.extend(identity.get(k) for k in ("source", "event_id", "player_id", "proof_sha256"))
    if numbered:
        if not _number(offer.get("cbb_number")):
            return None
        fields.append(offer["cbb_number"])
    return ("jersey:" if numbered else "direct:") + hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def renewable(offer, row, enabled):
    # Older snapshots have neither the roster number nor the type of proof.
    # They cannot authorize another quote with only a provider name/line match.
    if not isinstance(row.get("identity"), dict) or not isinstance(row.get("forecast"), dict):
        return False
    tag = row["identity"].get("cbb_binding")
    if not isinstance(tag, str):
        return False
    numbered = tag.startswith("jersey:")
    return (enabled or not numbered) and tag == binding(offer, row, numbered=numbered)
