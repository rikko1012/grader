"""Tennis singles. A verified athlete is not a verified upcoming fixture.

Only the member's history reads this data. There is no new fixture ID, guessed
set count, model input, regrade or price. A new athlete needs two completed
tour matches with independent, pre-start identities from that same provider.
"""
from datetime import datetime
import math
import re

from . import expansion_context

# Full provider identities reviewed 2026-12-26 against the pregame singles
# slate and the named athletes' completed ESPN tour scoreboards. Recheck
# both IDs and both exact names against the live offer and past finals.
_PLAYERS = {
    "tennis:prizepicks:205044": ("Aryna Sabalenka", "wta:player:espn:3038"),
    "tennis:prizepicks:203182": ("Mirra Andreeva", "wta:player:espn:9820"),
    "tennis:prizepicks:201377": ("Iga Swiatek", "wta:player:espn:3730"),
    "tennis:prizepicks:201271": ("Daniil Medvedev", "atp:player:espn:2383"),
    "tennis:prizepicks:201395": ("Alexander Zverev", "atp:player:espn:2375"),
    "tennis:prizepicks:201260": ("Casper Ruud", "atp:player:espn:2989"),
    # Reviewed Dec 28. Reciprocal PP singles 205118 / 205143 and ESPN ATP
    # 339-2026 competitions 187509 / 187510 matched both names and scheduled
    # starts (Nov 18 vs Medvedev and Nov 20 vs Cobolli, both 13:00 UTC).
    "tennis:prizepicks:201284": ("Carlos Alcaraz", "atp:player:espn:3782"),
}
_LABELS = {"games_played": ("Total Games",), "games_won": ("Games Won", "Total Games Won"),
           "breakpoints_won": ("Break Points Won",), "fantasy_tennis": ("Fantasy Score",),
           "aces": ("Aces",), "double_faults": ("Double Faults",), "sets_played": ("Total Sets",),
           "sets_won": ("Sets Won",), "tie_breakers_played": ("Total Tie Breaks",)}
_NUMBER = r"[1-9][0-9]{0,19}"
_UD_PLAYER = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_TOUR_PLAYER = re.compile(rf"(atp|wta):player:espn:{_NUMBER}")
MAX_AGE = 180 * 86400


def provider_id(value, app, *, player=False):
    if app not in ("prizepicks", "underdog"):
        return False
    token = _UD_PLAYER if app == "underdog" and player else _NUMBER
    return isinstance(value, str) and bool(re.fullmatch(f"tennis:{app}:{token}", value))


def tour_event(value, tour):
    """ESPN tournaments use a numeric ID, sometimes followed by the season year."""
    return tour in ("atp", "wta") and isinstance(value, str) and bool(re.fullmatch(
        rf"{tour}:espn:{tour}:{_NUMBER}(?:-[0-9]{{4}})?:{_NUMBER}", value))


def full_name(n):
    return (isinstance(n, str) and n.strip() == n and 2 <= len(n.split()) and len(n) <= 100
            and n.isprintable() and not any(c in n for c in ("/", "+", "&")))


def on_tour(o, tour):
    label = str(o.get("competition") or "").lower()
    return (tour in ("atp", "wta") and o.get("tour") in (None, tour)
            and o.get("competition_code") in (None, tour)
            and not re.search(r"\b(?:challenger|125k?|doubles|itf)\b", label)
            and all(t == tour for t in re.findall(r"\b(?:atp|wta)\b", label)))


def singles(o):
    """Exact identity and full-match box semantics. Exclude pairs and exotic variants."""
    if not isinstance(o, dict):
        return False
    app = o.get("platform")
    name, rival, stat = o.get("player"), o.get("opponent"), o.get("stat")
    if (o.get("sport") != "tennis" or o.get("scope") != "full_game"
            or app not in ("underdog", "prizepicks") or not isinstance(stat, str) or stat not in _LABELS
            or not full_name(name) or not full_name(rival) or name.casefold() == rival.casefold()
            or o.get("tour") not in (None, "atp", "wta")
            or (o.get("teams") and (not isinstance(o["teams"], list) or len(o["teams"]) != 2
                                   or name not in o["teams"] or rival not in o["teams"]))):
        return False
    if not provider_id(o.get("player_id"), app, player=True) or not provider_id(o.get("event_id"), app):
        return False
    if app == "prizepicks":
        return (o.get("variant") == "standard" and o.get("role") == "Player"
                and o.get("team") == name and o.get("label") in _LABELS[stat])
    return (o.get("variant") in ("standard", "balanced") and not o.get("team") and not o.get("role")
            and on_tour(o, o.get("tour")) and stat != "fantasy_tennis"
            and o.get("label") in (*_LABELS[stat], stat))


