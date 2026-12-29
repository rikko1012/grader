"""A stable display slot is not proof that two prices belong to one sportsbook market."""
from __future__ import annotations


def _market_id(value):
    if type(value) is int:
        return value > 0
    return (isinstance(value, str) and value == value.strip()
            and value.lower() not in ("", "0", "none", "null", "undefined", "nan"))


def _same_player(a, b):
    return (a["league"] == b["league"] and a["provider_event_id"] == b["provider_event_id"]
            and a["player"] == b["player"] and a.get("provider_player_id") == b.get("provider_player_id")
            and a.get("start") == b.get("start"))


def _milestone(a, b):
    """FanDuel may repeat an Over in a separate X+ product. Keep that actual single
    listing intact. The live handoff independently checks every raw selection."""
    if (a["provider"] != "fanduel" or a["book"] != "fanduel" or a["side"] != "over"
            or a["market_type"] != "alternate" or a["status"] != "open" or b["status"] != "open"
            or a.get("provider_market_id") == b.get("provider_market_id")
            or not _market_id(a.get("provider_market_id")) or not _market_id(b.get("provider_market_id"))):
        return None
    from .fanduel import _THRESHOLD
    rung, alt = (a, b) if (b.get("stat_label") or "").startswith("Alt ") else (b, a)
    match = _THRESHOLD.fullmatch(rung.get("stat_label") or "")
    if (match and len(match["n"]) <= 6 and int(match["n"]) - 0.5 == a["line"]
            and alt.get("stat_label") == "Alt " + match["stat"]):
        return rung
    return None


def sides(rows):
    """One normalized book slot from one read. Empty means close an ambiguous slot.

    A genuine one-sided quote needs no join. A pair needs affirmative native
    market identity. Identical repeated rows are harmless, conflicting terms
    never win by list position, price, or a later per-selection timestamp.
    """
    result = {}
    for row in rows:
        which = row["side"]
        prev = result.get(which)
        if prev is not None:
            if not _same_player(prev, row):
                return {}
            if (prev.get("provider_market_id") != row.get("provider_market_id")
                    or prev.get("provider_selection_id") != row.get("provider_selection_id")
                    or prev["price_decimal"] != row["price_decimal"]
                    or prev.get("price_american") != row.get("price_american")
                    or prev["status"] != row["status"] or prev.get("stat_label") != row.get("stat_label")):
                if len(rows) != 2 or not (rung := _milestone(prev, row)):
                    return {}
                return {which: rung}
            if (prev.get("provider_updated_at") or "") >= (row.get("provider_updated_at") or ""):
                continue
        result[which] = row
    if len(result) == 2:
        over, under = result["over"], result["under"]
        mid = over.get("provider_market_id")
        if (not _market_id(mid) or not _market_id(under.get("provider_market_id"))
                or mid != under.get("provider_market_id") or not _same_player(over, under)):
            return {}
        # PointsBet can repeat its fixedMarketId as a fallback option id.
        sid = over.get("provider_selection_id")
        if over["provider"] != "pointsbet_au" and sid is not None and sid == under.get("provider_selection_id"):
            return {}
    return result
