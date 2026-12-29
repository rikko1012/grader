"""NBA/NFL board headshots from the two pick'em reads already made by ingest.

The adapter's exact offer ID bridges provider player IDs to the resolved ESPN ID.
No name matching or extra network reads. Image URLs do not enter the offer store.
"""
import re
from collections import defaultdict

from . import cache, config
from .pp_portraits import filename_letters, pair as _pair


PROVIDERS = ("underdog", "prizepicks")
MAX_PLAYERS = 1500
MAX_AGE_S = 24 * 3600
MAX_BYTES = 512 * 1024
_ASSET = r"[A-Za-z0-9_ .'-]+\.(?:webp|png|jpeg|jpg)"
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
        name = filename_letters(player.get("name") or player.get("display_name") or "")
        stem = re.sub("[^a-z0-9]", "", url.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower())
        if not name or not re.fullmatch(name + name[-1] + r"?\d*", stem):
            return None
    return url


class Inventory:
    """Collect the separate, unresolved provider IDs directly from the validated multi-league stream."""

    def __init__(self, platform):
        self.platform = platform
        self.photos = {}
        self.ambiguous = set()
        self.owner = {}
        self.native = {}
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
            if self.platform == "prizepicks":
                native = player.get("ppid")
                name = player.get("name")
                if (isinstance(native, str) and re.fullmatch(code[1] + r"_player_[A-Za-z0-9]{22,24}", native)
                        and pid.isascii() and pid.isdigit() and len(pid) <= 12 and player.get("combo") is False
                        and (player.get("display_name") or name) == name
                        and all(isinstance(v, str) and 0 < len(v) <= 100 for v in
                                (name, player.get("team"), player.get("position")))):
                    self.native[key] = (native, player["league"][3:], name, player["team"], player["position"])
            url = _portrait(league, self.platform, player)
            if self.platform == "prizepicks" and player.get("combo"):
                url = _pair(player)
            # A second record can reveal shared art even if its filename
            # failed the name check and it could never itself be displayed.
            raw = player.get("image_url")
            if isinstance(raw, str) and 0 < len(raw) <= 500 and self.owner.setdefault(raw, key) != key:
                self.owner[raw] = None
            if key in self.photos:
                self.ambiguous.add(key)
            self.photos[key] = url
        except Exception:
            return

    def period_owners(self, league, rows):
        """Only current, unambiguous PP aliases. Never share provider artwork.

        The consumer still has to prove a live, exact full-game quote for
        this player, and can reuse only an already-ready official portrait.
        """
        if self.failed or self.platform != "prizepicks":
            return {}
        scopes = {"": "full_game", "1H": "first_half", "2H": "second_half", "1Q": "q1", "2Q": "q2",
                  "3Q": "q3", "4Q": "q4"}
        groups, labels, blocked = {}, {}, set()
        for r in rows:
            key = league, r[3]
            if key not in self.native:
                continue
            native, part, name, club, role = self.native[key]
            actors = groups.setdefault(native, {})
            label = r[1:3] + r[4:8]
            if (key in self.ambiguous or r[14] or not all(label) or r[5] == r[6] or r[10] != scopes.get(part)
                    or (r[4], r[5], r[7]) != (name, club, role) or labels.setdefault(native, label) != label
                    or actors.setdefault(part, r[3]) != r[3]):
                blocked.add(native)
        return {pid: actors[""] for native, actors in groups.items() if native not in blocked and "" in actors
                for part, pid in actors.items() if part and pid != actors[""]}

    def images(self, league, rows):
        if self.failed:
            return {}
        # Reuse an exact app player + fixture ID already linked by the league
        # ingest. No names, team shorthand or stat-title guesses. Background only.
        try:
            verified = cache.get("portrait-ids:" + self.platform, league, max_age_s=3600)
            if not isinstance(verified, dict) or len(verified) > MAX_PLAYERS:
                verified = {}
        except Exception:
            verified = {}
        result, used, seen, conflict = {}, 0, {}, set()
        for row in rows:
            pid = row[3]
            url = self.photos.get((league, pid))
            key = f"{league}:{self.platform}:{pid}"
            if (league, pid) not in self.photos or (league, pid) in self.ambiguous:
                continue
            if (url and bool(row[14]) == ("/CMBO_group_" in url)
                    and self.owner.get(url) == (league, pid)):
                result[key] = [url]
            athlete = verified.get(pid)
            if (not row[14] and isinstance(athlete, list) and len(athlete) == 2
                    and athlete[0] == row[2] and isinstance(athlete[1], str)
                    and re.fullmatch("[1-9][0-9]{0,11}", athlete[1])):
                seen[key] = athlete[1]
            else:
                conflict.add(key)
        for key, aid in seen.items():
            if key not in conflict:
                result.setdefault(key, []).append(f"https://a.espncdn.com/i/headshots/{league}/players/full/{aid}.png")
        bounded = {}
        for key, urls in result.items():
            used += sum(len(url) + 4 for url in urls) + len(key) + 8
            if used > MAX_BYTES:
                break
            bounded[key] = urls
        return bounded