def valid_link(v):
    """The worker and member card use identical exact identifiers and pregame clocks."""
    who = v["athlete"]
    tour = who[:3]
    app = v["provider"].split(":")[1]
    start, listed = _stamp(v["start"]), _stamp(v["listed"])
    return (app in ("underdog", "prizepicks") and provider_id(v["provider"], app, player=True)
            and provider_id(v["event"], app) and tour_event(v["match"], tour)
            and _TOUR_PLAYER.fullmatch(who) and _TOUR_PLAYER.fullmatch(v["rival_id"])
            and v["rival_id"].startswith(tour + ":") and who != v["rival_id"]
            and full_name(v["name"]) and full_name(v["rival"]) and v["name"].casefold() != v["rival"].casefold()
            and _stamp(v["seen"]) < min(start, listed) and abs(start - listed) <= 7200)


def athlete(o, proof=None, now=None):
    if not singles(o):
        return
    target = _PLAYERS.get(o.get("player_id"))
    if target:
        name, player = target
        if o["player"] == name and on_tour(o, player[:3]):
            return player
        return
    if not isinstance(proof, list) or len(proof) != 2 or not now:
        return
    try:
        player = proof[0]["athlete"]
        if not on_tour(o, player[:3]) or not now < _stamp(o["start"]):
            return
        for v in proof:
            if (not valid_link(v) or v["athlete"] != player or v["name"] != o["player"]
                    or v["provider"] != o["player_id"] or v["event"] == o["event_id"]
                    or not 0 < now - _stamp(v["start"]) <= MAX_AGE or _stamp(v["listed"]) >= now
                    or not _stamp(v["start"]) < _stamp(v["known_at"]) <= now):
                return
        if (len({_stamp(v["start"]) // 86400 for v in proof}) == 2
                and all(proof[0][k] != proof[1][k] for k in ("event", "match", "rival", "rival_id"))):
            return player
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, OSError):
        return


def _stamp(s):
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError
    return dt.timestamp()


def games(o, block, now):
    """A card may use an exact, recent worker read of fully completed results."""
    try:
        if not isinstance(block, dict):
            return []
        stamp = _stamp(block["as_of"])
        pid = athlete(o, block.get("proof"), stamp)
        if not pid or pid != block.get("athlete"):
            return []
        dynamic = o["player_id"] not in _PLAYERS
        if (not 0 <= now - stamp < 1200 or not now < _stamp(o["start"])
                or dynamic and not 0 <= now - _stamp(o["observed_at"]) < 300
                or block.get("binding") != expansion_context.binding(o)):
            return []
        rows = block["games"]
        if not isinstance(rows, list) or not 0 < len(rows) <= 20:
            return []
        seen = set()
        evidence = {v["match"]: v for v in block["proof"]} if dynamic else {}
        last = stamp
        tour = pid[:3]
        for g in rows:
            date = _stamp(g["date"])
            key = g["event_id"]
            if (key in seen or not re.fullmatch(rf"{tour}:espn:{tour}:[a-zA-Z0-9]+(?:-[0-9]{{4}})?:{_NUMBER}", key)
                    or dynamic and not tour_event(key, tour)
                    or key in evidence and (g["date"] != evidence[key]["start"]
                                            or g["opponent"] != evidence[key]["rival"])
                    or not date < last or not date < _stamp(g["known_at"]) <= stamp
                    or type(g["value"]) not in (int, float) or not math.isfinite(g["value"])
                    or not isinstance(g["opponent"], str) or not g["opponent"].strip()
                    or g["opponent"] == o["player"] or g["source"] not in ("espn", "thescore")):
                return []
            seen.add(key)
            last = date
        return rows
    except (TypeError, KeyError, ValueError, AttributeError, OverflowError, OSError):
        return []
