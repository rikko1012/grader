"""storage-room-1222: finished games' sportsbook prices move into compressed, verified blocks inside books.db.

books.db was already change-only (store.save_offers: a row when a price or status changes, last_seen_at otherwise). What
filled the disk is the width of a row: 28 mostly repeated text columns + 2 index entries, and one offer_state row + 3 index
entries per line that ever existed, kept hot for good although nothing reads a game after it is over.

Now a game no feed has listed for AFTER_H hours, and which has started, is moved whole, a few hundred offers at a time: its
offer_state rows and every quote row (removed and late ones too) become one compressed block in sports_book_archive.

  one transaction per block   read the rows -> insert the block -> read the block BACK from the table, check its sha256, decode
                              it and compare every value and type with the rows -> delete exactly those rows -> commit.
                              Power loss, a kill or an error at any point rolls all of it back: rows and block change together,
                              in one file, under the same WAL. No manifest, no second file, nothing to recover.
  what stays hot              every offer of a game that is upcoming, listed, or seen in the last AFTER_H hours. So
                              save_offers, compare.current and every member read are untouched, and so is older code after a
                              rollback: an archived offer simply has no state row, like one never seen.
  space                       books.db is never VACUUMed. The freed pages are reused, so the file stops growing instead of
                              shrinking.
  where                       a time slice at the end of the books job (the only writer, same lease). No new job.

Reading back (hot + archived, one snapshot):
  history(db, provider, provider_event_id)   every quote row of a game, in id order, exactly as it was stored
  as_of(db, league, at, ...)                 the board as it stood at any past moment: each offer's last on-time quote at or
                                             before `at`, and when that price was last confirmed (seen_at)
  quote(db, quote_id)                        one row by its id
SPORTS_BOOK_ARCHIVE_1222=0 stops new blocks; blocks already written stay readable. SQLite only (the Postgres option is unused).
"""
import hashlib
import json
import os
import shutil
import time
import zlib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import store

VERSION = 1
AFTER_H = 72                    # same as the canonical store's cold rule (sports/archive.py)
PART_ROWS = 800                 # quote rows per block: a short write transaction, about 1 MB of Python rows
PART_OFFERS = 400
MAX_OFFER_ROWS = 3000           # one offer is never split; one with more changes than this stays hot (the job is capped at 108 MB)
SLICE_S = 4.0
MIN_FREE = 2 * 1024**3
CURSOR, STATUS = "quote_archive:cursor", "quote_archive:status"
DDL = (
    "CREATE TABLE IF NOT EXISTS sports_book_archive (id INTEGER PRIMARY KEY, provider TEXT NOT NULL, "
    "provider_event_id TEXT NOT NULL, league TEXT NOT NULL, start_hi TEXT NOT NULL, first_at TEXT NOT NULL, "
    "id_lo INTEGER NOT NULL, id_hi INTEGER NOT NULL, n_quotes INTEGER NOT NULL, n_offers INTEGER NOT NULL, "
    "archived_at TEXT NOT NULL, sha256 TEXT NOT NULL, body BLOB NOT NULL)",
    "CREATE INDEX IF NOT EXISTS sports_book_archive_when ON sports_book_archive (league, start_hi, first_at)",
    "CREATE INDEX IF NOT EXISTS sports_book_archive_game ON sports_book_archive (provider, provider_event_id)",
    "CREATE TRIGGER IF NOT EXISTS sports_book_archive_no_update BEFORE UPDATE ON sports_book_archive "
    "BEGIN SELECT RAISE(ABORT, 'archived prices are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS sports_book_archive_no_delete BEFORE DELETE ON sports_book_archive "
    "BEGIN SELECT RAISE(ABORT, 'archived prices are append-only'); END")


class ArchiveCorrupt(Exception):
    """A block does not match its own checksum or the rows it was made from."""


def on():
    return os.environ.get("SPORTS_BOOK_ARCHIVE_1222", "1").strip().lower() not in ("0", "off", "no", "false")


