"""Private, exact player identities for the LoL and Dota portrait warmer.

No I/O. Sources are attached to the same snapshot as the records. A missing
identity never falls back to a name, an opponent or a previous roster.
"""
from collections import defaultdict
import re
from urllib.parse import unquote, urlsplit

_ID = re.compile(r"[1-9][0-9]{0,23}")
_PROVIDERS = {"pp": ("static.prizepicks.com", ("/images/players/",)),
              "riot": ("static.lolesports.com", ("/players/",))}
_GENERIC = ("default", "placeholder", "avatar", "silhouette", "blankplayer", "jersey", "cmbo_", "/teams/", "noimage")


def dota_sources(body):
    """Keep the private player attributes only, including owners of shared artwork."""
    try:
        pairs = []
        for item in body.get("included") or ():
            if item.get("type") != "new_player":
                continue
            a = item.get("attributes") or {}
            pairs.append((str(item.get("id")), a.get("image_url"),
                          not a.get("combo") and str(a.get("league_id", 174)) == "174"))
        return {"pp": pairs}
    except (AttributeError, TypeError):
        return {}


def _image(provider, value):
    if not isinstance(value, str) or not value or len(value) > 500:
        return None
    host, roots = _PROVIDERS[provider]
    try:
        u = urlsplit(value)
    except ValueError:
        return None
    if u.netloc != host or u.scheme not in (("http", "https") if provider == "riot" else ("https",)):
        return None
    path = unquote(u.path)
    if (not path.startswith(roots) or not path.lower().endswith((".png", ".webp", ".jpg", ".jpeg"))
            or any(mark in path.lower() for mark in _GENERIC)
            or any(c in path for c in ("%", "?", "#", "\\", "..")) or not path.isprintable()):
        return None
    # These CDN paths are public, non-signed image assets. Query variants
    # must not make one shared silhouette look like several unique players.
    return "https://" + host + path


def _unique(provider, rows):
    owners, by_id, excluded = defaultdict(set), defaultdict(set), set()
    for pid, raw, eligible in rows:
        url = _image(provider, raw)
        if url:
            owners[url].add(pid)
        if not url or eligible is not True or not _ID.fullmatch(pid):
            excluded.add(pid)
        else:
            by_id[pid].add(url)
    return {pid: url for pid, urls in by_id.items() if len(urls) == 1 and pid not in excluded
            for url in urls if len(owners[url]) == 1}


def candidates(sport, snap, recs, *, allow_archive=True):
    """Return {board player id: (cache key, [URL])}. Missing or ambiguous implies no entry."""
    if sport not in ("dota", "lol") or not snap:
        return {}
    try:
        return _candidates(sport, snap, recs, allow_archive)
    except (AttributeError, KeyError, TypeError, ValueError):
        return {}  # optional malformed worker metadata never interrupts a board


def _candidates(sport, snap, recs, allow_archive):
    sources = snap.get("portrait_sources") or {}
    pp = _unique("pp", sources.get("pp") or ())
    riot = _unique("riot", sources.get("riot") or ()) if sport == "lol" else {}
    mapping = sources.get("riot_ids") or {}
    verified = sources.get("verified") or {}
    index = snap.get("index") or {}
    entries, teams, conflicted = {}, {}, set()
    ids, owners, groups = defaultdict(set), defaultdict(set), defaultdict(set)
    for r in recs:
        if r.get("sport") != sport:
            continue
        pl, offer = r["player"], r["offer"]
        pid, book = str(pl.get("id") or ""), offer["platform"]
        ix = index.get((book, offer["offer_id"])) or {}
        if not pid or book not in ("prizepicks", "underdog"):
            continue
        if sport == "dota":
            stored = ix.get("player") or {}
            team = pl.get("team")
            if (stored.get("id") != pid or stored.get("source_id") != pl.get("source_id")
                    or stored.get("team") != team or teams.setdefault(pid, team) != team):
                conflicted.add(pid)
                continue
            source = str(pl.get("source_id") or "")
            key = ("dltv", source) if _ID.fullmatch(source) and verified.get(pid) == source else ("offer", pid)
            if key[0] == "dltv" and isinstance(snap.get("player_src"), dict):
                entries[pid] = snap["player_src"].get((book, offer["offer_id"]))
            pp_id = pid.removeprefix("pp-") if pid.startswith("pp-") else ""
        else:
            # The board id can be a hash of a name for unresolved players.
            # Only a confirmed, linked player has a usable canonical id.
            if ix.get("pkey") != pid or not ix.get("pid") or not ix.get("portrait_linked"):
                continue
            key = ("lol", ix["pid"])
            first = str(ix.get("market_key") or "").partition("|")[0]
            pp_id = first[3:] if first.startswith("pp:") else ""
        groups[pid].add(key)
        if book == "prizepicks" and _ID.fullmatch(pp_id):
            ids[key].add(pp_id)
            owners[pp_id].add(key)
    out = {}
    for pid, keys in groups.items():
        if len(keys) != 1 or pid in conflicted:
            continue
        key = next(iter(keys))
        rid = mapping.get(key[1]) if sport == "lol" else None
        if rid in riot:
            out[pid] = (("p", sport, "riot" + rid), [riot[rid]])
        elif len(ids[key]) == 1:
            pp_id = next(iter(ids[key]))
            pp_player = "pp-" + pp_id
            if (len(owners[pp_id]) == 1 and pp_id in pp and
                    (sport != "dota" or (pp_player not in conflicted and teams.get(pp_player) == teams[pid]))):
                out[pid] = (("p", sport, "pp" + pp_id), [pp[pp_id]])
        # A cold first page reads only existing first-party image files.
        # Archive lookups, including renewal, belong to the full index.
        if allow_archive and key[0] == "dltv" and len(ids[key]) <= 1 and entries.get(pid):
            import img_cache as ic
            import img_dota
            if pid in out and not ic.missing(out[pid][0]):
                continue  # keep the exact platform asset unless that source failed
            hit = img_dota.lookup(key[1], entries.get(pid))
            if hit:
                out[pid] = hit
    return out
