"""Private artwork references between two tabs of the same PrizePicks receipt."""
import re
from collections import defaultdict
from unicodedata import normalize
from urllib.parse import unquote

from offer_contracts import new_sports_prices as wire
from .offers import PP_LEAGUES
from .pp_period_prices import TABS, BAD

FILE = "prizepicks-period"
NUMBER = re.compile("[1-9][0-9]{0,11}")


def owner_path(url):
    """Only for rejecting shared artwork. Never change a fetched URL or its receipt."""
    return normalize("NFC", unquote(url.partition("?")[0].partition("#")[0]))


def _edge(row, field, kind):
    ref = row["relationships"][field]["data"]
    key = str(ref["id"])
    if ref["type"] != kind or not NUMBER.fullmatch(key):
        raise ValueError
    return key


def _index(body, owners):
    records, players = {}, {}
    for row in body["included"]:
        key = row["type"], str(row["id"])
        if key in records:
            raise ValueError
        records[key] = row
        if key[0] == "new_player":
            p = row["attributes"]
            ext, url = p.get("ppid"), p.get("image_url")
            if isinstance(ext, str):
                players[ext] = key[1] if ext not in players else None
            if isinstance(url, str) and len(url) <= 600:
                # Even rejected offers and an alternate spelling can prove sharing.
                owners[owner_path(url)].add(key[1])
    return records, players


def period_photos(sport, standard, period, teams, tail, seen):
    """Bind the retained period quote seal to one full-game player and URL.

    The two tabs assign different player *and team* IDs. An exact external
    player ID is essential. Names, roster labels and the image can only veto.
    The member must still retain both quotes and approve the original URL.
    """
    lid, tab, provider, _, scope = TABS[sport]
    primary = str(PP_LEAGUES[sport])
    owners = defaultdict(set)
    full, left = _index(standard, owners)
    part, right = _index(period, owners)
    proofs = {}
    for compact, prices, _ in tail:
        try:
            o = wire.unpack(sport, seen, compact)
            if not o or o["scope"] != scope or "+" in o["player"]:
                continue
            pid, gid = (o[k].split(":")[-1] for k in ("player_id", "event_id"))
            player = part["new_player", pid]
            a = player["attributes"]
            ext = a["ppid"]
            src = left.get(ext)
            if (not src or not NUMBER.fullmatch(src) or not NUMBER.fullmatch(pid)
                    or not NUMBER.fullmatch(gid) or right.get(ext) != pid
                    or ("new_player", pid) in full or ("new_player", src) in part
                    or not re.fullmatch(provider + "_player_[A-Za-z0-9_-]{1,100}", ext)):
                continue
            first = full["new_player", src]
            b = first["attributes"]
            url = b.get("image_url")
            if (not isinstance(url, str) or not 0 < len(url) <= 600 or a.get("image_url") not in (None, "", url)
                    or owners[owner_path(url)] - {src, pid}
                    or b["combo"] is not False or a["combo"] is not False
                    or a["league"] != tab or b["league"] != sport.upper()
                    or str(a["league_id"]) != lid or str(b["league_id"]) != primary
                    or _edge(first, "league", "league") != primary or _edge(player, "league", "league") != lid
                    or a.get("jersey_number") != b.get("jersey_number")
                    or any(not isinstance(a[k], str) or not a[k].strip() or a[k] != b[k]
                           for k in ("team", "market", "team_name", "name", "display_name", "position"))):
                continue
            game = full["game", gid]
            if game != part["game", gid]:
                continue
            own = _edge(first, "team_data", "team")
            home, away = (_edge(game, side + "_team_data", "team") for side in ("home", "away"))
            club = [a["team"], a["market"], a["team_name"]]
            if (home == away or own != (home if o["teams"][1] == a["team"] else away)
                    or teams[_edge(player, "team_data", "team")] != club
                    or [full["team", own]["attributes"][k] for k in ("abbreviation", "market", "name")] != club):
                continue
            parent = f"{sport}:prizepicks:{src}"
            proofs[prices[0]] = [parent, wire.digest([prices[0], parent, url])]
        except BAD:
            continue
    return proofs