def after_h():
    """SPORTS_BOOK_ARCHIVE_AFTER_H, 24-720 (default 72)."""
    try:
        v = float(os.environ.get("SPORTS_BOOK_ARCHIVE_AFTER_H", AFTER_H))
    except ValueError:
        return AFTER_H
    return v if 24 <= v <= 720 else AFTER_H


def _step(name):
    """Test hook between the steps of one block; no-op in production."""


# ------------------------------------------------------------------------------------------------ block format

def _pack(values):
    """One column. Whole numbers as steps, repeated values once with positions, anything else as it is."""
    if values and all(type(v) is int for v in values):
        return {"d": [values[0]] + [b - a for a, b in zip(values, values[1:])]}
    seen, idx = {}, []
    for v in values:                                     # 1, 1.0 and True are different values here
        idx.append(seen.setdefault((type(v).__name__, repr(v)), len(seen)))
    if len(seen) * 2 <= len(values):
        first = {}
        for i, v in zip(idx, values):
            first.setdefault(i, v)
        return {"k": [first[i] for i in range(len(seen))], "i": idx}
    return {"v": values}


def _unpack(col):
    if "d" in col:
        out, total = [], 0
        for d in col["d"]:
            total += d
            out.append(total)
        return out
    return [col["k"][i] for i in col["i"]] if "k" in col else col["v"]


