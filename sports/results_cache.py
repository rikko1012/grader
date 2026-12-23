"""rc-1 (results-fast-1210): the public Results build (sports/results_public.py, job "results-public") without re-reading
the whole season every 30 minutes. Same file, byte for byte; no grading, chance, side or letter changes.

WHY. results_public.build read EVERY settled forecast of the season on every run (decode, offer identities, archive
lookups, as-shown reads, one spill row per forecast revision): ~179 s in early November, killed at the 900 s timeout by
December (live 2026-12-10: 894.2 s ok, 900.1 s timeout). Settled games do not change, so their work is kept.

WHAT IS CACHED. The build reads the season in chunks (results_public.event_batches: the sorted settled events, 4 per
pass). Per chunk this module keeps the chunk's REDUCTION - what league_block's first half leaves in its spill tables
for those rows, computed by the same code (results_public._rows_from -> _spill_rows -> the representative query):
  * raw counts (rows, settled, leans) and the chunk's settled games;
  * the chunk's representatives (one per game x player x stat x model) with their sort keys (source rank, closeness,
    forecast time, forecast id, arrival number);
  * its head-to-head rows that pass the head-to-head line rule (results_public._HH_WHERE, own / lines from the chunk's
    representatives) and its mvlean-1 open lines (opn).
Every key in those tables starts with the game, and a chunk reads only its own games' forecasts, so a chunk's reduction
is exactly its share of the season's tables (a chunk whose rows name another game is never cached: the league falls
back to the full stream). Arrival numbers are chunk-local and offset when assembled (the stream's order), so the
assembled spill tables equal the full build's and league_block's own tail (one-pick-per-prop, summaries, intervals,
grades, recent, calendar, head to head) runs unchanged on them.

WHEN A CHUNK IS RE-READ (else its reduction is used):
  * its events changed: per event (count, newest rid, rid sum) of its settlement and forecast records (learning.event_sig
    rule, index-only) - a correction, a late settlement or a new forecast is a new row;
  * the chunk list moved (a newly settled event sorted into the middle: every later chunk is a new key);
  * the as-shown store changed for any of its forecasts: per shown.db table (shown, shown_cf, shown_as) the (count, max
    rowid, rowid sum, content check) of the rows of the chunk's forecast ids, read every run (rows appended or removed
    after the fill -> re-read). Taken against the high-water rowid read BEFORE the chunk was read, so a row written during
    the read also forces a re-read. Only shown_as is append-only BY TRIGGER (update / delete abort). shown and shown_cf
    rely on their writer's INSERT OR IGNORE (first write wins) - nothing in the file stops an in-place UPDATE, which the
    rowid triple cannot see; the content check (an integer sum over the columns the read uses: shown p_over / p_under /
    p_push to 1e-6, shown_cf `why` length + first character) catches such an edit of those values in the same bounded
    scan. It is a cheap check, not a content hash;
  * the context changed: SPORTS_PP_ONESIDED / _FROM, SPORTS_LATEST_LINE (league), the Grader model list (NBA_STATS8),
    or the code that produces a reduction (CODE: the source of the functions the chunk read and its reduction call -
    _hashed(), function by function - plus the whole contracts/ and spill.py files; a deploy that edits any of it re-reads
    all, an edit of league_block's tail or of any other code does not).
Never cached (used for this run only, as the full build would have used it):
  * a chunk whose offer read failed inside one_sided_forecast (it reads failures as "not one-sided");
  * a chunk read while an archive lookup was degraded: archive._has_tables / _has2 swallow sqlite3.Error and answer "no
    archive", so store.get answers None for an archived offer and identities_by_record_id {} (forecasts left unlinked).
    During a chunk read both are wrapped (_watch_reads, this thread only, same answers): a "no" is checked again on
    sqlite_master, and a check that fails or finds the table marks the chunk. archive.install swallows the same error
    when the store connection opens (records_all = the hot table only): a records_all view without the archive tables
    the store holds marks every chunk of the run (_archive_view_note);
  * a chunk whose rows miss a shown / calibration-fallback / as-shown mark the store holds (get_many / fallback_many
    swallow read errors).

COLD CACHE. Missing chunks are read in order until SPORTS_RESULTS_CACHE_BUDGET_S (600 s); a fill that does not finish
saves what it read and the run ends cleanly without writing the file (the last results_public.json stays), so the next
run continues - no 900 s kill, no failure back-off. The first run after a deploy that changes CODE is such a run. Every
run reports results_cache {partial, chunks_done, chunks_total, ...} in its result; sheets.main keeps it in
results_stages.json, which the admin ops route shows (results_stages) - a partial run is visible there, its exit stays 0.

File: <SPORTS_DATA_DIR>/results_public_cache.db (own file; the store stays read-only). Entries of chunks no longer in
the list are deleted after a complete fill. Unreadable / corrupt file -> deleted and refilled; unwritable -> the full
stream (the old build). SPORTS_RESULTS_CACHE=0 -> the full stream every run (rollback; the tests' reference build).
"""
from __future__ import annotations

