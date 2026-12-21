"""Player portraits from the same identities used by workspace_newsports on the board and card.

No network reads here. League URLs need a canonical provider id. The optional sports image
map also supports provider-only lines and explicitly linked siblings on the same board.
"""
import re
from urllib.parse import urlsplit

import img_cache as ic
import img_profiles
from offer_contracts import research_portraits

ESPN = {"cbb": "mens-college-basketball", "cfb": "college-football", "wnba": "wnba"}
SPORTS = {**dict.fromkeys(ESPN, "espn"), "nhl": "nhl", "mlb": "mlb", "valorant": "vlr", "cod": "breakingpoint"}
_NUMBER = re.compile(r"[1-9][0-9]{0,11}")
_UD = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _identity(sport, pid):
    if isinstance(pid, str) and sport in SPORTS:
        league, source, ident = (pid.split(":", 2) + ["", ""])[:3]
        if league == sport:
            if source in (SPORTS[sport], "prizepicks") and _NUMBER.fullmatch(ident):
                return source, ident
            if source == "underdog" and (_UD.fullmatch(ident) or _NUMBER.fullmatch(ident)):
                return source, ident
    return None


def _league_url(sport, ident):
    if sport in ESPN:
        return ic.espn_headshot(ESPN[sport], ident)
    if sport == "nhl":
        return f"https://assets.nhle.com/mugs/nhl/latest/{ident}.png"
    if sport == "mlb":
        # No generic fallback transformation. A missing player must miss, not become a shared silhouette.
        return f"https://img.mlbstatic.com/mlb-photos/image/upload/w_426/v1/people/{ident}/headshot/67/current.png"
    return None


def _checked(sport, pid, url):
    """Only the expected player-photo sources, even if another sport allows a broader host."""
    try:
        url = ic.safe_url(url)
    except ValueError:
        return None
    if not url:
        return None
    s = urlsplit(url)
    if s.hostname == "static.prizepicks.com" and s.path.startswith(("/images/players/", "/images/manual/")):
        return url
    folder = {"cod": "esports", "valorant": "val"}.get(sport, sport)
    if s.hostname == "assets.underdogfantasy.com" and s.path.startswith(f"/player-images/{folder}/"):
        return url
    source, ident = _identity(sport, pid)
    if source == SPORTS[sport]:
        if sport == "nhl" and s.hostname == "assets.nhle.com" and re.fullmatch(
                rf"/mugs/nhl/[0-9]{{8}}/[A-Z]{{2,4}}/{ident}\.png", s.path):
            return url
        if url == _league_url(sport, ident):
            return url
    return None


def sources(sport, snap, *, ready_refs=None):
    """Map a provider photo to the exact visible player. Reject ambiguous links and URLs shared across players."""
    images = (snap or {}).get("images")
    if not isinstance(images, dict) or not images:
        return {}
    aliases, logs, events = {}, {}, {}
    for item in (snap.get("index") or {}).values():
        row = item.get("row") or {}
        offer = row.get("offer") or {}
        pid = ((item.get("rec") or {}).get("player") or {}).get("id")
        provider = offer.get("player_id")
        link = row.get("identity") or row.get("link") or {}
        linked = link.get("player_id")
        if offer.get("sport") != sport or not _identity(sport, pid) or pid != (linked or provider):
            continue
        aliases.setdefault(pid, set()).add(pid)
        source = _identity(sport, provider)
        if source and source[0] == offer.get("platform") and source[0] in ("prizepicks", "underdog"):
            aliases.setdefault(provider, set()).add(pid)
            if ready_refs is not None and sport in ("cbb", "cfb", "nhl") and linked and linked != provider:
                event = link.get("event_id")
                events.setdefault(provider, set()).add(event if isinstance(event, str) else None)
            if pid == provider and row.get("research_log"):
                official = research_portraits.roster_id(sport, row)
                # A positive tally on an unjoined record means the log passed
                # workspace_newsports._past_games, including the date checks.
                tally = ((item["rec"].get("history") or {}).get("l10") or {})
                if official and tally.get("n"):
                    logs.setdefault(pid, set()).add(official)
                    events.setdefault(pid, set()).add(row["research_log"]["event_id"])

    by_player, owners = {}, {}
    for alias, players in aliases.items():
        if len(players) != 1:
            continue
        pid = next(iter(players))
        url = _checked(sport, pid, images.get(alias))
        if url:
            owners.setdefault(url.split("?")[0], set()).add(pid)
            by_player.setdefault(pid, []).append((alias != pid, url))
    out = {pid: list(dict.fromkeys(url for _, url in sorted(urls) if len(owners[url.split("?")[0]]) == 1))
           for pid, urls in by_player.items()}
    for pid, official_ids in logs.items():
        if pid in out or len(official_ids) != 1:
            continue
        official = next(iter(official_ids))
        url = _checked(sport, official, images.get(official))
        # Never inherit another book's picture or synthesize a new URL here.
        if url and urlsplit(url).hostname in ("a.espncdn.com", "assets.nhle.com"):
            if aliases[pid] == {pid}:
                out[pid] = [url]
            elif (ready_refs is not None and aliases[pid] == {pid, official}
                  and len(events[pid]) == 1 and out.get(official) == [url]):
                # A linked line and its research-only sibling agree on
                # athlete and fixture. Reuse only an already-ready photo.
                ready_refs[pid] = official
    return out


def candidates(sport, pid, extra, name=None):
    identity = _identity(sport, pid)
    if not identity:
        return None, None
    source, ident = identity
    key = ("p", sport, source + ident)
    urls = list((extra or {}).get(pid, ()))
    if source == SPORTS[sport]:
        if sport in ("valorant", "cod"):
            profile = img_profiles.lookup(key, ident, name, urls)
            if profile:
                urls.append(profile)
            return key, urls  # after a restart a stored portrait may be ready before the next lookup
        league = _league_url(sport, ident)
        if league and league not in urls:
            urls.append(league)
    return (key, urls) if urls else (None, None)
