"""Use a missing college opponent label only when the game's own team links prove it."""

from __future__ import annotations

import os
from collections import Counter

PREFIX = {"cbb": "NCAAMB_team_", "cfb": "NCAAFB_team_"}


def unique_resources(sport, included):
    if sport not in PREFIX or os.getenv("SPORTS_PP_COLLEGE_GAME_TEAMS", "1").strip().lower() in (
        "0",
        "false",
        "off",
        "no",
    ):
        return None
    counts = Counter((item.get("type"), str(item.get("id"))) for item in included)
    return {k for k, n in counts.items() if n == 1}


def _team_link(record, field):
    refs = record.get("relationships")
    ref = refs.get(field) if isinstance(refs, dict) else None
    data = ref.get("data") if isinstance(ref, dict) else None
    if isinstance(data, dict) and data.get("type") == "team" and data.get("id"):
        return ("team", str(data["id"]))
    return None


def _valid(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def opponent_label(offer, game_ref, player_ref, included, unique, utc):
    """No team abbreviation is learned globally. ESPN still has to prove the roster and fixture."""
    tags = offer["teams"]
    if unique is None or len(tags) != 2 or not all(map(_valid, tags)) or tags[0] == tags[1]:
        return None
    if offer["team"] not in tags:
        return None
    own = tags.index(offer["team"])
    if tags[1 - own] != offer["opponent"]:
        return None
    if game_ref.get("type") != "game" or player_ref.get("type") != "new_player":
        return None
    game_key, player_key = ("game", str(game_ref["id"])), ("new_player", str(player_ref["id"]))
    if game_key not in unique or player_key not in unique:
        return None
    game, player = included[game_key], included[player_key]
    if utc(game["attributes"].get("start_time")) != offer["start"]:
        return None
    links = [_team_link(game, field) for field in ("away_team_data", "home_team_data")]
    if (
        links[0] == links[1]
        or not all(link in unique for link in links)
        or _team_link(player, "team_data") != links[own]
    ):
        return None
    pair = [included[link].get("attributes") for link in links]
    prefix = PREFIX[offer["sport"]]
    for tag, team in zip(tags, pair, strict=True):
        if (
            not isinstance(team, dict)
            or team.get("abbreviation") != tag
            or not all(_valid(team.get(k)) for k in ("market", "name", "ppid"))
            or not team["ppid"].startswith(prefix)
            or team["ppid"] == prefix
        ):
            return None
    if (
        pair[0]["ppid"] == pair[1]["ppid"]
        or pair[own]["name"] != offer["team_name"]
        or pair[own]["market"] != player["attributes"].get("market")
    ):
        return None
    opponent = pair[1 - own]
    return f"{opponent['market']} {opponent['name']}"