import contextvars
import hashlib
import inspect
import json
import os
import pickle
import sqlite3
import sys
import time
import zlib
from contextlib import contextmanager
from pathlib import Path

from . import config, grade_rules, snapshots, spill, store

VERSION = "rc-1"
FILE = "results_public_cache.db"
SHOWN_TABLES = ("shown", "shown_cf", "shown_as")
_PLANS = {}                     # league -> [entry ids, in chunk order] from the last complete fill (this process)
_MEM = {}                       # negative id -> reduction used for this run only (never written)
_READ = [0]                     # chunks read by the current fill() call
_NOTE = contextvars.ContextVar("results_cache_degraded", default=None)   # the chunk read in progress (this thread)
_ARCH_PROBES = (("_has_tables", "archive_rows"), ("_has2", "arch_revs"))  # archive helper -> the table it looks for
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS entry (id INTEGER PRIMARY KEY, lg TEXT NOT NULL, bkey TEXT NOT NULL, ctx TEXT NOT NULL, "
    "sig TEXT NOT NULL, fp TEXT NOT NULL, n INTEGER NOT NULL, made_at REAL NOT NULL, data BLOB NOT NULL, "
    "UNIQUE (lg, bkey))",
    "CREATE TABLE IF NOT EXISTS fid (b INTEGER NOT NULL, fid TEXT NOT NULL, PRIMARY KEY (b, fid)) WITHOUT ROWID",
)


class CacheReadError(Exception):
    """A kept reduction could not be read back: this league is built from the full stream (results_public._league)."""


class NotLocal(Exception):
    """A chunk's rows name a game outside the chunk: its reduction is not its share of the season's tables."""


def on():
    """SPORTS_RESULTS_CACHE (default ON): only 0 / false / no / off turn it off (the full stream every run)."""
    return os.environ.get("SPORTS_RESULTS_CACHE", "").strip().lower() not in ("0", "false", "no", "off")


def budget_s():
    try:
        return float(os.environ.get("SPORTS_RESULTS_CACHE_BUDGET_S", "600"))
    except ValueError:
        return 600.0


def path() -> Path:
    return config.DATA_DIR / FILE


def _log(**kw):
    print(json.dumps({"job": "results-public", "cache": VERSION, **kw}), file=sys.stderr, flush=True)


# -------------------------------------------------------------------------------------------------------- context
def _hashed():
    """What can change a chunk's reduction -> (functions / classes, (module, constant names), whole files).

    Function by function: everything the chunk read (results_public._rows_from and what it calls: the settlement /
    forecast link, store.get and the archive lookups behind it, the one-sided rule, the shown.db readers, at_line) and
    its reduction (_spill_rows and its keys, the representative query) executes, plus this module's own read / reduce
    code. Checked by sports/tests/test_results_cache_1210.py: every sports function a traced chunk read calls is here or
    in a whole file, and every module constant those functions read is listed. league_block's tail (one pick per prop,
    summaries, intervals, grades, calendar, head to head - _feed_head_to_head) runs on the assembled tables every build,
    so it is NOT hashed: editing it re-reads nothing. Whole files: contracts/ (from_dict dispatches on the record kind
    to any record class) and spill.py (small; the reduction's table / blob layer)."""
    from . import archive, capabilities, forecast_detail, results_public as rp, settlement
    from .model import shown
    me = sys.modules[__name__]
    objs = (
        rp._rows_from, rp.lean_side, rp._source_rank, rp._closeness, rp._rep_key, rp._plat_keys, rp._open_keys,
        rp._hh_key, rp._is_market, rp._scout, rp._spill_rows, rp._flush_spill, rp._ordered, rp._reps_ids_sql,
        rp.event_batches,
        snapshots._event_settlements, snapshots.settled_forecast_links, snapshots.one_sided_forecast,
        store._unpack, store._rec, store.get, store._archive,
        archive._has_tables, archive._has2, archive._heads, archive._archived_rid, archive.row_by_record_id,
        archive.identities_by_record_id, archive.install, archive._Files, archive._Lines,
        capabilities.is_one_sided, capabilities.variant_of, capabilities._pp_one_sided, capabilities.nba8_models,
        capabilities.nba_stats8_on,
        forecast_detail.kind,
        grade_rules._on, grade_rules._from, grade_rules._utc, grade_rules._at_or_after, grade_rules.pp_onesided_on,
        grade_rules.pp_onesided_record_drop, grade_rules.latest_line_on,
        settlement.at_line,
        shown.path, shown.get_many, shown.fallback_many, shown.as_shown_many, shown._decode, shown._pick_key,
        shown.AsShownReadError,
        me.reduce_rows, me._read_chunk, me._watch_reads, me._archive_view_note, me._marks_ok, me._hw, me._fp_upto,
        me._fps, me._sig, me._pack, me._unpack, me._keep_in_memory, me._log, me.NotLocal)
    consts = (
        (rp, ("PICKEM", "SCOUT", "_SPILL_SCHEMA", "_SPILL_BATCH", "_REP_UPSERT", "_LAT_UPSERT", "_OPN_UPSERT",
              "_HH_UPSERT", "_HH_WHERE")),
        (snapshots, ("RESULTS_EVENTS_PER_PASS",)),
        (archive, ("COLS", "LINE_COLS", "LINE_DEFAULTS", "DIM_COLS", "FILE_COLS", "TS", "META", "PARSED_ROWS_MAX")),
        (capabilities, ("UNGRADED_VARIANTS", "PP_STANDARD", "NBA_STATS8_VERSION", "_ON")),
        (forecast_detail, ("MARKET_MODELS",)),
        (grade_rules, ("MVLEAN_VERSION", "_YES", "_NO")),
        (shown, ("CHUNK", "AS_COLS", "_JSON_COLS", "PICKEM_FIRST")),
        (me, ("VERSION", "SHOWN_TABLES", "_EMPTY_FP", "_CONTENT", "_ARCH_PROBES")))
    files = sorted((config.PKG_DIR / "contracts").glob("*.py")) + [Path(spill.__file__)]
    return objs, consts, files


