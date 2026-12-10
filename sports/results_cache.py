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
    rowid, rowid sum) of the rows of the chunk's forecast ids, read every run (rows appended or removed after the fill
    -> re-read). Taken against the high-water rowid read BEFORE the chunk was read, so a row written during the read
    also forces a re-read;
  * the context changed: SPORTS_PP_ONESIDED / _FROM, SPORTS_LATEST_LINE (league), the Grader model list (NBA_STATS8),
    or the source of the code that produces a reduction (CODE, hashed - a deploy that edits any of it re-reads all).
Never cached: a chunk whose offer read failed inside one_sided_forecast (it reads failures as "not one-sided"), or whose
rows miss a shown / calibration-fallback / as-shown mark the store holds (get_many / fallback_many swallow read errors)
- such a chunk is used for this run only, as the full build would have used it.

COLD CACHE. Missing chunks are read in order until SPORTS_RESULTS_CACHE_BUDGET_S (600 s); a fill that does not finish
saves what it read and the run ends cleanly without writing the file (the last results_public.json stays), so the next
run continues - no 900 s kill, no failure back-off. The first run after a deploy that changes CODE is such a run.

File: <SPORTS_DATA_DIR>/results_public_cache.db (own file; the store stays read-only). Entries of chunks no longer in
the list are deleted after a complete fill. Unreadable / corrupt file -> deleted and refilled; unwritable -> the full
stream (the old build). SPORTS_RESULTS_CACHE=0 -> the full stream every run (rollback; the tests' reference build).
"""
from __future__ import annotations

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
def _code():
    """Hash of the source of everything that produces a chunk's reduction (any edit -> every chunk is re-read)."""
    from . import capabilities, forecast_detail, results_public as rp, settlement
    from .model import shown
    h = hashlib.sha256(VERSION.encode())
    for obj in (rp._rows_from, rp.lean_side, rp._source_rank, rp._closeness, rp._rep_key, rp._plat_keys, rp._open_keys,
                rp._hh_key, rp._is_market, rp._scout, rp._spill_rows, rp._flush_spill, rp._ordered, rp._reps_ids_sql,
                rp.event_batches, rp.league_block, rp._feed_head_to_head,
                snapshots._event_settlements, snapshots.settled_forecast_links, snapshots.one_sided_forecast,
                store._unpack, store._rec, store.get, store._archive,
                grade_rules._on, grade_rules._from, grade_rules._utc, grade_rules._at_or_after,
                grade_rules.pp_onesided_on, grade_rules.pp_onesided_record_drop, grade_rules.latest_line_on):
        h.update(inspect.getsource(obj).encode())
    h.update(repr((rp._SPILL_SCHEMA, rp._REP_UPSERT, rp._LAT_UPSERT, rp._OPN_UPSERT, rp._HH_UPSERT, rp._HH_WHERE,
                   rp.PICKEM, grade_rules.MVLEAN_VERSION, grade_rules._YES, grade_rules._NO)).encode())
    files = [Path(m.__file__) for m in (settlement, capabilities, forecast_detail, shown, spill, sys.modules[__name__])]
    files += sorted((config.PKG_DIR / "contracts").glob("*.py")) + [config.PKG_DIR / "archive.py"]
    for f in files:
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


def _fps(cc, tabs, lg):
    """{entry id: fingerprint} for every entry of the league: per shown.db table (count, max rowid, rowid sum) of the
    rows of the entry's forecast ids. Read errors raise (the build fails and keeps its last file, as as_shown_many)."""
    per = {}
    for i, t in enumerate(SHOWN_TABLES):
        if t not in tabs:
            continue
        for b, n, top, tot in cc.execute(f"SELECT f.b, COUNT(*), MAX(s.rowid), SUM(s.rowid) FROM fid f JOIN sh.{t} s "
                                         "ON s.forecast_id = f.fid WHERE f.b IN (SELECT id FROM entry WHERE lg = ?) "
                                         "GROUP BY f.b", (lg,)):
            per.setdefault(b, [[0, 0, 0]] * len(SHOWN_TABLES))[i] = [n, top, tot]
    return {b: json.dumps(v) for b, v in per.items()}


_EMPTY_FP = json.dumps([[0, 0, 0]] * len(SHOWN_TABLES))


def _fp_upto(cc, tabs, b, hw):
    v = [[0, 0, 0] for _ in SHOWN_TABLES]
    for i, t in enumerate(SHOWN_TABLES):
        if t in tabs:
            n, top, tot = cc.execute(f"SELECT COUNT(*), MAX(s.rowid), SUM(s.rowid) FROM fid f JOIN sh.{t} s "
                                     "ON s.forecast_id = f.fid WHERE f.b = ? AND s.rowid <= ?", (b, hw[i])).fetchone()
            if n:
                v[i] = [n, top, tot]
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
    """Offer reads that failed while a chunk was read (one_sided_forecast reads a failure as 'not one-sided')."""
    real, failed = store.get, []

    def get(con, record_id):
        try:
            return real(con, record_id)
        except Exception:                               # noqa: BLE001 - re-raised; only noted
            failed.append(record_id)
            raise
    store.get = get
    try:
        yield failed
    finally:
        store.get = real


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
    per league {"chunks", "hits", "read", "fallback"}}. A complete fill leaves the plans for prepared()."""
    _PLANS.clear()
    _MEM.clear()
    _READ[0] = 0
    budget = budget_s() if budget is None else budget
    t0 = time.monotonic()
    out = {"complete": True, "version": VERSION}
    try:
        cc, tabs = _connect()
    except (sqlite3.Error, OSError) as e:               # unwritable disk / folder: the full stream, as before
        _log(state="cache_unavailable", why=f"{type(e).__name__}: {str(e)[:120]}")
        for lg in (leagues or snapshots.LEAGUES):
            _PLANS[lg] = None
        out["unavailable"] = type(e).__name__
        return out
    try:
        code = _code()
        for lg in (leagues or snapshots.LEAGUES):
            st = _fill_league(con, cc, tabs, lg, code, t0, budget)
            out[lg] = st
            if not st.get("complete", True):
                out["complete"] = False
                break
    finally:
        cc.close()
    out["fill_s"] = round(time.monotonic() - t0, 2)
    _log(state="fill", **{k: v for k, v in out.items() if k != "version"})
    return out


def _fill_league(con, cc, tabs, lg, code, t0, budget):
    from . import results_public as rp
    ctx = _context(lg, code)
    batches = rp.event_batches(con, lg)
    have = {bkey: (eid, c, s, fp) for eid, bkey, c, s, fp in cc.execute(
        "SELECT id, bkey, ctx, sig, fp FROM entry WHERE lg = ?", (lg,))}
    fps = _fps(cc, tabs, lg)
    plan, st = [], {"chunks": len(batches), "hits": 0, "read": 0, "read_s": 0.0}
    for part in batches:
        bkey = json.dumps(part)
        sig = _sig(con, part)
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
    _PLANS[lg] = plan
    return st


def _read_chunk(con, cc, tabs, lg, part, bkey, ctx, sig):
    """Read one chunk the way the full build does and keep its reduction. -> entry id (negative: this run only)."""
    from . import results_public as rp
    hw = _hw(cc, tabs)                                  # BEFORE the read: a shown row written during it -> re-read
    with _watch_reads() as failed:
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
            _log(state="not_cached", league=lg, chunk=part[0], why="offer read failed" if failed else "shown marks")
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
