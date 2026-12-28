"""Use a missing college opponent label only when the game's own team links prove it."""

from __future__ import annotations

import os
import re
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


def cfb_half_labels(offers, standard, half, observed):
    """Supply only a missing rival label on one combined CFB/CFB1H receipt.

    The two tabs have different player IDs and the half tab can have no
    opponents listed. A unique external athlete ID must bind the same player
    to an identical game resource. Only the full tab's typed game/team links
    can supply the label. The half still needs its own ESPN and split proof.
    """
    from .offers import utc

    def resources(slate):
        records = slate["included"]
        unique = unique_resources("cfb", records)
        if not unique or len(unique) != len(records):
            return {}, {}
        index = {(r["type"], str(r["id"])): r for r in records}
        people = {}
        for key, item in index.items():
            if key[0] == "new_player":
                pid = item["attributes"].get("ppid")
                if isinstance(pid, str) and re.fullmatch(r"NCAAFB_player_[A-Za-z0-9_-]{1,100}", pid):
                    people[pid] = key if pid not in people else None
        return index, people

    full, main_players = resources(standard)
    partial, half_players = resources(half)
    if not main_players or not half_players:
        return {}
    fields = ("team", "team_name", "market", "position", "name", "display_name")
    labels = {}
    for o in offers:
        if (o["sport"] != "cfb" or o["platform"] != "prizepicks" or o["scope"] != "full_game"
                or o["variant"] != "standard" or o["observed_at"] != observed or not o.get("opponent_name")):
            continue
        game = "game", o["event_id"].removeprefix("cfb:prizepicks:")
        person = "new_player", o["player_id"].removeprefix("cfb:prizepicks:")
        if game not in full or person not in full or full[game] != partial.get(game):
            continue
        athlete = full[person]["attributes"]
        pid = athlete.get("ppid")
        second = half_players.get(pid)
        if not second or second == person or main_players.get(pid) != person:
            continue
        linked = partial[second]["attributes"]
        if (athlete.get("combo") is not False or linked.get("combo") is not False
                or athlete.get("league") != "CFB" or linked.get("league") != "CFB1H"
                or any(not _valid(athlete.get(k)) or athlete[k] != linked.get(k) for k in fields)):
            continue
        label = opponent_label(o, {"type": "game", "id": game[1]}, {"type": "new_player", "id": person[1]},
                               full, full, utc)
        if label and label == o["opponent_name"]:
            key = o["event_id"], "cfb:prizepicks:" + second[1], o["stat"], o["start"], o["team"], o["opponent"]
            labels[key] = label if labels.get(key, label) == label else None
    return labels