def _source(obj):
    return inspect.getsource(obj)


def _stable(v):
    """repr with sets in a fixed order (a set's iteration order changes between processes)."""
    if isinstance(v, (set, frozenset)):
        return "{" + ", ".join(sorted(_stable(x) for x in v)) + "}"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{_stable(k)}: {_stable(x)}" for k, x in v.items()) + "}"
    if isinstance(v, (list, tuple)):
        return "(" + ", ".join(_stable(x) for x in v) + ")"
    return repr(v)


def _code():
    """Hash of _hashed(): the source of each function / class, the listed constants and the whole files (an edit of any
    of it -> every chunk is re-read; an edit of anything else -> nothing)."""
    objs, consts, files = _hashed()
    h = hashlib.sha256(VERSION.encode())
    for obj in objs:
        h.update(f"|{getattr(obj, '__module__', '')}.{getattr(obj, '__qualname__', '')}|".encode())
        h.update(_source(obj).encode())
    for mod, names in consts:
        for n in names:
            h.update(f"|{mod.__name__}.{n}=".encode() + _stable(getattr(mod, n)).encode())
    for f in files:
        h.update(f"|{f.name}|".encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


def _context(lg, code):
    from . import results_public as rp
    return json.dumps([code, lg, grade_rules.pp_onesided_on(), str(grade_rules._from("SPORTS_PP_ONESIDED_FROM")),
                       grade_rules.latest_line_on(lg), list(rp._scout())])


def _sig(con, events):
    """Per event (count, newest rid, rid sum) of its settlement and forecast records - index-only (records_event)."""
    out = []
    for ev in events:
        for kind in ("settlement", "forecast"):
            n, top, tot = con.execute("SELECT COUNT(*), MAX(rid), SUM(rid) FROM records WHERE kind=? AND event_id=?",
                                      (kind, ev)).fetchone()
            out.append(f"{n}:{top}:{tot}")
    return "|".join(out)


# ------------------------------------------------------------------------------------------------- the cache file
def _open():
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    # uri=True: _attach opens shown.db read-only through its URI (mode=ro)
    cc = sqlite3.connect(p.as_uri(), uri=True, timeout=30, isolation_level=None)
    try:
        cc.execute("PRAGMA journal_mode=WAL")
        cc.execute("PRAGMA synchronous=NORMAL")
        for ddl in _SCHEMA:
            cc.execute(ddl)
        cc.execute("SELECT COUNT(*) FROM entry").fetchone()
    except BaseException:
        cc.close()
        raise
    return cc


def _attach(cc):
    """shown.db read-only as `sh` -> the as-shown tables it holds. An unreadable shown.db raises AsShownReadError (the
    build fails and keeps its last file - shown.as_shown_many's rule); no file -> none."""
    from .model.shown import AsShownReadError
    sh = _shown_path()
    if not sh.exists():
        return ()
    try:
        cc.execute("ATTACH DATABASE ? AS sh", (sh.as_uri() + "?mode=ro",))
        tabs = {r[0] for r in cc.execute("SELECT name FROM sh.sqlite_master WHERE type = 'table'")}
    except sqlite3.Error as e:
        cc.close()
        raise AsShownReadError(f"shown.db open: {e}") from e
    return tuple(t for t in SHOWN_TABLES if t in tabs)


def _shown_path():
    from .model import shown
    return shown.path()


def _connect():
    """(connection, shown tables present). A corrupt cache file is deleted and created again once."""
    try:
        cc = _open()
    except sqlite3.DatabaseError as e:
        if not path().exists() or not _is_cache_error(e):
            raise
        _log(state="cache_reset", why=f"{type(e).__name__}: {str(e)[:120]}")
        for suffix in ("", "-wal", "-shm"):
            try:
                os.unlink(str(path()) + suffix)
            except OSError:
                pass
        cc = _open()
    return cc, _attach(cc)


def _is_cache_error(e):
    """A damaged cache file (never a shown.db / disk problem: those are not fixed by deleting the cache)."""
    return any(x in str(e) for x in ("not a database", "malformed", "file is encrypted", "no such column",
                                     "no such table"))


def _hw(cc, tabs):
    """High-water rowid per shown.db table (0 when the table / file is absent)."""
    return [cc.execute(f"SELECT COALESCE(MAX(rowid), 0) FROM sh.{t}").fetchone()[0] if t in tabs else 0
            for t in SHOWN_TABLES]


# The content check per shown.db table: an INTEGER sum (exact, the same whatever order a query plan adds the rows in) over
# the columns the chunk read uses. shown_as is append-only by trigger (its rowid triple is enough); shown / shown_cf are
# kept first-write-wins by their writer's INSERT OR IGNORE only, so an in-place UPDATE keeps the rowid triple - this sum
# catches an edit of the values the record reads (a cheap check in the same scan, not a content hash).
_CONTENT = {
    "shown": ("SUM(CAST(ROUND(s.p_over * 1000000) AS INTEGER) + 3 * CAST(ROUND(s.p_under * 1000000) AS INTEGER) "
              "+ 7 * CAST(ROUND(s.p_push * 1000000) AS INTEGER))"),
    "shown_cf": "SUM(LENGTH(CAST(s.why AS BLOB)) * 1000 + COALESCE(UNICODE(s.why), 0))",
    "shown_as": "0",
}


def _fps(cc, tabs, lg):
    """{entry id: fingerprint} for every entry of the league: per shown.db table (count, max rowid, rowid sum, content
    check) of the rows of the entry's forecast ids. Read errors raise (the build fails and keeps its last file, as
    as_shown_many)."""
    per = {}
    for i, t in enumerate(SHOWN_TABLES):
        if t not in tabs:
            continue
        for b, n, top, tot, cs in cc.execute(f"SELECT f.b, COUNT(*), MAX(s.rowid), SUM(s.rowid), {_CONTENT[t]} FROM fid "
                                             f"f JOIN sh.{t} s ON s.forecast_id = f.fid WHERE f.b IN (SELECT id FROM "
                                             "entry WHERE lg = ?) GROUP BY f.b", (lg,)):
            per.setdefault(b, [[0, 0, 0, 0]] * len(SHOWN_TABLES))[i] = [n, top, tot, cs]
    return {b: json.dumps(v) for b, v in per.items()}


_EMPTY_FP = json.dumps([[0, 0, 0, 0]] * len(SHOWN_TABLES))


def _fp_upto(cc, tabs, b, hw):
    v = [[0, 0, 0, 0] for _ in SHOWN_TABLES]
    for i, t in enumerate(SHOWN_TABLES):
        if t in tabs:
            n, top, tot, cs = cc.execute(f"SELECT COUNT(*), MAX(s.rowid), SUM(s.rowid), {_CONTENT[t]} FROM fid f JOIN "
                                         f"sh.{t} s ON s.forecast_id = f.fid WHERE f.b = ? AND s.rowid <= ?",
                                         (b, hw[i])).fetchone()
            if n:
                v[i] = [n, top, tot, cs]
    return json.dumps(v)


def _marks_ok(cc, tabs, b, hw, rows):
    """Every shown / calibration-fallback / as-shown row (up to hw) of the chunk's forecasts reached its row: else a
    swallowed read error (shown.get_many / fallback_many answer {} on an error) left a row unmarked - never cached."""
    marks = (("shown", "chance", ""), ("shown_cf", "calfb", ""),
             ("shown_as", "as_shown", " AND s.source = 'board' AND s.kind = 'first'"))
    for i, (t, key, extra) in enumerate(marks):
        if t not in tabs:
            continue
        held = {r["forecast_id"] for r in rows if key in r}
        for (fid,) in cc.execute(f"SELECT DISTINCT f.fid FROM fid f JOIN sh.{t} s ON s.forecast_id = f.fid WHERE "
                                 f"f.b = ? AND s.rowid <= ?{extra}", (b, hw[i])):
            if fid not in held:
                return False
    return True


@contextmanager
def _watch_reads():
    """-> a list of the reads that failed or were degraded while a chunk was read (empty: a clean read; else the chunk is
    used for this run only, never kept). Every wrapper answers exactly what the real function answers - only noted:
      * store.get raising (one_sided_forecast reads a failure as 'not one-sided');
      * archive._has_tables / _has2 answering False while their table is there, or with the check itself failing: they
        swallow sqlite3.Error and answer 'no archive', so store.get answers None for an archived offer and
        identities_by_record_id {} (forecasts left unlinked). A False is checked again on sqlite_master (one indexed
        lookup; a True is never re-checked).
    Notes go to this thread's chunk read only (_NOTE, a context variable): another thread calling the same functions
    meanwhile gets the real answer and notes nothing."""
    from . import archive
    failed = []
    token = _NOTE.set(failed)
    real_get = store.get
    real_has = {name: getattr(archive, name) for name, _t in _ARCH_PROBES}

    def get(con, record_id):
        try:
            return real_get(con, record_id)
        except Exception:                               # noqa: BLE001 - re-raised; only noted
            note = _NOTE.get()
            if note is not None:
                note.append(f"store.get {record_id}")
            raise

    def probe(name, table, real):
        def has(con):
            ok = real(con)
            note = _NOTE.get()
            if ok or note is None:
                return ok
            try:
                there = con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                                    (table,)).fetchone() is not None
            except sqlite3.Error as e:
                note.append(f"archive.{name}: {type(e).__name__}")
                return ok
            if there:
                note.append(f"archive.{name}: answered no archive, {table} is there")
            return ok
        return has
    store.get = get
    for name, table in _ARCH_PROBES:
        setattr(archive, name, probe(name, table, real_has[name]))
    try:
        yield failed
    finally:
        store.get = real_get
        for name, _t in _ARCH_PROBES:
            setattr(archive, name, real_has[name])
        _NOTE.reset(token)


