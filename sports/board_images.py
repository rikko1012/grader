"""NBA/NFL board headshots from the two pick'em reads already made by ingest.

The adapter's exact offer ID bridges provider player IDs to the resolved ESPN ID.
No name matching or extra network reads. Image URLs do not enter the offer store.
"""
import re
from collections import defaultdict

from . import cache, config


PROVIDERS = ("underdog", "prizepicks")
MAX_PLAYERS = 1500
MAX_AGE_S = 24 * 3600
MAX_BYTES = 512 * 1024
_ASSET = r"[A-Za-z0-9_.-]+\.(?:webp|png|jpeg|jpg)"
_PP = re.compile(r"https://static\.prizepicks\.com/images/(?:manual/|players/(?:[A-Za-z0-9_-]+/)?)" + _ASSET)


def _safe(league, platform, url):
    if (not isinstance(url, str) or len(url) > 500 or ".." in url
            or any(mark in url.lower() for mark in ("placeholder", "jersey", "logo", "avatar", "fallback",
                                                     "default", "silhouette", "cmbo_group", "team_art"))):
        return False
    if platform == "prizepicks":
        if not _PP.fullmatch(url):
            return False
        folder = url.rsplit("/", 2)[-2].lower()
        return folder in ("manual", "players") or bool(re.fullmatch(league + r"(?:[12]h|[1-4]q)?", folder))
    return (platform == "underdog" and bool(re.fullmatch(
        r"https://assets\.underdogfantasy\.com/player-images/" + league +
        r"/[a-zA-Z0-9_-]*[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}\.(?:webp|png|jpeg|jpg)", url)))


def _unique(rows):
    """Keep only unambiguous provider identifiers, including before filtering player artwork."""
    indexed = {}
    for row in rows:
        key = row.get("id")
        if key:
            indexed[key] = None if key in indexed else row
    return {k: row for k, row in indexed.items() if row is not None}


def _portrait(league, platform, player):
    url = player.get("image_url")
    if player.get("combo") or not _safe(league, platform, url):
        return None
    if "/images/manual/" in url:
        # Manual photos sometimes repeat the last letter or end in a number.
        # The filename can veto team art, never establish an identity.
        name = re.sub("[^a-z0-9]", "", str(player.get("name") or player.get("display_name") or "").lower())
        stem = re.sub("[^a-z0-9]", "", url.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower())
        if not name or not re.fullmatch(name + name[-1] + r"?\d*", stem):
            return None
    return url


def _pair(player):
    """Only the exact two-player PP composite. Never attach a teammate or a team badge."""
    key = player.get("ppid")
    name = player.get("display_name") or player.get("name")
    url = player.get("image_url")
    if (player.get("combo") is True and isinstance(key, str) and re.fullmatch(r"CMBO_group_[A-Za-z0-9_-]{12,80}", key)
            and isinstance(name, str) and re.fullmatch(r"[^+]{1,80} \+ [^+]{1,80}", name)
            and url == f"https://static.prizepicks.com/images/players/{key}.webp"):
        return url


class Inventory:
    """Collect the separate, unresolved provider IDs directly from the validated multi-league stream."""

    def __init__(self, platform):
        self.platform = platform
        self.photos = {}
        self.owner = {}
        self.failed = False

    def accept(self, row):
        if self.failed:
            return
        try:
            if self.platform == "prizepicks":
                player = row["attributes"]
                code = re.fullmatch(r"(NBA|NFL)(?:[12]H|[1-4]Q)?", player.get("league") or "")
                if not code:
                    return
                league = code[1].lower()
            else:
                player = row
                league = row["sport_id"].lower()
            pid = str(row["id"])
            if league not in ("nba", "nfl") or not re.fullmatch(r"[A-Za-z0-9_-]{1,90}", pid):
                return
            if len(self.photos) >= 4 * MAX_PLAYERS:
                self.failed = True
                return
            key = league, pid
            url = _portrait(league, self.platform, player)
            if self.platform == "prizepicks" and player.get("combo"):
                url = _pair(player)
            if url:
                if self.owner.setdefault(url, key) != key:
                    self.owner[url] = None
            self.photos[key] = None if key in self.photos else url
        except Exception:
            return

    def images(self, league, rows):
        if self.failed:
            return {}
        result, used = {}, 0
        for row in rows:
            pid = row[3]
            url = self.photos.get((league, pid))
            key = f"{league}:{self.platform}:{pid}"
            if (url and bool(row[14]) == ("/CMBO_group_" in url) and key not in result
                    and self.owner.get(url) == (league, pid)):
                used += len(url) + len(key) + 10
                if used > MAX_BYTES:
                    break
                result[key] = [url]
        return result


