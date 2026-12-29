"""Display-only headshots from provider and official roster reads already made by the workers.

Store each writer's images separately. Never add image fields to offers, identity
proofs, roster facts, or forecast inputs. The board returns only on-slate IDs.
"""
import json
import os
import re
import threading
from collections import Counter, defaultdict
from pathlib import Path
from unicodedata import normalize
from urllib.parse import urlsplit

from offer_contracts import research_portraits

from ..expansion_images import PLACEHOLDER_MARKS
from ..pp_portraits import filename_letters
from .offers import PP_LEAGUES
from .period_portraits import FILE as PERIOD_FILE, owner_path, period_photos

SOURCES = {"cbb": "espn", "cfb": "espn", "wnba": "espn", "nhl": "nhl",
           "mlb": "mlb", "valorant": "vlr", "cod": "breakingpoint"}
ESPN = {"cbb": "mens-college-basketball", "cfb": "college-football", "wnba": "wnba"}
FILES = ("roster", "prizepicks", "underdog")
KEEP = 8000
MAX_FILE = 2 * 1024 * 1024
MAX_RESPONSE = 512 * 1024


def _id(value):
    return isinstance(value, (str, int)) and not isinstance(value, bool) and re.fullmatch(
        r"[A-Za-z0-9_-]{1,96}", str(value)) is not None


def _nhl_named(url):
    return not url.isascii() or "/images/players/NHL/" in url and ("'" in url or "%" in url)


def _nhl_label(url):
    """The two provider filename forms outside the ordinary ASCII path grammar."""
    if url.isascii():
        match = re.fullmatch(r"https://static\.prizepicks\.com/images/players/NHL/"
                             r"([A-Za-z]+(?:_[A-Za-z]+)*(?:'|%27)[A-Za-z]+(?:_[A-Za-z]+)*)_"
                             r"(NHL_player_[A-Za-z0-9]{1,100})\.webp", url)
        if match and "_" in match[1]:
            return match[1].replace("%27", "'"), match[2]
    else:
        # Compare canonical spelling only. Keep the original path for the actual request and period digest.
        match = re.fullmatch(r"https://static\.prizepicks\.com/images/manual/"
                             r"([A-Za-zÀ-ÖØ-öø-ÿ]+(?:[_-][A-Za-zÀ-ÖØ-öø-ÿ]+)+)\.png", normalize("NFC", url))
        if match and "_" in match[1] and not match[1].isascii():
            return match[1], None


def _valid(sport, source, pid, url):
    if not _id(pid) or not isinstance(url, str) or len(url) > 500:
        return False
    if (not url.startswith("https://") or any(ord(c) < 32 or ord(c) == 127 for c in url)
            or any(mark in url.lower() for mark in (*PLACEHOLDER_MARKS, "placeholder", "default", "logo", "fallback"))):
        return False
    if sport == "nhl" and source == "prizepicks" and _nhl_named(url):
        return bool(re.fullmatch(r"[1-9][0-9]{0,11}", str(pid)) and _nhl_label(url))
    if not url.isascii():
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    path = parts.path
    if source == "prizepicks" and path.startswith("/images/manual/"):
        return (parts.netloc == "static.prizepicks.com" and not parts.query and not parts.fragment
                and ".." not in path and re.fullmatch(r"/images/manual/[A-Za-z0-9_ .'-]+\.(?:png|webp|jpg|jpeg)",
                                                      path, re.I) is not None)
    if (parts.query or parts.fragment or ".." in path
            or not re.fullmatch(r"/[A-Za-z0-9_./-]+\.(?:png|webp|jpg|jpeg)", path, re.I)):
        return False
    if source == "prizepicks":
        return parts.netloc == "static.prizepicks.com" and path.startswith(("/images/players/", "/images/manual/"))
    if source == "underdog":
        # Generic esport badges (e.g. esports/Valorant.png) are never players.
        league = {"cod": "esports", "valorant": "val"}.get(sport, sport)
        return (parts.netloc == "assets.underdogfantasy.com" and path.startswith(f"/player-images/{league}/")
                and re.search(r"[a-f0-9]{8}-[a-f0-9-]{27}\.", path, re.I) is not None)
    if source == "roster" and sport in ESPN:
        return (parts.netloc == "a.espncdn.com"
                and path == f"/i/headshots/{ESPN[sport]}/players/full/{pid}.png")
    if source == "roster" and sport == "nhl":
        return (parts.netloc == "assets.nhle.com"
                and re.fullmatch(r"/mugs/nhl/[0-9]{8}/[A-Z]{2,3}/" + re.escape(str(pid)) + r"\.png", path) is not None)
    return False


