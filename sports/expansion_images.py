"""PrizePicks and Underdog player pictures for soccer / tennis cards (v3, owner 2026-11-20). Display only.

Use existing player records only. Exclude generic or shared artwork and check the sport-specific path for Underdog
and tennis headshot assets. Keys retain the sport, platform and exact provider ID. The map lives in images.json beside
board.json (never inside the offers: an offer's revision hash and the board size stay exactly as they were) and goes out with
the research=1 answer as "images", limited to the players on that board.
"""
import json
import os
import threading
import re
from pathlib import Path
from urllib.parse import urlsplit

FILE = "images.json"
HOST = "static.prizepicks.com"
PLACEHOLDER_MARKS = ("placeholder.png", "player_avatar.png", "default_headshot", "/images/teams/", "jersey")
KEEP = 8000
_LOCK = threading.Lock()


def _pairs(body, sport):
    if sport not in ("soccer", "tennis") or not isinstance(body, dict):
        return
    league = "FIFA" if sport == "soccer" else "TENNIS"
    for player in body.get("players") or ():
        if not isinstance(player, dict) or player.get("sport_id") != league:
            continue
        uid, url = str(player.get("id")), player.get("image_url")
        if not re.fullmatch(r"[0-9]{1,12}|[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", uid):
            continue
        key = f"{sport}:underdog:{uid}"
        # Reject generic balls, jerseys, flags and league logos even when listed for just one player.
        if (isinstance(url, str) and len(url) <= 500 and not player.get("combo")
                and not any(m in url.lower() for m in (*PLACEHOLDER_MARKS, "avatar", "logo", "default", "placeholder"))
                and re.fullmatch(r"https://assets\.underdogfantasy\.com/player-images/" + league.lower()
                                 + r"/[a-zA-Z0-9_-]*[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}\.(?:png|jpg|jpeg|webp)", url)):
            yield key, url
        else:
            yield key, None
    for x in body.get("included") or ():
        if not isinstance(x, dict) or x.get("type") != "new_player" or not re.fullmatch(r"[0-9]{1,12}", str(x.get("id"))):
            continue
        a = x.get("attributes") or {}
        if not isinstance(a, dict):
            continue
        key = f"{sport}:prizepicks:{x['id']}"
        url = a.get("image_url")
        if sport == "soccer" and a.get("combo") is True:
            # Only the provider's own two-player composite, with the exact
            # group asset ID. Never use a keeper's individual photo for both.
            from .pp_portraits import pair
            from .expansion_offers import PP_SOCCER_LEAGUES
            league = str(a.get("league_id") or "")
            yield key, pair(a) if league in map(str, PP_SOCCER_LEAGUES) else None
            continue
        if (a.get("combo") or not isinstance(url, str) or len(url) > 500
                or (sport == "tennis" and (str(a.get("league_id", 5)) != "5" or "/" in str(a.get("name"))))):
            yield key, None
            continue
        url = url.strip()
        try:
            s = urlsplit(url)
        except ValueError:
            yield key, None
            continue
        good = (s.scheme == "https" and s.netloc == HOST and s.path.startswith(("/images/players/", "/images/manual/"))
                and not any(m in url.lower() for m in (*PLACEHOLDER_MARKS, "placeholder", "cmbo_", "..", "silhouette")))
        if sport == "tennis" and re.fullmatch(
                r"https://(?:static\.flashscore\.com/res/image/data/[A-Za-z0-9]{8}-[A-Za-z0-9]{8}\.png"
                r"|www\.atptour\.com/-/media/alias/player-headshot/[A-Z0-9]{4})", url):
            good = True
        yield key, url if good else None


def _unique(pairs):
    owners, art = {}, {}
    for pid, url in pairs:
        if url:
            owners.setdefault(url.split("?")[0], set()).add(pid)
        art.setdefault(pid, set()).add(url)
    return {pid: url for pid, urls in art.items() if len(urls) == 1
            for url in urls if url and len(owners[url.split("?")[0]]) == 1}


def from_body(body, sport):
    """Private portraits by exact provider ID. Exclude shared and contradictory assets."""
    return _unique(_pairs(body, sport))


def remember(body, sport, directory):
    """Merge one answer's pictures into <directory>/images.json (atomic, bounded). Never raises: pictures are optional."""
    try:
        pairs = list(_pairs(body, sport))
        if not pairs:
            return 0
        found = _unique(pairs)
        path = Path(directory) / FILE
        with _LOCK:
            try:
                old = json.loads(path.read_text(encoding="utf-8"))
                old = old if isinstance(old, dict) else {}
            except (OSError, ValueError):
                old = {}
            seen = {k for k, _ in pairs}
            if all(old.get(k) == found.get(k) for k in seen):
                return 0                               # nothing new: the file (and the research body's cache key) stays
            for k in seen:
                old.pop(k, None)                       # newest last: the oldest entries are the ones dropped
            old.update(found)
            if len(old) > KEEP:
                old = dict(list(old.items())[-KEEP:])
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{FILE}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(old, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, path)
        return len(found)
    except Exception:                                  # noqa: BLE001
        return 0


def for_board(directory, offers):
    """The saved pictures of the players on this board only ({} when there is no file)."""
    try:
        saved = json.loads((Path(directory) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict):
        return {}
    ids = {o.get("player_id") for o in offers or [] if isinstance(o, dict)}
    # A second slate may reveal that what looked like a headshot was actually shared.
    unique = _unique((k, v) for k, v in saved.items() if isinstance(v, str))
    out, size = {}, 0
    for key, url in unique.items():
        if key in ids:
            size += len(json.dumps([key, url])) + 2
            if size > 512 * 1024:
                break
            out[key] = url
    return out
