"""sh-1: the chance members SAW for a forecast (REGISTER.md amendment A9a 6).

While a cal-mi-1 market is ON the board shows the calibrated chance, not the raw sm-1 chance in the forecast record.
The forecast record is immutable (its id is a hash of its content), so the shown chance is kept beside it, keyed by
forecast id, in <SPORTS_DATA_DIR>/model/shown.db:

    shown(forecast_id PK, league, stat, line, p_over, p_under, p_push,      <- the displayed (calibrated) chance
          raw_over, raw_under, raw_push,                                    <- the record's raw chance (also kept there)
          cal_version, mode, shown_at)

Written at snapshot-build time (sports/snapshots.write_cal_index) for every board quote whose OWN forecast carries a
cal-mi chance; first write wins (INSERT OR IGNORE) = the chance shown when the forecast first reached the board. Read
by the public results page (sports/results_public.py) so results score what members saw. Nothing is written while every
market is OFF (the file is never created then).

cf-1 (2026-12-03, Codex decision item 2): a forecast the board showed as a calibration-fallback Lean (its stat's cal-mi
parameters are the identity prior, ca["calfb"], or its calibration inputs are invalid) is also recorded, in its own table
so the shown table, its INSERT and every reader of it (get_many, gradecore_export) are untouched:

    shown_cf(forecast_id PK, league, stat, why, rule, shown_at)

A fallback mark is written only when the forecast's shown row is NEW in that same call (first write wins, as above): a
forecast members first saw with a letter before cf-1 keeps that letter in the record. The public record reads the marks
(fallback_many) so its letter is the board's Lean.
"""
from __future__ import annotations

import sqlite3

from .. import config

VERSION = "sh-1"
SCHEMA = """CREATE TABLE IF NOT EXISTS shown (forecast_id TEXT PRIMARY KEY, league TEXT, stat TEXT, line REAL,
    p_over REAL NOT NULL, p_under REAL NOT NULL, p_push REAL NOT NULL, raw_over REAL, raw_under REAL, raw_push REAL,
    cal_version TEXT, mode TEXT, shown_at TEXT)"""
CF_SCHEMA = """CREATE TABLE IF NOT EXISTS shown_cf (forecast_id TEXT PRIMARY KEY, league TEXT, stat TEXT, why TEXT NOT NULL,
    rule TEXT, shown_at TEXT)"""
CF_RULE = "cf-1"
CHUNK = 500


def path():
    return config.DATA_DIR / "model" / "shown.db"