def _archive_view_note(con):
    """archive.install swallows sqlite3.Error when the store connection opens (store.connect): records_all is then the
    hot table only, so store.get answers None for every archived offer of the run. -> why (every chunk read this run is
    then used for this run only), or None when records_all reads the archive tables the store holds."""
    try:
        have = sorted(r[0] for r in con.execute("SELECT name FROM main.sqlite_master WHERE type = 'table' AND name IN "
                                                "('archive_rows', 'arch_revs')"))
        if not have:
            return None
        row = con.execute("SELECT sql FROM temp.sqlite_master WHERE type = 'view' AND name = 'records_all'").fetchone()
    except sqlite3.Error as e:
        return f"archive view check: {type(e).__name__}"
    sql = (row[0] if row else None) or ""
    missing = [t for t in have if t not in sql]
    return f"records_all without {', '.join(missing)}" if missing else None


# ------------------------------------------------------------------------------------------------------ reduction
def reduce_rows(lg, rows):
    """One chunk's rows -> its reduction (see the module doc), with results_public's own spill code and queries."""
    from . import results_public as rp
    with spill.Spill("results-public") as sp:
        for ddl in rp._SPILL_SCHEMA:
            sp.execute(ddl)
        raw = rp._spill_rows(sp, iter(rows))
        reps = list(rp._ordered(sp, "rep", rp._reps_ids_sql(lg), "t.r0, t.r1, t.fa, t.fid, t.k_seq, t.blob"))
        scout_mv = rp._scout()
        own, lines = [], []
        for *_k, blob in reps:                          # = league_block's own / lines (one representative per key)
            r = spill.unpack(blob)
            if r.get("model") in scout_mv:
                ln = round(float(r["line"]), 3)
                own.append((repr((r["event_id"], r["player_id"], r["stat"], r.get("model"))), ln))
                lines.append((repr((r["event_id"], r["player_id"], r["stat"], ln)),))
        sp.executemany("INSERT OR REPLACE INTO own VALUES (?,?)", own)
        sp.executemany("INSERT OR IGNORE INTO lines VALUES (?)", lines)
        hh = list(sp.execute("SELECT h.k, h.k_seq, h.fa, h.prefix, h.k4m, h.ln, h.mkt, h.blob FROM hh h WHERE "
                             + rp._HH_WHERE + " ORDER BY h.k_seq"))
        opn = list(sp.execute("SELECT k, fa, fid, ln FROM opn ORDER BY k"))
    games = sorted({r["event_id"] for r in rows if r["status"] == "settled"}, key=repr)
    return {"n": raw["forecasts"], "settled": raw["settled"], "leans": raw["leans"], "games": games,
            "reps": reps, "hh": hh, "opn": opn}