def _pairs(body, sport, source, owners):
    if source == "prizepicks":
        pending, seen = [], Counter()
        for row in body.get("included", ()):
            if not isinstance(row, dict) or row.get("type") != "new_player":
                continue
            a = row.get("attributes")
            if not isinstance(a, dict) or str(a.get("league_id")) != str(PP_LEAGUES[sport]):
                continue
            url = a.get("image_url")
            if sport == "nhl":
                pid, ext = str(row.get("id")), a.get("ppid")
                seen["id", pid] += 1
                if isinstance(ext, str):
                    seen["ppid", ext] += 1
                if isinstance(url, str) and len(url) <= 500 and ("%" in url or _nhl_named(url)):
                    # Even a rejected row can prove another owner under an escaped spelling.
                    path = owner_path(url)
                    seen["path", path] += 1
                    label = _nhl_label(url)
                    name = a.get("name")
                    if (label and a.get("league") == "NHL" and a.get("combo") is False
                            and isinstance(name, str) and name == a.get("display_name")
                            and normalize("NFC", name.replace(" ", "_")) == label[0]
                            and isinstance(ext, str) and re.fullmatch("NHL_player_[A-Za-z0-9]{1,100}", ext)
                            and label[1] in (None, ext)):
                        pending.append((pid, ext, path, url))
                    continue
            if a.get("combo"):
                continue
            if isinstance(url, str) and "/images/manual/" in url:
                if len(url) <= 500:
                    owners[url].add(str(row.get("id")))  # even a mismatched filename can prove shared artwork
                # Manual esports artwork often identifies a team even when only one line is listed.
                stem = re.sub("[^a-z0-9]", "", Path(url).stem.lower())
                if not stem or stem != filename_letters(a.get("name") or ""):
                    continue
            yield row.get("id"), url
        for pid, ext, path, url in pending:
            if seen["id", pid] == seen["ppid", ext] == seen["path", path] == 1:
                yield pid, url
    elif source == "underdog":
        from .underdog import SPORT_IDS
        for row in body.get("players", ()):
            if (isinstance(row, dict) and row.get("sport_id") == SPORT_IDS.get(sport) and sport in SPORT_IDS
                    and (sport != "cod" or row.get("first_name") == "CoD:")):
                yield row.get("id"), row.get("image_url")
    elif sport == "nhl":
        for group in ("forwards", "defensemen", "goalies"):
            for player in body.get(group, ()):
                yield player.get("id"), player.get("headshot")
    elif sport in ESPN:
        for group in body.get("athletes", ()):
            for player in group.get("items", [group]):
                yield player.get("id"), (player.get("headshot") or {}).get("href")


def _path(directory, source):
    return Path(directory) / f"images-{source}.json"


def _read(path):
    try:
        with path.open("rb") as f:
            raw = f.read(MAX_FILE + 1)
        doc = json.loads(raw) if len(raw) <= MAX_FILE else None
        return doc if isinstance(doc, dict) and len(doc) <= KEEP else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _store(path, fresh, old):
    if fresh == old:
        return
    raw = json.dumps(dict(list(fresh.items())[-KEEP:]), separators=(",", ":")).encode()
    if len(raw) > MAX_FILE:
        return
    temp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    temp.write_bytes(raw)
    temp.replace(path)