def _provider(body, league, platform):
    """Map provider offer ID to player ID and player ID to photo URL, independently of offer eligibility."""
    lg = config.league(league)
    links, urls = {}, {}
    owners = defaultdict(set)
    if platform == "prizepicks":
        players = [item for item in body["included"] if item.get("type") == "new_player"]
        for item in players:
            image = (item.get("attributes") or {}).get("image_url")
            if isinstance(image, str):
                owners[image].add(item.get("id"))
        for pid, player in _unique(players).items():
            a = player["attributes"]
            url = _portrait(league, platform, a)
            if url and str(a.get("league_id")) == str(lg["pp"]) and len(owners[url]) == 1:
                urls[pid] = url
        for oid, offer in _unique(body["data"]).items():
            rel = offer.get("relationships") or {}
            player = (rel.get("new_player") or {}).get("data") or {}
            board = (rel.get("league") or {}).get("data") or {}
            if player.get("type") == "new_player" and str(board.get("id")) == str(lg["pp"]):
                links[f"pp:{oid}"] = player.get("id")
    else:
        for player in body["players"]:
            image = player.get("image_url")
            if isinstance(image, str):
                owners[image].add(player.get("id"))
        for pid, player in _unique(body["players"]).items():
            url = _portrait(league, platform, player)
            if url and player.get("sport_id") == lg["ud"] and len(owners[url]) == 1:
                urls[pid] = url
        apps = _unique(body["appearances"])
        for oid, offer in _unique(body["over_under_lines"]).items():
            stat = (offer.get("over_under") or {}).get("appearance_stat") or {}
            app = apps.get(stat.get("appearance_id")) or {}
            if app.get("match_type") == "Game" and stat.get("match_id", app.get("match_id")) == app.get("match_id"):
                links[f"ud:{oid}"] = app.get("player_id")
    return links, urls


def remember(league, platform, body, batch):
    """A failed or malformed image feed cannot suppress a quote, reprice it, or change its identity."""
    if league not in ("nba", "nfl") or platform not in PROVIDERS:
        return
    try:
        links, urls = _provider(body, league, platform)
        sources, canonical = defaultdict(set), defaultdict(set)
        for offer in batch.records:
            if (offer.platform != platform or offer.league != league or not offer.event_id
                    or not re.fullmatch(league + r":player:espn:\d+", offer.player_id or "")):
                continue
            provider_id = links.get(offer.offer_id)
            if provider_id:
                sources[offer.player_id].add(provider_id)
                canonical[provider_id].add(offer.player_id)
        images = {}
        for pid, ids in sources.items():
            if len(ids) == 1:
                provider_id, = ids
                if provider_id in urls and len(canonical[provider_id]) == 1:
                    images[pid] = urls[provider_id]
        if len(images) <= MAX_PLAYERS:
            cache.put("board-images:" + platform, league, images)
    except Exception:
        pass  # Optional display data only.


def for_board(league, rows):
    """At build time, return an ordered list per on-board player, with at most one URL per app."""
    if league not in ("nba", "nfl"):
        return {}
    out, used = {}, 0
    wanted = {r.get("player_id") for r in rows}
    for platform in PROVIDERS:
        try:
            images = cache.get("board-images:" + platform, league, max_age_s=MAX_AGE_S)
            if not isinstance(images, dict) or len(images) > MAX_PLAYERS:
                continue
            for pid, url in images.items():
                if (pid in wanted and re.fullmatch(league + r":player:espn:\d+", pid)
                        and _safe(league, platform, url)):
                    used += len(pid) + len(url) + 10
                    if used > MAX_BYTES:
                        return out
                    out.setdefault(pid, []).append(url)
        except Exception:
            continue
    return out