def _pack(d):
    return zlib.compress(pickle.dumps(d, protocol=pickle.HIGHEST_PROTOCOL), 6)


def _unpack(b):
    return pickle.loads(zlib.decompress(b))


# ----------------------------------------------------------------------------------------------------------- fill
def fill(con, leagues=None, budget=None):
    """Bring every league's chunk reductions up to date (misses read in chunk order until the budget). -> {"complete",
    per league {"chunks", "hits", "read", "uncached", "fallback"}, "results_cache": the run's summary (_summary)}. A
    complete fill leaves the plans for prepared()."""
    _PLANS.clear()
    _MEM.clear()
    _READ[0] = 0
    budget = budget_s() if budget is None else budget
    t0 = time.monotonic()
    out = {"complete": True, "version": VERSION}
    lgs = tuple(leagues or snapshots.LEAGUES)
    try:
        cc, tabs = _connect()
    except (sqlite3.Error, OSError) as e:               # unwritable disk / folder: the full stream, as before
        _log(state="cache_unavailable", why=f"{type(e).__name__}: {str(e)[:120]}")
        for lg in lgs:
            _PLANS[lg] = None
        out["unavailable"] = type(e).__name__
        out["results_cache"] = {"version": VERSION, "partial": False, "unavailable": type(e).__name__}
        return out
    try:
        code = _code()
        for lg in lgs:
            st = _fill_league(con, cc, tabs, lg, code, t0, budget)
            out[lg] = st
            if not st.get("complete", True):
                out["complete"] = False
                break
    finally:
        cc.close()
    out["fill_s"] = round(time.monotonic() - t0, 2)
    out["results_cache"] = _summary(con, out, lgs)
    _log(state="fill", **{k: v for k, v in out.items() if k not in ("version", "results_cache")})
    return out


