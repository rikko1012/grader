"""Underdog Pick'em fantasy in completed, verified games only.

https://help.underdogsports.com/en/articles/10905524-pick-em-scoring-esports
The fourth component is creep score in League of Legends, last hits in Dota 2.
"""

from collections import namedtuple
from datetime import datetime
from math import isfinite

DOTA = "MAPS 1-2 Fantasy Points"
DOTA3 = "MAPS 1-3 Fantasy Points"
DOTA_SCOPES = {
    "maps_1_2": (DOTA, "Maps 1-2"),
    "maps_1_2_3": (DOTA3, "Maps 1-3"),
}
LOL = "fantasy_points"
TERMS = {
    "dota": (DOTA, "Maps 1-2", "maps_1_2", "dltv"),
    "lol": (LOL, "maps13", "maps_1_2_3", "lol"),
}

# The worker, member board and result reader must agree on both the label
# printed by Underdog and the numbered games covered by that exact market.
_Period = namedtuple("_Period", "period label stat_label count")
LOL_SCOPES = {
    "maps_1": _Period("map1", "Map 1", "Fantasy Points on Map 1", 1),
    "maps_1_2": _Period("maps12", "Maps 1-2", "Fantasy Points on Maps 1+2", 2),
    "maps_1_2_3": _Period("maps13", "Maps 1-3", "Fantasy Points on Maps 1+2+3", 3),
}


def dota_scope(stat, period):
    """Require both exact Underdog labels. A three-game price can never bind two games."""
    return next((scope for scope, pair in DOTA_SCOPES.items() if (stat, period) == pair), None)


def lol_scope(label, stat_label):
    return next((scope for scope, p in LOL_SCOPES.items() if (p.label, p.stat_label) == (label, stat_label)), None)


def lol_format(scope, best_of):
    period = LOL_SCOPES.get(scope) if isinstance(scope, str) else None
    return bool(period and type(best_of) is int and best_of in (1, 3, 5) and best_of >= period.count)


def cents(kills, deaths, assists, farm):
    vals = (kills, deaths, assists, farm)
    if any(type(v) not in (int, float) or not isfinite(v) or v != int(v) or v < 0 for v in vals):
        return None
    return int(300 * kills + 200 * assists - 100 * deaths + 2 * farm)


def source(sport, event, player, start, *, scope=None):
    stat, _, default_scope, provider = TERMS[sport]
    if scope is None:
        scope = default_scope
    if sport == "dota" and scope == "maps_1_2_3":
        stat = DOTA3
    return dict(kind="box", sport=sport, platform="underdog", graded_by="high_score",
                event=event if sport == "lol" else f"{provider}:series:{event}",
                player=player if sport == "lol" else f"{provider}:player:{player}",
                stat=stat, scope=scope, start_utc=start)


def _instant(value):
    try:
        return isinstance(value, str) and datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is not None
    except ValueError:
        return False


def valid(ref, sport):
    if sport not in TERMS or not isinstance(ref, dict):
        return False
    stat, _, scope, provider = TERMS[sport]
    if sport == "dota" and ref.get("stat") == DOTA3:
        stat, scope = DOTA3, "maps_1_2_3"
    if sport == "lol":
        scope = ref.get("scope")
        if not lol_format(scope, ref.get("best_of")):
            return False
    if (ref.get("sport"), ref.get("platform"), ref.get("kind"), ref.get("graded_by"),
            ref.get("stat"), ref.get("scope")) != (sport, "underdog", "box", "high_score", stat, scope):
        return False
    fields = [("series", "event"), ("player", "player")]
    if sport == "lol":
        if not _instant(ref.get("posted")):
            return False
        fields.append(("team", "team"))
    for kind, field in fields:
        value = ref.get(field)
        prefix = f"{provider}:{kind}:"
        if not isinstance(value, str) or not value.startswith(prefix):
            return False
        raw = value[len(prefix):]
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 32 or int(raw) < 1:
            return False
    return (_instant(ref.get("start_utc")) and all(isinstance(ref.get(k), str) and ref[k]
            for k in ("row_id", "offer_event", "offer_player", "revision"))
            and type(ref.get("line")) in (int, float) and isfinite(ref["line"]))


def bind_offer(record, ref):
    """Keep the exact board identity next to the private final-stat identifiers."""
    offer = record["offer"]
    return dict(ref, row_id=offer["offer_id"], line=offer["line"], revision=offer["revision"],
                offer_player=record["player"]["id"], offer_event=record["event"]["id"])


def binds(record, ref):
    sport = record.get("sport")
    if not valid(ref, sport):
        return False
    market, offer = record["market"], record["offer"]
    period = LOL_SCOPES[ref["scope"]].period if sport == "lol" else DOTA_SCOPES[ref["scope"]][1]
    return (offer.get("platform") == ref["platform"] and market.get("stat") == ref["stat"]
            and market.get("period") == period and market.get("line_type") == "standard"
            and record["event"].get("start_utc") == ref["start_utc"]
            and offer.get("offer_id") == ref["row_id"] and offer.get("line") == ref["line"]
            and offer.get("revision") == ref["revision"] and record["event"].get("id") == ref["offer_event"]
            and record["player"].get("id") == ref["offer_player"])


def ids(ref):
    if ref["sport"] == "lol":
        return ref["event"], ref["player"]
    return ref["event"].split(":", 2)[2], ref["player"].split(":", 2)[2]
