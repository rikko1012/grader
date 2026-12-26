"""Four verified provider identities for the ordinary FotMob final rotation.

Each ESPN roster and FotMob squad matched uniquely on club, birth date and shirt on
2026-12-26. The comments identify a confirmed ESPN / FotMob final for each player.
Names alone are insufficient. No new match is scheduled for these links.
"""
import re

from . import soccer_pass_recovery as proof

# source ID: competition, team ID, ESPN team ID, team name, shirt, source name, ESPN ID and name.
LINKS = {
    # 401879204 / 5795566
    "795179": ("eng.1", 9825, "359", "Arsenal", "6", "Gabriel", "236322", "Gabriel Magalhães"),
    # 401878738 / 5795574
    "1047676": ("eng.1", 9826, "384", "Crystal Palace", "10", "Yéremi Pino", "297370", "Yéremy Pino"),
    # 401878739 / 5795568
    "774448": ("eng.1", 10204, "331", "Brighton & Hove Albion", "24", "Ferdi Kadıoğlu", "238318", "Ferdi Kadioglu"),
    # 401880082 / 5837012
    "1573122": ("eng.2", 8602, "380", "Wolverhampton Wanderers", "28", "Fer López", "395625", "Fernando López"),
}
PLAYERS = frozenset("soccer:player:espn:" + v[6] for v in LINKS.values())


def identify(m, general, header, row_id, player, team, providers):
    """Called for an unmatched row after the ordinary final, two clubs and scores were checked."""
    from .expansion_history import normalized
    try:
        source = str(row_id)
        comp, club, team_id, club_name, shirt, name, espn, canonical = LINKS[source]
        pid = "soccer:player:espn:" + espn
        teams = header["teams"]
        if (source != str(player.get("id")) or player["name"] != name
                or player["teamId"] != club or str(player["shirtNumber"]) != shirt
                or team != "soccer:team:espn:" + team_id or m["competition"] != comp
                or not re.fullmatch("soccer:espn:" + re.escape(comp) + ":[0-9]+:[0-9]+", m["event_id"])
                or not proof.same_time(header["status"]["utcTime"], m["start"])
                or not proof.detail_matches(general, teams, m)
                or len({t["id"] for t in teams}) != 2 or len({t["id"] for t in m["participants"]}) != 2
                or not any(t["id"] == club and t["name"] == club_name for t in teams)
                or not any(t["id"] == team and t["name"] == club_name for t in m["participants"])):
            return []
        same = sum(str(p.get("id")) == source or (str(p.get("teamId")) == str(club) and
                   (str(p.get("shirtNumber")) == shirt or normalized(p.get("name")) in
                    (normalized(name), normalized(canonical)))) for p in providers.values())
        roster = [p for p in m["players"] if p["id"] == pid or (p["team_id"] == team
                  and normalized(p["name"]) in (normalized(name), normalized(canonical)))]
        if (same != 1 or len(roster) != 1 or roster[0]["id"] != pid or roster[0]["team_id"] != team
                or roster[0]["name"] != canonical):
            return []
        return roster
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
        return []


def verified_fields(player, fields):
    """Omitted fields stay missing. Reject duplicate, contradictory or non-count attempts."""
    from .expansion import _number
    result, seen = {}, set()
    for group in player.get("stats") or []:
        for row in (group.get("stats") or {}).values():
            key = row.get("key")
            if key not in fields:
                continue
            data = row.get("stat") or {}
            if key in seen:
                result.pop(key, None)
                continue
            seen.add(key)
            value = _number(data.get("value"))
            if value is None or value < 0 or type(data.get("value")) is bool:
                continue
            if fields[key][1] == "total":
                total = _number(data.get("total"))
                if (data.get("type") != "fractionWithPercentage" or type(data.get("total")) is bool
                        or not value.is_integer() or total is None or total < value or not total.is_integer()):
                    continue
            result[key] = data
    return result