def record(league, items, now, marks=None, stats=None):
    """items: [(forecast_id, stat, line, cal dict from board_view.calibrated)] -> rows newly written to shown.
    cf-1: an item whose cal dict carries "calfb" also writes a shown_cf mark when its shown row is new in this call;
    marks: [(forecast_id, stat, why)] for quotes shown as a fallback Lean with no cal dict (invalid calibration inputs),
    written first-wins. stats (dict, optional) receives {"cf_new": marks newly written}."""
    rows, cf = [], {}
    for fid, stat, line, ca in items:
        if not fid or not ca or ca.get("po") is None or ca.get("pu") is None:
            continue
        raw = list(ca.get("raw") or [None, None, None]) + [None, None, None]
        rows.append((fid, league, stat, line, ca["po"], ca["pu"], ca.get("pp") or 0.0, raw[0], raw[1], raw[2],
                     ca.get("v"), ca.get("mode"), now))
        if ca.get("calfb"):
            cf[fid] = (stat, str(ca["calfb"]))
    extra = [(fid, stat, str(why)) for fid, stat, why in (marks or ()) if fid and why]
    if not rows and not extra:
        return 0
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=30)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute(SCHEMA)
        if cf or extra:
            con.execute(CF_SCHEMA)
        old = set()
        ids = sorted(cf)
        for i in range(0, len(ids), CHUNK):             # cf-1: which fallback forecasts were already shown (keep them)
            part = ids[i:i + CHUNK]
            old.update(f for (f,) in con.execute(
                f"SELECT forecast_id FROM shown WHERE forecast_id IN ({','.join('?' * len(part))})", part))
        before = con.total_changes
        if rows:
            con.executemany("INSERT OR IGNORE INTO shown VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        n = con.total_changes - before
        cfr = [(fid, league, st, why, CF_RULE, now) for fid, (st, why) in cf.items() if fid not in old]
        cfr += [(fid, league, st, why, CF_RULE, now) for fid, st, why in extra]
        if cfr:
            b2 = con.total_changes
            con.executemany("INSERT OR IGNORE INTO shown_cf VALUES (?,?,?,?,?,?)", cfr)
            if stats is not None:
                stats["cf_new"] = con.total_changes - b2
        con.commit()
        return n
    finally:
        con.close()


def get_many(fids):
    """{forecast_id: {"p_over", "p_under", "p_push", "v"}} for the ids that have a shown chance ({} without a file)."""
    p = path()
    ids = sorted({f for f in fids if f})
    if not ids or not p.exists():
        return {}
    try:
        con = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return {}
    out = {}
    try:
        for i in range(0, len(ids), CHUNK):
            part = ids[i:i + CHUNK]
            for fid, po, pu, pp, v in con.execute(
                    f"SELECT forecast_id, p_over, p_under, p_push, cal_version FROM shown WHERE forecast_id IN "
                    f"({','.join('?' * len(part))})", part):
                out[fid] = {"p_over": po, "p_under": pu, "p_push": pp, "v": v}
    except sqlite3.Error:
        return out
    finally:
        con.close()
    return out


def fallback_many(fids):
    """cf-1: {forecast_id: why} for the ids the board showed as a calibration-fallback Lean ({} without the file or the
    table - a shown.db written before cf-1 has none)."""
    p = path()
    ids = sorted({f for f in fids if f})
    if not ids or not p.exists():
        return {}
    try:
        con = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return {}
    out = {}
    try:
        for i in range(0, len(ids), CHUNK):
            part = ids[i:i + CHUNK]
            for fid, why in con.execute(
                    f"SELECT forecast_id, why FROM shown_cf WHERE forecast_id IN ({','.join('?' * len(part))})", part):
                out[fid] = why
    except sqlite3.Error:
        return out
    finally:
        con.close()
    return out


# ================================================================================ sh-2: as-shown snapshots (append-only)
# Codex decision 2026-12-03 B: an IMMUTABLE per-forecast record of what the board SHOWED, written at snapshot-build time
# (sports/snapshots.write_as_shown) - never at member request time - for every board quote whose OWN forecast it served:
#
#   shown_as(seq PK, forecast_id, record_id, platform, league, stat, line, kind 'first' | 'correction', source 'board',
#            side, grade, chance, basis 'excl_push' | 'incl_push', p_win, p_loss, p_push, p_over, p_under,
#            offered (JSON [over, under]), reason ('cf' | 'rc' | 'pe' | 'pb' | 'hold:<code>' | NULL), versions (JSON),
#            detail (JSON: gr0, mw, pe, pb, cr, n4, b), why (a correction's reason), corrects (seq), shown_at, written_at)
#
# side / grade / chance = the lean, letter and printed chance of the quote as served (chance on `basis`: excluding pushes
# on an NBA whole line, pb-2); p_win / p_loss / p_push = the RAW unconditional chances of that side (pl / plo / pp);
# reason = why the side carries no stake (precedence cf > pe > pb, or the hold code). FIRST WRITE WINS per (forecast,
# record, source): a partial unique index + INSERT OR IGNORE. Rows are never updated or deleted (triggers abort it); a
# correction / dedupe is a NEW row (kind 'correction', its reason in `why`, `corrects` = the seq it supersedes) that
# readers apply on top of the first row. The shown / shown_cf tables above are untouched. shown_as_meta keeps the
# migration metadata (first activation time, version): no grading / display rule reads it; the snapshot WRITE path uses
# it once, as migration, to leave out forecasts made before sh-2 existed (snapshots.write_as_shown, review 2026-12-03:
# "do not relabel old forecasts") - those have no row and keep today's rule in the record.
#
# One forecast, several records (a pick'em line and book quotes at the same number): the reader picks the asked
# platform's row, else a pick'em row, else the earliest shown (review 2026-12-03: a book hold served in an earlier build
# never decides a forecast members saw lettered on PrizePicks / Underdog).
#
# Read errors: a missing file or a shown.db written before sh-2 (no table) reads {} (every forecast keeps today's rule);
# any OTHER read error raises AsShownReadError, so a results / gradecheck build fails and keeps its last good output
# instead of silently scoring every forecast on today's rule (transient failures never change grades).
AS_VERSION = "sh-2"
AS_SCHEMA = """CREATE TABLE IF NOT EXISTS shown_as (seq INTEGER PRIMARY KEY AUTOINCREMENT, forecast_id TEXT NOT NULL,
    record_id TEXT NOT NULL, platform TEXT, league TEXT, stat TEXT, line REAL, kind TEXT NOT NULL, source TEXT NOT NULL,
    side TEXT, grade TEXT, chance REAL, basis TEXT NOT NULL, p_win REAL, p_loss REAL, p_push REAL, p_over REAL,
    p_under REAL, offered TEXT, reason TEXT, versions TEXT, detail TEXT, why TEXT, corrects INTEGER,
    shown_at TEXT NOT NULL, written_at TEXT NOT NULL)"""
AS_DDL = (AS_SCHEMA,
          "CREATE UNIQUE INDEX IF NOT EXISTS shown_as_first ON shown_as (forecast_id, record_id, source) "
          "WHERE kind = 'first'",
          "CREATE INDEX IF NOT EXISTS shown_as_fid ON shown_as (forecast_id)",
          "CREATE TRIGGER IF NOT EXISTS shown_as_no_update BEFORE UPDATE ON shown_as "
          "BEGIN SELECT RAISE(ABORT, 'shown_as is append-only'); END",
          "CREATE TRIGGER IF NOT EXISTS shown_as_no_delete BEFORE DELETE ON shown_as "
          "BEGIN SELECT RAISE(ABORT, 'shown_as is append-only'); END",
          "CREATE TABLE IF NOT EXISTS shown_as_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
AS_COLS = ("forecast_id", "record_id", "platform", "league", "stat", "line", "kind", "source", "side", "grade", "chance",
           "basis", "p_win", "p_loss", "p_push", "p_over", "p_under", "offered", "reason", "versions", "detail", "why",
           "corrects", "shown_at", "written_at")
_JSON_COLS = ("offered", "versions", "detail")
PICKEM_FIRST = ("prizepicks", "underdog")


class AsShownReadError(RuntimeError):
    """shown.db exists but its sh-2 rows could not be read (locked / corrupt / I/O): never read as 'no snapshot'."""


def _as_row(e, kind, now):
    import json
    out = []
    for c in AS_COLS:
        v = e.get(c)
        if c == "kind":
            v = kind
        elif c == "written_at":
            v = now
        elif c == "source":
            v = v or "board"
        elif c == "basis":
            v = v or "incl_push"
        elif c in _JSON_COLS and v is not None:
            v = json.dumps(v, sort_keys=True, separators=(",", ":"))
        out.append(v)
    return tuple(out)


def _open_rw():
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    for ddl in AS_DDL:
        con.execute(ddl)
    return con


def activation(now):
    """sh-2 migration metadata: the activation time = the first sh-2 build's time (written once, never moved; also written
    by a build that records nothing) -> that time (str)."""
    con = _open_rw()
    try:
        con.execute("INSERT OR IGNORE INTO shown_as_meta VALUES ('activated_at', ?)", (now,))
        con.execute("INSERT OR IGNORE INTO shown_as_meta VALUES ('version', ?)", (AS_VERSION,))
        con.commit()
        return con.execute("SELECT v FROM shown_as_meta WHERE k = 'activated_at'").fetchone()[0]
    finally:
        con.close()


def record_as_shown(entries, now):
    """entries: [{forecast_id, record_id, platform, league, stat, line, side, grade, chance, basis, p_win, p_loss,
    p_push, p_over, p_under, offered, reason, versions, detail, shown_at}] -> rows newly written (first write wins per
    forecast + record + source; an entry already recorded is ignored, never overwritten)."""
    rows = [_as_row(e, "first", now) for e in entries if e.get("forecast_id") and e.get("record_id")
            and e.get("shown_at")]
    if not rows:
        return 0
    con = _open_rw()
    try:
        con.execute("INSERT OR IGNORE INTO shown_as_meta VALUES ('activated_at', ?)", (now,))
        con.execute("INSERT OR IGNORE INTO shown_as_meta VALUES ('version', ?)", (AS_VERSION,))
        before = con.total_changes
        con.executemany(f"INSERT OR IGNORE INTO shown_as ({','.join(AS_COLS)}) VALUES ({','.join('?' * len(AS_COLS))})",
                        rows)
        n = con.total_changes - before
        con.commit()
        return n
    finally:
        con.close()


def append_correction(forecast_id, record_id, fields, why, now, source="board"):
    """Append a correction / dedupe row for (forecast, record, source): `fields` = the as-shown values it states
    (side, grade, chance, basis ...), `why` its reason (required). The first row stays as written. -> the new seq."""
    if not why or not str(why).strip():
        raise ValueError("a correction needs a reason")
    con = _open_rw()
    try:
        first = con.execute("SELECT seq, platform, league, stat, line, shown_at FROM shown_as WHERE forecast_id = ? AND "
                            "record_id = ? AND source = ? AND kind = 'first'", (forecast_id, record_id, source)).fetchone()
        if first is None:
            raise KeyError("no as-shown row to correct")
        e = dict(fields, forecast_id=forecast_id, record_id=record_id, source=source, why=str(why), corrects=first[0],
                 platform=first[1], league=first[2], stat=first[3], line=first[4],
                 shown_at=fields.get("shown_at") or first[5])
        cur = con.execute(f"INSERT INTO shown_as ({','.join(AS_COLS)}) VALUES ({','.join('?' * len(AS_COLS))})",
                          _as_row(e, "correction", now))
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


def _decode(cols, row):
    import json
    d = dict(zip(cols, row))
    for c in _JSON_COLS:
        if d.get(c) is not None:
            try:
                d[c] = json.loads(d[c])
            except ValueError:
                d[c] = None
    return d


def _pick_key(d, platform):
    """Deterministic choice among one forecast's first rows: the asked platform, then a pick'em platform, then the
    earliest shown, then the record id. Platform before time: a book quote held (cap-3) in an earlier build never decides
    a forecast that a pick'em line showed with a side and letter."""
    return (0 if platform and d.get("platform") == platform else 1, 0 if d.get("platform") in PICKEM_FIRST else 1,
            d.get("shown_at") or "", d.get("record_id") or "")


def as_shown_many(fids, platforms=None):
    """{forecast_id: as-shown dict} for the ids with a board snapshot ({} without the file / table - a forecast served
    before sh-2 has none and keeps today's rule). platforms: {forecast_id: preferred platform} (optional). The newest
    correction of the chosen (forecast, record) replaces the stated fields; the dict then carries "corrected": its why.
    Raises AsShownReadError on any other read error (see above)."""
    p = path()
    ids = sorted({f for f in fids if f})
    if not ids or not p.exists():
        return {}
    try:
        con = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=10)
    except sqlite3.Error as e:
        raise AsShownReadError(f"shown.db open: {e}") from e
    cols = ("seq",) + AS_COLS
    firsts, corr = {}, {}
    try:
        for i in range(0, len(ids), CHUNK):
            part = ids[i:i + CHUNK]
            for row in con.execute(f"SELECT {','.join(cols)} FROM shown_as WHERE source = 'board' AND forecast_id IN "
                                   f"({','.join('?' * len(part))}) ORDER BY seq", part):
                d = _decode(cols, row)
                if d["kind"] == "first":
                    firsts.setdefault(d["forecast_id"], []).append(d)
                elif d["kind"] == "correction":
                    corr[(d["forecast_id"], d["record_id"])] = d          # ORDER BY seq: the newest wins
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):                   # a shown.db written before sh-2: no snapshot for anyone
            return {}
        raise AsShownReadError(f"shown.db read: {e}") from e
    except sqlite3.Error as e:
        raise AsShownReadError(f"shown.db read: {e}") from e
    finally:
        con.close()
    out = {}
    for fid, rows in firsts.items():
        d = min(rows, key=lambda x: _pick_key(x, (platforms or {}).get(fid)))
        c = corr.get((fid, d["record_id"]))
        if c is not None:
            keep = {k: d[k] for k in ("seq", "forecast_id", "record_id", "platform", "league", "stat", "line")}
            d = dict(c, **keep, corrected=c.get("why"), correction_seq=c["seq"])
        out[fid] = d
    return out
