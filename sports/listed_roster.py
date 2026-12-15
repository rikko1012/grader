"""Fresh team proof from the canonical worker's existing ESPN cache.
Only a unique, exact historical athlete can gain a research series through it.
A stale cache, ambiguity or cache contention must never prevent another listing.
"""

from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time
import zlib


def exact_name(name):
    if not isinstance(name, str):
        return ""
    return " ".join(name.casefold().split())


def entries(path, at, *, publish_ttl):
    """Unfiltered NBA identity rows, with ESPN team ID and actual cache clock.

    Callers must reject ambiguity under their own name normalization rules.
    """
    if not Path(path).is_file() or not 0 < publish_ttl < 12 * 3600:
        return ()
    cutoff = at - 12 * 3600 + publish_ttl
    # Charged to the shared worker deadline. A busy disk may take more than
    # 200ms to decode the active teams, especially after a restart.
    until = time.monotonic() + 0.55
    rows_out = []
    clubs = set()
    try:
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.03)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA cache_size=-512")
            db.set_progress_handler(lambda: int(time.monotonic() > until), 2000)
            # The exact bucket/key pairs are the ones populated by _espn_roster.
            rows = db.execute(
                "SELECT name,at,CASE WHEN length(data)<=524288 THEN data END FROM kv "
                "WHERE bucket='espn:roster' AND name GLOB 'nba:[0-9]*' AND at>=? AND at<=? LIMIT 33",
                (cutoff, at),
            )
            for i, (key, seen, blob) in enumerate(rows):
                if i >= 32 or time.monotonic() > until or not cutoff <= seen <= at:
                    return ()
                z = zlib.decompressobj()
                body = z.decompress(blob, 2_000_001)
                if not z.eof or z.unused_data or len(body) > 2_000_000:
                    return ()
                d = json.loads(body)
                team = d["team"]
                club = team["abbreviation"]
                if (
                    not isinstance(club, str)
                    or not club.isalpha()
                    or not 2 <= len(club) <= 4
                    or club in clubs
                    or key != "nba:" + str(team["id"])
                ):
                    return ()
                clubs.add(club)
                people = d["athletes"]
                if not isinstance(people, list) or not 1 <= len(people) <= 60:
                    return ()
                for player in people:
                    pid = str(player["id"])
                    name = exact_name(player["displayName"])
                    if not pid.isdecimal() or not name or len(name) > 160:
                        return ()
                    rows_out.append((club, name, pid, str(team["id"]), seen))
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        zlib.error,
        sqlite3.Error,
        OverflowError,
    ):
        return ()
    return tuple(rows_out)


def read(path, at, *, publish_ttl):
    """Return sorted (club, exact display name, ESPN athlete id) triples."""
    triples = [r[:3] for r in entries(path, at, publish_ttl=publish_ttl)]
    # Duplicates in the same roster, a player still on two current rosters, or
    # two players with the exact same displayed name all block the new path.
    ids = Counter(pid for _, _, pid in triples)
    labels = Counter(name for _, name, _ in triples)
    return tuple(sorted(r for r in triples if ids[r[2]] == labels[r[1]] == 1))