def _provider(body, league, platform):
    """Map provider offer ID to player ID and player ID to photo URL, independently of offer eligibility."""
    lg = config.league(league)
    links, urls, games, eligible = {}, {}, {}, set()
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
            if not a.get("combo") and str(a.get("league_id")) == str(lg["pp"]):
                eligible.add(pid)
                if url and len(owners[url]) == 1:
                    urls[pid] = url
        for oid, offer in _unique(body["data"]).items():
            rel = offer.get("relationships") or {}
            player = (rel.get("new_player") or {}).get("data") or {}
            board = (rel.get("league") or {}).get("data") or {}
            if player.get("type") == "new_player" and str(board.get("id")) == str(lg["pp"]):
                if player.get("id") in eligible:
                    links[f"pp:{oid}"] = player["id"]
                    games[f"pp:{oid}"] = ((rel.get("game") or {}).get("data") or {}).get("id")
    else:
        for player in body["players"]:
            image = player.get("image_url")
            if isinstance(image, str):
                owners[image].add(player.get("id"))
        for pid, player in _unique(body["players"]).items():
            url = _portrait(league, platform, player)
            if player.get("sport_id") == lg["ud"]:
                eligible.add(pid)
                if url and len(owners[url]) == 1:
                    urls[pid] = url
        apps = _unique(body["appearances"])
        for oid, offer in _unique(body["over_under_lines"]).items():
            stat = (offer.get("over_under") or {}).get("appearance_stat") or {}
            app = apps.get(stat.get("appearance_id")) or {}
            if app.get("match_type") == "Game" and stat.get("match_id", app.get("match_id")) == app.get("match_id"):
                if app.get("player_id") in eligible:
                    links[f"ud:{oid}"] = app["player_id"]
                    games[f"ud:{oid}"] = app.get("match_id")
    return links, urls, games


def remember(league, platform, body, batch):
    """A failed or malformed image feed cannot suppress a quote, reprice it, or change its identity."""
    if league not in ("nba", "nfl") or platform not in PROVIDERS:
        return
    try:
        links, urls, games = _provider(body, league, platform)
        sources, canonical, events = defaultdict(set), defaultdict(set), defaultdict(set)
        for offer in batch.records:
            if (offer.platform != platform or offer.league != league or not offer.event_id
                    or not re.fullmatch(league + r":player:espn:\d+", offer.player_id or "")):
                continue
            provider_id = links.get(offer.offer_id)
            if provider_id:
                sources[offer.player_id].add(provider_id)
                canonical[provider_id].add(offer.player_id)
                events[provider_id].add((games[offer.offer_id], offer.event_id))
        images, verified = {}, {}
        for pid, ids in sources.items():
            if len(ids) == 1:
                provider_id, = ids
                if len(canonical[provider_id]) != 1:
                    continue
                if provider_id in urls:
                    images[pid] = urls[provider_id]
                if len(events[provider_id]) == 1:
                    game, _ = next(iter(events[provider_id]))
                    if game and len(str(game)) <= 90 and len(str(provider_id)) <= 90:
                        verified[str(provider_id)] = [str(game), pid.rsplit(":", 1)[1]]
        if len(images) <= MAX_PLAYERS:
            cache.put("board-images:" + platform, league, images)
        if len(verified) <= MAX_PLAYERS:
            cache.put("portrait-ids:" + platform, league, verified)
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