def encode(state_cols, states, quote_cols, quotes):
    doc = {"v": VERSION, "sc": list(state_cols), "s": [_pack([r[i] for r in states]) for i in range(len(state_cols))],
           "qc": list(quote_cols), "q": [_pack([r[i] for r in quotes]) for i in range(len(quote_cols))]}
    return zlib.compress(json.dumps(doc, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8"), 9)


def decode(body, sha256=None):
    """-> (state columns, [state rows], quote columns, [quote rows]); rows are tuples exactly as stored."""
    if sha256 is not None and hashlib.sha256(body).hexdigest() != sha256:
        raise ArchiveCorrupt("checksum")
    doc = json.loads(zlib.decompress(body))
    if doc.get("v") != VERSION:
        raise ArchiveCorrupt("version")
    return (doc["sc"], list(zip(*(_unpack(c) for c in doc["s"]))), doc["qc"], list(zip(*(_unpack(c) for c in doc["q"]))))


# ------------------------------------------------------------------------------------------------ moving finished games

def ready(db):
    return db.con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sports_book_archive'").fetchone() is not None


def _ensure(db):
    if not ready(db):
        for sql in DDL:
            db.con.execute(sql)
        db.con.commit()


def _next_game(db, after):
    """The next (provider, provider_event_id) in key order: one index step, however many offers a game has."""
    return db.con.execute("SELECT provider, provider_event_id FROM sports_book_offer_state "
                          "WHERE (provider, provider_event_id) > (?, ?) ORDER BY provider, provider_event_id LIMIT 1",
                          tuple(after)).fetchone()


def _finished(db, provider, event, cutoff):
    """Started and not seen by anyone since the cutoff. The game list answers for nearly every live game in one lookup."""
    row = db.con.execute("SELECT start, last_seen_at FROM sports_book_events WHERE provider = ? AND provider_event_id = ?",
                         (provider, event)).fetchone()
    if row is not None and ((row[1] or "") >= cutoff or (row[0] or "") >= cutoff):
        return False
    if db.con.execute("SELECT 1 FROM sports_book_offer_state WHERE provider = ? AND provider_event_id = ? AND "
                      "last_seen_at >= ? LIMIT 1", (provider, event, cutoff)).fetchone():
        return False
    if row is not None and row[0]:
        return True
    return db.con.execute("SELECT 1 FROM sports_book_offer_state s JOIN sports_book_quotes q ON q.id = s.last_quote_id WHERE "
                          "s.provider = ? AND s.provider_event_id = ? AND q.start >= ? LIMIT 1",
                          (provider, event, cutoff)).fetchone() is None


def _cols(db, table):
    return [r[1] for r in db.con.execute(f"PRAGMA table_info({table})")]


def _block(db, provider, event, cutoff, now):
    """Move one block of this game. -> (quote rows, offers, stored bytes), or None when nothing (more) can move."""
    con = db.con
    db.begin_write()
    try:
        if not _finished(db, provider, event, cutoff):   # decided again under the write lock
            con.rollback()
            return None
        sc, qc = _cols(db, "sports_book_offer_state"), _cols(db, "sports_book_quotes")
        states, quotes = [], []
        skipped = 0
        for st in con.execute(f"SELECT {', '.join(sc)} FROM sports_book_offer_state WHERE provider = ? AND "
                              "provider_event_id = ? LIMIT ?", (provider, event, PART_OFFERS)).fetchall():
            st = tuple(st)
            rows = [tuple(r) for r in con.execute(f"SELECT {', '.join(qc)} FROM sports_book_quotes WHERE offer_key = ? "
                                                  "ORDER BY id LIMIT ?", (st[sc.index("offer_key")], MAX_OFFER_ROWS + 1))]
            if not rows or len(rows) > MAX_OFFER_ROWS:
                skipped += 1
                continue
            if quotes and len(quotes) + len(rows) > PART_ROWS:
                break
            states.append(st)
            quotes.extend(rows)
        if not states:
            con.rollback()
            return None
        quotes.sort(key=lambda r: r[qc.index("id")])
        ids = [r[qc.index("id")] for r in quotes]
        body = encode(sc, states, qc, quotes)
        starts = [r[qc.index("start")] for r in quotes]
        cur = con.execute("INSERT INTO sports_book_archive (provider, provider_event_id, league, start_hi, first_at, id_lo, "
                          "id_hi, n_quotes, n_offers, archived_at, sha256, body) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          (provider, event, states[0][sc.index("league")], "9999" if None in starts else max(starts),
                           min(r[qc.index("observed_at")] for r in quotes), ids[0], ids[-1], len(quotes), len(states),
                           store.iso(now), hashlib.sha256(body).hexdigest(), body))
        _step("inserted")
        back = con.execute("SELECT sha256, body FROM sports_book_archive WHERE id = ?", (cur.lastrowid,)).fetchone()
        got = decode(back[1], back[0])
        if repr(got) != repr((sc, states, qc, quotes)):  # repr: values AND types, so 10 is not 10.0
            raise ArchiveCorrupt("read-back")
        _step("verified")
        gone = 0
        for i in range(0, len(ids), 400):
            part = ids[i:i + 400]
            gone += con.execute(f"DELETE FROM sports_book_quotes WHERE id IN ({','.join('?' * len(part))})", part).rowcount
        keys = [s[sc.index("offer_key")] for s in states]
        left = con.execute(f"DELETE FROM sports_book_offer_state WHERE offer_key IN ({','.join('?' * len(keys))})", keys).rowcount
        if gone != len(ids) or left != len(keys):
            raise ArchiveCorrupt("removal count")
        _step("deleted")
        con.commit()
        _step("committed")
        return len(quotes), len(states), len(body)
    except BaseException:
        if con.in_transaction:
            con.rollback()
        raise


def run(db, now=None, budget_s=SLICE_S, clock=time.monotonic):
    """One slice: walk the games from where the last slice stopped and move finished ones until the time is up. The caller
    holds the books lease. -> counts (also kept as the setting STATUS for ops)."""
    if db.pg or not on():
        return {"state": "off"}
    now = now or datetime.now(timezone.utc)
    end = clock() + budget_s
    main = db.con.execute("PRAGMA database_list").fetchone()[2]
    if main and shutil.disk_usage(Path(main).parent).free < MIN_FREE:
        return {"state": "disk_reserve"}
    _ensure(db)
    cutoff = store.iso(now - timedelta(hours=after_h()))
    try:
        at = json.loads(store.setting(db, CURSOR) or '["", ""]')
        start = at if isinstance(at, list) and len(at) == 2 and all(isinstance(x, str) for x in at) else ["", ""]
    except ValueError:
        start = ["", ""]
    out = {"state": "ok", "at": store.iso(now), "games": 0, "quotes": 0, "offers": 0, "bytes": 0, "blocks": 0, "lap": False}
    at, wrapped = list(start), False
    while clock() < end:
        row = _next_game(db, at)
        if row is None:
            if wrapped or at == ["", ""]:
                out["lap"], at = True, ["", ""]
                break
            wrapped, at = True, ["", ""]
            continue
        game = [row[0], row[1]]
        if wrapped and game > start:                     # every game was looked at once in this slice
            out["lap"] = True
            break
        moved = done = False
        if _finished(db, *game, cutoff):
            while clock() < end:
                got = _block(db, *game, cutoff, now)
                if got is None:
                    done = True
                    break
                moved = True
                out["blocks"] += 1
                for k, n in zip(("quotes", "offers", "bytes"), got):
                    out[k] += n
        else:
            done = True
        out["games"] += int(moved)
        if not done:
            break                                        # time is up inside this game: the next slice goes on with it
        at = game
    if at != start:
        store.set_setting(db, CURSOR, json.dumps(at), now=now)
    total = status(db).get("archived") or {}             # a running total: counting the blocks would read all of them
    out["archived"] = {k: int(total.get(k) or 0) + out[k] for k in ("blocks", "quotes", "offers", "bytes")}
    if out["blocks"]:
        store.set_setting(db, STATUS, json.dumps(out, separators=(",", ":")), now=now)
    return out


def status(db):
    """The last slice that moved something, with running totals ({} before the first)."""
    try:
        got = json.loads(store.setting(db, STATUS) or "{}")
        return got if isinstance(got, dict) else {}
    except ValueError:
        return {}


# ------------------------------------------------------------------------------------------------ reading back

@contextmanager
def _snapshot(db):
    """Hot rows and blocks from ONE moment: a game moved meanwhile is seen exactly once."""
    own = not db.pg and not db.con.in_transaction
    if own:
        db.con.execute("BEGIN")
    try:
        yield
    finally:
        if own:
            db.rollback()


def _blocks(db, where, args, order="id"):
    if db.pg or not ready(db):
        return
    for (n,) in db.con.execute(f"SELECT id FROM sports_book_archive WHERE {where} ORDER BY {order}", args).fetchall():
        sha, body = db.con.execute("SELECT sha256, body FROM sports_book_archive WHERE id = ?", (n,)).fetchone()
        sc, states, qc, quotes = decode(body, sha)
        yield [dict(zip(sc, r)) for r in states], [dict(zip(qc, r)) for r in quotes]


def history(db, provider, provider_event_id):
    """Every quote row of one game in id order, exactly as stored, wherever it is kept now."""
    with _snapshot(db):
        rows = db.all("SELECT * FROM sports_book_quotes WHERE offer_key IN (SELECT offer_key FROM sports_book_offer_state "
                      "WHERE provider = ? AND provider_event_id = ?)", (provider, provider_event_id))
        for _, quotes in _blocks(db, "provider = ? AND provider_event_id = ?", (provider, provider_event_id)):
            rows.extend(quotes)
    return sorted(rows, key=lambda r: r["id"])


def quote(db, quote_id):
    """One stored quote row by id, or None."""
    with _snapshot(db):
        row = db.one("SELECT * FROM sports_book_quotes WHERE id = ?", (quote_id,))
        if row is None:
            for _, quotes in _blocks(db, "id_lo <= ? AND id_hi >= ?", (quote_id, quote_id)):
                row = next((q for q in quotes if q["id"] == quote_id), None)
                if row is not None:
                    break
    return row


def _standing(quotes, state, at):
    """The offer's quote at the moment `at` from its on-time rows in id order, or None."""
    now = after = None
    for q in quotes:
        if q["late"]:
            continue
        if q["observed_at"] <= at:
            now, after = q, None
        elif after is None:
            after = q
    if now is None:
        return None
    # the end of this price's run: the next change says when it was last confirmed; the newest row's run is the state's
    end = after.get("prev_seen_at") if after is not None else state["last_seen_at"]
    end = max(end or now["observed_at"], now["observed_at"])
    return {**now, "quote_id": now["id"], "first_seen_at": state["first_seen_at"], "seen_at": min(at, end), "confirmed": at <= end}


def iter_as_of(db, league, at, *, provider=None, provider_event_id=None, event_key=None, player_key=None, market=None,
               period=None, started=False, statuses=("open", "suspended")):
    """Each offer's quote as it stood at `at` ('YYYY-MM-DDTHH:MM:SSZ'), one offer at a time.

    seen_at    when that price had last been confirmed as of `at`. confirmed: it was seen again at or after `at`, so it stood
               for the whole gap; False: seen_at was the last sighting before the price changed or the feed went quiet.
               Rows written before 2026-12-22 have no such mark: their run counts as confirmed at its own first sighting only.
    started    False = games that had not started yet (compare.current's rule)."""
    def wanted(q):
        return (q["status"] in statuses and (started or (q["start"] or "") > at)
                and all(v is None or q[k] == v for k, v in (("event_key", event_key), ("player_key", player_key),
                                                            ("market", market), ("period", period))))
    where, args = "s.league = ? AND s.first_seen_at <= ?", [league, at]
    for col, val in (("provider", provider), ("provider_event_id", provider_event_id)):
        if val is not None:
            where += f" AND s.{col} = ?"
            args.append(val)
    with _snapshot(db):
        for state in db.execute(f"SELECT s.* FROM sports_book_offer_state s WHERE {where} ORDER BY s.offer_key", args):
            state = dict(state)
            q = _standing(db.all("SELECT * FROM sports_book_quotes WHERE offer_key = ? ORDER BY id", (state["offer_key"],)),
                          state, at)
            if q is not None and wanted(q):
                yield q
        where, args = "league = ? AND first_at <= ?", [league, at]
        if not started:
            where += " AND start_hi > ?"
            args.append(at)
        for col, val in (("provider", provider), ("provider_event_id", provider_event_id)):
            if val is not None:
                where += f" AND {col} = ?"
                args.append(val)
        game, newer = None, set()                        # one game listed again after it was moved: its newest rows win
        for states, quotes in _blocks(db, where, args, "provider, provider_event_id, id DESC"):
            by = {}
            for q in quotes:
                by.setdefault(q["offer_key"], []).append(q)
            for state in states:
                k = state["offer_key"]
                if game != (state["provider"], state["provider_event_id"]):
                    game, newer = (state["provider"], state["provider_event_id"]), set()
                q = _standing(by[k], state, at)
                if q is None or k in newer:
                    continue
                newer.add(k)
                if wanted(q) and db.one("SELECT 1 AS n FROM sports_book_quotes WHERE offer_key = ? AND late = 0 AND "
                                        "observed_at <= ? LIMIT 1", (k, at)) is None:
                    yield q


def as_of(db, league, at, **kw):
    return list(iter_as_of(db, league, at if isinstance(at, str) else store.iso(at), **kw))


def verify(db):
    """Read every block and check it against its checksum and counts. -> problem list (a research / ops check, not a job)."""
    bad = []
    if db.pg or not ready(db):
        return bad
    for (n,) in db.con.execute("SELECT id FROM sports_book_archive ORDER BY id").fetchall():
        row = db.con.execute("SELECT n_quotes, n_offers, sha256, body FROM sports_book_archive WHERE id = ?", (n,)).fetchone()
        try:
            _, states, _, quotes = decode(row[3], row[2])
            if (len(quotes), len(states)) != (row[0], row[1]):
                bad.append(f"count:{n}")
        except (ArchiveCorrupt, ValueError, zlib.error) as exc:
            bad.append(f"{type(exc).__name__}:{n}")
    return bad