def remember(directory, sport, source, body, *, period=None):
    """Keep only unique, player-specific images. Corrupt or absent art must never interrupt collection."""
    try:
        if sport not in SOURCES or source not in FILES:
            return
        path = _path(directory, source)
        by_id, by_url = defaultdict(set), defaultdict(set)
        for pid, url in _pairs(body, sport, source, by_url):
            if _valid(sport, source, pid, url):
                by_id[str(pid)].add(url)
                by_url[url].add(str(pid))
        fresh = {pid: url for pid, urls in by_id.items() if len(urls) == 1 for url in urls if len(by_url[url]) == 1}
        old = _read(path)
        # Rosters arrive one team at a time. Provider responses are complete league snapshots.
        if source == "roster":
            fresh = {**{k: v for k, v in old.items() if k not in by_id}, **fresh}
        _store(path, fresh, old)
        if source == "prizepicks" and sport in ("nhl", "cfb"):
            path = _path(directory, PERIOD_FILE)
            _store(path, dict(period or ()), _read(path))
    except Exception:
        return


def stamp(directory):
    result = []
    for source in (*FILES, PERIOD_FILE):
        try:
            st = _path(directory, source).stat()
            result.append((st.st_ino, st.st_mtime_ns, st.st_size))
        except OSError:
            result.append(None)
    return tuple(result)


def price_photos_on(env):
    return (env.get("SPORTS_PRICE_PORTRAITS_1228", "1") == "1"
            and os.environ.get("SPORTS_PRICE_PORTRAITS_1228", "1") == "1")


def _price_photos(sport, board, at, available, aliases, out, size, rows, proofs, refs):
    """The web tier unpacks standalone prices after the main roster was built.

    Supply only the exact app player's own headshot. No lookup, name match,
    alias promotion, or displacement of a regular row's art. The web reader
    still has to validate that same offer before it can show anything.
    """
    from offer_contracts import new_sports_prices as wire
    try:
        block = (board.get("research_prices") or {}).get(wire.PP) or {}
        feed = (board.get("feeds") or {}).get(wire.PP) or {}
        if (not wire.enabled(wire.PP) or not price_photos_on(os.environ)
                or sport not in wire.SPORTS or board.get("sport") != sport
                or block.get("sport") != sport or block.get("platform") != wire.PP
                or feed.get("state") != "ok" or not isinstance(block.get("other"), list)
                or wire.ts(block["seen"]) != wire.ts(feed["at"])
                or not 0 <= at - wire.ts(block["seen"]) < wire.LIFE):
            return
        # Do not let a large ladder enlarge the optional part by more than 128 KiB.
        limit = min(MAX_RESPONSE, size + 128 * 1024)
        by_pid, blocked = {}, set()
        # An absent full-game fixture, a cropped price or a sidecar from a
        # different observation must never supply a period photo.
        full, periods = {}, {}

        def fixture(o):
            return tuple(o.get(k) for k in ("start", "player", "team", "opponent", "role"))

        if proofs:
            for row in rows:
                o = row.get("offer") or {}
                if (o.get("platform") == wire.PP and o.get("sport") == sport and o.get("scope") == "full_game"
                        and o.get("observed_at") == block["seen"] and o.get("player_id") in out):
                    full[o["player_id"], o.get("event_id")] = fixture(o)
        for item in wire.groups(sport, block["other"]):
            try:
                # Ignore the common case of already-listed players before decoding.
                compact = item[0]
                if not isinstance(compact, list) or len(compact) != len(wire.OFFER) + 1:
                    continue
                pid = compact[wire.OFFER.index("player_id")]
                partial = compact[wire.OFFER.index("scope")] == wire.PERIOD_SCOPE.get(sport)
                if (not isinstance(pid, str) or (partial and (not proofs or pid in available or pid in aliases))
                        or (not partial and pid not in available)
                        or not re.fullmatch(rf"{sport}:prizepicks:[1-9][0-9]{{0,11}}", pid)):
                    continue
                if pid in aliases and (not proofs or (pid, compact[wire.OFFER.index("event_id")]) in full):
                    continue
                if partial and item[1][0] not in proofs:
                    blocked.add(pid)
                    continue
                decoded = wire.extra(sport, block["seen"], item, at)
                if not decoded:
                    continue
                row, _ = decoded
                o = row["offer"]
                if o["player_id"] != pid or "+" in o["player"] or o["stat"] == "combo_kills":
                    blocked.add(pid)
                    continue
                if partial:
                    stamp = item[1][0]
                    parent, digest = proofs.get(stamp, (None, None))
                    if (not isinstance(parent, str) or parent not in available
                            or digest != wire.digest([stamp, parent, available[parent]])):
                        blocked.add(pid)
                        continue
                    source, games = periods.setdefault(pid, (parent, set()))
                    if parent != source:
                        blocked.add(pid)
                    games.add((o["event_id"], fixture(o)))
                    continue
                if proofs and o["scope"] == "full_game":
                    full[pid, o["event_id"]] = fixture(o)
                if pid in aliases or pid in out:
                    continue
                # A player can play again tomorrow. Never conflate two
                # different athletes published under one app key.
                who = o["player"], o["team"]
                if by_pid.setdefault(pid, who) != who:
                    blocked.add(pid)
            except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
                continue
        for pid in by_pid:
            if pid in blocked:
                continue
            url = available[pid]
            size += len(pid) + len(url) + 6
            if size > limit:
                break
            out[pid] = url
        for pid, (source, games) in periods.items():
            if (pid in blocked or source in blocked or not games
                    or any(full.get((source, eid)) != fields for eid, fields in games)
                    or out.get(source) != available[source]):
                continue
            size += len(pid) + len(source) + 6
            if size + 32 > limit:
                break
            refs[pid] = source
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
        return