def _summary(con, out, lgs):
    """The run's cache state for the job result / results_stages.json (admin ops): partial = the budget ran out before
    every chunk was ready (the run wrote no results file; exit 0, the next run continues). chunks_total counts the
    leagues the fill never reached too (their chunk lists are read here: index-only)."""
    from . import settled_scan
    done = total = read = uncached = 0
    for lg in lgs:
        st = out.get(lg)
        if st is None:                                  # after the league that ran out of budget
            try:
                total += len(settled_scan.batches(con, lg))
            except Exception:                           # noqa: BLE001 - a count for ops only
                pass
            continue
        total += st["chunks"]
        done += st["hits"] + st["read"]
        read += st["read"]
        uncached += st.get("uncached", 0)
    phases = {f"{lg}_{k}": out[lg][k] for lg in lgs if isinstance(out.get(lg), dict)
              for k in ("batches_s", "fps_s", "sig_s") if k in out[lg]}    # sched-sweep-1212 telemetry (additive)
    return {"version": VERSION, "partial": not out["complete"], "chunks_done": done, "chunks_total": total,
            "chunks_read": read, "chunks_uncached": uncached, "fill_s": out["fill_s"], **phases}


FPS_FULL_S = 6 * 3600


def _fps_now(cc, tabs, lg, have):
    """_fps, looking only at the shown.db rows written since the last complete fill -> ({entry id: fingerprint}, what the
    fill keeps when it completes). jobs-1223: live 39 s of a run that found nothing.

    An entry whose forecasts have no newer row still has the fingerprint it was last found equal to; one that has is read
    again exactly (_fp_upto). The kept high-water is the one BEFORE that fill compared anything. The rows are written
    once and never changed; an edit or a removal of an old row is found by the full read every FPS_FULL_S, and at once
    when a table lost its newest rows. SPORTS_RESULTS_FPS_NEW=0: the full read every run."""
    hw, now = _hw(cc, tabs), time.time()
    if os.environ.get("SPORTS_RESULTS_FPS_NEW", "1").strip().lower() in ("0", "false", "no", "off"):
        return _fps(cc, tabs, lg), None
    full = json.dumps({"hw": hw, "tabs": list(tabs), "full_at": now})
    try:
        kept = json.loads(cc.execute("SELECT v FROM meta WHERE k = ?", (f"fps:{lg}",)).fetchone()[0])
        old, full_at = [int(x) for x in kept["hw"]], float(kept["full_at"])
        if (kept["tabs"] != list(tabs) or len(old) != len(hw) or any(a > b for a, b in zip(old, hw))
                or not 0 <= now - full_at < FPS_FULL_S):
            return _fps(cc, tabs, lg), full
    except (TypeError, ValueError, KeyError):
        return _fps(cc, tabs, lg), full
    cc.execute("CREATE TEMP TABLE IF NOT EXISTS newfid (fid TEXT PRIMARY KEY) WITHOUT ROWID")
    cc.execute("DELETE FROM temp.newfid")
    for i, t in enumerate(SHOWN_TABLES):
        if t in tabs:
            cc.execute(f"INSERT OR IGNORE INTO temp.newfid SELECT forecast_id FROM sh.{t} WHERE rowid > ? AND "
                       "forecast_id IS NOT NULL", (old[i],))
    out = {e[0]: e[3] for e in have.values()}
    if cc.execute("SELECT 1 FROM temp.newfid LIMIT 1").fetchone():
        for (b,) in cc.execute("SELECT DISTINCT b FROM fid WHERE fid IN (SELECT fid FROM temp.newfid)").fetchall():
            if b in out:
                out[b] = _fp_upto(cc, tabs, b, [2 ** 62] * len(SHOWN_TABLES))
    return out, json.dumps({"hw": hw, "tabs": list(tabs), "full_at": full_at})


