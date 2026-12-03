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
        con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=10)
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
        con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=10)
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