def for_board(directory, sport, rows, *, board=None, at=None, period_refs=None):
    """Resolve existing links only. A provider key that maps to two different people is withheld."""
    try:
        available, aliases = {}, defaultdict(set)
        for source in FILES:
            prefix = SOURCES[sport] if source == "roster" else source
            for pid, url in _read(_path(directory, source)).items():
                if _valid(sport, source, pid, url):
                    available[f"{sport}:{prefix}:{pid}"] = url
        if not available:
            return {}
        roster = set()
        for row in rows:
            offer = row.get("offer") or {}
            platform, pid = offer.get("platform"), offer.get("player_id")
            if (offer.get("sport") != sport or platform not in ("prizepicks", "underdog")
                    or not isinstance(pid, str) or not pid.startswith(f"{sport}:{platform}:")
                    or not _id(pid.split(":", 2)[-1]) or offer.get("stat") == "combo_kills"):
                continue
            ids = aliases[pid]
            resolved = (row.get("identity") or row.get("link") or {}).get("player_id")
            if (isinstance(resolved, str) and resolved.startswith(f"{sport}:{SOURCES[sport]}:")
                    and _id(resolved.split(":", 2)[-1])):
                ids.add(resolved)
            elif row.get("research_log"):
                official = research_portraits.roster_id(sport, row)
                if official in available and pid not in available:
                    roster.add(official)
        groups = defaultdict(list)
        for pid, ids in aliases.items():
            if len(ids) <= 1:
                groups[next(iter(ids), pid)].append(pid)
        out, size = {}, 0
        for canonical, providers in groups.items():
            url = available.get(canonical) or next((available[p] for p in sorted(providers) if p in available), None)
            if url:
                for key in dict.fromkeys([canonical, *providers]):
                    # Give each exact app its own fallback when the official roster
                    # URL is unavailable. Canonical-only data still covers siblings.
                    own = available.get(key, url)
                    size += len(key) + len(own) + 6
                    if size > MAX_RESPONSE:
                        return out
                    out[key] = own
        # Keep provider identities unchanged. Only send the existing roster
        # URL under its own official key, after all ordinary photos fit.
        for key in sorted(roster - out.keys()):
            size += len(key) + len(available[key]) + 6
            if size > MAX_RESPONSE:
                break
            out[key] = available[key]
        if board and at is not None:
            proofs = (_read(_path(directory, PERIOD_FILE)) if period_refs is not None and sport in ("nhl", "cfb")
                      else {})
            _price_photos(sport, board, at, available, aliases, out, size, rows, proofs, period_refs)
        return out
    except Exception:
        return {}