def _fill_league(con, cc, tabs, lg, code, t0, budget):
    from . import settled_scan
    # sched-sweep-1212 (telemetry only, never read by the build): where an all-hit fill spends its time - live
    # 2026-12-12 14:39Z fill_s 498 of a 583.8 s run with 106 / 106 chunks cached and 0 read
    tm = time.monotonic()
    ctx = _context(lg, code)
    from . import event_marks                           # jobs-1223: only the rows stored since the last run
    marks = event_marks.read(con, lg)
    if marks is None:
        batches = settled_scan.batches(con, lg)
    else:
        n, evs = snapshots.RESULTS_EVENTS_PER_PASS, list(marks)
        batches = [evs[i:i + n] for i in range(0, len(evs), n)]
    t_batches = time.monotonic() - tm
    have = {bkey: (eid, c, s, fp) for eid, bkey, c, s, fp in cc.execute(
        "SELECT id, bkey, ctx, sig, fp FROM entry WHERE lg = ?", (lg,))}
    tm = time.monotonic()
    fps, fps_seen = _fps_now(cc, tabs, lg, have)
    t_fps = time.monotonic() - tm
    plan, st = [], {"chunks": len(batches), "hits": 0, "read": 0, "uncached": 0, "read_s": 0.0,
                    "batches_s": round(t_batches, 2), "fps_s": round(t_fps, 2), "sig_s": 0.0}
    for part in batches:
        bkey = json.dumps(part)
        tm = time.monotonic()
        sig = _sig(con, part) if marks is None else "|".join(x for ev in part for x in marks[ev])
        st["sig_s"] = round(st["sig_s"] + time.monotonic() - tm, 3)
        e = have.get(bkey)
        if e is not None and e[1] == ctx and e[2] == sig and e[3] == fps.get(e[0], _EMPTY_FP):
            plan.append(e[0])
            st["hits"] += 1
            continue
        if time.monotonic() - t0 > budget and _READ[0]:  # at least one chunk per run: a fill always moves on
            st["complete"] = False
            st["left"] = len(batches) - len(plan)
            return st
        t1 = time.monotonic()
        try:
            eid = _read_chunk(con, cc, tabs, lg, part, bkey, ctx, sig)
        except NotLocal as nl:
            _log(state="not_local", league=lg, why=str(nl)[:200])
            _PLANS[lg] = None                           # this league: the full stream (the old build), never a guess
            st["fallback"] = "not_local"
            return st
        st["read"] += 1
        st["uncached"] += eid < 0                       # used for this run only (a degraded read / a full disk)
        _READ[0] += 1
        st["read_s"] = round(st["read_s"] + time.monotonic() - t1, 2)
        plan.append(eid)
    # complete: forget chunks that are no longer in the list (a moved chunk boundary, a re-keyed chunk)
    keep = {x for x in plan if x > 0}
    gone = [x for (x,) in cc.execute("SELECT id FROM entry WHERE lg = ?", (lg,)) if x not in keep]
    if gone:
        cc.execute("BEGIN")
        for i in range(0, len(gone), 500):
            part = gone[i:i + 500]
            marks = ",".join("?" * len(part))
            cc.execute(f"DELETE FROM fid WHERE b IN ({marks})", part)
            cc.execute(f"DELETE FROM entry WHERE id IN ({marks})", part)
        cc.execute("COMMIT")
        st["dropped"] = len(gone)
    if fps_seen:                                        # every chunk was compared: the next run looks at newer rows only
        cc.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (f"fps:{lg}", fps_seen))
    if plan and min(plan) > 0:                          # what the league is assembled from (results_public.unchanged)
        rows = {r[0]: r[1:] for r in cc.execute("SELECT id, bkey, ctx, sig, fp, made_at FROM entry WHERE lg = ?", (lg,))}
        st["inputs"] = hashlib.sha256(json.dumps([rows[x] for x in plan]).encode()).hexdigest()
    _PLANS[lg] = plan
    return st


def _read_chunk(con, cc, tabs, lg, part, bkey, ctx, sig):
    """Read one chunk the way the full build does and keep its reduction. -> entry id (negative: this run only)."""
    from . import results_public as rp
    hw = _hw(cc, tabs)                                  # BEFORE the read: a shown row written during it -> re-read
    with _watch_reads() as failed:
        view = _archive_view_note(con)                  # the connection's records_all lost the archive at open
        if view:
            failed.append(view)
        rows = rp._rows_from(con, lg, snapshots._event_settlements(con, part))
    evs = set(part)
    stray = next((r["event_id"] for r in rows if r["event_id"] not in evs), None)
    if stray is not None or (rows and any(r["event_id"] is None for r in rows)):
        raise NotLocal(f"{lg} chunk {part[0]}..: a row of {stray!r}")
    data = reduce_rows(lg, rows)
    try:
        cc.execute("BEGIN IMMEDIATE")
        old = cc.execute("SELECT id FROM entry WHERE lg = ? AND bkey = ?", (lg, bkey)).fetchone()
        if old is not None:
            cc.execute("DELETE FROM fid WHERE b = ?", (old[0],))
            cc.execute("DELETE FROM entry WHERE id = ?", (old[0],))
        cur = cc.execute("INSERT INTO entry (lg, bkey, ctx, sig, fp, n, made_at, data) VALUES (?,?,?,?,?,?,?,?)",
                         (lg, bkey, ctx, sig, _EMPTY_FP, data["n"], time.time(), _pack(data)))
        eid = cur.lastrowid
        cc.executemany("INSERT OR IGNORE INTO fid VALUES (?, ?)", ((eid, r["forecast_id"]) for r in rows))
        if failed or not _marks_ok(cc, tabs, eid, hw, rows):
            cc.execute("ROLLBACK")                      # used for this run only, never kept
            _log(state="not_cached", league=lg, chunk=part[0],
                 why=("degraded read: " + "; ".join(sorted(set(failed)))[:200]) if failed else "shown marks")
            return _keep_in_memory(data)
        cc.execute("UPDATE entry SET fp = ? WHERE id = ?", (_fp_upto(cc, tabs, eid, hw), eid))
        cc.execute("COMMIT")
        return eid
    except sqlite3.Error as e:                          # a full disk: this run uses it from memory
        try:
            cc.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        _log(state="not_cached", league=lg, chunk=part[0], why=f"{type(e).__name__}: {str(e)[:120]}")
        return _keep_in_memory(data)


