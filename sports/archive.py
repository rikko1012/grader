"""Compaction of COLD canonical-store rows into verified archive files - nothing is deleted, every row stays readable
(owner 2026-10-24: "make this work with the cheapest plan without getting rid of any data").

What is cold: every revision of an OFFER identity (platform + provider offer id) whose newest sighting
(max of last_seen_at / observed_at / known_at over its revisions) is older than SPORTS_ARCHIVE_AFTER_H (72 h) - the
book removed it or the game started three days ago. Events, players, stats, contexts, forecasts and settlements stay
hot (small, or read in full by learning / results).

Where it goes (same crash-safe protocol as the esports ml_store archive, ml_store.py):
  <SPORTS_DATA_DIR>/archive/records/offer-<league>-<day>-<seq>.jsonl.xz  one JSON line per row with EVERY column
      verbatim (payload as its decompressed JSON text, content_hash with any "~r<rev>" tag), lzma preset 6
  canonical.db  archive_files  manifest: file, rows, sha256 of the lines, bytes, rid range, version
                archive_rows   one slim row per archived row (identity, dims, line, times, file + line number) -
                               what queries filter on; archive_dims holds the repeated strings once
  Pass per part: write temp file -> fsync -> re-read + check (rows, sha256, every payload re-parses to its stored
  content hash) -> rename -> fsync dir -> re-read the final file -> ONE transaction: manifest row + archive_rows +
  DELETE of exactly those rids (rows re-checked unchanged first; the delete must touch exactly that many rows).
  A crash before the commit leaves every row hot (an orphan final file is never listed and is redone); after the
  commit the rows exist only in the verified file + index. `verify` re-reads every listed file against the manifest.

Reads (transparent): install(con) adds the TEMP VIEWs records_all (every column) and records_meta_all (metadata only,
no file reads - what selections GROUP BY over before fetching the chosen rows by rid) - records_all (hot records UNION ALL archived rows, same columns;
payload / content_hash / schema_version / stored_at come from the file through the SQL function sports_arch, files
cached in a bounded LRU) - store.py's record lookups, point-in-time and event / player-scoped reads use it, so callers
cannot tell where a row lives. League-wide CURRENT listings (store.offers without as_of, raw SQL on `records`) read
the hot window - an offer not seen for 72 h is not current; this is what keeps the builders' memory bounded.

    python -m sports.archive pass [--time-budget-s 600] # one bounded pass (the scheduler runs it every 6 h)
    python -m sports.archive verify                    # re-read every listed file (daily)
    python -m sports.archive stats                     # sizes / counts (read-only)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
import sqlite3
import threading
import time
import zlib
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, settle_archive_reuse

VERSION = "arch-2"           # arch-2 (2026-10-24): one index row per identity segment + a tiny row per revision
AFTER_H = float(os.environ.get("SPORTS_ARCHIVE_AFTER_H", "72"))
# 2500 (was 5000): a part of 5,000 rows held the write lock 39 s on average live (Jan 1), longer than the 30 s other writers wait.
PART_ROWS = int(os.environ.get("SPORTS_ARCHIVE_PART_ROWS", "2500"))
DISK_FLOOR_MB = float(os.environ.get("SPORTS_ARCHIVE_DISK_FLOOR_MB", "300"))
PROGRESS_OPS = 20000         # SQLite VM steps between budget checks during the candidate scan
LRU_BYTES = int(float(os.environ.get("SPORTS_ARCHIVE_CACHE_MB", "32")) * 1_000_000)
PREFIX_CAPS = {}            # store-path prefix -> byte cap inside the LRU (expansion_compact.bound_service_cache)
COLS = ("rid", "kind", "record_id", "source", "source_key", "revision", "content_hash", "schema_version", "league",
        "event_id", "player_id", "stat", "platform", "line", "observed_at", "known_at", "stored_at", "payload",
        "last_seen_at", "seen_count")
# line correctness (store migration 3, sports/LINE_CORRECTNESS.md): the late flag is indexed (archive_rows.late), the
# source / origin columns live in the file; a store or file written before migration 3 reads them as 0 / NULL
LINE_COLS = ("late", "source_updated_at", "last_source_updated_at", "origin")
COLS = COLS + LINE_COLS
LINE_DEFAULTS = {"late": "0", "source_updated_at": "NULL", "last_source_updated_at": "NULL", "origin": "NULL"}
DIM_COLS = ("kind", "source", "league", "event_id", "player_id", "stat", "platform")
FILE_COLS = ("content_hash", "schema_version", "stored_at", "payload", "source_updated_at", "last_source_updated_at",
             "origin")

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS archive_files (
         id INTEGER PRIMARY KEY, file TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, league TEXT, day TEXT NOT NULL,
         seq INTEGER NOT NULL, rows INTEGER NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
         min_rid INTEGER NOT NULL, max_rid INTEGER NOT NULL, archived_at TEXT NOT NULL, version TEXT NOT NULL,
         verified_at TEXT)""",
    "CREATE TABLE IF NOT EXISTS archive_dims (id INTEGER PRIMARY KEY, v TEXT NOT NULL UNIQUE)",
    """CREATE TABLE IF NOT EXISTS archive_rows (
         rid INTEGER PRIMARY KEY, kind INTEGER NOT NULL, source INTEGER NOT NULL, source_key TEXT NOT NULL,
         revision INTEGER NOT NULL, h10 TEXT NOT NULL, rid_text TEXT, league INTEGER, event_id INTEGER,
         player_id INTEGER, stat INTEGER, platform INTEGER, line REAL, observed_at TEXT, known_at TEXT NOT NULL,
         last_seen_at TEXT, seen_count INTEGER NOT NULL, file INTEGER NOT NULL, ln INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS archive_rows_ident ON archive_rows (source, source_key, revision)",
    "CREATE INDEX IF NOT EXISTS archive_rows_event ON archive_rows (event_id)",
    "CREATE INDEX IF NOT EXISTS archive_rows_player ON archive_rows (player_id, stat)",
    "CREATE INDEX IF NOT EXISTS archive_rows_league ON archive_rows (kind, league, known_at)",
    "CREATE INDEX IF NOT EXISTS archive_rows_ridtext ON archive_rows (rid_text) WHERE rid_text IS NOT NULL",
]


# arch-2 index: per archived revision only (rid, segment, revision, hash prefix as an integer, known time as epoch
# seconds, late flag, line number in the file) - ~25-45 B; identity + dims once per SEGMENT (consecutive revisions of
# one identity with the same dims, in one file). arch_text holds the rare values that cannot be rebuilt exactly.
SCHEMA2 = [
    """CREATE TABLE IF NOT EXISTS arch_segs (
         id INTEGER PRIMARY KEY, kind INTEGER NOT NULL, source INTEGER NOT NULL, source_key TEXT NOT NULL,
         league INTEGER, event_id INTEGER, player_id INTEGER, stat INTEGER, platform INTEGER, file INTEGER NOT NULL,
         min_rev INTEGER NOT NULL, max_rev INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS arch_segs_ident ON arch_segs (source, source_key)",
    "CREATE INDEX IF NOT EXISTS arch_segs_event ON arch_segs (event_id)",
    "CREATE INDEX IF NOT EXISTS arch_segs_player ON arch_segs (player_id, stat)",
    "CREATE INDEX IF NOT EXISTS arch_segs_league ON arch_segs (kind, league)",
    """CREATE TABLE IF NOT EXISTS arch_revs (
         rid INTEGER PRIMARY KEY, seg INTEGER NOT NULL, revision INTEGER NOT NULL, h INTEGER NOT NULL,
         known INTEGER NOT NULL, late INTEGER NOT NULL DEFAULT 0, ln INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS arch_revs_seg ON arch_revs (seg, revision)",
    "CREATE TABLE IF NOT EXISTS arch_text (rid INTEGER PRIMARY KEY, record_id TEXT, known_at TEXT)",
]
TS = "%Y-%m-%dT%H:%M:%SZ"
META = ("rid", "kind", "record_id", "source", "source_key", "revision", "league", "event_id", "player_id", "stat",
        "platform", "line", "observed_at", "known_at", "last_seen_at", "seen_count", "late")


def archive_dir() -> Path:
    return config.DATA_DIR / "archive" / "records"


def ensure_schema(con):
    for s in SCHEMA + SCHEMA2:
        con.execute(s)
    con.commit()


def _has2(con):
    try:
        return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='arch_revs'").fetchone() is not None
    except sqlite3.Error:
        return False


def _has_tables(con):
    try:
        return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='archive_rows'").fetchone() is not None
    except sqlite3.Error:
        return False


# --------------------------------------------------------------------------------------------- file cache (reads)
class _Files:
    def __init__(self):
        self.lock = threading.Lock()
        self.lru = OrderedDict()                        # file id -> (lines list, bytes)
        self.size = 0
        self.names = {}                                 # (db path, file id) -> file name
        self.stats = {"loads": 0, "hits": 0}

    def rows(self, con_path, fid, name_lookup):
        key = (con_path, fid)
        with self.lock:
            hit = self.lru.get(key)
            if hit is not None:
                self.lru.move_to_end(key)
                self.stats["hits"] += 1
                return hit[0]
        name = name_lookup(fid)
        path = Path(con_path).parent / "archive" / "records" / name
        # arbfresh-1130: read line by line - the same lines as f.read().split(b"\n") without holding the whole
        # decompressed file (~8 MB) next to its lines while loading (load peak ~2x -> ~1x the file)
        with settle_archive_reuse.loading(key) as packed, lzma.open(path, "rb") as f:
            if packed:
                parsed = settle_archive_reuse.Blocks(f)
                raw_len = parsed.size
            else:
                lines = [ln[:-1] if ln.endswith(b"\n") else ln for ln in f]
                raw_len = sum(len(ln) + 1 for ln in lines)
                parsed = _Lines(lines)
        with self.lock:
            self.stats["loads"] += 1
            have = self.lru.get(key)
            if have is not None:                        # another thread loaded the same file meanwhile: keep ITS entry,
                self.lru.move_to_end(key)               # never count the bytes twice (bug sweep 2026-11-06 #32)
                return have[0]
            self.lru[key] = (parsed, raw_len)
            self.size += raw_len
            while self.size > LRU_BYTES and len(self.lru) > 1:
                _k, (_p, n) = self.lru.popitem(last=False)
                self.size -= n
            self._cap_prefixes(key)
        return parsed

    def _cap_prefixes(self, key):
        """sg-stability 2026-11-20: files of stores under a registered directory (the soccer / tennis result stores,
        read by member history requests in the web process) share their own smaller byte cap inside the global LRU, so
        they can never take the NBA / NFL share or grow the service towards its restart watchdog. Nothing registered
        (the default, and every NBA / NFL path) = the global rule only, unchanged."""
        def norm(x):
            return os.path.normcase(os.path.abspath(x))
        for prefix, cap in PREFIX_CAPS.items():
            if not norm(str(key[0])).startswith(prefix):
                continue
            mine = [k for k in self.lru if norm(str(k[0])).startswith(prefix)]
            used = sum(self.lru[k][1] for k in mine)
            for k in mine:
                if used <= cap or k == key:
                    break
                used -= self.lru[k][1]
                self.size -= self.lru.pop(k)[1]


PARSED_ROWS_MAX = 256       # parsed rows kept per cached file (arbfresh-1130)


class _Lines:
    """One archive file's lines, each JSON-parsed only when a column of that row is asked for. The parsed rows are a
    small working set (records_all asks sports_arch for each file column of a row in turn), never the whole file:
    arbfresh-1130 measured a books pass re-listing archived lines keep ~14k parsed rows (~50 MB) beside the LRU's
    byte count, which counts only the raw lines. Values are identical either way (a dropped row is parsed again)."""
    __slots__ = ("raw", "done")

    def __init__(self, raw):
        self.raw, self.done = raw, {}

    def __getitem__(self, i):
        d = self.done.get(i)
        if d is None:
            if len(self.done) >= PARSED_ROWS_MAX:
                self.done.clear()
            d = self.done[i] = json.loads(self.raw[i])
        return d

    def __len__(self):
        return len(self.raw)


FILES = _Files()


def install(con, db_path=None):
    """Make records_all available on this connection (a TEMP VIEW + the sports_arch SQL function). Safe on every
    connection (read-only too); without archive tables, records_all is just the hot table."""
    try:
        if not _has_tables(con):
            src = "temp.records" if con.execute("SELECT 1 FROM temp.sqlite_master WHERE type='view' AND "
                                                "name='records'").fetchone() else "main.records"
            con.execute(f"CREATE TEMP VIEW IF NOT EXISTS records_all AS SELECT * FROM {src}")
            con.execute(f"CREATE TEMP VIEW IF NOT EXISTS records_meta_all AS SELECT * FROM {src}")
            con.execute(f"CREATE TEMP VIEW IF NOT EXISTS records_meta_all_keys AS SELECT * FROM {src}")
            return False
        path = str(db_path or con.execute("PRAGMA database_list").fetchone()[2])
        names = {}

        def name_of(fid):
            n = names.get(fid)
            if n is None:
                row = con.execute("SELECT file FROM main.archive_files WHERE id = ?", (fid,)).fetchone()
                if row is None:
                    raise sqlite3.DatabaseError(f"archive file id {fid} not in the manifest")
                n = names[fid] = row[0]
            return n

        def arch(fid, ln, col):
            rows = FILES.rows(path, fid, name_of)
            return rows[ln].get(col)
        con.create_function("sports_arch", 3, arch, deterministic=True)
        hot_have = {r[1] for r in con.execute("PRAGMA main.table_info(records)").fetchall()}
        arch_have = {r[1] for r in con.execute("PRAGMA main.table_info(archive_rows)").fetchall()}
        hot = [c if c in hot_have else f"{LINE_DEFAULTS[c]} AS {c}" for c in COLS]
        cols = []
        for c in COLS:
            if c == "record_id":
                cols.append("COALESCE(a.rid_text, dk.v || ':' || ds.v || ':' || a.source_key || ':r' || a.revision || "
                            "':' || a.h10) AS record_id")
            elif c == "kind":
                cols.append("dk.v AS kind")
            elif c == "source":
                cols.append("ds.v AS source")
            elif c in DIM_COLS:                         # joined (not a correlated subquery): filters use indexes
                cols.append(f"d_{c}.v AS {c}")
            elif c == "late":
                cols.append("a.late AS late" if "late" in arch_have else "0 AS late")
            elif c in FILE_COLS:
                cols.append(f"sports_arch(a.file, a.ln, '{c}') AS {c}")
            else:
                cols.append(f"a.{c} AS {c}")
        dim_joins = "".join(f" LEFT JOIN main.archive_dims d_{c} ON d_{c}.id = a.{c}"
                            for c in DIM_COLS if c not in ("kind", "source"))
        arm2, arm2_meta, arm2_keys = "", "", ""
        if _has2(con):
            c2, m2 = [], []
            meta_set = ("rid", "kind", "record_id", "source", "source_key", "revision", "league", "event_id",
                        "player_id", "stat", "platform", "known_at", "late")
            for c in COLS:
                if c == "rid":
                    e = "r.rid"
                elif c == "record_id":
                    e = ("COALESCE(t.record_id, k2.v || ':' || s2.v || ':' || g.source_key || ':r' || r.revision || ':' || "
                         "printf('%010x', r.h))")
                elif c == "kind":
                    e = "k2.v"
                elif c == "source":
                    e = "s2.v"
                elif c == "source_key":
                    e = "g.source_key"
                elif c == "revision":
                    e = "r.revision"
                elif c in DIM_COLS:
                    e = f"e_{c}.v"
                elif c == "known_at":
                    e = f"COALESCE(t.known_at, strftime('{TS}', r.known, 'unixepoch'))"
                elif c == "late":
                    e = "r.late"
                else:                                   # line, times, counts, payload ...: from the file
                    e = f"sports_arch(g.file, r.ln, '{c}')"
                c2.append(f"{e} AS {c}")
                if c in META:                           # the same columns as records_meta_all's other arms
                    m2.append(f"{e} AS {c}" if c in meta_set else f"NULL AS {c}")   # selection only, no file reads
            regular_from = " FROM main.arch_revs r JOIN main.arch_segs g ON g.id = r.seg "
            keyed_from = (" FROM main.arch_segs g INDEXED BY arch_segs_ident "
                          "CROSS JOIN main.arch_revs r INDEXED BY arch_revs_seg ON g.id = r.seg ")
            joins2 = ("JOIN main.archive_dims k2 ON "
                      "k2.id = g.kind JOIN main.archive_dims s2 ON s2.id = g.source LEFT JOIN main.arch_text t ON "
                      "t.rid = r.rid" + "".join(f" LEFT JOIN main.archive_dims e_{c} ON e_{c}.id = g.{c}"
                                                for c in DIM_COLS if c not in ("kind", "source")))
            arm2 = " UNION ALL SELECT " + ", ".join(c2) + regular_from + joins2
            meta_prefix = " UNION ALL SELECT " + ", ".join(m2)
            arm2_meta = meta_prefix + regular_from + joins2
            arm2_keys = meta_prefix + keyed_from + joins2
        con.execute("DROP VIEW IF EXISTS temp.records_all")
        src = "temp.records" if con.execute("SELECT 1 FROM temp.sqlite_master WHERE type='view' AND "
                                            "name='records'").fetchone() else "main.records"
        hot = list(COLS) if src == "temp.records" else hot     # store.connect's compat view already has them
        con.execute("CREATE TEMP VIEW records_all AS SELECT " + ", ".join(hot) + f" FROM {src} UNION ALL "
                    "SELECT " + ", ".join(cols) + " FROM main.archive_rows a JOIN main.archive_dims dk ON dk.id = a.kind"
                    " JOIN main.archive_dims ds ON ds.id = a.source" + dim_joins + arm2)
        meta = META
        meta_cols = [x for x, c in zip(cols, COLS) if c in meta]
        meta_hot = [x for x, c in zip(hot if src != "temp.records" else list(COLS), COLS) if c in meta]
        con.execute("DROP VIEW IF EXISTS temp.records_meta_all")
        # Keep the general view unconstrained for event, league and player lookups.
        # SQLite 3.45 and 3.46 otherwise choose arch_segs_league on a 256-key IN
        # lookup and visit every offer. Only the identity view pins the cold indexes.
        def meta_sql(rows_hint="", segments=arm2_meta):
            return ("SELECT " + ", ".join(meta_hot) + f" FROM {src} UNION ALL "
                    "SELECT " + ", ".join(meta_cols) + " FROM main.archive_rows a" + rows_hint +
                    " JOIN main.archive_dims dk ON dk.id = a.kind JOIN main.archive_dims ds ON ds.id = a.source"
                    + dim_joins + segments)

        con.execute("CREATE TEMP VIEW records_meta_all AS " + meta_sql())
        con.execute("DROP VIEW IF EXISTS temp.records_meta_all_keys")
        indexes = {r[0] for r in con.execute(
            "SELECT name FROM main.sqlite_master WHERE type='index' AND name IN "
            "('archive_rows_ident','arch_segs_ident','arch_revs_seg')")}
        hints = " INDEXED BY archive_rows_ident" if "archive_rows_ident" in indexes else ""
        segs = arm2_keys if {"arch_segs_ident", "arch_revs_seg"} <= indexes else arm2_meta
        con.execute("CREATE TEMP VIEW records_meta_all_keys AS " + meta_sql(hints, segs))
        return True
    except sqlite3.Error:
        return False


def _locate(con, rids):
    """{rid: (file id, line number)} for the archived rids among `rids` (index lookups only, no file read)."""
    where = {}
    for i in range(0, len(rids), 900):
        part = rids[i:i + 900]
        q = ",".join("?" * len(part))
        if _has2(con):
            for rid, fid, ln in con.execute(f"SELECT r.rid, g.file, r.ln FROM arch_revs r JOIN arch_segs g ON g.id = r.seg "
                                            f"WHERE r.rid IN ({q})", part):
                where[rid] = (fid, ln)
        if _has_tables(con):
            for rid, fid, ln in con.execute(f"SELECT rid, file, ln FROM archive_rows WHERE rid IN ({q})", part):
                where[rid] = (fid, ln)
    return where


def stream_payloads(con, rids, *, field="payload", deadline=None):
    """Archived rows among `rids` -> (rid, requested field, default payload JSON text), the same payload records_all returns, one file at a time
    and STREAMED: lzma line by line up to the last wanted line of each file, never through the shared FILES LRU.

    arbfresh-1130: the books sink's withdrawal check reads each game's current offers per platform. An NFL game is listed
    a week ahead, so most of its withdrawn identities are archived, one archive file per day (~8 MB of lines each, all
    games of that day). Through records_all every call decoded those files into the LRU (32 MB + a ~16 MB load
    transient): measured on a live-shaped synthetic NFL slate the sink alone took the books job from 37 to 123 MB, over
    its 108 MB cap, and the job was killed every ~19 min. Here memory is one line plus the lzma decoder whatever the
    file size; rids that are not archived are simply not returned (the caller reads them from the hot table)."""
    rids = list(rids)
    if not rids or not (_has2(con) or _has_tables(con)):
        return
    where = _locate(con, rids)
    if not where:
        return
    by_file = {}
    for rid, (fid, ln) in where.items():
        by_file.setdefault(fid, {})[ln] = rid
    base = Path(con.execute("PRAGMA database_list").fetchone()[2]).parent / "archive" / "records"
    for fid in sorted(by_file):
        want = by_file[fid]
        row = con.execute("SELECT file FROM main.archive_files WHERE id = ?", (fid,)).fetchone()
        if row is None:
            raise sqlite3.DatabaseError(f"archive file id {fid} not in the manifest")
        last = max(want)
        with lzma.open(base / row[0], "rb") as f:
            for i, raw in enumerate(f):
                if deadline is not None and i % 64 == 0 and time.monotonic() >= deadline:
                    raise TimeoutError("archive read budget")
                rid = want.get(i)
                if rid is not None:
                    yield rid, json.loads(raw)[field]
                if i >= last:
                    break


def fetch_order(con, rids, batch=400):
    """rids -> batches for `SELECT * FROM records_all WHERE rid IN (...)`: hot rids first, then archived rids grouped by
    their file (in line order), so a selection spanning many archived rows decodes each file once."""
    rids = list(rids)
    if not rids:
        return []
    where = _locate(con, rids)
    hot = [r for r in rids if r not in where]
    arch = sorted((r for r in rids if r in where), key=lambda r: where[r])
    out = [hot[i:i + batch] for i in range(0, len(hot), batch)]
    cur, cur_f = [], None
    for r in arch:
        f = where[r][0]
        if cur and (f != cur_f or len(cur) >= batch):
            out.append(cur)
            cur = []
        cur.append(r)
        cur_f = f
    if cur:
        out.append(cur)
    return out


def _heads(head):
    """Every (kind, source, source_key) a record-id head 'kind:source:source_key' can stand for. A source may itself
    contain ':' ('oddsapi:fanduel', 'oddspapi:draftkings'), so each split point is tried - the plain one first; the
    index query then confirms the exact identity (bug sweep 2026-11-06 #31)."""
    kind, sep, rest = head.partition(":")
    if not sep:
        return []
    cuts = [i for i, ch in enumerate(rest) if ch == ":"]
    return [(kind, rest[:i], rest[i + 1:]) for i in cuts]


def row_by_record_id(con, record_id):
    """The archived row (records_all columns) for one record id, through the identity index - never a scan."""
    rid = _archived_rid(con, record_id)
    if rid is None:
        return None
    return con.execute("SELECT * FROM records_all WHERE rid = ?", (rid,)).fetchone()


def identity_by_record_id(con, record_id):
    """(kind, source, source_key) of one ARCHIVED record id - the same index lookups as row_by_record_id, then the
    metadata view (records_meta_all), so no archive file is read or decoded (results / ledger links of archived offer
    revisions, 2026-11-08: one file decode per revision). None when the id is not archived."""
    rid = _archived_rid(con, record_id)
    if rid is None:
        return None
    return con.execute("SELECT kind, source, source_key FROM records_meta_all WHERE rid = ?", (rid,)).fetchone()


def identities_by_record_id(con, record_ids):
    """Exact archived identities in bounded batches, without decoding archive files.

    Match the scalar reader's precedence: ordinary v1, ordinary v2, explicit
    v1 record id, then explicit v2 record id. Each normal head is confirmed by
    the archive indexes; parsing an id alone never establishes an identity.
    """
    if not _has_tables(con):
        return {}
    has2 = _has2(con)
    out = {}
    ids = list(dict.fromkeys(r for r in record_ids if r))
    for start in range(0, len(ids), 100):
        batch = ids[start:start + 100]
        candidates = []
        for pos, rid in enumerate(batch):
            parts = str(rid).rsplit(':', 2)
            if len(parts) != 3 or not parts[1].startswith('r') or not parts[1][1:].isdigit():
                continue
            for rank, head in enumerate(_heads(parts[0])):
                candidates.append((pos, rank, *head, int(parts[1][1:]), parts[2]))
        # A colon-rich source may have many possible heads. Bound those too,
        # staying below SQLite's conservative 999-bind limit.
        for version in (1, 2) if has2 else (1,):
            for offset in range(0, len(candidates), 100):
                rows = candidates[offset:offset + 100]
                if version == 2:
                    numeric = []
                    for row in rows:
                        try:
                            value = int(row[-1], 16)
                        except ValueError:
                            continue
                        numeric.append((*row[:-1], value))
                    rows = numeric
                if not rows:
                    continue
                values = ','.join('(?,?,?,?,?,?,?)' for _ in rows)
                prefix = 'WITH wanted(pos,rank,kind,source,skey,revision,hash) AS (VALUES ' + values + ') '
                if version == 1:
                    query = ("SELECT w.pos,w.rank,dk.v,ds.v,a.source_key FROM wanted w "
                             "JOIN archive_dims dk ON dk.v=w.kind JOIN archive_dims ds ON ds.v=w.source "
                             "JOIN archive_rows a ON a.source=ds.id AND a.source_key=w.skey "
                             "AND a.revision=w.revision AND a.kind=dk.id AND a.h10=w.hash "
                             "WHERE a.rid_text IS NULL ORDER BY w.pos,w.rank")
                else:
                    query = ("SELECT w.pos,w.rank,dk.v,ds.v,g.source_key FROM wanted w "
                             "JOIN archive_dims dk ON dk.v=w.kind JOIN archive_dims ds ON ds.v=w.source "
                             "JOIN arch_segs g ON g.source=ds.id AND g.source_key=w.skey AND g.kind=dk.id "
                             "JOIN arch_revs r ON r.seg=g.id AND r.revision=w.revision AND r.h=w.hash "
                             "LEFT JOIN arch_text t ON t.rid=r.rid WHERE t.record_id IS NULL "
                             "ORDER BY w.pos,w.rank")
                for pos, rank, kind, source, skey in con.execute(prefix + query, [x for row in rows for x in row]):
                    out.setdefault(batch[pos], {'kind': kind, 'source': source, 'source_key': skey})
        for version in (1, 2) if has2 else (1,):
            missing = [rid for rid in batch if rid not in out]
            if not missing:
                break
            marks = ','.join('?' for _ in missing)
            if version == 1:
                query = ("SELECT a.rid_text,dk.v,ds.v,a.source_key FROM archive_rows a "
                         "JOIN archive_dims dk ON dk.id=a.kind JOIN archive_dims ds ON ds.id=a.source "
                         f"WHERE a.rid_text IN ({marks})")
            else:
                query = ("SELECT t.record_id,dk.v,ds.v,g.source_key FROM arch_text t "
                         "JOIN arch_revs r ON r.rid=t.rid JOIN arch_segs g ON g.id=r.seg "
                         "JOIN archive_dims dk ON dk.id=g.kind JOIN archive_dims ds ON ds.id=g.source "
                         f"WHERE t.record_id IN ({marks})")
            for rid, kind, source, skey in con.execute(query, missing):
                out.setdefault(rid, {'kind': kind, 'source': source, 'source_key': skey})
    return out


def _archived_rid(con, record_id):
    if not record_id or not _has_tables(con):
        return None
    rid = None
    parts = str(record_id).rsplit(":", 2)
    ok = len(parts) == 3 and parts[1][:1] == "r" and parts[1][1:].isdigit()
    heads = _heads(parts[0]) if ok else []
    for head in heads:
        row = con.execute("SELECT a.rid FROM archive_rows a JOIN archive_dims dk ON dk.id = a.kind "
                          "JOIN archive_dims ds ON ds.id = a.source WHERE dk.v = ? AND ds.v = ? AND "
                          "a.source_key = ? AND a.revision = ? AND a.h10 = ? AND a.rid_text IS NULL",
                          (head[0], head[1], head[2], int(parts[1][1:]), parts[2])).fetchone()
        if row:
            rid = row[0]
            break
    if rid is None and heads and _has2(con):
        try:
            h = int(parts[2], 16)
        except ValueError:
            h = None
        for head in heads if h is not None else ():
            row = con.execute("SELECT r.rid FROM arch_segs g JOIN arch_revs r ON r.seg = g.id JOIN archive_dims dk ON "
                              "dk.id = g.kind JOIN archive_dims ds ON ds.id = g.source LEFT JOIN arch_text t ON "
                              "t.rid = r.rid WHERE dk.v = ? AND ds.v = ? AND g.source_key = ? AND r.revision = ? AND "
                              "r.h = ? AND t.record_id IS NULL",
                              (head[0], head[1], head[2], int(parts[1][1:]), h)).fetchone()
            if row:
                rid = row[0]
                break
    if rid is None:
        row = con.execute("SELECT rid FROM archive_rows WHERE rid_text = ?", (record_id,)).fetchone()
        rid = row[0] if row else None
    if rid is None and _has2(con):
        row = con.execute("SELECT rid FROM arch_text WHERE record_id = ?", (record_id,)).fetchone()
        rid = row[0] if row else None
    return rid


def identity_tail(con, kind, source, source_key):
    """(max archived revision, its content_hash) for one identity, or None - store.put uses it so a returning offer
    continues its revision numbers (record ids never collide with archived ones)."""
    if not _has_tables(con):
        return None
    row = con.execute("SELECT a.revision, a.file, a.ln FROM archive_rows a JOIN archive_dims dk ON dk.id = a.kind "
                      "JOIN archive_dims ds ON ds.id = a.source WHERE dk.v = ? AND ds.v = ? AND a.source_key = ? "
                      "ORDER BY a.revision DESC LIMIT 1", (kind, source, source_key)).fetchone()
    if _has2(con):
        r2 = con.execute("SELECT r.revision, g.file, r.ln FROM arch_segs g JOIN arch_revs r ON r.seg = g.id JOIN "
                         "archive_dims dk ON dk.id = g.kind JOIN archive_dims ds ON ds.id = g.source WHERE dk.v = ? AND "
                         "ds.v = ? AND g.source_key = ? ORDER BY r.revision DESC LIMIT 1",
                         (kind, source, source_key)).fetchone()
        if r2 is not None and (row is None or r2[0] > row[0]):
            row = r2
    if row is None:
        return None
    path = con.execute("PRAGMA database_list").fetchone()[2]
    names = {}

    def name_of(fid):
        return con.execute("SELECT file FROM archive_files WHERE id = ?", (fid,)).fetchone()[0]
    rows = FILES.rows(path, row[1], name_of)
    return row[0], rows[row[2]]["content_hash"]


# -------------------------------------------------------------------------------------------------- archive pass
_STEP_HOOK = None


def _step(name, **kw):
    if _STEP_HOOK:
        _STEP_HOOK(name, **kw)


def _fsync(path):
    try:
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _line(row):
    keys = row.keys()
    d = {c: (row[c] if c in keys else (0 if c == "late" else None)) for c in COLS}
    p = d["payload"]
    d["payload"] = zlib.decompress(p).decode("utf-8") if isinstance(p, (bytes, bytearray)) else p
    return json.dumps(d, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _read_file(path):
    """-> (rows, sha256 over the lines, [rids], [content hashes re-derived from payloads OK?])"""
    h = hashlib.sha256()
    rids, n = [], 0
    with lzma.open(path, "rb") as f:
        for raw in f.read().split(b"\n"):
            if not raw:
                continue
            h.update(raw + b"\n")
            d = json.loads(raw)
            rids.append(d["rid"])
            n += 1
    return n, h.hexdigest(), rids


def _speed_on():
    """SPORTS_ARCHIVE_SPEED_1217 (default on): the same file, index rows and checks with fewer passes over the same
    bytes. 0 = as before."""
    return os.environ.get("SPORTS_ARCHIVE_SPEED_1217", "1").strip().lower() in ("1", "true", "yes", "on")


def _read_checked(path):
    """_read_file and the payload check of every line in ONE decompression -> (rows, sha256, [rids], [refused rids]),
    one line in memory at a time."""
    h, rids, bad, n = hashlib.sha256(), [], [], 0
    with lzma.open(path, "rb") as f:
        for raw in f:
            raw = raw[:-1] if raw.endswith(b"\n") else raw
            if not raw:
                continue
            h.update(raw + b"\n")
            d = json.loads(raw)
            rids.append(d["rid"])
            n += 1
            if not _payload_ok(d):
                bad.append(d.get("rid"))
    return n, h.hexdigest(), rids, bad


def _recheck_digest(path):
    """Recheck previously parsed canonical JSONL in bounded blocks, including every newline."""
    h, n = hashlib.sha256(), 0
    with lzma.open(path, "rb") as f:
        for chunk in iter(lambda: f.read(256 * 1024), b""):
            h.update(chunk)
            n += chunk.count(b"\n")
    return n, h.hexdigest()


def _read_digest(path):
    """(rows, sha256) as _read_file counts and hashes them. The bytes are proven by the hash, so no line is parsed."""
    h, n = hashlib.sha256(), 0
    with lzma.open(path, "rb") as f:
        for raw in f:
            raw = raw[:-1] if raw.endswith(b"\n") else raw
            if raw:
                h.update(raw + b"\n")
                n += 1
    return n, h.hexdigest()


_OFFER_KEYS = None


def _offer_hash(p):
    """OfferSnapshot content hash straight from a stored payload dict, or None when the payload does not have exactly
    the fields to_dict writes today (then only the full round trip through the record can judge it)."""
    global _OFFER_KEYS
    from dataclasses import fields
    from .contracts import schema
    if _OFFER_KEYS is None:
        _OFFER_KEYS = ({f.name for f in fields(schema.OfferSnapshot)} | {"kind"},
                       {f.name for f in fields(schema.SideQuote)})
    keys, side_keys = _OFFER_KEYS
    if p.get("kind") != "offer" or p.keys() != keys or not isinstance(p["sides"], list):
        return None
    if any(not isinstance(s, dict) or s.keys() != side_keys for s in p["sides"]):
        return None
    d = {k: v for k, v in p.items() if k not in schema.OfferSnapshot.HASH_EXCLUDE}
    d["sides"] = [{k: v for k, v in s.items() if k not in ("bid_size", "ask_size")} for s in p["sides"]]
    return hashlib.sha256(schema._canon(d).encode("utf-8")).hexdigest()[:32]


def _payload_ok(d):
    """The archived payload still describes the record its hash names (no silent corruption / truncation)."""
    from .contracts import from_dict
    if _speed_on():
        try:
            if _offer_hash(json.loads(d["payload"])) == str(d["content_hash"]).split("~", 1)[0]:
                return True                             # every other case is judged by the full check below
        except Exception:                               # noqa: BLE001
            pass
    try:
        return from_dict(json.loads(d["payload"])).content_hash() == str(d["content_hash"]).split("~", 1)[0]
    except Exception:                                   # noqa: BLE001
        return False


def _dim(con, cache, v):
    if v is None:
        return None
    i = cache.get(v)
    if i is None:
        con.execute("INSERT OR IGNORE INTO archive_dims (v) VALUES (?)", (v,))
        i = cache[v] = con.execute("SELECT id FROM archive_dims WHERE v = ?", (v,)).fetchone()[0]
    return i


# 2026-11-18: the former candidates query (a GROUP BY over records_ident_rev joined back through records_league) read
# the TABLE ROW (payload pages) of every hot offer revision twice - ~1.7x the store on a synthetic copy - so on the
# 14.8 GB store it ran 1,200-1,800+ s and every pass since at least 2026-11-16 broke out before its first part
# (archive data flat at 344 MB, canonical 10.8 -> 14.8 GB). The window form reads only records_offer_seen (covering:
# rid, league, source, source_key, revision and the three sighting times) - same rows, same order (plan_probe.py).
CANDIDATES_SQL = (
    "SELECT rid, league, substr(seen, 1, 10) AS day FROM (SELECT rid, league, source, source_key, revision, "
    "MAX(COALESCE(last_seen_at, observed_at, known_at)) OVER (PARTITION BY source, source_key) AS seen "
    "FROM records INDEXED BY records_offer_seen WHERE kind = 'offer') WHERE seen < ? "
    "ORDER BY league, day, source, source_key, revision LIMIT ?")
CANDIDATES_SQL_OLD = (
    "WITH ident AS (SELECT source, source_key, MAX(COALESCE(last_seen_at, observed_at, known_at)) AS seen "
    "FROM records WHERE kind = 'offer' GROUP BY source, source_key HAVING seen < ?) "
    "SELECT r.rid, r.league, substr(i.seen, 1, 10) AS day FROM records r JOIN ident i "
    "ON r.source = i.source AND r.source_key = i.source_key WHERE r.kind = 'offer' ORDER BY r.league, day, "
    "r.source, r.source_key, r.revision LIMIT ?")


def candidates(con, now=None, max_rows=None):
    """[(league, day, [rids...])] cold offer rows grouped by league and the day of the identity's last sighting - at
    most max_rows rows (the first ones in league / day / identity order; None = all)."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(hours=AFTER_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
    lim = -1 if max_rows is None else int(max_rows)
    try:
        cur = con.execute(CANDIDATES_SQL, (cutoff, lim))
    except sqlite3.OperationalError as e:            # no records_offer_seen (store < migration 8) / no window functions
        if "interrupt" in str(e).lower():
            raise
        cur = con.execute(CANDIDATES_SQL_OLD, (cutoff, lim))
    parts = OrderedDict()
    for rid, league, day in cur:
        parts.setdefault((league or "-", day), []).append(rid)
    out = []
    for (league, day), rids in parts.items():
        for i in range(0, len(rids), PART_ROWS):
            out.append((league, day, rids[i:i + PART_ROWS]))
    return out


# drain-1119: the streaming candidate scan. The window query above sorts EVERY hot offer row (PARTITION BY source,
# source_key does not follow records_offer_seen's order) and sorts again for ORDER BY league, day - on a live-sized
# store (~9M offer rows) ~2.3 GB read + ~1.4 GB temp written per pass, and LIMIT cannot stop it early. The scan reads
# records_offer_seen in its OWN order (no sorter, no temp file), resumes from a saved key and stops at a row bound or
# the deadline - always at a segment boundary, so no identity is ever cut. An identity whose revisions span leagues
# (two places in that order) is detected by a records_ident count probe and judged on ALL its revisions.
SCAN_SQL = ("SELECT rid, source, league, source_key, COALESCE(last_seen_at, observed_at, known_at) FROM records "
            "INDEXED BY records_offer_seen WHERE kind = 'offer' AND {} ORDER BY source, league, source_key, late, revision")
# resume after (source, league, source_key) - three plain range queries in index order (a row-value comparison
# against a NULL league is NULL: it would skip or repeat the NULL-league segment)
SCAN_RESUME = (("source = ? AND league IS ? AND source_key > ?", lambda s, lg, sk: (s, lg, sk)),
               ("source = ? AND league > ?", lambda s, lg, sk: (s, lg)),
               ("source = ? AND league IS NOT NULL", lambda s, lg, sk: (s,)),
               ("source > ?", lambda s, lg, sk: (s,)))
SCAN_EMIT_ROWS = int(os.environ.get("SPORTS_ARCHIVE_SCAN_ROWS", str(40 * 5000)))   # cold rows per scan batch
SCAN_MAX_ROWS = int(os.environ.get("SPORTS_ARCHIVE_SCAN_MAX", "1000000"))          # rows read per scan batch
PENDING_MAX = 2 * SCAN_EMIT_ROWS          # cold rids held between batches (ints; ~10 MB at 400k)
# canonical-room 2026-12-22 (SPORTS_CANONICAL_ROOM_1222, default on; 0 = the pass as it was). Why: on Dec 22-23 every pass read the
# same first 1,000,000 index rows again (a few held rows pinned the resume key, so later sources waited) and a part took 17-30 s,
# most of it one-at-a-time page reads inside the write transaction. The files, the index rows and every check stay as they are.
ROOM_EMIT_ROWS = 25000                    # cold rows per scan batch: about five parts, so little is read twice after a stop
ROOM_SCAN_ROWS = 250000                   # rows read per scan batch
ROOM_HOLD_BATCHES = 4                     # a league's rest below one part waits at most this many batches (it holds the resume key)
ROOM_PRESET = 3                           # lzma level: a fifth of level 6's time and a third of its memory, ~14 B a row larger
ROOM_CACHE_KB = 65536                     # one part's changed pages (~45 MB) stay in memory; level 3 frees more than this adds
DISK_ROOM_WAL_PAGES = 25000               # ~100 MB WAL during pass (vs 4 MB default); closing TRUNCATE checkpoints at end
WARM_THREADS = int(os.environ.get("SPORTS_ARCHIVE_WARM_THREADS", "4"))   # 0 = no read-ahead
WARM_MAX_S = 15.0                         # a read-ahead slower than this is given up; the part goes on without it


def room_on():
    return os.environ.get("SPORTS_CANONICAL_ROOM_1222", "1").strip().lower() not in ("0", "false", "off", "no")


def disk_room_0101_on():
    """disk-room-0101 (SPORTS_DISK_ROOM_0101, default ON; "0" = exact prior behavior): unsticks multi-league cursor
    pinning in _drain_room, pre-builds arch_segs min/max_rev without UPDATE inside BEGIN IMMEDIATE, avoids per-part
    4 MB WAL autocheckpoints, skips started Polymarket games and skips duplicate quarantine INSERT OR IGNORE writes."""
    return os.environ.get("SPORTS_DISK_ROOM_0101", "1").strip().lower() not in ("0", "false", "off", "no")


def archive_batch_0101_on():
    """G5b part 2 (SPORTS_ARCHIVE_BATCH_0101, default ON; "0" = exact prior single-part commit + 6h sleep):
    batches up to SPORTS_ARCHIVE_BATCH_PARTS (default 1: several parts in one commit hold the write lock too long) verified 5,000-row archive files
    into one BEGIN IMMEDIATE commit (same verified-archive-before-delete protocol, no VACUUM) and lets the
    scheduler continue at the same cursor in the next free slot while more_pending is true."""
    return os.environ.get("SPORTS_ARCHIVE_BATCH_0101", "1").strip().lower() not in ("0", "false", "off", "no")


def _batch_parts():
    try:
        return max(1, min(8, int(os.environ.get("SPORTS_ARCHIVE_BATCH_PARTS", "1"))))
    except ValueError:
        return 1


CACHE_KB = int(os.environ.get("SPORTS_ARCHIVE_CACHE_KB", "32768"))   # pass connection page cache: index pages reused across deletes (measured 64 MB: -38 % reads, +79 MB)


def _scan_sql(cursor):
    """[(sql, args)] that read records_offer_seen from just after `cursor` (None = from the start) to the end."""
    if cursor is None:
        return [(SCAN_SQL.format("1"), ())]
    s, lg, sk = cursor
    out = []
    for cond, args in SCAN_RESUME:
        if lg is not None and cond == "source = ? AND league IS NOT NULL":
            continue                                    # only after the NULL-league segment (NULL sorts first)
        if lg is None and cond == "source = ? AND league > ?":
            continue
        out.append((SCAN_SQL.format(cond), args(s, lg, sk)))
    return out


def _ident_count(con, source, source_key):
    try:
        return con.execute("SELECT COUNT(*) FROM records INDEXED BY records_ident WHERE kind = 'offer' AND source = ? "
                           "AND source_key = ?", (source, source_key)).fetchone()[0]
    except sqlite3.OperationalError:                    # no such index (never dropped from the NBA / NFL store)
        return con.execute("SELECT COUNT(*) FROM records WHERE kind = 'offer' AND source = ? AND source_key = ?",
                           (source, source_key)).fetchone()[0]


def _ident_rows(con, source, source_key):
    """Every hot revision of one offer identity: (rid, league, newest sighting). Through records_ident - left to the
    planner, SQLite picked records_offer_seen (kind, source, ...) and walked the source's whole range per identity
    (measured: ~300 league-changing identities = 50 GB read in one scan batch)."""
    q = ("SELECT rid, league, COALESCE(last_seen_at, observed_at, known_at) FROM records {} WHERE kind = 'offer' AND "
         "source = ? AND source_key = ?")
    try:
        return con.execute(q.format("INDEXED BY records_ident"), (source, source_key)).fetchall()
    except sqlite3.OperationalError:
        return con.execute(q.format(""), (source, source_key)).fetchall()


def scan(con, cutoff, cursor=None, deadline=None, emit_rows=None, max_rows=None, emitted=None):
    """One bounded batch of the streaming candidate scan.
    -> {"rows": [(rid, league or "-", day)], "cursor": key of the last COMPLETE segment (None = lap finished),
        "scanned": rows read, "cold": cold rows found, "seconds"}.
    Stops after a complete segment once emit_rows cold rows were found, max_rows rows were read or the deadline
    passed. emitted: set of identities of league-changing identities already emitted in this pass (shared between
    batches, so the second segment of such an identity is not emitted twice)."""
    t0 = time.time()
    emit_rows = SCAN_EMIT_ROWS if emit_rows is None else emit_rows
    max_rows = SCAN_MAX_ROWS if max_rows is None else max_rows
    emitted = set() if emitted is None else emitted
    out = {"rows": [], "cursor": cursor, "scanned": 0, "cold": 0, "lap_done": False, "changers": 0}
    seg, seg_rows, seg_max = None, [], ""

    def close_segment():
        if seg is None or seg_max >= cutoff:            # hot: some revision seen inside the window
            return
        s, lg, sk = seg
        if _ident_count(con, s, sk) != len(seg_rows):   # revisions in another league: judge the WHOLE identity
            out["changers"] += 1
            if (s, sk) in emitted:
                return
            allr = _ident_rows(con, s, sk)
            mx = max((r[2] or "") for r in allr)
            if mx >= cutoff:
                return
            emitted.add((s, sk))
            out["rows"].extend((r[0], r[1] or "-", mx[:10]) for r in allr)
            out["cold"] += len(allr)
            return
        out["rows"].extend((rid, lg or "-", seg_max[:10]) for rid in seg_rows)
        out["cold"] += len(seg_rows)

    stop = False
    for sql, args in _scan_sql(cursor):
        cur = con.execute(sql, args)
        try:
            for rid, s, lg, sk, seen in cur:
                key = (s, lg, sk)
                if key != seg:
                    close_segment()
                    if seg is not None:
                        out["cursor"] = seg
                        if (len(out["rows"]) >= emit_rows or out["scanned"] >= max_rows or
                                (deadline is not None and time.time() > deadline)):
                            stop = True
                            break
                    seg, seg_rows, seg_max = key, [], ""
                out["scanned"] += 1
                seg_rows.append(rid)
                if seen and seen > seg_max:
                    seg_max = seen
        finally:
            cur.close()                                 # no statement stays open while parts write
        if stop:
            break
    if not stop:                                        # the end of the index: the last segment is complete
        close_segment()
        out["cursor"], out["lap_done"] = None, True
    out["seconds"] = round(time.time() - t0, 3)
    return out


def _state_path():
    return config.DATA_DIR / "archive" / "scan_state.json"


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, separators=(",", ":"), default=str), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path):
    try:
        v = json.loads(path.read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _kind_sql(kinds):
    for k in kinds:
        if k not in ("offer", "stat", "context"):        # constants only: they are written into the SQL text
            raise ValueError(f"kind {k!r} is never archived")
    return "kind = 'offer'" if tuple(kinds) == ("offer",) else "kind IN (" + ", ".join(f"'{k}'" for k in kinds) + ")"


def part_sql(kinds=("offer",)):
    """The part statements. NOT INDEXED (drain-1119): with "kind = 'offer'" SQLite chose the partial index
    records_feed_seen (kind=?) and walked EVERY hot offer entry per statement (~1.4 GB read per 5,000-row part on a
    live-sized store, ~930 MB of it inside the write transaction); NOT INDEXED forces rowid lookups of exactly these
    rids, whatever the planner's statistics say."""
    k = _kind_sql(kinds)
    return {"stat": "SELECT COUNT(*), TOTAL(rid), MAX(COALESCE(last_seen_at, '')), TOTAL(seen_count) FROM records "
                    f"NOT INDEXED WHERE rid IN (SELECT r FROM temp.arch_ids) AND {k}",
            "delete": f"DELETE FROM records NOT INDEXED WHERE rid IN (SELECT r FROM temp.arch_ids) AND {k}"}


REFUSED_MAX = 20000                                 # audit-1215 #57: refused rids remembered in scan_state.json
REFUSE_AFTER = 3                                    # passes that refused a row before later passes leave it hot


class PayloadRejected(RuntimeError):
    """audit-1215 #57: a part with rows whose payloads do not re-derive their content hash - a property of those rows,
    not a transient failure. `rids` names them; nothing is removed."""
    def __init__(self, msg, rids):
        super().__init__(msg)
        self.rids = tuple(rids)


_IDENT = "x.source = r.source AND x.source_key = r.source_key"
WARM_LOOKUPS = (                                    # every index of records: the entry of row r (a delete changes each of them)
    ("sqlite_autoindex_records_1", f"x.kind = r.kind AND {_IDENT} AND x.content_hash = r.content_hash"),
    ("records_rid", "x.record_id = r.record_id"),
    ("records_ident", f"x.kind = r.kind AND {_IDENT} AND x.revision = r.revision"),
    ("records_ident_rev", f"x.kind = r.kind AND {_IDENT} AND x.revision = r.revision"),
    ("records_event", "x.kind = r.kind AND x.event_id IS r.event_id AND x.known_at = r.known_at"),
    ("records_player", "x.kind = r.kind AND x.player_id IS r.player_id AND x.stat IS r.stat AND x.known_at = r.known_at"),
    ("records_league", "x.kind = r.kind AND x.league IS r.league AND x.known_at = r.known_at"),
    ("records_current", f"x.kind = r.kind AND {_IDENT} AND x.late = r.late AND x.revision = r.revision"),
    ("records_feed_seen", "x.kind = 'offer' AND x.platform IS r.platform AND "
                          "coalesce(x.last_seen_at, x.observed_at) IS coalesce(r.last_seen_at, r.observed_at)"),
    ("records_current_league", f"x.late = 0 AND x.kind = r.kind AND x.league IS r.league AND {_IDENT} AND x.revision = r.revision"),
    ("records_offer_seen", f"x.kind = 'offer' AND x.league IS r.league AND {_IDENT} AND x.late = r.late AND x.revision = r.revision"),
    ("records_current_stat", f"x.late = 0 AND x.kind = r.kind AND x.league IS r.league AND x.stat IS r.stat AND {_IDENT} "
                             "AND x.revision = r.revision"),
)


def warm_sql(con):
    """One statement that visits the table row and every index entry of the rids in temp.warm_ids."""
    have = {r[1] for r in con.execute("PRAGMA main.index_list(records)")}
    looks = "".join(f", TOTAL(EXISTS(SELECT 1 FROM main.records x INDEXED BY {name} WHERE {cond}))"
                    for name, cond in WARM_LOOKUPS if name in have)
    return ("SELECT TOTAL(LENGTH(r.payload))" + looks +
            " FROM temp.warm_ids w CROSS JOIN main.records r NOT INDEXED ON r.rid = w.r")


def _warm_chunk(path, rids, until):
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
    try:
        con.execute("PRAGMA cache_size = -2000")
        con.set_progress_handler(lambda: 1 if time.monotonic() > until else 0, PROGRESS_OPS)
        con.execute("CREATE TEMP TABLE warm_ids (r INTEGER PRIMARY KEY)")
        con.executemany("INSERT INTO temp.warm_ids (r) VALUES (?)", ((r,) for r in rids))
        return con.execute(warm_sql(con)).fetchone()
    finally:
        con.close()


def _warm(con, rids):
    """Read the pages a part is about to change into the system's file cache, on a few read-only connections side by side and
    BEFORE the write transaction: its deletes then find them in memory, so the write lock is short. Advice only: it changes
    nothing, and any failure or a slow disk just leaves the reads to the part itself."""
    if WARM_THREADS <= 0 or not rids:
        return False
    try:
        from concurrent.futures import ThreadPoolExecutor
        path = con.execute("PRAGMA database_list").fetchone()[2]
        ids, until = sorted(rids), time.monotonic() + WARM_MAX_S
        n = -(-len(ids) // WARM_THREADS)
        with ThreadPoolExecutor(WARM_THREADS) as pool:
            for job in [pool.submit(_warm_chunk, path, ids[i:i + n], until) for i in range(0, len(ids), n)]:
                job.result()
        return True
    except Exception:                                   # noqa: BLE001
        return False


def warm2_on():
    """SPORTS_ARCHIVE_WARM2_0102=0: the archive index's own pages are read inside the write transaction, as before."""
    return os.environ.get("SPORTS_ARCHIVE_WARM2_0102", "1").strip().lower() not in ("0", "false", "off", "no")


WARM2_SQL = (                                       # where _write_index2_fast puts a row: a new segment has the highest id of its key
    "SELECT 1 FROM arch_revs WHERE rid = ?",
    "SELECT MAX(id) FROM arch_segs INDEXED BY arch_segs_ident WHERE source = ? AND source_key = ?",
    "SELECT MAX(id) FROM arch_segs INDEXED BY arch_segs_event WHERE event_id = ?",
    "SELECT MAX(id) FROM arch_segs INDEXED BY arch_segs_player WHERE player_id = ? AND stat = ?",
    "SELECT MAX(id) FROM arch_segs INDEXED BY arch_segs_league WHERE kind = ? AND league = ?",
)


def _warm2_keys(plan2, dims):
    """[(statement number, key)] of every place in the archive index that this part's rows go to. A name the index has not
    seen yet (no dim id) has no place yet."""
    get, seen = dims.get, set()
    out = [(0, (r[0],)) for seg in plan2[0] for r in seg[4]]
    for source_key, (kind, source, league, event, player, stat, _platform), *_ in plan2[0]:
        seen.update(((1, (get(source), source_key)), (2, (get(event),)), (3, (get(player), get(stat))), (4, (get(kind), get(league)))))
    out.extend(k for k in seen if None not in k[1])
    return sorted(out)


def _warm2_chunk(path, keys, until):
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
    try:
        con.execute("PRAGMA cache_size = -2000")
        for i, (n, key) in enumerate(keys):
            if not i % 64 and time.monotonic() > until:
                break
            con.execute(WARM2_SQL[n], key).fetchone()
    finally:
        con.close()


def _warm2(con, plan2, dims):
    """arch-warm-0102: _warm reads ahead only the pages of `records`. The part then also writes its rows into the archive's own
    index (28 million rows, another place for every row) and read those pages from the disk one by one while it held the write
    lock: live on Jan 2 2027 17 s a part of 2,500 rows, at under 2 s of processor time. Now they are read before the lock too.
    Advice only, as _warm: it changes nothing, and a failure leaves the reads to the part itself."""
    if WARM_THREADS <= 0 or plan2 is None or not warm2_on():
        return False
    try:
        from concurrent.futures import ThreadPoolExecutor
        path = con.execute("PRAGMA database_list").fetchone()[2]
        keys, until = _warm2_keys(plan2, dims), time.monotonic() + WARM_MAX_S
        n = max(1, -(-len(keys) // WARM_THREADS))
        with ThreadPoolExecutor(WARM_THREADS) as pool:
            for job in [pool.submit(_warm2_chunk, path, keys[i:i + n], until) for i in range(0, len(keys), n)]:
                job.result()
        return True
    except Exception:                                   # noqa: BLE001
        return False


def _usage():
    """(processor seconds, seconds spent waiting for a processor, MB read from the disk) of this process so far. Linux, else 0."""
    wait = read = 0.0
    try:
        with open("/proc/self/schedstat", encoding="ascii") as f:
            wait = int(f.read().split()[1]) / 1e9
        with open("/proc/self/io", encoding="ascii") as f:
            read = next(int(x.split()[1]) for x in f if x.startswith("read_bytes")) / 1e6
    except (OSError, ValueError, IndexError, StopIteration):
        pass
    return time.process_time(), wait, read


class _LockClock:
    """Where the seconds inside one write transaction go (admin ops, part_split_s: lock_<step>)."""
    def __init__(self):
        self.at, self.used, self.out = time.monotonic(), _usage(), {}

    def __call__(self, name):
        now = time.monotonic()
        self.out["lock_" + name] = now - self.at
        self.at = now

    def done(self):
        for k, a, b in zip(("lock_cpu", "lock_cpu_wait", "lock_read_mb"), self.used, _usage()):
            self.out[k] = b - a
        return self.out


def _archive_part(con, league, day, rids, now_s, kinds=("offer",), adir=None, label="offer", preset=6, warm=False):
    """Archive one part: exactly these rids (all of kind in `kinds`) into one verified file in adir (default: the
    NBA / NFL store's archive/records), manifest kind `label`, file name '<label>-<league>-<day>-<seq>.jsonl.xz'."""
    sql = part_sql(kinds)
    t_read = time.monotonic()
    adir = Path(adir) if adir is not None else archive_dir()
    adir.mkdir(parents=True, exist_ok=True)
    try:
        import shutil
        free = shutil.disk_usage(adir).free / 1e6
    except OSError:
        free = None
    if free is not None and free < DISK_FLOOR_MB:
        raise RuntimeError(f"disk free {free:.0f} MB < floor {DISK_FLOOR_MB:.0f} MB - archive postponed")
    seq = con.execute("SELECT COALESCE(MAX(seq) + 1, 0) FROM archive_files WHERE kind=? AND league IS ? AND day=?",
                      (label, league, day)).fetchone()[0]
    name = f"{label}-{league}-{day}-{seq:04d}.jsonl.xz"
    final, tmp = adir / name, adir / f".{name}.tmp"
    if warm:
        _warm(con, rids)
    con.execute("CREATE TEMP TABLE IF NOT EXISTS arch_ids (r INTEGER PRIMARY KEY)")
    con.execute("DELETE FROM temp.arch_ids")
    con.executemany("INSERT INTO temp.arch_ids (r) VALUES (?)", ((r,) for r in rids))
    stat = con.execute(sql["stat"]).fetchone()
    rows = con.execute("SELECT * FROM records WHERE rid IN (SELECT r FROM temp.arch_ids) "
                       "ORDER BY event_id, player_id, source, source_key, revision").fetchall()
    # event-clustered and identity-contiguous: an event's offers sit in few files, an identity's revisions are
    # adjacent (lzma sees the repeats)
    if len(rows) != len(rids):
        raise RuntimeError("archive candidates changed before the write")
    t_write = time.monotonic()
    h = hashlib.sha256()
    with lzma.open(tmp, "wb", preset=preset) as f:
        for r in rows:
            ln = _line(r) + b"\n"
            h.update(ln)
            f.write(ln)
    _fsync(tmp)
    digest = h.hexdigest()
    _step("written", tmp=tmp)
    t_check = time.monotonic()
    speed = _speed_on()
    n, d2, back, bad = _read_checked(tmp) if speed else (*_read_file(tmp), None)
    if n != len(rows) or d2 != digest or back != [r["rid"] for r in rows]:
        raise RuntimeError(f"archive {name} failed verification ({len(rows)} expected, {n} re-read)")
    if not speed:
        with lzma.open(tmp, "rb") as f:
            bad = [d.get("rid") for d in (json.loads(raw) for raw in f.read().split(b"\n") if raw) if not _payload_ok(d)]
    if bad:
        raise PayloadRejected(f"archive {name}: {len(bad)} payloads do not re-derive their content hash; nothing removed",
                              bad)
    os.replace(tmp, final)
    _fsync(adir)
    _step("renamed", final=final)
    n3, d3 = _read_digest(final) if speed else _read_file(final)[:2]
    if n3 != len(rows) or d3 != digest:
        raise RuntimeError(f"archive {name} re-read after the rename does not match; nothing removed")
    size = final.stat().st_size
    dims = {}
    fast_idx = disk_room_0101_on()
    plan2 = _prep_index2(con, rows, dims) if fast_idx else None
    t_ahead = time.monotonic()
    ahead = warm and _warm2(con, plan2, dims)
    t_move = time.monotonic()
    con.execute("BEGIN IMMEDIATE")
    t_lock, clock = time.monotonic(), _LockClock()
    try:
        again = con.execute(sql["stat"]).fetchone()
        if tuple(again) != tuple(stat):
            raise RuntimeError(f"rows of {name} changed during the archive; nothing removed")
        cur = con.execute("INSERT INTO archive_files (file, kind, league, day, seq, rows, sha256, bytes, min_rid, max_rid, "
                          "archived_at, version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          (name, label, league, day, seq, len(rows), digest, size, min(r["rid"] for r in rows),
                           max(r["rid"] for r in rows), now_s, VERSION))
        fid = cur.lastrowid
        _step("manifest", final=final)
        clock("recheck")
        if plan2 is not None:
            _write_index2_fast(con, plan2, fid, dims)
        else:
            _write_index2(con, rows, fid, dims)
        clock("index")
        cur = con.execute(sql["delete"])
        if cur.rowcount != len(rows):
            raise RuntimeError(f"delete of {name} touched {cur.rowcount} rows, expected {len(rows)}")
        _step("deleted", final=final)
        clock("delete")
        con.execute("COMMIT")
        clock("commit")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    end = time.monotonic()
    return {"file": name, "rows": len(rows), "bytes": size, "split_s": {
        "read": t_write - t_read, "write": t_check - t_write, "check": t_ahead - t_check, "move": end - t_move,
        **({"lock": end - t_lock, **clock.done()} if warm else {}), **({"ahead": t_move - t_ahead} if ahead else {})}}


_ORIG_ARCHIVE_PART = _archive_part


def _archive_parts_batch(con, specs, now_s, kinds=("offer",), adir=None, label="offer", preset=6, warm=False):
    """Archive 1..N parts (each <= PART_ROWS into its own verified .jsonl.xz file so the archive read LRU stays
    small) using ONE combined BEGIN IMMEDIATE commit (manifest + arch-2 index + sorted-rid DELETE).
    Preserves the exact verified-archive-before-delete and crash-safety invariants: every file is written,
    fsynced, hash+payload verified, atomically renamed, dir-fsynced, and re-read BEFORE BEGIN IMMEDIATE."""
    if len(specs) == 1:
        r = _archive_part(con, *specs[0], now_s, kinds=kinds, adir=adir, label=label, preset=preset, warm=warm)
        return [r], dict(r.get("split_s") or {})
    sql = part_sql(kinds)
    t_read = time.monotonic()
    adir = Path(adir) if adir is not None else archive_dir()
    adir.mkdir(parents=True, exist_ok=True)
    try:
        import shutil
        free = shutil.disk_usage(adir).free / 1e6
    except OSError:
        free = None
    if free is not None and free < DISK_FLOOR_MB:
        raise RuntimeError(f"disk free {free:.0f} MB < floor {DISK_FLOOR_MB:.0f} MB - archive postponed")
    all_rids = sorted(r for _, _, rids in specs for r in rids)
    if len(set(all_rids)) != len(all_rids):
        raise RuntimeError("duplicate rids in archive batch")
    if warm:
        _warm(con, all_rids)
    con.execute("CREATE TEMP TABLE IF NOT EXISTS arch_ids (r INTEGER PRIMARY KEY)")
    # Capture combined stat BEFORE reading/writing any file so any mutation during file write
    # or rename is caught inside BEGIN IMMEDIATE and aborts cleanly with 0 rows deleted.
    con.execute("DELETE FROM temp.arch_ids")
    con.executemany("INSERT INTO temp.arch_ids (r) VALUES (?)", ((r,) for r in all_rids))
    stat = con.execute(sql["stat"]).fetchone()
    next_seq = {}
    dims = {}
    speed = _speed_on()
    prepared = []
    write_s = check_s = 0.0
    for league, day, rids in specs:
        key = (league, day)
        if key not in next_seq:
            next_seq[key] = con.execute(
                "SELECT COALESCE(MAX(seq) + 1, 0) FROM archive_files WHERE kind=? AND league IS ? AND day=?",
                (label, league, day)).fetchone()[0]
        seq = next_seq[key]
        next_seq[key] = seq + 1
        name = f"{label}-{league}-{day}-{seq:04d}.jsonl.xz"
        final, tmp = adir / name, adir / f".{name}.tmp"
        con.execute("DELETE FROM temp.arch_ids")
        con.executemany("INSERT INTO temp.arch_ids (r) VALUES (?)", ((r,) for r in rids))
        rows = con.execute("SELECT * FROM records WHERE rid IN (SELECT r FROM temp.arch_ids) "
                           "ORDER BY event_id, player_id, source, source_key, revision").fetchall()
        if len(rows) != len(rids):
            raise RuntimeError("archive candidates changed before the write")
        tw0 = time.monotonic()
        h = hashlib.sha256()
        with lzma.open(tmp, "wb", preset=preset) as f:
            for r in rows:
                ln = _line(r) + b"\n"
                h.update(ln)
                f.write(ln)
        _fsync(tmp)
        digest = h.hexdigest()
        _step("written", tmp=tmp)
        tc0 = time.monotonic()
        write_s += tc0 - tw0
        n, d2, back, bad = _read_checked(tmp) if speed else (*_read_file(tmp), None)
        if n != len(rows) or d2 != digest or back != [r["rid"] for r in rows]:
            raise RuntimeError(f"archive {name} failed verification ({len(rows)} expected, {n} re-read)")
        if not speed:
            with lzma.open(tmp, "rb") as f:
                bad = [d.get("rid") for d in (json.loads(raw) for raw in f.read().split(b"\n") if raw) if not _payload_ok(d)]
        if bad:
            raise PayloadRejected(f"archive {name}: {len(bad)} payloads do not re-derive their content hash; nothing removed",
                                  bad)
        os.replace(tmp, final)
        _fsync(adir)
        _step("renamed", final=final)
        n3, d3 = _read_digest(final) if speed else _read_file(final)[:2]
        if n3 != len(rows) or d3 != digest:
            raise RuntimeError(f"archive {name} re-read after the rename does not match; nothing removed")
        size = final.stat().st_size
        plan2 = _prep_index2(con, rows, dims)
        check_s += time.monotonic() - tc0
        prepared.append({
            "name": name, "final": final, "league": league, "day": day, "seq": seq,
            "rows": len(rows), "digest": digest, "size": size,
            "min_rid": min(r["rid"] for r in rows), "max_rid": max(r["rid"] for r in rows),
            "plan2": plan2,
        })
    con.execute("DELETE FROM temp.arch_ids")
    con.executemany("INSERT INTO temp.arch_ids (r) VALUES (?)", ((r,) for r in all_rids))
    t_move = time.monotonic()
    read_s = max(0.0, t_move - t_read - write_s - check_s)
    con.execute("BEGIN IMMEDIATE")
    t_lock = time.monotonic()
    try:
        again = con.execute(sql["stat"]).fetchone()
        if tuple(again) != tuple(stat):
            raise RuntimeError("rows of archive batch changed during the archive; nothing removed")
        for p in prepared:
            cur = con.execute("INSERT INTO archive_files (file, kind, league, day, seq, rows, sha256, bytes, min_rid, max_rid, "
                              "archived_at, version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                              (p["name"], label, p["league"], p["day"], p["seq"], p["rows"], p["digest"], p["size"],
                               p["min_rid"], p["max_rid"], now_s, VERSION))
            fid = cur.lastrowid
            _step("manifest", final=p["final"])
            _write_index2_fast(con, p["plan2"], fid, dims)
        cur = con.execute(sql["delete"])
        if cur.rowcount != len(all_rids):
            raise RuntimeError(f"delete of archive batch touched {cur.rowcount} rows, expected {len(all_rids)}")
        _step("deleted", final=prepared[-1]["final"])
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    end = time.monotonic()
    split_s = {
        "read": read_s, "write": write_s, "check": check_s, "move": end - t_move,
        **({"lock": end - t_lock} if warm else {}),
    }
    results = [{"file": p["name"], "rows": p["rows"], "bytes": p["size"]} for p in prepared]
    return results, split_s


def _epoch(ts):
    try:
        return int(datetime.strptime(str(ts), TS).replace(tzinfo=timezone.utc).timestamp())
    except (TypeError, ValueError):
        return None


def _prep_index2(con, rows, dims):
    """Pre-compute arch-2 segments (with exact min_rev/max_rev), revision tuples, texts and existing dim IDs before
    BEGIN IMMEDIATE, eliminating per-segment UPDATE arch_segs and redundant dim lookups inside the write lock."""
    segs, texts = [], []
    seg_key, cur_revs, cur_min, cur_max = None, None, None, None
    need_dims = set()
    for i, r in enumerate(rows):
        dimv = tuple(r[c] for c in ("kind", "source", "league", "event_id", "player_id", "stat", "platform"))
        for v in dimv:
            if v is not None:
                need_dims.add(v)
        key = (r["source"], r["source_key"], dimv)
        rev = r["revision"]
        if key != seg_key:
            if cur_revs is not None:
                segs.append((seg_key[1], seg_key[2], cur_min, cur_max, cur_revs))
            seg_key, cur_revs, cur_min, cur_max = key, [], rev, rev
        else:
            if rev < cur_min:
                cur_min = rev
            if rev > cur_max:
                cur_max = rev
        h10 = str(r["content_hash"]).split("~", 1)[0][:10]
        try:
            hv = int(h10, 16) if len(h10) == 10 else None
        except ValueError:
            hv = None
        rebuilt = f"{r['kind']}:{r['source']}:{r['source_key']}:r{rev}:{h10}"
        ep = _epoch(r["known_at"])
        ok_id = hv is not None and rebuilt == r["record_id"]
        ok_t = ep is not None and datetime.fromtimestamp(ep, timezone.utc).strftime(TS) == r["known_at"]
        cur_revs.append((r["rid"], rev, hv if hv is not None else 0, ep if ep is not None else 0,
                         (r["late"] if "late" in r.keys() else 0) or 0, i))
        if not (ok_id and ok_t):
            texts.append((r["rid"], None if ok_id else r["record_id"], None if ok_t else r["known_at"]))
    if cur_revs is not None:
        segs.append((seg_key[1], seg_key[2], cur_min, cur_max, cur_revs))
    vals = list(need_dims)
    for j in range(0, len(vals), 400):
        chunk = vals[j:j + 400]
        for row in con.execute(f"SELECT v, id FROM archive_dims WHERE v IN ({','.join('?' * len(chunk))})", chunk):
            dims[row[0]] = row[1]
    return segs, texts


def _write_index2_fast(con, plan2, fid, dims):
    segs, texts = plan2
    revs = []
    for source_key, dimv, min_rev, max_rev, seg_revs in segs:
        cur = con.execute("INSERT INTO arch_segs (kind, source, source_key, league, event_id, player_id, stat, "
                          "platform, file, min_rev, max_rev) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (_dim(con, dims, dimv[0]), _dim(con, dims, dimv[1]), source_key,
                           _dim(con, dims, dimv[2]), _dim(con, dims, dimv[3]), _dim(con, dims, dimv[4]),
                           _dim(con, dims, dimv[5]), _dim(con, dims, dimv[6]), fid, min_rev, max_rev))
        seg_id = cur.lastrowid
        for rid, rev, hv, ep, late, ln in seg_revs:
            revs.append((rid, seg_id, rev, hv, ep, late, ln))
    con.executemany("INSERT INTO arch_revs (rid, seg, revision, h, known, late, ln) VALUES (?,?,?,?,?,?,?)", revs)
    if texts:
        con.executemany("INSERT INTO arch_text (rid, record_id, known_at) VALUES (?,?,?)", texts)


def _write_index2(con, rows, fid, dims):
    """arch-2 index rows for one file (inside the archive transaction): a SEGMENT per run of one identity with the
    same dims, a tiny row per revision. Anything that would not rebuild exactly (record id, known_at text) is kept
    verbatim in arch_text - the view returns the original value either way."""
    seg_key, seg_id, seg_rows = None, None, []
    revs, texts = [], []

    def close_seg():
        if seg_id is not None:
            con.execute("UPDATE arch_segs SET min_rev = ?, max_rev = ? WHERE id = ?",
                        (min(seg_rows), max(seg_rows), seg_id))
    for i, r in enumerate(rows):
        dimv = tuple(r[c] for c in ("kind", "source", "league", "event_id", "player_id", "stat", "platform"))
        key = (r["source"], r["source_key"], dimv)
        if key != seg_key:
            close_seg()
            cur = con.execute("INSERT INTO arch_segs (kind, source, source_key, league, event_id, player_id, stat, "
                              "platform, file, min_rev, max_rev) VALUES (?,?,?,?,?,?,?,?,?,0,0)",
                              (_dim(con, dims, r["kind"]), _dim(con, dims, r["source"]), r["source_key"],
                               _dim(con, dims, r["league"]), _dim(con, dims, r["event_id"]),
                               _dim(con, dims, r["player_id"]), _dim(con, dims, r["stat"]),
                               _dim(con, dims, r["platform"]), fid))
            seg_key, seg_id, seg_rows = key, cur.lastrowid, []
        seg_rows.append(r["revision"])
        h10 = str(r["content_hash"]).split("~", 1)[0][:10]
        try:
            hv = int(h10, 16) if len(h10) == 10 else None
        except ValueError:
            hv = None
        rebuilt = f"{r['kind']}:{r['source']}:{r['source_key']}:r{r['revision']}:{h10}"
        ep = _epoch(r["known_at"])
        ok_id = hv is not None and rebuilt == r["record_id"]
        ok_t = ep is not None and datetime.fromtimestamp(ep, timezone.utc).strftime(TS) == r["known_at"]
        revs.append((r["rid"], seg_id, r["revision"], hv if hv is not None else 0, ep if ep is not None else 0,
                     (r["late"] if "late" in r.keys() else 0) or 0, i))
        if not (ok_id and ok_t):
            texts.append((r["rid"], None if ok_id else r["record_id"], None if ok_t else r["known_at"]))
    close_seg()
    con.executemany("INSERT INTO arch_revs (rid, seg, revision, h, known, late, ln) VALUES (?,?,?,?,?,?,?)", revs)
    if texts:
        con.executemany("INSERT INTO arch_text (rid, record_id, known_at) VALUES (?,?,?)", texts)


def _remove_stale_tmp(adir=None):
    n = 0
    d = Path(adir) if adir is not None else archive_dir()
    if d.exists():
        for f in d.glob(".*.tmp"):
            try:
                f.unlink()
                n += 1
            except OSError:
                pass
    return n


def _remove_orphans(con, adir=None, label="offer"):
    """Final files without a manifest row (a crash between rename and commit): their rows are still hot - redone."""
    d = Path(adir) if adir is not None else archive_dir()
    if not d.exists():
        return 0
    listed = {r[0] for r in con.execute("SELECT file FROM archive_files")}
    n = 0
    for f in d.glob(f"{label}-*.jsonl.xz"):
        if f.name not in listed:
            f.unlink()
            n += 1
    return n


LAST_PASS = "last_pass.json"                           # admin ops: how far the latest pass got (even a killed one)


def _write_last_pass(out, t0, finished, prog=None):
    """The pass's own result without the file list, written after every stage, after every part and at the end: a pass that is killed
    (cap / timeout) or interrupted still says where it stopped. A record only - never a reason for the pass to fail."""
    try:
        d = archive_dir()
        d.mkdir(parents=True, exist_ok=True)
        rec = {k: v for k, v in out.items() if k != "parts"}
        rec.pop("progress", None)
        if prog:                                        # drain-1119: the pass's progress numbers (rows moved, scan
            rec.update({k: v for k, v in prog.items() if k not in ("parts", "started_at", "finished", "took_s")})
            rec["started_utc"] = prog.get("started_at")  # seconds, per-part times, cursor, remaining estimate)
        rec.update(parts_done=len(out["parts"]), started_at=round(t0), written_at=round(time.time()),
                   pid=os.getpid(), finished=finished)
        tmp = d / f".{LAST_PASS}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(rec, default=str), encoding="utf-8")
        os.replace(tmp, d / LAST_PASS)
    except Exception:                                   # noqa: BLE001
        pass


def last_pass(max_bytes=65536):
    """The record above for admin ops; None when no pass has written one or it cannot be read."""
    try:
        path = archive_dir() / LAST_PASS
        if path.stat().st_size > max_bytes:
            return None
        got = json.loads(path.read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else None
    except (OSError, ValueError):
        return None


def _has_scan_index(con):
    try:
        return con.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='records_offer_seen'").fetchone() \
            is not None
    except sqlite3.Error:
        return False


def _cursor_of(v):
    return tuple(v) if isinstance(v, (list, tuple)) and len(v) == 3 else None


def run_pass(con=None, now=None, max_parts=None, time_budget_s=1200):
    """One bounded pass. time_budget_s covers the WHOLE pass (setup + candidate scans + parts): scan batches and parts
    alternate until the budget is spent - no scan batch runs past the budget, no part starts when the slowest part so
    far would not end inside it (so the canonical lock is held at most budget + one part), and the closing WAL
    checkpoint waits at most 5 s for readers. max_parts (None = no cap) bounds the parts of one pass.
    Progress is written to archive/last_pass.json after every part (ops reads it; a killed pass still shows what it
    moved) and the scan's resume key to archive/scan_state.json."""
    from . import store
    own = con is None
    con = con or store.connect()
    con.isolation_level = None
    room = room_on()
    disk0101 = room and disk_room_0101_on()
    old_wal_auto = None
    try:
        con.execute(f"PRAGMA cache_size = -{max(CACHE_KB, ROOM_CACHE_KB) if room else CACHE_KB}")
        if disk0101:
            row = con.execute("PRAGMA wal_autocheckpoint").fetchone()
            old_wal_auto = int(row[0]) if row else None
            con.execute(f"PRAGMA wal_autocheckpoint = {DISK_ROOM_WAL_PAGES}")
    except sqlite3.Error:
        pass
    out = {"at": None, "parts": [], "rows": 0, "bytes": 0, "error": None, "stages": []}
    t0 = time.time()
    deadline = t0 + time_budget_s
    prog = {"started_at": datetime.now(timezone.utc).strftime(TS), "budget_s": time_budget_s, "finished": False,
            "rows_moved": 0, "parts": 0, "bytes": 0, "scan_s": 0.0, "scan_batches": 0, "rows_scanned": 0,
            "cold_rows_found": 0, "part_s_max": None, "part_s_mean": None, "part_rows_min": None,
            "part_rows_max": None, "stopped": None, "error": None}
    part_s = []
    state = {}

    def stage(name):
        out["stages"].append((name, round(time.time() - t0, 1)))
        _write_last_pass(out, t0, False, prog)

    _write_last_pass(out, t0, False, prog)

    def save(final=False):
        prog["part_s_max"] = round(max(part_s), 2) if part_s else None
        prog["part_s_mean"] = round(sum(part_s) / len(part_s), 2) if part_s else None
        try:
            if state:
                _write_json(_state_path(), state)
            if final:
                prog["finished"] = True
                prog["finished_at"] = datetime.now(timezone.utc).strftime(TS)
                try:
                    prog["freelist_pages"] = con.execute("PRAGMA freelist_count").fetchone()[0]
                    prog["page_count"] = con.execute("PRAGMA page_count").fetchone()[0]
                    if room:                            # rows ever kept in quarantine: one index seek, not a count
                        prog["quarantine_rows"] = con.execute("SELECT MAX(qid) FROM quarantine").fetchone()[0] or 0
                except sqlite3.Error:
                    pass
        except OSError:                                 # progress files never fail a pass
            pass
        _write_last_pass(out, t0, final, prog)          # admin ops (archive_dir()/last_pass.json); never raises

    def do_part(league, day, rids):
        tp = time.time()
        r = _archive_part(con, league, day, rids, out["at"], **({"preset": ROOM_PRESET, "warm": True} if room else {}))
        part_s.append(time.time() - tp)
        split = prog.setdefault("part_split_s", {})     # admin ops: seconds of all parts by step
        for k, v in (r.get("split_s") or {}).items():
            split[k] = round(split.get(k, 0.0) + v, 2)
        out["parts"].append(r["file"])
        out["rows"] += r["rows"]
        out["bytes"] += r["bytes"]
        prog.update(rows_moved=out["rows"], parts=len(out["parts"]), bytes=out["bytes"])
        prog["part_rows_min"] = min(prog["part_rows_min"] or r["rows"], r["rows"])
        prog["part_rows_max"] = max(prog["part_rows_max"] or 0, r["rows"])
        return part_s[-1]

    def do_batch(specs):
        tp = time.time()
        results, split_s = _archive_parts_batch(
            con, specs, out["at"], **({"preset": ROOM_PRESET, "warm": True} if room else {}))
        elapsed = time.time() - tp
        per = elapsed / max(1, len(results))
        for _ in results:
            part_s.append(per)
        split = prog.setdefault("part_split_s", {})
        for k, v in split_s.items():
            split[k] = round(split.get(k, 0.0) + v, 2)
        for r in results:
            out["parts"].append(r["file"])
            out["rows"] += r["rows"]
            out["bytes"] += r["bytes"]
            prog["part_rows_min"] = min(prog["part_rows_min"] or r["rows"], r["rows"])
            prog["part_rows_max"] = max(prog["part_rows_max"] or 0, r["rows"])
        prog.update(rows_moved=out["rows"], parts=len(out["parts"]), bytes=out["bytes"])
        prog["batches"] = prog.get("batches", 0) + 1
        return elapsed

    try:
        ensure_schema(con)
        install(con)
        now = now or datetime.now(timezone.utc)
        out["at"] = now.strftime(TS)
        prog["now"] = out["at"]
        out["removed_tmp"] = _remove_stale_tmp()
        out["removed_orphans"] = _remove_orphans(con)
        stage("setup")
        if not _has_scan_index(con):                    # store before migration 8: the former single candidate list
            con.set_progress_handler(lambda: 1 if time.time() > deadline else 0, PROGRESS_OPS)
            try:
                parts = candidates(con, now, max_rows=(max_parts or 40) * PART_ROWS + 1)
            finally:
                con.set_progress_handler(None, 0)
            stage("candidates")
            out["pending_parts"] = len(parts)
            slowest = 0.0
            for league, day, rids in parts[:max_parts or 40]:
                if time.time() + slowest > deadline:
                    out["stopped"] = "time budget"
                    break
                slowest = max(slowest, do_part(league, day, rids))
                save()
            stage("parts")
        else:
            out["stopped"] = (_drain_room(con, now, deadline, max_parts, out, prog, do_part, save, stage, state, do_batch=do_batch)
                              if room else _drain(con, now, deadline, max_parts, out, prog, do_part, save, stage, state))
            if out["stages"][-1][0] != "parts":
                stage("parts")
        try:                                            # bounded wait on readers (was the store's 30 s busy timeout)
            con.execute("PRAGMA busy_timeout=5000")
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        finally:
            con.execute("PRAGMA busy_timeout=30000")
        stage("checkpoint")
    except Exception as e:                              # noqa: BLE001 - every row stays hot on any failure
        out["error"] = f"{type(e).__name__}: {str(e)[:300]}"
    finally:
        if old_wal_auto is not None:
            try:
                con.execute(f"PRAGMA wal_autocheckpoint = {old_wal_auto}")
            except sqlite3.Error:
                pass
        out["took_s"] = round(time.time() - t0, 2)
        prog["stopped"] = out.get("stopped")
        prog["error"] = out["error"]
        save(final=True)
        if own:
            con.close()
    return out


def _drain(con, now, deadline, max_parts, out, prog, do_part, save, stage, state):
    """The streaming loop: scan batch -> parts of PART_ROWS rows per (league, day) -> next batch, until the budget.
    A (league, day) group under PART_ROWS waits for the next batch (fewer, fuller files) and is written once the scan
    reaches the end, the held rows reach PENDING_MAX, or the last 15 % of the budget (>= 20 s) begins. Rows still held
    at the end stay hot; the saved resume key points before the oldest of them, so the next pass sees them again."""
    cutoff = (now - timedelta(hours=AFTER_H)).strftime(TS)
    saved = _read_json(_state_path())
    cursor = _cursor_of(saved.get("cursor"))
    started_at_cursor = cursor is not None
    lap = dict(saved.get("lap") or {"scanned": 0, "cold": 0})
    last_lap = saved.get("last_lap") or None
    flush_reserve = max(20.0, 0.15 * (deadline - time.time()))
    # an upper bound on the hot rows without a COUNT (which walks every index entry): rowids ever handed out minus the
    # rows already in archive files (O(log n) + the small manifest). Other kinds and deleted rows make it an upper bound.
    try:
        top = con.execute("SELECT MAX(rid) FROM records").fetchone()[0] or 0
        gone = con.execute("SELECT COALESCE(SUM(rows), 0) FROM archive_files").fetchone()[0] or 0
        hot_upper0 = max(0, int(top) - int(gone))
    except sqlite3.Error:
        hot_upper0 = None
    pending = OrderedDict()                             # (league, day) -> [rids]   (scan order)
    first_mark = {}                                     # (league, day) -> (seq, resume key from before its oldest rid)
    emitted, slowest, exhausted, wrapped, stopped, seq, n_pending = set(), 0.0, False, False, None, 0, 0
    held = set()                                        # rids in `pending`
    refused = {str(k): int(v) for k, v in (saved.get("refused") or {}).items()}   # audit-1215 #57: rid -> refusals
    skip = {int(k) for k, v in refused.items() if v >= REFUSE_AFTER}   # refused REFUSE_AFTER times: stay hot
    if refused:
        prog["refused_rows"] = len(refused)

    def update_state():
        resume = min(first_mark.values(), key=lambda m: m[0])[1] if first_mark else cursor
        share = None
        if lap["scanned"]:
            share = lap["cold"] / lap["scanned"]
        elif last_lap and last_lap.get("scanned"):
            share = last_lap["cold"] / last_lap["scanned"]
        state.clear()
        state.update(cursor=list(resume) if resume else None, lap=dict(lap), last_lap=last_lap, cutoff=cutoff,
                     updated_at=datetime.now(timezone.utc).strftime(TS))
        if refused:
            state["refused"] = dict(refused)
        prog["cold_rows_held"] = n_pending
        prog["lap_rows_scanned"] = lap["scanned"]
        prog["last_lap"] = last_lap
        prog["cursor"] = state["cursor"]
        # cold rows not yet moved: those held + the cold share of the rows this lap has not read yet (a lap read in
        # full in this pass leaves only the held rows). An estimate - None until one full lap was read.
        hot_upper = None if hot_upper0 is None else max(0, hot_upper0 - prog["rows_moved"])
        prog["hot_rows_upper_bound"] = hot_upper
        if exhausted:
            prog["remaining_estimate_rows"] = n_pending
            prog["remaining_basis"] = "full lap read in this pass"
        elif last_lap and share is not None:
            prog["remaining_estimate_rows"] = int(n_pending + share * max(0, last_lap["scanned"] - lap["scanned"]))
            prog["remaining_basis"] = "last full lap's cold share"
        elif share is not None and hot_upper is not None:
            # before the first full lap: this lap's cold share x the rows it has not read yet (from the upper bound)
            prog["remaining_estimate_rows"] = int(n_pending + share * max(0, hot_upper0 - lap["scanned"]))
            prog["remaining_basis"] = "current lap's cold share x hot-row upper bound (rough)"
        else:
            prog["remaining_estimate_rows"] = None
            prog["remaining_basis"] = None

    while True:
        if max_parts and len(out["parts"]) >= max_parts:
            stopped = "max parts"
            break
        left = deadline - time.time()
        if left <= slowest:
            stopped = "time budget"
            break
        final = exhausted or left < flush_reserve
        scanned_now = False
        if not final and n_pending < PENDING_MAX:
            mark_before = cursor
            b = scan(con, cutoff, cursor, deadline=deadline - slowest, emitted=emitted)
            scanned_now = True
            prog["scan_s"] = round(prog["scan_s"] + b["seconds"], 2)
            prog["scan_batches"] += 1
            prog["rows_scanned"] += b["scanned"]
            prog["cold_rows_found"] += b["cold"]
            lap["scanned"] += b["scanned"]
            lap["cold"] += b["cold"]
            for rid, lg, day in b["rows"]:
                if rid in held or rid in skip:          # rescanned after a wrap while still held: once only
                    continue
                held.add(rid)
                g = pending.get((lg, day))
                if g is None:
                    g = pending[(lg, day)] = []
                if not g:
                    seq += 1
                    first_mark[(lg, day)] = (seq, mark_before)
                g.append(rid)
            n_pending = len(held)
            cursor = b["cursor"]
            if b["lap_done"]:
                last_lap = {"scanned": lap["scanned"], "cold": lap["cold"],
                            "finished_at": datetime.now(timezone.utc).strftime(TS)}
                lap = {"scanned": 0, "cold": 0}
                if wrapped or not started_at_cursor:
                    exhausted = True                    # the whole index was read in this pass
                wrapped = True
            stage("candidates")
        groups = sorted(pending.items(), key=lambda kv: -len(kv[1]))
        work = [(key, g[i:i + PART_ROWS]) for key, g in groups for i in range(0, len(g) - len(g) % PART_ROWS, PART_ROWS)]
        if not work and (final or n_pending >= PENDING_MAX or not scanned_now):
            work = [(key, list(g)) for key, g in groups if g]       # the remainders, largest first
        if not work:
            if not scanned_now or (exhausted and not n_pending):
                stopped = "done" if exhausted and not n_pending else ("time budget" if final else "held")
                break
            update_state()
            save()
            continue
        stop = False
        for key, rids in work:
            if max_parts and len(out["parts"]) >= max_parts:
                stop, stopped = True, "max parts"
                break
            if time.time() + slowest > deadline:
                stop, stopped = True, "time budget"
                break
            try:
                slowest = max(slowest, do_part(key[0], key[1], rids))
            except PayloadRejected as e:
                # audit-1215 #57: this pass still ends here (nothing removed, the error reported), but the refused rows
                # are remembered: later passes leave them hot and drain everything else (before, the same part was
                # rebuilt and refused on every pass and nothing behind the cursor ever moved)
                for r in e.rids:
                    refused[str(r)] = refused.get(str(r), 0) + 1
                while len(refused) > REFUSED_MAX:
                    refused.pop(next(iter(refused)))
                if not state:
                    state.update(saved)                 # keep the saved cursor / lap exactly as before
                state["refused"] = dict(refused)
                prog["refused_rows"] = len(refused)
                raise
            done = set(rids)
            rest = [r for r in pending[key] if r not in done]
            held.difference_update(done)
            n_pending = len(held)
            if rest:
                pending[key] = rest
            else:
                del pending[key]
                first_mark.pop(key, None)
            update_state()
            save()
        stage("parts")
        if stop:
            break
        if exhausted and not n_pending:
            stopped = "done"
            break
    update_state()
    out["pending_parts"] = sum(-(-len(g) // PART_ROWS) for g in pending.values())
    out["more_pending"] = bool(n_pending) or not exhausted
    return stopped


def _key_order(cur):
    """A resume key in the scan's own order (a NULL league sorts first)."""
    return (cur[0], cur[1] is not None, cur[1] or "", cur[2])


def _drain_room(con, now, deadline, max_parts, out, prog, do_part, save, stage, state, *, do_batch=None):
    """The streaming loop of SPORTS_CANONICAL_ROOM_1222: small scan batches, and every league's cold rows leave in the order they
    were found, PART_ROWS at a time. The rows still held are therefore always the newest finds, and the saved resume key (from
    before the oldest of them, as in _drain) moves on with every part: no row is skipped and the next pass goes on where this
    one stopped. _drain groups by (league, day), so a few held rows of a rare day kept the key at the first batch.
    A rest below one part waits for the next batches and is written once it is ROOM_HOLD_BATCHES old, the whole index was
    read, or the last 15 % of the budget (>= 20 s) begins."""
    cutoff = (now - timedelta(hours=AFTER_H)).strftime(TS)
    saved = _read_json(_state_path())
    cursor = start = _cursor_of(saved.get("cursor"))
    lap = dict(saved.get("lap") or {"scanned": 0, "cold": 0})
    last_lap = saved.get("last_lap") or None
    flush_reserve = max(20.0, 0.15 * (deadline - time.time()))
    try:                                                # an upper bound on the hot rows without a COUNT, as in _drain
        hot_upper0 = max(0, int(con.execute("SELECT MAX(rid) FROM records").fetchone()[0] or 0)
                         - int(con.execute("SELECT COALESCE(SUM(rows), 0) FROM archive_files").fetchone()[0] or 0))
    except sqlite3.Error:
        hot_upper0 = None
    pending = {}                                        # league -> [(rid, day, batch)] in scan order
    marks = {}                                          # batch -> the resume key from before it
    held, emitted, batch, slowest, exhausted, wrapped = set(), set(), 0, 0.0, False, False
    disk0101 = disk_room_0101_on()
    batch_cap = _batch_parts() if (disk0101 and archive_batch_0101_on() and do_batch is not None
                                   and _archive_part is _ORIG_ARCHIVE_PART) else 1
    parts_written, parts_total_s = 0, 0.0
    refused = {str(k): int(v) for k, v in (saved.get("refused") or {}).items()}
    skip = {int(k) for k, v in refused.items() if v >= REFUSE_AFTER}
    if refused:
        prog["refused_rows"] = len(refused)

    def oldest():
        return min((g[0][2] for g in pending.values()), default=None)

    def update_state():
        first = oldest()
        resume = cursor if first is None else marks[first]
        state.clear()
        state.update(cursor=list(resume) if resume else None, lap=dict(lap), last_lap=last_lap, cutoff=cutoff,
                     updated_at=datetime.now(timezone.utc).strftime(TS))
        if refused:
            state["refused"] = dict(refused)
        prog.update(cold_rows_held=len(held), lap_rows_scanned=lap["scanned"], last_lap=last_lap, cursor=state["cursor"])
        prog["hot_rows_upper_bound"] = None if hot_upper0 is None else max(0, hot_upper0 - prog["rows_moved"])
        seen = lap if lap["scanned"] else (last_lap or {})
        share = seen["cold"] / seen["scanned"] if seen.get("scanned") else None
        size, basis = ((last_lap["scanned"], "last full lap's size") if last_lap else
                       (hot_upper0, "hot-row upper bound (rough)"))
        if exhausted:
            prog.update(remaining_estimate_rows=len(held), remaining_basis="full lap read in this pass")
        elif share is not None and size is not None:
            prog.update(remaining_estimate_rows=int(len(held) + share * max(0, size - lap["scanned"])),
                        remaining_basis="cold share so far x " + basis)
        else:
            prog.update(remaining_estimate_rows=None, remaining_basis=None)

    while True:
        if max_parts and len(out["parts"]) >= max_parts:
            stopped = "max parts"
            break
        left = deadline - time.time()
        if left <= slowest:
            stopped = "time budget"
            break
        final = exhausted or left < flush_reserve
        cur_lg = (cursor[1] or "-") if cursor is not None else None
        ready = [lg for lg, g in pending.items() if len(g) >= PART_ROWS]
        if disk0101 and pending:
            for lg, g in pending.items():
                if lg in ready:
                    continue
                if batch - g[0][2] >= ROOM_HOLD_BATCHES or (len(pending) > 1 and lg != cur_lg):
                    ready.append(lg)
            if not ready and final:
                ready = [min(pending, key=lambda k: pending[k][0][2])]
        elif not ready and pending:
            if final:
                ready = [max(pending, key=lambda lg: len(pending[lg]))]
            elif batch - oldest() >= ROOM_HOLD_BATCHES:
                ready = [min(pending, key=lambda lg: pending[lg][0][2])]
        if ready:
            if batch_cap > 1:
                limit = batch_cap if not max_parts else min(batch_cap, max(1, max_parts - len(out["parts"])))
                specs, taken = [], []
                ordered = sorted(ready, key=lambda k: (pending[k][0][2],
                                                       0 if (len(pending) > 1 and k != cur_lg and len(pending[k]) < PART_ROWS) else 1,
                                                       k))
                for lg_pick in ordered:
                    buf = pending[lg_pick]
                    off = 0
                    while len(specs) < limit and off < len(buf):
                        rem = len(buf) - off
                        if rem < PART_ROWS and off > 0 and not final:
                            break
                        chunk = buf[off:off + PART_ROWS]
                        specs.append((lg_pick, max(d for _, d, _ in chunk), [r for r, _, _ in chunk]))
                        taken.append((lg_pick, len(chunk)))
                        off += len(chunk)
                        if rem < PART_ROWS:
                            break
                    if len(specs) >= limit:
                        break
                try:
                    took = do_batch(specs) if len(specs) > 1 else do_part(*specs[0])
                    slowest = max(slowest, took)
                    parts_written += len(specs)
                    parts_total_s += took
                except PayloadRejected as e:
                    for r in e.rids:
                        refused[str(r)] = refused.get(str(r), 0) + 1
                    while len(refused) > REFUSED_MAX:
                        refused.pop(next(iter(refused)))
                    if not state:
                        state.update(saved)
                    state["refused"] = dict(refused)
                    prog["refused_rows"] = len(refused)
                    raise
                for lg_pick, n_take in taken:
                    chunk = pending[lg_pick][:n_take]
                    held.difference_update(r for r, _, _ in chunk)
                    pending[lg_pick] = pending[lg_pick][n_take:]
                    if not pending[lg_pick]:
                        del pending[lg_pick]
                update_state()
                _step("part done")
                save()
                continue
            if disk0101:
                lg = min(ready, key=lambda k: (pending[k][0][2],
                                               0 if (len(pending) > 1 and k != cur_lg and len(pending[k]) < PART_ROWS) else 1,
                                               k))
            else:
                lg = min(ready, key=lambda k: pending[k][0][2])
            part = pending[lg][:PART_ROWS]
            rids = [r for r, _, _ in part]
            try:
                took = do_part(lg, max(d for _, d, _ in part), rids)
                slowest = max(slowest, took)
                parts_written += 1
                parts_total_s += took
            except PayloadRejected as e:                # as in _drain: the pass ends, the refused rows are remembered
                for r in e.rids:
                    refused[str(r)] = refused.get(str(r), 0) + 1
                while len(refused) > REFUSED_MAX:
                    refused.pop(next(iter(refused)))
                if not state:
                    state.update(saved)
                state["refused"] = dict(refused)
                prog["refused_rows"] = len(refused)
                raise
            held.difference_update(rids)
            pending[lg] = pending[lg][PART_ROWS:]
            if not pending[lg]:
                del pending[lg]
            update_state()
            _step("part done")
            save()
            continue
        if final:                                       # nothing held: the index was read in full, or no time for a batch
            stopped = "done" if exhausted else "time budget"
            break
        batch += 1
        marks[batch] = cursor
        emit_rows = ROOM_EMIT_ROWS
        if disk0101 and parts_written > 0:
            mean_s = parts_total_s / parts_written
            fit = max(1, int(max(0.0, left - slowest) / max(mean_s, 0.1)) + 1)
            emit_rows = min(ROOM_EMIT_ROWS, fit * PART_ROWS)
        b = scan(con, cutoff, cursor, deadline=deadline - slowest, emit_rows=emit_rows, max_rows=ROOM_SCAN_ROWS,
                 emitted=emitted)
        prog["scan_s"] = round(prog["scan_s"] + b["seconds"], 2)
        prog["scan_batches"] += 1
        prog["rows_scanned"] += b["scanned"]
        prog["cold_rows_found"] += b["cold"]
        lap["scanned"] += b["scanned"]
        lap["cold"] += b["cold"]
        for rid, lg, day in b["rows"]:
            if rid not in held and rid not in skip:
                held.add(rid)
                pending.setdefault(lg, []).append((rid, day, batch))
        cursor = b["cursor"]
        if b["lap_done"]:
            last_lap = {"scanned": lap["scanned"], "cold": lap["cold"], "finished_at": datetime.now(timezone.utc).strftime(TS)}
            lap = {"scanned": 0, "cold": 0}
            exhausted, wrapped = wrapped or start is None, True
        elif wrapped and _key_order(cursor) >= _key_order(start):
            exhausted = True                            # back at the key this pass began with: every row was read once
        first = oldest()
        marks = {k: v for k, v in marks.items() if first is not None and k >= first}
        stage("candidates")
        update_state()
        save()
    update_state()
    stage("parts")
    out["pending_parts"] = sum(-(-len(g) // PART_ROWS) for g in pending.values())
    out["more_pending"] = bool(held) or not exhausted
    return stopped


PART_FILES = 200        # verify-resume-0101: files whose index rows one part of a check counts, at most


def verify(con=None, adir=None, *, fresh_for_s=0, after=None, until=None):
    """Re-read every manifest-listed file: rows, sha256 and the archive_rows count per file must match. adir: the
    store's archive directory (default: the NBA / NFL store's; a soccer / tennis store passes its own).
    Scheduled runs may reuse successful verification for at most one day; manual
    calls default to a full check. Future/invalid timestamps are never fresh.
    after / until (verify-resume-0101, sports/expansion_compact.py): one part of a check, the files with an id above `after`
    until the clock (time.monotonic) passes `until`, one file at least -> also "last" (id) and "more" (files are left)."""
    if not 0 <= fresh_for_s <= 86400:
        raise ValueError('verification freshness must be between 0 and 86400 seconds')
    from . import store
    own = con is None
    con = con or store.connect()
    base = Path(adir) if adir is not None else archive_dir()
    out = {"files": 0, "rows": 0, "bad": []}
    try:
        if not _has_tables(con):
            return out
        manifest = con.execute("SELECT id,file,rows,sha256,verified_at FROM archive_files").fetchall()
        if until is not None:
            manifest = sorted(row for row in manifest if row[0] > (after or 0))
            out["more"] = len(manifest) > PART_FILES
            manifest = manifest[:PART_FILES]
        if fresh_for_s:
            now = datetime.now(timezone.utc)
            def fresh(stamp):
                try:
                    age = (now - datetime.fromisoformat(stamp.replace('Z', '+00:00'))).total_seconds()
                    return 0 <= age < fresh_for_s
                except (AttributeError, TypeError, ValueError):
                    return False
            due = [row for row in manifest if not fresh(row[4])]
            out['skipped_fresh'] = len(manifest) - len(due)
            manifest = due
            # Avoid the large archive-index aggregation when a restart has no
            # new or overdue files. A failed prior check never stamps success.
            if not manifest:
                return out
        # Scheduled rechecks still count actual index rows. A narrow list
        # avoids grouping an entire archive for one newly written part.
        fast = bool(fresh_for_s and _speed_on())
        narrow = (fast or until is not None) and len(manifest) <= 500
        binds = tuple(r[0] for r in manifest) if narrow else ()
        subset = " WHERE file IN (" + ",".join("?" for _ in binds) + ")" if narrow else ""
        indexed = dict(con.execute("SELECT file, COUNT(*) FROM archive_rows" + subset + " GROUP BY file", binds))
        if _has2(con):
            if fast and con.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='arch_revs_seg'").fetchone():
                # Count revisions through the covering index in segment order;
                # sort one count per segment instead of every revision.
                query = ("SELECT g.file, SUM((SELECT COUNT(*) FROM arch_revs r INDEXED BY arch_revs_seg "
                         "WHERE r.seg=g.id)) FROM arch_segs g" + subset + " GROUP BY g.file")
            else:
                query = ("SELECT g.file, COUNT(*) FROM arch_revs r JOIN arch_segs g ON g.id = r.seg"
                         + subset + " GROUP BY g.file")
            for fid, count in con.execute(query, binds):
                indexed[fid] = indexed.get(fid, 0) + count
        for i, (fid, name, rows, sha, prior) in enumerate(manifest):
            if until is not None:
                if i and time.monotonic() >= until:
                    out["more"], manifest = True, manifest[:i]
                    break
                out["last"] = fid
            try:
                # A previous full parse validated the JSON and rids. Only
                # byte-identical content may reuse that proof. Keep manual,
                # first and changed checks on the original parser.
                checked = None
                if fast and isinstance(prior, str):
                    try:
                        if datetime.strptime(prior, TS).replace(tzinfo=timezone.utc) <= now:
                            checked = _recheck_digest(base / name)
                    except ValueError:
                        pass
                if checked == (rows, sha):
                    n, d = checked
                else:
                    n, d, _ = _read_file(base / name)
                idx = indexed.get(fid, 0)
                if n != rows or d != sha or idx != rows:
                    out["bad"].append({"file": name, "rows": [rows, n, idx], "sha_ok": d == sha})
            except (OSError, ValueError, EOFError, lzma.LZMAError) as e:
                out["bad"].append({"file": name, "error": str(e)[:200]})
            out["files"] += 1
            out["rows"] += rows
        if not out["bad"]:
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            # Never mark a file added after our snapshot as verified. Bind the
            # update to the exact manifest content that was actually checked.
            con.executemany("UPDATE archive_files SET verified_at = ? WHERE id=? AND file=? AND rows=? AND sha256=?",
                            ((stamp, fid, name, rows, sha) for fid, name, rows, sha, _ in manifest))
            con.commit()
    finally:
        if own:
            con.close()
    return out


def stats(con, hot=True):
    """Archive manifest totals; hot=True adds the hot offer COUNT (walks every offer index entry - the CLI only, never
    the web process: ops passes hot=False)."""
    if not _has_tables(con):
        return {"files": 0, "rows": 0, "file_mb": 0.0}
    f, r, b = con.execute("SELECT COUNT(*), TOTAL(rows), TOTAL(bytes) FROM archive_files").fetchone()
    out = {"files": f, "rows": int(r), "file_mb": round(b / 1e6, 2)}
    if hot:
        out["hot_offer_rows"] = con.execute("SELECT COUNT(*) FROM records WHERE kind='offer'").fetchone()[0]
    return out


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m sports.archive")
    p.add_argument("cmd", choices=("pass", "verify", "stats"))
    p.add_argument("--max-parts", type=int, default=None)
    p.add_argument("--time-budget-s", type=int, default=1200)
    p.add_argument("--fresh-for-s", type=int, default=0)
    a = p.parse_args(argv)
    from . import flags, store
    if a.cmd == "pass":
        flags.require("SPORTS_INGEST")
        out = run_pass(max_parts=a.max_parts, time_budget_s=a.time_budget_s)
    elif a.cmd == "verify":
        out = verify(fresh_for_s=a.fresh_for_s)
    else:
        with store.opened(read_only=True) as con:
            out = stats(con)
    print(json.dumps(out, indent=1, default=str))
    return 1 if (out.get("error") or out.get("bad")) else 0


if __name__ == "__main__":
    raise SystemExit(main())
