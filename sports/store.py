"""Canonical sports storage: one SQLite file <SPORTS_DATA_DIR>/canonical.db (separate from the data branch's research
log sports.db and its cache.db). Nothing here touches a CS2 / LoL file.

Model
  records      every contract record (sports/contracts). Unique on (kind, source, source_key, content_hash):
               - same identity + same content  -> "duplicate" (not stored again; first observation kept, the
                 sighting columns last_seen_at / seen_count move - they are bookkeeping, not history)
               - same identity + new content   -> "revision" (revision = previous + 1; every earlier revision kept)
               Forecasts are immutable: a forecast_id is stored once; different content under one id is refused.
  quarantine   records that could not be typed reliably, with a reason (never silently substituted)
  jobs         the worker's resumable job ledger (sports/worker.py)
  meta         migration level

Migrations are ADDITIVE ONLY (CREATE TABLE / CREATE INDEX / ADD COLUMN); tests/test_store refuses DROP, RENAME, DELETE
and UPDATE-of-history statements in MIGRATIONS. Rollback of Sports is flags-off, never a database restore.

Point-in-time rule: every historical read takes `as_of` and returns only rows with known_at <= as_of (the latest
revision KNOWN at that time). assert_known_before() is the guard model code uses for joins.

CURRENT (the one rule every reader shares - sports/LINE_CORRECTNESS.md):
  the current revision of an identity = its highest revision among rows with late = 0 (SQL: CURRENT_SQL), known at
  as_of when one is given. put() is the only writer that decides it, inside BEGIN IMMEDIATE (one writer at a time per
  SQLite file, across processes), and UNIQUE (kind, source, source_key, revision) makes a second row with the same
  revision impossible - so no identity can ever have two current revisions.
  - same content as the CURRENT revision -> duplicate: only the sighting columns move (last_seen_at = the newest
    observation, last_source_updated_at = the newest source time, seen_count + 1); never a new revision
  - different content (including content equal to an OLDER revision: A -> B -> A) -> a new revision, current
  - an OLDER, delayed response (is_late()) -> stored as history with late = 1, never current: ordered by the SOURCE
    update time when both the new record and the current revision carry one and they differ, otherwise by our
    observation time (new observed_at < the current revision's last_seen_at)
  Source time (source_updated_at / last_source_updated_at) and observation time (observed_at / last_seen_at) are kept
  in separate columns; the payload is the record exactly as first observed (replay reads it, never the columns).

Reads from the web process use connect(read_only=True) (mode=ro): the web never writes the sports store.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import zlib
from contextlib import contextmanager
from pathlib import Path

from . import config
from .contracts import ContractError, Forecast, from_dict, now_utc

def _archive_schema2():
    from .archive import SCHEMA2                        # CREATE TABLE / CREATE INDEX only
    return SCHEMA2


def _archive_schema():
    from .archive import SCHEMA                         # CREATE TABLE / CREATE INDEX only
    return SCHEMA


MIGRATIONS = [
    (1, [
        """CREATE TABLE IF NOT EXISTS records (
             rid INTEGER PRIMARY KEY AUTOINCREMENT,
             kind TEXT NOT NULL, record_id TEXT NOT NULL, source TEXT NOT NULL, source_key TEXT NOT NULL,
             revision INTEGER NOT NULL, content_hash TEXT NOT NULL, schema_version TEXT NOT NULL,
             league TEXT, event_id TEXT, player_id TEXT, stat TEXT, platform TEXT, line REAL,
             observed_at TEXT, known_at TEXT NOT NULL, stored_at TEXT NOT NULL, payload BLOB NOT NULL,
             last_seen_at TEXT, seen_count INTEGER NOT NULL DEFAULT 1,
             UNIQUE (kind, source, source_key, content_hash))""",
        "CREATE UNIQUE INDEX IF NOT EXISTS records_rid ON records (record_id)",
        "CREATE INDEX IF NOT EXISTS records_ident ON records (kind, source, source_key, revision)",
        "CREATE INDEX IF NOT EXISTS records_event ON records (kind, event_id, known_at)",
        "CREATE INDEX IF NOT EXISTS records_player ON records (kind, player_id, stat, known_at)",
        "CREATE INDEX IF NOT EXISTS records_league ON records (kind, league, known_at)",
        """CREATE TABLE IF NOT EXISTS quarantine (
             qid INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, source TEXT NOT NULL, source_key TEXT,
             league TEXT, reason TEXT NOT NULL, payload_hash TEXT NOT NULL, observed_at TEXT NOT NULL,
             payload TEXT, UNIQUE (kind, source, source_key, reason, payload_hash))""",
        "CREATE INDEX IF NOT EXISTS quarantine_reason ON quarantine (kind, source, reason)",
        """CREATE TABLE IF NOT EXISTS jobs (
             job_key TEXT PRIMARY KEY, job TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
             cursor TEXT, result TEXT, error TEXT, created_at TEXT NOT NULL, started_at TEXT, heartbeat_at TEXT,
             finished_at TEXT)""",
        "CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
    ]),
    (2, list(_archive_schema())),                       # compaction index + manifest (sports/archive.py), additive
    (3, [                                          # line correctness (LINE_CORRECTNESS.md): additive columns only
        "ALTER TABLE records ADD COLUMN late INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE records ADD COLUMN source_updated_at TEXT",
        "ALTER TABLE records ADD COLUMN last_source_updated_at TEXT",
        "ALTER TABLE records ADD COLUMN origin TEXT",
        "CREATE INDEX IF NOT EXISTS records_current ON records (kind, source, source_key, late, revision)",
        "ALTER TABLE archive_rows ADD COLUMN late INTEGER NOT NULL DEFAULT 0",
    ]),
    (4, [                                          # incremental forecasting (LINE_CORRECTNESS.md C11)
        """CREATE TABLE IF NOT EXISTS forecast_keys (
             input_key TEXT PRIMARY KEY, forecast_id TEXT NOT NULL, league TEXT, known_at TEXT NOT NULL)""",
    ]),
    (5, list(_archive_schema2())),                      # per-identity archive index arch-2 (sports/archive.py)
    (6, [
        # Freshness reads need only these small index entries, not multi-GB payload pages.
        "CREATE INDEX IF NOT EXISTS records_feed_seen ON records "
        "(kind, platform, coalesce(last_seen_at, observed_at)) WHERE kind = 'offer'",
    ]),
    (7, [
        # Current league listings can group revisions without reading historical payload pages.
        "CREATE INDEX IF NOT EXISTS records_current_league ON records "
        "(kind, league, source, source_key, revision, platform) WHERE late = 0",
    ]),
    (8, [
        # store-slow 2026-11-09: two reads that fetched EVERY stored offer revision's table row (payload pages included)
        # now read index entries only. The board withdrawal check (worker._board_offers, twice per ingest-<league>
        # cycle): one venue + league's identities, their current revision and their newest sighting. The per-market
        # offer list (store.iter_offers(league, stat) - model-forward, once per market): the stat was not in any index.
        "CREATE INDEX IF NOT EXISTS records_offer_seen ON records "
        "(kind, source, league, source_key, late, revision, last_seen_at, observed_at, known_at) "
        "WHERE kind = 'offer'",
        "CREATE INDEX IF NOT EXISTS records_current_stat ON records "
        "(kind, league, stat, source, source_key, revision, platform) WHERE late = 0",
    ]),
    (9, [
        # fc-confirm-1204: the last forward run that re-made a stored forecast from the SAME inputs (put() "unchanged").
        # NULL = never re-confirmed (readers fall back to the forecast's own forecast_at). The forecast record, its
        # forecast_at and its content hash are never touched: an as-shown forecast stays exactly as it was saved.
        "ALTER TABLE forecast_keys ADD COLUMN confirmed_at TEXT",
    ]),
    (10, [
        # canonical-room 2026-12-22: a rejected record read again unchanged is counted on its first row (quarantine()).
        # NULL last_seen_at = seen once, at observed_at.
        "ALTER TABLE quarantine ADD COLUMN last_seen_at TEXT",
        "ALTER TABLE quarantine ADD COLUMN seen_count INTEGER NOT NULL DEFAULT 1",
    ]),
]
# the newest sighting of a stored row - records_offer_seen holds its three plain columns, so the expression is read
# from the index on every SQLite version (an expression index is only covering on newer SQLite; CI's was not)
SEEN_SQL = "COALESCE(last_seen_at, observed_at, known_at)"
# One seek per platform instead of grouping every historical index entry.
# Keep NULL platforms too for compatibility with an old/imported database.
FEED_SIGHTINGS_SQL = """WITH RECURSIVE platforms(platform) AS (
    SELECT min(platform) FROM records INDEXED BY records_feed_seen WHERE kind='offer'
    UNION ALL
    SELECT (SELECT min(platform) FROM records INDEXED BY records_feed_seen
            WHERE kind='offer' AND platform > platforms.platform)
    FROM platforms WHERE platform IS NOT NULL
)
SELECT p.platform, (SELECT max(coalesce(last_seen_at, observed_at))
                   FROM records INDEXED BY records_feed_seen
                   WHERE kind='offer' AND platform=p.platform)