def _keep_in_memory(data):
    eid = min(_MEM, default=0) - 1                     # negative ids: never an entry row
    _MEM[eid] = data
    return eid


# ------------------------------------------------------------------------------------------------------- assemble
def prepared(con, lg):
    """league_block's `prepared` for this league (fills first when build() did not), or None -> the full stream."""
    if lg not in _PLANS:
        st = fill(con, leagues=(lg,), budget=float("inf"))
        if st.get("unavailable"):
            return None
    plan = _PLANS.pop(lg, None)
    if plan is None:
        return None

    def run(sp):
        return assemble(sp, plan)
    return run


def assemble(sp, plan):
    """The season's spill tables from the chunk reductions, in chunk order (arrival numbers offset by the rows before
    the chunk) -> (raw_counts, the representatives in league_block's order)."""
    from . import results_public as rp
    sp.execute("CREATE TABLE crep (id INTEGER PRIMARY KEY, r0 INTEGER, r1 REAL, fa TEXT, fid TEXT, kseq INTEGER, "
               "blob BLOB)")
    n = settled = leans = 0
    games = set()
    cc = None
    try:
        for eid in plan:
            if eid < 0:
                d = _MEM.pop(eid)
            else:
                try:
                    if cc is None:
                        cc = sqlite3.connect(str(path()), timeout=30)
                    d = _unpack(cc.execute("SELECT data FROM entry WHERE id = ?", (eid,)).fetchone()[0])
                except Exception as e:                  # noqa: BLE001 - never a failed build over the cache
                    _drop(cc, eid)
                    _log(state="entry_unreadable", entry=eid, why=f"{type(e).__name__}: {str(e)[:120]}")
                    raise CacheReadError(str(e)) from e
            off = n
            sp.executemany("INSERT INTO crep (r0, r1, fa, fid, kseq, blob) VALUES (?,?,?,?,?,?)",
                           [(r0, r1, fa, fid, ks + off, blob) for r0, r1, fa, fid, ks, blob in d["reps"]])
            sp.executemany("INSERT INTO hh VALUES (?,?,?,?,?,?,?,?)",
                           [(k, ks + off, fa, pre, k4m, ln, mkt, blob) for k, ks, fa, pre, k4m, ln, mkt, blob in d["hh"]])
            sp.executemany("INSERT INTO opn VALUES (?,?,?,?)", d["opn"])
            n += d["n"]
            settled += d["settled"]
            leans += d["leans"]
            games.update(d["games"])
    finally:
        if cc is not None:
            cc.close()
    raw = {"forecasts": n, "settled": settled, "leans": leans, "games": len(games),
           "per_game": round(settled / max(1, len(games)), 1)}
    return raw, rp._ordered(sp, "crep", "SELECT id FROM crep ORDER BY r0, r1, fa DESC, fid, kseq")


def _drop(cc, eid):
    """Forget one kept reduction (its chunk is read again by the next fill)."""
    try:
        cc = cc or sqlite3.connect(str(path()), timeout=30)
        cc.execute("DELETE FROM fid WHERE b = ?", (eid,))
        cc.execute("DELETE FROM entry WHERE id = ?", (eid,))
        cc.commit()
    except Exception:                                   # noqa: BLE001 - a broken file: the next open resets it
        pass


def stats():
    """Read-only size / counts of the cache file (ops)."""
    p = path()
    if not p.exists():
        return {"exists": False}
    con = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        by = {lg: [n, rows] for lg, n, rows in con.execute("SELECT lg, COUNT(*), SUM(n) FROM entry GROUP BY lg")}
        fids = con.execute("SELECT COUNT(*) FROM fid").fetchone()[0]
    finally:
        con.close()
    return {"exists": True, "bytes": sum(os.path.getsize(str(p) + s) for s in ("", "-wal") if os.path.exists(str(p) + s)),
            "chunks": by, "forecast_ids": fids}
