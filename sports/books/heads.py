"""Which offers of one game can a complete book read still have to withdraw? (speed-1217, the books sink.)

bridge.withdrawals used to answer this from the whole history on every read: group EVERY stored revision of the game
(all platforms, hot and archived), then decode every identity the read did not list, including the ones withdrawn days
ago. That work grows with each price change of the game, so it peaks on the evenings the job has the most to read.

Here the answer is carried from read to read in a small side file, book_heads.db beside canonical.db: per (game,
platform) the identities not yet known to be removed, and the highest rid the list covers. Stored rows are never
rewritten and rids only grow, so the next read needs just the game's rows above that rid. They are found by a scan of the
game's entries in the records_event index, without the table rows behind them, and only offers that left the list since
are decoded. The result is the same as the full read.

The side file is a cache and nothing else. It is rebuilt from canonical.db when missing, unreadable, older than
its age limit (8-12 h, well inside the 72 h after which rows move to the archive) or when the store does not hold the
very row it was read up to (a restored backup). SPORTS_BOOKS_HEADS_1217=0 = the full read every time.
"""
import json
import logging
import os
import sqlite3
import time
import zlib
from pathlib import Path

from .. import archive, store

FILE = "book_heads.db"
VERSION = 1
MAX_AGE_S = min(12.0, archive.AFTER_H / 4) * 3600
KEEP_S = 2 * 86400
_SCHEMA = ("CREATE TABLE IF NOT EXISTS heads (event_id TEXT NOT NULL, platform TEXT NOT NULL, built REAL NOT NULL, "
           "body BLOB NOT NULL, PRIMARY KEY (event_id, platform))")


def enabled():
    return os.environ.get("SPORTS_BOOKS_HEADS_1217", "1").strip().lower() in ("1", "true", "on", "yes")


def _max_age(event_id, platform):
    """60-100% of MAX_AGE_S, fixed per list, so the lists of one evening are not all rebuilt in the same run."""
    return MAX_AGE_S * (0.6 + 0.4 * (zlib.crc32(f"{event_id}|{platform}".encode()) % 1000) / 1000)


def _path(con):
    main = con.execute("PRAGMA database_list").fetchone()[2]
    return Path(main).parent / FILE if main else None


_HEADS_INIT = set()


def _open(path):
    """One short connection per call: the file is only a cache, so no fsync and no long wait."""
    # the table is made once per process and path, and again whenever the file is missing or EMPTY (repair-1222)
    need_init = str(path) not in _HEADS_INIT or not Path(path).exists() or Path(path).stat().st_size == 0
    side = sqlite3.connect(path, timeout=1)
    side.execute("PRAGMA synchronous=OFF")
    if need_init:
        side.execute(_SCHEMA)
        _HEADS_INIT.add(str(path))
    return side


def _load(path, event_id, platform):
    if not path.exists():
        return None
    side = _open(path)
    try:
        row = side.execute("SELECT built, body FROM heads WHERE event_id = ? AND platform = ?",
                           (event_id, platform)).fetchone()
    finally:
        side.close()
    if row is None or not 0 <= time.time() - row[0] <= _max_age(event_id, platform):
        return None
    doc = json.loads(zlib.decompress(row[1]))
    if doc["v"] != VERSION:
        return None
    return {"built": row[0], "mark": doc["mark"], "live": doc["live"]}


def _save(path, event_id, platform, state):
    body = zlib.compress(json.dumps({"v": VERSION, "mark": state["mark"], "live": state["live"]}, separators=(",", ":")).encode(), 1)
    side = _open(path)
    try:
        with side:
            side.execute("INSERT OR REPLACE INTO heads (event_id, platform, built, body) VALUES (?,?,?,?)",
                         (event_id, platform, state["built"], body))
            side.execute("DELETE FROM heads WHERE built < ?", (time.time() - KEEP_S,))
    finally:
        side.close()


def _mark(con):
    """[rid, record_id] of the newest stored row of any kind. rids are AUTOINCREMENT, so every later row is above it."""
    row = con.execute("SELECT rid, record_id FROM main.records ORDER BY rid DESC LIMIT 1").fetchone()
    return [row[0], row[1]] if row else None