FROM platforms p WHERE p.platform IS NOT NULL
UNION ALL
SELECT NULL, max(coalesce(last_seen_at, observed_at))
FROM records INDEXED BY records_feed_seen
WHERE kind='offer' AND platform IS NULL HAVING count(*) > 0"""
CURRENT_SQL = "late = 0"                           # the predicate every 'current' reader adds (see module docstring)
UNIQUE_REVISION_INDEX = ("CREATE UNIQUE INDEX IF NOT EXISTS records_ident_rev ON records "
                         "(kind, source, source_key, revision)")
REPAIR_ORIGIN = "repair:prefix-duplicate"          # revisions written by repair_prefix_duplicates()
FORBIDDEN_IN_MIGRATIONS = ("drop ", "rename ", "delete ", "update ", "replace into", "truncate")

_WRITE_LOCK = threading.RLock()


class LeakageError(RuntimeError):
    """A historical join tried to use information not known at forecast time."""


def db_path() -> Path:
    return config.DATA_DIR / "canonical.db"


def _level(con):
    row = con.execute("SELECT v FROM meta WHERE k = 'schema_level'").fetchone()
    return int(row[0]) if row else 0


def migrate(con):
    """Apply missing migrations atomically (BEGIN IMMEDIATE: two processes starting together migrate once; a crash
    mid-migration rolls back to the previous level), then the one-time repair of pre-fix duplicate sightings."""
    con.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
    con.commit()
    if _level(con) >= MIGRATIONS[-1][0] and _meta(con, "repair_prefix_duplicates") is not None and \
            _meta(con, "forecast_keys_backfill") is not None:
        return _level(con)
    with _WRITE_LOCK:
        con.execute("BEGIN IMMEDIATE")
        try:
            level = _level(con)
            for n, stmts in MIGRATIONS:
                if n <= level:
                    continue
                for st in stmts:
                    try:
                        con.execute(st)
                    except sqlite3.OperationalError as e:   # ADD COLUMN guard: a column already present is kept as is
                        if not (st.lstrip().lower().startswith("alter table") and "duplicate column" in str(e).lower()):
                            raise
                con.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('schema_level', ?)", (str(n),))
                level = n
            if _meta(con, "revision_unique") is None:
                try:
                    con.execute(UNIQUE_REVISION_INDEX)
                    _set_meta(con, "revision_unique", "on")
                except sqlite3.IntegrityError:          # an old race left two rows with one revision: kept, reported
                    _set_meta(con, "revision_unique", "blocked: duplicate revisions exist")
            if _meta(con, "repair_prefix_duplicates") is None:
                report = repair_prefix_duplicates(con, _in_tx=True)
                _set_meta(con, "repair_prefix_duplicates", json.dumps(report, sort_keys=True))
            if _meta(con, "forecast_keys_backfill") is None:
                _set_meta(con, "forecast_keys_backfill", json.dumps(backfill_forecast_keys(con)))
            con.commit()
        except BaseException:
            con.rollback()
            raise
    return level


def _meta(con, k):
    row = con.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
    return row[0] if row else None


def _set_meta(con, k, v):
    con.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)", (k, v))


_COMPAT = ("CREATE TEMP VIEW IF NOT EXISTS records AS SELECT *, 0 AS late, NULL AS source_updated_at, "
           "NULL AS last_source_updated_at, NULL AS origin FROM main.records")


def connect(path=None, read_only=False):
    p = Path(path) if path else db_path()
    if read_only:
        if not p.exists():
            raise FileNotFoundError(f"sports store not created yet: {p}")
        con = sqlite3.connect(p.resolve().as_uri() + '?mode=ro', uri=True, timeout=10, check_same_thread=False)
        con.row_factory = sqlite3.Row
        try:                                       # a store the worker has not migrated yet (level < 3) is read
            cols = {r[1] for r in con.execute("PRAGMA main.table_info(records)").fetchall()}
            if cols and "late" not in cols:        # through a temp view with the level-3 columns' defaults
                con.execute(_COMPAT)
        except sqlite3.OperationalError:
            pass
        _archive().install(con, p)                      # records_all = hot + archived rows (sports/archive.py)
        return con
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    migrate(con)
    _archive().install(con, p)
    return con


def _archive():
    from . import archive                               # compaction of cold offer rows (Starter plan, 2026-10-24)
    return archive


@contextmanager
def opened(path=None, read_only=False):
    con = connect(path, read_only)
    try:
        yield con
    finally:
        con.close()


# ------------------------------------------------------------------------------------------------------------ writes
def _cols(rec):
    d = rec.to_dict()
    return {"league": d.get("league"), "event_id": d.get("event_id"),
            "player_id": d.get("player_id") or d.get("participant_id") or d.get("subject_id"),
            "stat": d.get("stat"), "platform": d.get("platform"), "line": d.get("line"),
            "observed_at": d.get("observed_at")}


def _pack(d):
    return zlib.compress(json.dumps(d, separators=(",", ":"), default=str).encode("utf-8"), 6)


def _unpack(blob):
    if isinstance(blob, str):
        return json.loads(blob)
    return json.loads(zlib.decompress(blob))


def is_late(new_observed, new_source, cur_seen, cur_source) -> bool:
    """THE ordering rule for a response that arrives while a current revision exists (LINE_CORRECTNESS.md R3):
    by SOURCE update time when both carry one and they differ, else by our observation time. Late = older."""
    if new_source and cur_source and new_source != cur_source:
        return new_source < cur_source
    if new_observed and cur_seen:
        return new_observed < cur_seen
    return False


def _payload_source_time(row):
    try:
        return _unpack(row["payload"]).get("source_updated_at")
    except (ValueError, zlib.error, TypeError, AttributeError):
        return None


def current_times(row):
    """(newest observation, newest source time) of a stored revision. Rows stored before migration 2 have no source
    columns: their source time is the payload's (the first observation's)."""
    seen = row["last_seen_at"] or row["observed_at"] or row["known_at"]
    src = row["last_source_updated_at"] or row["source_updated_at"] or _payload_source_time(row)
    return seen, src


def _current_row(con, kind, source, source_key):
    # The writer only needs the identity, duplicate key and revision clocks.
    # Keep current_times' payload fallback for rows missing both source clocks,
    # including rows written before those columns were added.
    return con.execute("SELECT rid, record_id, revision, content_hash, last_seen_at, observed_at, known_at, "
                       "last_source_updated_at, source_updated_at, "
                       "CASE WHEN length(last_source_updated_at)>0 OR length(source_updated_at)>0 "
                       "THEN NULL ELSE payload END AS payload "
                       f"FROM records WHERE kind=? AND source=? AND source_key=? AND {CURRENT_SQL} "
                       "ORDER BY revision DESC LIMIT 1", (kind, source, source_key)).fetchone()


def archived_kinds(con):
    """Kinds besides offers this store archives (meta 'archived_kinds', set by sports/expansion_compact.py before its
    first part - soccer / tennis competition stores only; the NBA / NFL store never sets it). -> set."""
    try:
        row = con.execute("SELECT v FROM main.meta WHERE k = 'archived_kinds'").fetchone()
    except sqlite3.Error:
        return set()
    return set(row[0].split(",")) if row and row[0] else set()


def _span(kind, con=None):
    """The table a read of `kind` uses: offers are archived (sports/archive.py), and the kinds a store marks archived
    (archived_kinds); every other kind is hot."""
    if kind == "offer" or (con is not None and kind in archived_kinds(con)):
        return "records_all"
    return "records"


def _archived_current(con, kind, source, source_key):
    """The CURRENT revision of an identity whose rows are all archived (sports/archive.py), via records_all."""
    try:
        return con.execute(f"SELECT * FROM records_all WHERE kind=? AND source=? AND source_key=? AND {CURRENT_SQL} "
                           "ORDER BY revision DESC LIMIT 1", (kind, source, source_key)).fetchone()
    except sqlite3.OperationalError:
        return None


@contextmanager
def write_tx(con):
    """One atomic write: BEGIN IMMEDIATE (the SQLite write lock, across processes) unless the caller already holds a
    transaction; commit on success, roll back on error."""
    with _WRITE_LOCK:
        own = not con.in_transaction
        if own:
            con.execute("BEGIN IMMEDIATE")
        try:
            yield con
            if own:
                con.commit()
        except BaseException:
            if own:
                con.rollback()
            raise


def put(con, rec, known_at=None, commit=True) -> dict:
    """Validate and store one record. -> {"status": inserted|duplicate|revision|late, "record_id", "revision"}.
    Raises ContractError for an invalid record (callers quarantine instead of storing a bad row).
    commit=False lets put_many write a whole batch in one transaction (the caller commits)."""
    rec.validate_or_raise()
    if commit:
        with write_tx(con):
            return _put(con, rec, known_at)
    with _WRITE_LOCK:
        if not con.in_transaction:
            con.execute("BEGIN IMMEDIATE")
        return _put(con, rec, known_at)


def _put(con, rec, known_at):
    if isinstance(rec, Forecast):
        # The old sharp-1 importer preserves unlinked historical research verbatim.
        # It cannot produce member grades or stakes; all canonical forecasts must
        # resolve their exact revisions, including offers now in the archive.
        legacy = (rec.model_version == "sharp-1" and rec.research_only
                  and rec.grade is None and rec.stake_units is None
                  and "legacy_sharp1_import" in rec.reason_codes
                  and bool(rec.offer_snapshot_ids)
                  and all(str(rid).startswith("legacy:") for rid in rec.offer_snapshot_ids))
        if not legacy:
            rec.validate_offers({rid: get(con, rid) for rid in rec.offer_snapshot_ids})
    source, source_key = rec.identity()
    h = rec.content_hash()
    known = known_at or getattr(rec, "known_at", None) or getattr(rec, "observed_at", None) or \
        getattr(rec, "forecast_at", None) or getattr(rec, "settled_at", None) or now_utc()
    obs = getattr(rec, "observed_at", None)
    src = getattr(rec, "source_updated_at", None)
    cur = _current_row(con, rec.KIND, source, source_key)
    # duplicate = the same content as the CURRENT revision only. Content equal to an older revision (a line that moved
    # 20.5 -> 21.5 -> back to 20.5) is a new revision, otherwise "latest" would keep the 21.5 that no longer exists.
    if cur is not None and cur["content_hash"].split("~", 1)[0] == h:
        seen = obs or now_utc()
        _, cur_src = current_times(cur)
        new_src = max(x for x in (cur_src, src) if x) if (cur_src or src) else None
        # The row came from this same write transaction. Use its local
        # primary key directly, avoiding another lookup by the public ID.
        con.execute("UPDATE records SET last_seen_at = MAX(COALESCE(last_seen_at, ''), ?), "
                    "seen_count = seen_count + 1, last_source_updated_at = ? WHERE rid = ?",
                    (seen, new_src, cur["rid"]))
        return {"status": "duplicate", "record_id": cur["record_id"], "revision": cur["revision"]}
    if isinstance(rec, Forecast):
        fkey = forecast_key(rec)
        ex = con.execute("SELECT forecast_id FROM forecast_keys WHERE input_key = ?", (fkey,)).fetchone()
        if ex:                                 # the same forecast, made again from unchanged inputs: nothing written
            # fc-confirm-1204: ... except the time of this re-confirmation on the input key (monotonic: a replayed or
            # out-of-order run never moves it back). The stored forecast, its forecast_at and hash stay as first saved.
            # SPORTS_FC_CONFIRMED_1204=0: main exactly - nothing written (snapshots.confirmed_select_on, same switch)
            at = getattr(rec, "forecast_at", None) if os.environ.get("SPORTS_FC_CONFIRMED_1204", "1").strip().lower()                 not in ("0", "false", "off", "no") else None
            if at:
                con.execute("UPDATE forecast_keys SET confirmed_at = ? WHERE input_key = ? "
                            "AND (confirmed_at IS NULL OR confirmed_at < ?)", (at, fkey, at))
            return {"status": "unchanged", "record_id": ex[0], "revision": 1}
        clash = con.execute("SELECT 1 FROM records WHERE kind='forecast' AND source='forecast' AND source_key=?",
                            (rec.forecast_id,)).fetchone()
        if clash:
            raise ContractError(f"forecast {rec.forecast_id} already stored with other content (immutable)")
    last = con.execute("SELECT MAX(revision) FROM records WHERE kind=? AND source=? AND source_key=?",
                       (rec.KIND, source, source_key)).fetchone()[0]
    tail = _archive().identity_tail(con, rec.KIND, source, source_key) if last is None else None
    if tail:                                    # archived identity seen again: numbering continues from the archive
        last = tail[0]
        if cur is None:                         # its current revision is archived: the late rule still applies
            cur = _archived_current(con, rec.KIND, source, source_key)
            # drain-1119: an archived soccer / tennis result re-read unchanged (a final's 24 h re-read) is a duplicate,
            # never a new revision. Offers keep their rule (a returning offer is a new revision); the NBA / NFL store
            # archives offers only, so nothing changes there.
            if (cur is not None and rec.KIND != "offer" and rec.KIND in archived_kinds(con)
                    and str(cur["content_hash"]).split("~", 1)[0] == h):
                return {"status": "duplicate", "record_id": cur["record_id"], "revision": cur["revision"]}
    late = 0
    if cur is not None and rec.KIND != "forecast":
        late = int(is_late(obs, src, *current_times(cur)))
    rev = (last or 0) + 1
    rid = f"{rec.KIND}:{source}:{source_key}:r{rev}:{h[:10]}" if rec.KIND != "forecast" else rec.forecast_id
    stored_h = h                               # UNIQUE (kind, source, source_key, content_hash) is additive-only: a
    if con.execute("SELECT 1 FROM records WHERE kind=? AND source=? AND source_key=? AND content_hash=?",
                   (rec.KIND, source, source_key, h)).fetchone() or \
            (tail and str(tail[1]).split("~", 1)[0] == h):
        stored_h = f"{h}~r{rev}"               # returning content keeps its hash, tagged with the revision
    c = _cols(rec)
    con.execute("INSERT INTO records (kind, record_id, source, source_key, revision, content_hash, schema_version, "
                "league, event_id, player_id, stat, platform, line, observed_at, known_at, stored_at, payload, "
                "last_seen_at, late, source_updated_at, last_source_updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rec.KIND, rid, source, source_key, rev, stored_h, rec.schema_version, c["league"], c["event_id"],
                 c["player_id"], c["stat"], c["platform"], c["line"], c["observed_at"], known, now_utc(),
                 _pack(rec.to_dict()), c["observed_at"], late, src, src))
    if isinstance(rec, Forecast):
        con.execute("INSERT OR IGNORE INTO forecast_keys (input_key, forecast_id, league, known_at) VALUES (?,?,?,?)",
                    (forecast_key(rec), rid, rec.league, known))
    if late:
        return {"status": "late", "record_id": rid, "revision": rev}
    return {"status": "inserted" if rev == 1 else "revision", "record_id": rid, "revision": rev}


def reconfirm(con, fc, key, rowid, forecast_id):
    """put(fc) for a forecast an earlier run already found stored as `forecast_id` under this input key, at this
    forecast_keys row (sports-fast-1223, model/forward_known.py): the same check, the same "unchanged" and the same
    confirmed_at, without the lookups in three indexes ordered by hash (a cold page each on the live store). Inside the
    caller's write transaction (opened here when there is none, as put(commit=False) does). None = not provably that
    case: the caller uses put()."""
    if os.environ.get("SPORTS_FC_CONFIRMED_1204", "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    if fc.forecast_id == forecast_id or not fc.forecast_at:         # the very same record again: put() counts a sighting
        return None
    fc.validate_or_raise()
    with _WRITE_LOCK:
        if not con.in_transaction:
            con.execute("BEGIN IMMEDIATE")
        fc.validate_offers({rid: get(con, rid) for rid in fc.offer_snapshot_ids})
        n = con.execute("UPDATE forecast_keys SET confirmed_at = CASE WHEN confirmed_at IS NULL OR confirmed_at < ? THEN ? ELSE "
                        "confirmed_at END WHERE rowid = ? AND input_key = ? AND forecast_id = ?",
                        (fc.forecast_at, fc.forecast_at, rowid, key, forecast_id)).rowcount
    return {"status": "unchanged", "record_id": forecast_id, "revision": 1} if n == 1 else None


def forecast_key(fc) -> str:
    """The INPUT KEY of a forecast (LINE_CORRECTNESS.md C11): everything in its content except the time it was made -
    offer revision (offer_snapshot_ids), every input record id, model / artifact / data / calibration / grade-policy /
    stake-policy versions (data_version = the hash of the feature row), and the output those inputs determine. Two
    forecasts with one key are the same forecast made twice: only the first is stored."""
    d = fc.hash_payload()
    d.pop("forecast_at", None)
    return forecast_input_digest(d)


def forecast_input_digest(d):
    """Shared canonical encoding for input-key writes and read-only carried snapshot keys."""
    import hashlib
    return hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                                     default=str).encode("utf-8")).hexdigest()[:32]


def confirmed_at(con, fc, as_of=None):
    """fc-confirm-1204: the last time a forward run re-made this exact forecast from the same inputs, or None (never
    re-confirmed, a store from before migration 9, a key that indexes another forecast, a time after as_of, or a time
    not later than the forecast's own forecast_at). Read only; never raises.
    Only the LATEST confirmation is kept (one column, no per-run history: a row per forecast per run would grow the store
    every 30 min). A read as of a past time before that latest confirmation therefore sees None - main's rule (newest
    forecast_at) - not an earlier confirmation; production reads are as of now (snapshots / pool / record builds)."""
    try:
        r = con.execute("SELECT forecast_id, confirmed_at FROM forecast_keys WHERE input_key = ?",
                        (forecast_key(fc),)).fetchone()
    except Exception:                                   # noqa: BLE001 - no column / table yet: the made time stands
        return None
    if not r or r[0] != fc.forecast_id or not r[1]:
        return None
    c = str(r[1])
    if (as_of and c > as_of) or c <= (fc.forecast_at or ""):
        return None
    return c


def backfill_forecast_keys(con) -> dict:
    """Index the input keys of forecasts stored before migration 3 (oldest first: the first forecast of a key is the
    one kept as its reference). Additive: INSERT OR IGNORE into forecast_keys; no forecast is touched."""
    n = 0
    for r in con.execute("SELECT record_id, league, known_at, payload FROM records WHERE kind='forecast' "
                         "ORDER BY rid").fetchall():
        try:
            fc = _rec(r)
        except (ContractError, TypeError, ValueError):
            continue
        n += con.execute("INSERT OR IGNORE INTO forecast_keys (input_key, forecast_id, league, known_at) "
                         "VALUES (?,?,?,?)", (forecast_key(fc), r["record_id"], r["league"], r["known_at"])).rowcount
    return {"indexed": n}


def withdrawn(rec, observed_at):
    """The 'removed' revision for an offer a COMPLETE read no longer lists. Its time is OUR observation (the source
    published nothing), so source_updated_at is cleared: a delayed older response is then ordered by observation
    time and cannot reopen it (is_late)."""
    from dataclasses import replace
    return replace(rec, availability="removed", observed_at=observed_at, known_at=observed_at,
                   source_updated_at=None, source_time_unknown=True)


def row_name(con, rid):
    """The record id stored at row `rid`, or None. What a job kept "up to row N" is only good for the store it was read
    from: it keeps this name with N, and another name there = another store (a restored copy): read whole (join-1223)."""
    r = con.execute("SELECT record_id FROM records WHERE rid = ?", (rid,)).fetchone()
    return r[0] if r else None


def put_many(con, recs, then=None) -> dict:
    """One transaction for the whole batch (BEGIN IMMEDIATE): a crash or kill mid-batch leaves none of it.
    then: more records of the same transaction, stored after `recs` and counted apart (["then"]): a board read's
    withdrawals, so that no reader sees the new lines beside the ones they replace."""
    counts = {"inserted": 0, "duplicate": 0, "revision": 0, "invalid": 0, "late": 0, "unchanged": 0}
    later = dict(counts)
    ids, bad = [], []
    with write_tx(con):
        for tally, part in ((counts, recs), (later, then or ())):
            for r in part:
                try:
                    res = put(con, r, commit=False)
                except ContractError as e:
                    tally["invalid"] += 1
                    bad.append((r, str(e)))
                    continue
                tally[res["status"]] += 1
                ids.append(res["record_id"])
    for r, e in bad:
        quarantine(con, r.KIND, r.identity()[0], r.identity()[1], f"invalid: {e[:160]}", r.to_dict(),
                   getattr(r, "league", None))
    return {**counts, "record_ids": ids, **({"then": later} if then is not None else {})}


def repair_prefix_duplicates(con, dry_run=False, _in_tx=False) -> dict:
    """One-time, ADDITIVE repair of stores written before c0cc754: put() then matched a returning content against ANY
    earlier revision, so A -> B -> A only moved revision 1's sighting columns (last_seen_at / seen_count: "revision 1
    counted twice") and 'latest' kept B. Evidence in the old rows: an earlier revision SEEN AFTER the current one was
    last seen. For each such identity a new revision is appended with the most recently seen content, known_at =
    observed_at = that sighting time (the only time we know it was listed again; the exact return time is lost),
    origin = REPAIR_ORIGIN:<source record id>. Nothing is updated or deleted. -> report."""
    q = (f"SELECT o.kind, o.source, o.source_key, o.record_id, o.revision, o.last_seen_at, o.content_hash, "
         f"cur.content_hash AS cur_h FROM records o JOIN (SELECT r.* FROM records r JOIN (SELECT kind, source, "
         f"source_key, MAX(revision) rv FROM records WHERE kind != 'forecast' AND {CURRENT_SQL} GROUP BY kind, source, "
         f"source_key HAVING COUNT(*) > 1) mx ON r.kind = mx.kind AND r.source = mx.source AND "
         f"r.source_key = mx.source_key AND r.revision = mx.rv) cur ON o.kind = cur.kind AND o.source = cur.source "
         f"AND o.source_key = cur.source_key AND o.revision < cur.revision WHERE o.late = 0 AND "
         f"o.last_seen_at IS NOT NULL AND o.last_seen_at > COALESCE(cur.last_seen_at, cur.observed_at, cur.known_at)")
    best = {}
    for r in con.execute(q).fetchall():
        if r["content_hash"].split("~", 1)[0] == r["cur_h"].split("~", 1)[0]:
            continue
        k = (r["kind"], r["source"], r["source_key"])
        b = best.get(k)
        if b is None or (r["last_seen_at"], r["revision"]) > (b["last_seen_at"], b["revision"]):
            best[k] = r
    report = {"identities": len(best), "by_kind": {}, "dry_run": bool(dry_run), "repaired": 0}
    for k in sorted(best):
        report["by_kind"][k[0]] = report["by_kind"].get(k[0], 0) + 1
    if dry_run or not best:
        return report

    def apply():
        n = 0
        for (kind, source, source_key), r in sorted(best.items()):
            old = con.execute("SELECT * FROM records WHERE record_id = ?", (r["record_id"],)).fetchone()
            d = _unpack(old["payload"])
            t = r["last_seen_at"]
            if "observed_at" in d:
                d["observed_at"] = t
            if "known_at" in d:
                d["known_at"] = t
            rev = con.execute("SELECT MAX(revision) FROM records WHERE kind=? AND source=? AND source_key=?",
                              (kind, source, source_key)).fetchone()[0] + 1
            h = old["content_hash"].split("~", 1)[0]
            rid = f"{kind}:{source}:{source_key}:r{rev}:{h[:10]}"
            src = old["last_source_updated_at"] or old["source_updated_at"] or d.get("source_updated_at")
            con.execute("INSERT INTO records (kind, record_id, source, source_key, revision, content_hash, "
                        "schema_version, league, event_id, player_id, stat, platform, line, observed_at, known_at, "
                        "stored_at, payload, last_seen_at, late, source_updated_at, last_source_updated_at, origin) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,?)",
                        (kind, rid, source, source_key, rev, f"{h}~r{rev}", old["schema_version"], old["league"],
                         old["event_id"], old["player_id"], old["stat"], old["platform"], old["line"], t, t, now_utc(),
                         _pack(d), t, src, src, f"{REPAIR_ORIGIN}:{r['record_id']}"))
            n += 1
        return n
    if _in_tx:
        report["repaired"] = apply()
    else:
        with write_tx(con):
            report["repaired"] = apply()
    return report


def quarantine(con, kind, source, source_key, reason, payload=None, league=None, observed_at=None, commit=True):
    """Keep an unreliable record OUT of the canonical tables, with its reason. Idempotent per (reason, payload).

    canonical-room 2026-12-22 (SPORTS_CANONICAL_ROOM_1222): an invalid record's payload is the whole record WITH its read
    times, so the same bad line made a new row on every read; and SQLite never finds two NULL keys equal, so an entry
    without a key did too. The read times are not part of the content (as in contracts' HASH_EXCLUDE): such a repeat moves
    last_seen_at / seen_count of the first row. Any other change is still a new row. 0 = a row per read, as before."""
    import hashlib
    raw = json.dumps(payload, sort_keys=True, default=str) if payload is not None else ""
    arch = _archive()
    room = arch.room_on()
    disk0101 = room and arch.disk_room_0101_on()
    timed = room and isinstance(payload, dict) and "kind" in payload and "observed_at" in payload
    skip_keys = ("observed_at", "known_at", "source_updated_at") if disk0101 else ("observed_at", "known_at")
    content = json.dumps({k: v for k, v in payload.items() if k not in skip_keys}, sort_keys=True,
                         default=str) if timed else raw
    ph = hashlib.sha256(content.encode("utf-8")).hexdigest()
    with _WRITE_LOCK:
        if timed or (room and source_key is None):
            at = observed_at or now_utc()
            seen = con.execute("UPDATE quarantine SET last_seen_at = MAX(COALESCE(last_seen_at, observed_at), ?), "
                               "seen_count = seen_count + 1 WHERE qid = (SELECT qid FROM quarantine WHERE kind = ? AND "
                               "source = ? AND source_key IS ? AND reason = ? AND payload_hash = ? LIMIT 1)",
                               (at, kind, source, source_key, reason, ph)).rowcount
            if seen:
                if commit:
                    con.commit()
                return
        elif disk0101:
            # Skip INSERT OR IGNORE when the row already exists so SQLite AUTOINCREMENT does not bump sqlite_sequence
            # and dirty WAL pages on every unchanged repeat (live: ~600 PrizePicks NFL quarantine rows every pass).
            if con.execute("SELECT 1 FROM quarantine WHERE kind = ? AND source = ? AND source_key IS ? AND "
                           "reason = ? AND payload_hash = ? LIMIT 1",
                           (kind, source, source_key, reason, ph)).fetchone():
                return
        con.execute("INSERT OR IGNORE INTO quarantine (kind, source, source_key, league, reason, payload_hash, "
                    "observed_at, payload) VALUES (?,?,?,?,?,?,?,?)",
                    (kind, source, source_key, league, reason, ph, observed_at or now_utc(), raw[:4000]))
        if commit:
            con.commit()


def quarantine_many(con, items, league=None, observed_at=None):
    # the inserts AND the commit under the write lock: an unlocked commit on a shared connection cut another thread's
    # BEGIN IMMEDIATE batch short (bug sweep 2026-11-06 #45). Another thread's write_tx holds this lock end to end.
    with _WRITE_LOCK:
        for x in items:
            quarantine(con, x["kind"], x["source"], x.get("source_key"), x["reason"], x.get("payload"), league,
                       observed_at, commit=False)
        con.commit()
    return len(items)


def size_mb(path=None):
    p = Path(path) if path else db_path()
    tot = 0
    for suffix in ("", "-wal", "-shm"):
        q = Path(str(p) + suffix)
        if q.exists():
            tot += q.stat().st_size
    return tot / 1e6


# ------------------------------------------------------------------------------------------------------------- reads
def _rec(row):
    return from_dict(_unpack(row["payload"])) if row else None


def get(con, record_id):
    row = con.execute("SELECT payload FROM records WHERE record_id = ?", (record_id,)).fetchone() or \
        _archive().row_by_record_id(con, record_id)
    return _rec(row)


def row_meta(con, record_id):
    """Bookkeeping of one stored revision: observation times (observed_at = first, last_seen_at = newest), source
    times (source_updated_at = first, last_source_updated_at = newest), late / origin, revision. Hot or archived."""
    row = con.execute("SELECT record_id, kind, source, source_key, revision, content_hash, observed_at, known_at, "
                      "stored_at, last_seen_at, seen_count, late, source_updated_at, last_source_updated_at, origin, "
                      "payload FROM records WHERE record_id = ?", (record_id,)).fetchone() or \
        _archive().row_by_record_id(con, record_id)
    if not row:
        return None
    out = {k: row[k] for k in row.keys() if k not in ("payload", "rid")}
    out["last_source_updated_at"] = current_times(row)[1]
    return out


def revisions(con, kind, source, source_key):
    """Every stored revision, oldest first: [(meta, record)]."""
    rows = con.execute(f"SELECT * FROM {_span(kind, con)} WHERE kind=? AND source=? AND source_key=? ORDER BY revision",
                       (kind, source, source_key)).fetchall()
    return [({k: r[k] for k in ("record_id", "revision", "known_at", "content_hash", "late", "origin", "last_seen_at",
                                "observed_at", "source_updated_at")}, _rec(r)) for r in rows]


def latest(con, kind, source, source_key, as_of=None):
    q = f"SELECT * FROM {_span(kind, con)} WHERE kind=? AND source=? AND source_key=? AND {CURRENT_SQL}"
    a = [kind, source, source_key]
    if as_of:
        q += " AND known_at <= ?"
        a.append(as_of)
    row = con.execute(q + " ORDER BY revision DESC LIMIT 1", a).fetchone()
    return _rec(row)


def current_record_id(con, kind, source, source_key):
    """The CURRENT revision's record id of one identity (one indexed lookup, records_current) - the cheap live check
    slip copy uses against a cached pool. A copy is only for a listed (hot) offer: an archived one is not current."""
    row = con.execute(f"SELECT record_id FROM records WHERE kind=? AND source=? AND source_key=? AND {CURRENT_SQL} "
                      "ORDER BY revision DESC LIMIT 1", (kind, source, source_key)).fetchone()
    return row[0] if row else None


def _latest_rows(con, kind, where, args, as_of, limit, scoped=False, stream=False):
    """CURRENT revision per identity (store.CURRENT_SQL) among rows matching `where`, known at as_of. A CURRENT (as_of
    None) league-wide offer listing reads the hot window (offers seen in the last SPORTS_ARCHIVE_AFTER_H); point-in-time
    and event / player scoped reads span hot + archive (records_all) - sports/archive.py."""
    if kind == "offer":                             # offers archive; a current league-wide listing is the hot window
        tbl = "records" if (as_of is None and not scoped) else "records_all"
    else:                                           # soccer / tennis stores may archive stat / context (archived_kinds)
        tbl = "records_all" if kind in archived_kinds(con) else "records"
    cond = f"kind = ? AND {CURRENT_SQL}" + (f" AND {where}" if where else "")
    a = [kind] + list(args)
    if as_of:
        cond += " AND known_at <= ?"
        a.append(as_of)
    if tbl == "records_all":                        # spans the archive: select on metadata, then fetch by rid
        return _archive_span_latest(con, cond, a, limit)
    # SQLite's single MAX aggregate returns bare rid from that maximum row. Revisions are unique per identity.
    # Join by primary key so the planner cannot scan every historical offer payload on the outer side.
    # For a full player stat page SQLite otherwise walks the source/revision
    # index for the entire sport to avoid sorting. Unary + preserves the stored
    # text value while letting it seek (kind, player_id) and group that small set.
    # The archive reader and pre-migration compatibility views still work.
    group = "+source, source_key" if kind == "stat" and where == "player_id=?" else "source, source_key"
    q = (f"SELECT r.* FROM (SELECT rid, MAX(revision) AS rv FROM {tbl} WHERE {cond} "
         f"GROUP BY {group}) z CROSS JOIN {tbl} r "
         f"WHERE r.rid = z.rid AND r.kind = ? ORDER BY r.known_at DESC, r.source, r.source_key LIMIT ?")
    cursor = con.execute(q, a + [kind, int(limit)])
    return cursor if stream else cursor.fetchall()


def _archive_span_latest(con, cond, args, limit, *, allow_source=None, payload_only=False):
    """_latest_rows over hot + archive without a self-join of the view (which would read every archived file): one
    GROUP BY on records_meta_all (SQLite returns the bare columns of the MAX(revision) row - the same row the hot
    query joins back to), then the chosen rows from records_all by rid, in the same order."""
    picks = _archive_heads(con, cond, args, limit)
    return _selected_rows(con, picks, allow_source, payload_only)


def _archive_heads(con, cond, args, limit):
    return con.execute(f"SELECT rid, known_at, source, source_key, MAX(revision) FROM records_meta_all WHERE {cond} "
                       "GROUP BY source, source_key ORDER BY known_at DESC, source, source_key LIMIT ?",
                       list(args) + [int(limit)]).fetchall()


def _selected_rows(con, picks, allow_source, payload_only):
    rids = [r[0] for r in picks if allow_source is None or allow_source(r[2])]
    got = {}
    # Each archived column can trigger a file lookup. Settlement needs only identity and payload.
    fields = "rid, record_id, payload" if payload_only else "*"
    for part in _archive().fetch_order(con, rids):  # grouped by archive file: each file is decoded once
        for r in con.execute(f"SELECT {fields} FROM records_all WHERE rid IN ({','.join('?' * len(part))})", part):
            got[r["rid"]] = r
    return [got[x] for x in rids if x in got]


def offers(con, league=None, event_id=None, player_id=None, stat=None, platform=None, as_of=None, limit=5000):
    return list(iter_offers(con, league, event_id, player_id, stat, platform, as_of, limit))


def iter_offers(con, league=None, event_id=None, player_id=None, stat=None, platform=None, as_of=None, limit=5000,
                platforms=None, exclude_platforms=None):
    """CURRENT revision of each offer (per platform + provider offer id) known at as_of -> [(record_id, OfferSnapshot)].
    The board, the player card, the slip pool / validation and new forecasts all read offers through this one rule.
    platforms / exclude_platforms keep (drop) whole identities by platform - an offer's identity source IS its platform
    (OfferSnapshot.identity), so each kept identity has the same current revision and the same relative order as in
    the unfiltered listing, and only the kept identities' rows are read (model-forward 2026-11-11: the target list and
    the market-quote list each read every current offer row of the league)."""
    w, a = _offer_where(league, event_id, player_id, stat, platform, platforms, exclude_platforms)
    rows = _latest_rows(con, "offer", " AND ".join(w), a, as_of, limit,
                        scoped=event_id is not None or player_id is not None, stream=True)
    for r in rows:
        yield r["record_id"], _rec(r)


def scoped_offer_payloads(con, event_id, allow_source, limit=100000, run=None):
    """Same order and revision window as offers(event_id=...). Filter by
    immutable OfferSnapshot.identity()[0] *after* the limit. No settlement
    reader should have to decompress unused price-reference payloads.
    run: a settle run's index-only selection (settle_run.Run), the same rows.
    """
    if not event_id:
        raise ValueError("expected an event")
    from time import perf_counter
    from . import settle_archive_reuse, settle_heads

    started = perf_counter()
    picks = run.current(event_id, limit) if run is not None else None
    if picks is None:
        picks = settle_heads.current(con, event_id, limit, CURRENT_SQL)
    narrow = picks is not None
    if not narrow:
        picks = _archive_heads(con, f"kind = ? AND {CURRENT_SQL} AND event_id = ?", ["offer", event_id], limit)
    selected = perf_counter()
    rows = _selected_rows(con, picks, allow_source, True)
    loaded = perf_counter()
    result = [(r["record_id"], _rec(r)) for r in rows]
    settle_archive_reuse.timing(narrow, selected - started, loaded - selected, perf_counter() - loaded)
    return result


def current_offer_heads(con, league=None, event_id=None, platform=None, limit=5000):
    """The identities store.offers(con, league=, event_id=, platform=, limit=) returns, same filter / CURRENT rule / order
    / limit, from METADATA only (records_meta_all: no payload is decoded, no archive file is read) ->
    [(rid, source, source_key, platform)]. Event-scoped (the books sink's withdrawal check, arbfresh-1130)."""
    if event_id is None:
        raise ValueError("current_offer_heads is event-scoped")
    w, a = _offer_where(league, event_id, None, None, platform, None, None)
    cond = f"kind = ? AND {CURRENT_SQL} AND " + " AND ".join(w)
    rows = con.execute(f"SELECT rid, known_at, source, source_key, platform, MAX(revision) FROM records_meta_all WHERE "
                       f"{cond} GROUP BY source, source_key ORDER BY known_at DESC, source, source_key LIMIT ?",
                       ["offer"] + a + [int(limit)]).fetchall()
    return [(r[0], r[2], r[3], r[4]) for r in rows]


def records_by_rid(con, rids, batch=400):
    """(rid, record) for each of `rids`: hot rows by primary key, archived rows streamed from their files
    (archive.stream_payloads - not through the shared file LRU). Order: the hot ones in the order given, then the
    archived ones file by file; each record is decoded only when the caller takes it."""
    rids = list(rids)
    found = set()
    for i in range(0, len(rids), batch):
        part = rids[i:i + batch]
        got = {r[0]: r[1] for r in con.execute(f"SELECT rid, payload FROM records WHERE rid IN "
                                               f"({','.join('?' * len(part))})", part).fetchall()}
        for rid in part:
            if rid in got:
                found.add(rid)
                yield rid, from_dict(_unpack(got[rid]))
    rest = [r for r in rids if r not in found]
    if rest:
        for rid, payload in _archive().stream_payloads(con, rest):
            yield rid, from_dict(_unpack(payload))


def _offer_where(league, event_id, player_id, stat, platform, platforms, exclude_platforms):
    w, a = [], []
    for col, v in (("league", league), ("event_id", event_id), ("player_id", player_id), ("stat", stat),
                   ("platform", platform)):
        if v is not None:
            # books-slow 2026-11-11: an event-scoped read must be served by the event index (records_event /
            # archive_rows_event / arch_segs_event). With "platform = ?" SQLite (no ANALYZE stats) chose
            # records_feed_seen (kind, platform) and read the table row of EVERY stored revision of that platform, all
            # leagues, once per game per platform in the books sink. Unary + only stops the other columns being used as
            # index keys; the rows returned are the same.
            w.append(f"+{col} = ?" if event_id is not None and col in ("league", "platform", "stat") else f"{col} = ?")
            a.append(v)
    for op, ps in (("IN", platforms), ("NOT IN", exclude_platforms)):
        if ps is not None:
            ps = sorted(set(ps))
            w.append(f"source {op} ({','.join('?' * len(ps))})" if ps else ("0" if op == "IN" else "1"))
            a.extend(ps)
    return w, a


def events(con, league=None, as_of=None, limit=2000):
    rows = _latest_rows(con, "event", "league = ?" if league else "", [league] if league else [], as_of, limit)
    return [(r["record_id"], _rec(r)) for r in rows]


def history(con, player_id, stat, before, as_of=None, limit=200):
    """A player's stat observations from events that STARTED before `before`, as known at as_of (default = before).
    -> [(record_id, StatObservation, event_start)] newest first. Enforces chronology: an event that starts at or after
    `before` is never returned, and nothing known after as_of is used."""
    as_of = as_of or before
    if as_of > before:
        raise LeakageError("history as_of later than the forecast time")
    rows = _latest_rows(con, "stat", "player_id = ? AND stat = ?", [player_id, stat], as_of, 100000)
    out = []
    for r in rows:
        obs = _rec(r)
        ev = latest(con, "event", "espn", obs.event_id, as_of=as_of) or _any_event(con, obs.event_id, as_of)
        start = ev.start_utc if ev else None
        if start is None or start >= before:
            continue
        out.append((r["record_id"], obs, start))
    out.sort(key=lambda x: x[2], reverse=True)
    return out[:limit]


def _any_event(con, event_id, as_of):
    row = con.execute("SELECT * FROM records WHERE kind='event' AND source_key=? AND known_at <= ? AND "
                      f"{CURRENT_SQL} ORDER BY revision DESC LIMIT 1", (event_id, as_of)).fetchone()
    return _rec(row)


def forecasts(con, league=None, event_id=None, player_id=None, model_version=None, limit=5000):
    w, a = ["kind = 'forecast'"], []
    for col, v in (("league", league), ("event_id", event_id), ("player_id", player_id)):
        if v is not None:
            w.append(f"{col} = ?")
            a.append(v)
    rows = con.execute(f"SELECT * FROM records WHERE {' AND '.join(w)} ORDER BY known_at DESC LIMIT ?",
                       a + [int(limit)]).fetchall()                # forecasts are never archived (sports/archive.py)
    recs = [(r["record_id"], _rec(r)) for r in rows]
    return [x for x in recs if model_version is None or x[1].model_version == model_version]


def settlements(con, offer_id=None, platform=None, forecast_id=None, *, include_late=True):
    """Every settlement revision, oldest first. Current readers select the latest non-delayed revision."""
    w, a = ["kind = 'settlement'"], []
    if not include_late:
        w.append(CURRENT_SQL)
    if platform:
        w.append("platform = ?")
        a.append(platform)
    if offer_id:
        w.append("source_key LIKE ?")
        a.append(f"{offer_id}|%")
    rows = con.execute(f"SELECT * FROM records WHERE {' AND '.join(w)} ORDER BY source_key, revision", a).fetchall()
    recs = [(r["record_id"], _rec(r)) for r in rows]
    if forecast_id:
        recs = [x for x in recs if forecast_id in x[1].affected_forecast_ids]
    return recs


def assert_known_before(con, record_ids, forecast_at):
    """The leakage guard for model joins: every input record must have been known at or before forecast_at."""
    bad = []
    for rid in record_ids:
        m = row_meta(con, rid)
        if m is None:
            bad.append(f"{rid}: unknown record")
        elif m["known_at"] > forecast_at:
            bad.append(f"{rid}: known_at {m['known_at']} > forecast_at {forecast_at}")
    if bad:
        raise LeakageError("; ".join(bad[:5]))
    return True


def quarantine_counts(con, kind=None):
    q = "SELECT kind, source, reason, COUNT(*) n FROM quarantine"
    a = []
    if kind:
        q += " WHERE kind = ?"
        a.append(kind)
    return [dict(r) for r in con.execute(q + " GROUP BY kind, source, reason ORDER BY n DESC", a).fetchall()]


def counts(con):
    rows = con.execute("SELECT kind, league, platform, COUNT(*) n, COUNT(DISTINCT source || '|' || source_key) ids, "
                       "MIN(known_at) first, MAX(known_at) last FROM records GROUP BY kind, league, platform").fetchall()
    return [dict(r) for r in rows]