def _build(con, league, event_id, platform, limit):
    """The full read's own selection. -> None when it reached the limit (the caller keeps the full read)."""
    mark = _mark(con)                                   # before the selection: a row added meanwhile is read again
    w, a = store._offer_where(league, event_id, None, None, platform, None, None)
    picks = store._archive_heads(con, f"kind = ? AND {store.CURRENT_SQL} AND " + " AND ".join(w), ["offer"] + a, limit)
    if len(picks) >= limit:
        return None
    live = {r[3]: [r[0], r[4], r[1], r[2]] for r in picks}      # source_key -> rid, revision, known_at, source
    if len(live) != len(picks):
        return None                                     # one key under two sources: not an offer of one platform
    return {"built": time.time(), "mark": mark, "live": live}


def _advance(con, state, league, event_id, platform):
    """Add the game's rows written since. -> False when the store is not the one the list was built on."""
    upto, mark = state["mark"], _mark(con)
    if not upto or not mark:
        return False
    row = con.execute("SELECT record_id FROM main.records WHERE rid = ?", (upto[0],)).fetchone()
    if row is None or row[0] != upto[1]:
        return False
    # rid is part of every index entry, so this step reads no table row
    rids = [r[0] for r in con.execute("SELECT rid FROM main.records INDEXED BY records_event WHERE kind = 'offer' "
                                      "AND event_id = ? AND rid > ?", (event_id, upto[0]))]
    changed = False
    for i in range(0, len(rids), 400):
        part = rids[i:i + 400]
        for rid, source, key, rev, known in con.execute(
                f"SELECT rid, source, source_key, revision, known_at FROM main.records WHERE rid IN "
                f"({','.join('?' * len(part))}) AND platform = ? AND league = ? AND {store.CURRENT_SQL}",
                part + [platform, league]):
            have = state["live"].get(key)
            if have is not None and have[3] != source:
                return False
            if have is None or rev > have[1]:
                state["live"][key] = [rid, rev, known, source]
            changed = True
    state["mark"] = mark
    state["changed"] = changed or len(rids) > 200       # many rows of other platforms: do not read them again
    return True


def unlisted(con, league, event_id, platform, seen, limit):
    """[(record, ...)] = this platform's current offers of the game that are not in `seen` and not removed, in the order
    store.offers(event_id=, platform=) lists them. None = not answered here (the caller does the full read)."""
    if not enabled():
        return None
    try:
        path = _path(con)
        if path is None:
            return None
        state = None
        try:
            state = _load(path, event_id, platform)
            if state is not None and not _advance(con, state, league, event_id, platform):
                state = None
        except (ValueError, TypeError, KeyError, IndexError, zlib.error, OSError, sqlite3.DatabaseError):
            state = None
        fresh = state is None
        if fresh:
            state = _build(con, league, event_id, platform, limit)
            if state is None:
                return None
        live = state["live"]
        # newest first, then source and key: two stable sorts, as SQL's ORDER BY known_at DESC, source, source_key
        gone = sorted((k for k, v in live.items() if (v[3], k) not in seen), key=lambda k: (live[k][3], k))
        gone.sort(key=lambda k: live[k][2], reverse=True)
        place = {live[k][0]: i for i, k in enumerate(gone)}
        out = []
        for rid, rec in store.records_by_rid(con, list(place)):
            if rec.availability == "removed":
                del live[gone[place[rid]]]
            elif (rec.platform, rec.offer_id) not in seen:
                out.append((place[rid], rec))
        removed = len(gone) - len(out)
        out = [rec for _, rec in sorted(out, key=lambda x: x[0])]
    except sqlite3.OperationalError as exc:
        if "no such" not in str(exc).lower() and "no query solution" not in str(exc).lower():
            raise
        return None                                     # an old store without the index or the columns
    if fresh or removed or state.get("changed"):
        try:
            _save(path, event_id, platform, state)
        except (OSError, sqlite3.Error) as exc:
            logging.getLogger(__name__).warning("Book heads not saved (%s)", type(exc).__name__)
            try:
                if isinstance(exc, sqlite3.DatabaseError) and not isinstance(exc, sqlite3.OperationalError):
                    path.unlink(missing_ok=True)        # a damaged cache file: the next read starts a new one
            except OSError:
                pass
    return out
