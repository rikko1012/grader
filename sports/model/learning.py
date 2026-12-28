"""Continuous-learning plumbing (worker only; REGISTER.md 7 + 9): settlement -> scorecard + diagnostic queue,
registered retrain trigger, champion / challenger registry. Nothing here promotes anything automatically.

on_settled(scon)       called by the worker after every settle cycle: every settled forecast of a model version gets a
                       scorecard row (once per forecast x settlement revision; a correction makes a new row and marks
                       the old one superseded) and a diagnostic-queue entry when it is a large miss (|PIT - 0.5| >=
                       0.45), a void, or a corrected settlement
scorecard(...)         per version x market x sport: n, distinct games, chosen-side hit rate vs mean probability,
                       log-loss / Brier at the offered line, pushes, voids - with game-clustered intervals
retrain_due(...)       cadence (7 days) or sample trigger (>= 2,000 NBA / >= 600 NFL new settled player-games since the
                       last fit) -> a CHALLENGER artifact (same frozen config, new data) in the registry
forward_gate(...)      per sport x market, on every settled prop so far: is the chosen side's chance right within 3 points
                       (the gap counted by its games) and is the log-loss lower than sharp-2's? A report, never a wait
"""
from __future__ import annotations

import json
import heapq
import os
import itertools
from contextlib import ExitStack, closing
from operator import itemgetter
import math
import sqlite3
import time
from datetime import timedelta

import numpy as np

from gradecore import autoswitch

from .. import config, settlement, store
from ..contracts import now_utc, parse_utc
from . import evaluate, forward

RETRAIN_DAYS = 7
SAMPLE_TRIGGER = {"nba": 2000, "nfl": 600}


def db():
    p = config.DATA_DIR / "model" / "learning.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=30, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""CREATE TABLE IF NOT EXISTS scorecard (forecast_id TEXT, settlement_id TEXT, model_version TEXT,
        league TEXT, stat TEXT, event_id TEXT, platform TEXT, line REAL, side TEXT, p_side REAL, p_over REAL,
        p_under REAL, p_push REAL, status TEXT, outcome TEXT, value REAL, pit REAL, forecast_at TEXT, settled_at TEXT,
        superseded INTEGER DEFAULT 0, PRIMARY KEY (forecast_id, settlement_id))""")
    con.execute("""CREATE TABLE IF NOT EXISTS diagnostics (forecast_id TEXT, settlement_id TEXT, kind TEXT, detail TEXT,
        created_at TEXT, reviewed INTEGER DEFAULT 0, PRIMARY KEY (forecast_id, settlement_id, kind))""")
    con.execute("""CREATE TABLE IF NOT EXISTS fits (sport TEXT, artifact_sha TEXT, fitted_at TEXT, data_as_of TEXT,
        settled_rows INTEGER, role TEXT, PRIMARY KEY (sport, artifact_sha))""")
    # per-event progress of on_settled (2026-11-08): the event's stored settlement + forecast records (count, newest
    # rid, rid sum) at its last full pass - an unchanged event is a no-op and is skipped without decoding anything
    con.execute("CREATE TABLE IF NOT EXISTS learn_events (event_id TEXT PRIMARY KEY, sig TEXT, scored_at TEXT)")
    # settle-post resume state (2026-11-20): a sweep that spans runs - sweep_start (the event it began at),
    # pending_cutoff (its window start), resume_event, and inside it resume_rid / resume_sig (the forecast it stopped
    # at, valid while the event's records are unchanged). Empty once a sweep is complete.
    con.execute("CREATE TABLE IF NOT EXISTS learn_meta (key TEXT PRIMARY KEY, value TEXT)")
    # Separate additive table: immutable forecast/settlement IDs preserve replay.
    # Probabilities alone cannot tell whether the point projection improved.
    con.execute("""CREATE TABLE IF NOT EXISTS projection_reviews (
        forecast_id TEXT, settlement_id TEXT, projection REAL, actual REAL,
        error REAL, absolute_error REAL, squared_error REAL, reason TEXT,
        PRIMARY KEY(forecast_id,settlement_id))""")
    return con


def event_sig(scon, ev):
    """What one event's scoring reads from the store: its settlement and forecast records, as (count, newest rid,
    rid sum) each (records are append-only - a correction, a late result or a new forecast is a new row). Index-only."""
    out = []
    for kind in ("settlement", "forecast"):
        n, top, tot = scon.execute("SELECT COUNT(*), MAX(rid), SUM(rid) FROM records WHERE kind=? AND event_id=?",
                                   (kind, ev)).fetchone()
        out.append(f"{n}:{top}:{tot}")
    return "projection-review-1|" + "|".join(out)


# No new table or job. Walk the existing sorted index once per event instead of
# visiting every settlement to discover the few hundred events on both scorecards.
_SETTLED_EVENTS = """
WITH RECURSIVE events(id) AS (
    SELECT MIN(event_id) FROM records INDEXED BY records_event
    WHERE kind='settlement' AND event_id IS NOT NULL
  UNION ALL
    SELECT (SELECT MIN(event_id) FROM records INDEXED BY records_event
            WHERE kind='settlement' AND event_id > events.id)
    FROM events WHERE events.id IS NOT NULL
)
SELECT id FROM events
WHERE id IS NOT NULL AND EXISTS (
    SELECT 1 FROM records INDEXED BY records_event
    WHERE kind='settlement' AND event_id=events.id AND known_at>=?
)"""


def _read_once():
    return os.getenv("SPORTS_SETTLE_READ_ONCE_1221", "1").strip().lower() in ("1", "true", "on", "yes")


def _settled_events(con, cutoff):
    if _read_once():
        try:
            return {ev for ev, in con.execute(_SETTLED_EVENTS, (cutoff,))}
        except sqlite3.OperationalError as exc:
            if "no such index" not in str(exc).lower():
                raise
    return {ev for ev, in con.execute(
        "SELECT DISTINCT event_id FROM records WHERE kind='settlement' AND known_at >= ? "
        "AND event_id IS NOT NULL", (cutoff,))}


class _SharedSignatures:
    """One on_settled invocation, one canonical connection, no payloads.

    Both scorecards need the same event fingerprint. Reuse the first query only
    while every record visible to the connection is unchanged. SQLite data_version
    tracks commits on other connections, total_changes includes this connection's
    own writes. Never populate from an open transaction (including a savepoint).
    """
    LIMIT = 512

    def __init__(self, con):
        self.con = con
        self.values = {}
        self.hits = 0
        self.enabled = _read_once() and isinstance(con, sqlite3.Connection)

    def _stamp(self):
        if self.con.in_transaction:
            return None
        row = self.con.execute("PRAGMA main.data_version").fetchone()
        return (row[0], self.con.total_changes) if row else None

    def get(self, con, ev):
        if not self.enabled or con is not self.con or not isinstance(ev, str) or len(ev) > 256:
            return event_sig(con, ev)
        before = self._stamp()
        if before is None:
            self.values.clear()
            return event_sig(con, ev)
        cached = self.values.get(ev)
        if cached and before == cached[0]:
            self.hits += 1
            return cached[1]
        result = event_sig(con, ev)
        if len(self.values) < self.LIMIT and self._stamp() == before:
            self.values[ev] = (before, result)
        return result


_CHECK_PAGE = 4096
_CHECK_SQL = """SELECT source, source_key, late, revision, rid
    FROM records INDEXED BY records_current
    WHERE kind='settlement' AND (source, source_key, late, revision, rid) > (?, ?, ?, ?, ?)
    ORDER BY source, source_key, late, revision, rid LIMIT ?"""


def _pending_checks(scon, scores, marked, resume, deadline):
    """One-time check of pre-fix marks in either scorecard. No store writes.

    Only a delayed arrival or a third (or later) revision can have left the
    wrong result active. Page the covering index once, fetching event IDs
    only for these candidates. Cursor and queue commit together. A fresh
    scorecard has no previous marks to check. New arrivals already change
    event_sig. Completed events keep their ordinary signatures.
    """
    scores.execute("CREATE TABLE IF NOT EXISTS settlement_checks_v1 (event_id TEXT PRIMARY KEY, cursor TEXT)")
    row = scores.execute("SELECT cursor FROM settlement_checks_v1 WHERE event_id=''").fetchone()
    if not row and not marked and not resume:
        scores.execute("INSERT INTO settlement_checks_v1 VALUES ('', 'done')")
        scores.commit()
        return set()
    cursor = row[0] if row else None
    while cursor != "done":
        if _past(deadline):
            return None
        key = json.loads(cursor) if cursor else ("", "", 0, 0, 0)
        page = scon.execute(_CHECK_SQL, (*key, _CHECK_PAGE)).fetchall()
        ids = [rid for _, _, late, rev, rid in page if late or rev >= 3]
        for j in range(0, len(ids), 256):
            part = ids[j:j + 256]
            query = "SELECT DISTINCT event_id FROM records WHERE rid IN (" + ",".join("?" * len(part)) + ")"
            scores.executemany("INSERT OR IGNORE INTO settlement_checks_v1(event_id) VALUES (?)",
                               ((ev,) for ev, in scon.execute(query, part) if ev and (ev in marked or ev == resume)))
        cursor = json.dumps(tuple(page[-1])) if len(page) == _CHECK_PAGE else "done"
        scores.execute("INSERT OR REPLACE INTO settlement_checks_v1 VALUES ('', ?)", (cursor,))
        scores.commit()
    return {r[0] for r in scores.execute("SELECT event_id FROM settlement_checks_v1 WHERE event_id <> ''")}


def _settlements_for_event(scon, ev):
    """Latest non-delayed row per offer and side by store revision.

    A delayed row consumes a store revision but never becomes current.
    The next genuine correction can reuse its payload revision number.
    """
    latest = {}
    for row in scon.execute("SELECT source, source_key, revision, payload FROM records INDEXED BY records_event "
                            "WHERE kind='settlement' AND event_id=? AND late=0", (ev,)):
        key = row["source"], row["source_key"]
        if key not in latest or row["revision"] > latest[key]["revision"]:
            latest[key] = row
    by_offer = {}
    for (platform, key), row in latest.items():
        s = store._rec(row)
        if s.event_id == ev and s.identity() == (platform, key):
            by_offer.setdefault((platform, s.offer_id), []).append(s)
    return by_offer


def _pit(fc, value, pmf_row=None, lo=None):
    if pmf_row is None or value is None:
        return None
    p = np.asarray(pmf_row, float)
    ks = np.arange(lo, lo + len(p))
    return float(p[ks < value].sum() + 0.5 * p[ks == value].sum())


SHADOW_SHARE = 0.15             # settle-post (2026-11-20): the last 15% of the time budget is the sm-2 shadow's own slice
HARD_GRACE_S = 60.0             # a single statement still running this long after the deadline is interrupted
PROGRESS_OPS = 20000            # SQLite VM steps between two checks of that backstop
STATE_FILE = "learning_state.json"


def _past(t):
    return t is not None and time.time() >= t


def state_path():
    return config.DATA_DIR / "model" / STATE_FILE


def read_state():
    """model/learning_state.json: the last on_settled run ({"at", "partial", "events_left", "complete_at"}) - what
    grades-daily checks before it fits on learning.db (None when no run of this code wrote it yet)."""
    try:
        return json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_state(partial, left, at):
    """partial_since (2026-11-20 review): when the run of stopped passes began (kept across consecutive partial runs,
    None once a sweep completes) - the ops alert scorecard_behind reads it when no pass has ever completed."""
    prev = read_state() or {}
    obj = {"at": at, "partial": bool(partial), "events_left": int(left or 0),
           "complete_at": prev.get("complete_at") if partial else at,
           "partial_since": ((prev.get("partial_since") or prev.get("at")) if prev.get("partial") else at)
           if partial else None}
    try:
        p = state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(obj), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass


def _current_for_side(by_offer):
    """settlement_id -> the chosen sides it is the CURRENT settlement for, by the exact rule of the loop below (the
    side's own records, else all of the offer's; highest revision, first on a tie). Lets an already-scored forecast be
    recognised without reading its offer: a settlement id belongs to one offer, the one the earlier row was scored on."""
    out = {}
    for alls in by_offer.values():
        for side in ("over", "under"):
            sts = [x for x in alls if x.side == side] or alls
            cur = max(sts, key=lambda x: x.revision)
            out.setdefault(cur.settlement_id, set()).add(side)
    return out


def _reuse_scored(con, key, side, current, *, shadow=False):
    """A -> B -> A reuses A's immutable ID. Reactivate its scored
    pair without rereading an archived offer or replacing any history.
    An incomplete main review still goes through _score_one.
    """
    if shadow:
        read = "SELECT settlement_id,superseded FROM shadow_scorecard WHERE shadow_id=?"
        activate = "UPDATE shadow_scorecard SET superseded=(settlement_id != ?) WHERE shadow_id=?"
    else:
        read = ("SELECT s.settlement_id,s.superseded FROM scorecard s "
                "JOIN projection_reviews p USING(forecast_id,settlement_id) WHERE s.forecast_id=?")
        activate = "UPDATE scorecard SET superseded=(settlement_id != ?) WHERE forecast_id=?"
    for sid, superseded in con.execute(read, (key,)):
        if side in current.get(sid, ()):
            if superseded:
                con.execute(activate, (sid, key))
            return True
    return False


def on_settled(scon, log=None, now=None, days=30, deadline=None, shadow_share=SHADOW_SHARE):
    """Score every forecast whose event has a settlement learned within the last `days`.
    Idempotent: one row per forecast x current settlement; a corrected settlement supersedes the earlier row.

    Bounded (Starter, 2026-10-24): event by event - only events with a settlement known in the window are read, each
    event's settlements are read once (records_event index) and only that event's forecasts are decoded; a forecast
    already scored against its current settlement costs one indexed lookup and no offer read (2026-11-20). Never
    retrains (retrain_due only REPORTS whether the registered trigger is met; fitting needs `train fit` under
    SPORTS_TRAIN).

    deadline (epoch seconds, settle-post's time budget - stall 2026-11-09; strict since 2026-11-20, when a run went
    343 s past it): the main scorecard stops at (1 - shadow_share) of the time left, checked before every event AND
    every forecast. Rows written so far are committed; an unfinished event keeps no mark (its scored forecasts are
    skipped by the next run). The sm-2 shadow scorecard then gets the rest (its own slice: a long main pass never
    starves it), and retrain_due (a report) runs only if time is left. A statement still running HARD_GRACE_S after
    the deadline is interrupted (SQLite progress handler; the open event's rows roll back with it) and counts as a stop.
    A stopped run says "partial": True, "events_left"; the next run starts at the event it stopped at (wrapping round,
    so a backlog drains in order and no event is starved by earlier ones) - at the forecast it stopped at when that
    event's records are unchanged (resume_rid / resume_sig: an event bigger than one budget still finishes; a run
    that stops before it gets back into that event keeps the cursor) - and keeps the sweep's window start until the
    sweep completes, so a backlog older than `days` is never dropped. A sweep (review 2026-11-20) spans runs: it is
    complete when the walk wraps back to the event it started at (sweep_start) - every event passed, unchanged or
    scored and marked - also when no single run can walk them all; the run then ends its main pass there (no
    "partial", learn_meta empty, the window back to `days`), the next run starts a new sweep. A run with no
    deadline walks every event (not only the sweep's remaining arc) and completes it."""
    lcon = db()
    signatures = _SharedSignatures(scon)
    icon = forward.inputs_db()
    t_start = time.time()
    main_deadline = None if deadline is None else t_start + max(0.0, deadline - t_start) * (1.0 - shadow_share)
    meta = dict(lcon.execute("SELECT key, value FROM learn_meta"))
    cutoff = (parse_utc(now or now_utc()) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # a sweep in progress (an earlier run stopped part way): its window start is kept until the sweep completes, so a
    # backlog older than `days` is never dropped - and released then (a new sweep takes the window of its first run)
    sweeping = bool(meta.get("sweep_start") or meta.get("resume_event"))
    if sweeping and meta.get("pending_cutoff") and meta["pending_cutoff"] < cutoff:
        cutoff = meta["pending_cutoff"]
    hard = None if deadline is None else deadline + HARD_GRACE_S
    fired = [False]                                     # the backstop interrupted a statement (some readers - e.g. the
    #                                                     archive's table probe - swallow the error and answer None)

    def _guard():
        if time.time() > hard:
            fired[0] = True
            return 1
        return 0
    if hard is not None:
        scon.set_progress_handler(_guard, PROGRESS_OPS)
    n_new = n_diag = n_skip = n_fc = n_offers = n_fast = n_scored_ev = 0
    evs, order, left, pos, interrupted, cursor, todo = [], [], 0, 0, False, None, 0
    sweep = None
    try:
        done = dict(lcon.execute("SELECT event_id, sig FROM learn_events"))
        resume = meta.get("resume_event")
        pending = _pending_checks(scon, lcon, done, resume, main_deadline)
        if pending is None:
            left = 1                                    # discovery saved its cursor; keep the current sweep
        else:
            evs = sorted(pending.union(_settled_events(scon, cutoff)))
        k = next((j for j, e in enumerate(evs) if e >= resume), len(evs)) if resume else 0
        order = evs[k:] + evs[:k]
        # settlepost-1120 review: a sweep may span runs. It began at sweep_start; this run walks the events from where
        # the last one stopped up to that start (wrapping), and when it gets there every event of the window was
        # passed (unchanged, or scored and marked) in this sweep - the sweep, i.e. the pass, is complete, also when no
        # single run could walk every event. An event that changes behind the cursor is read by the next sweep, as a
        # change right after one full run is. A sweep starting now (none in progress) is the whole circle.
        sweep = (meta.get("sweep_start") or resume) if sweeping else (order[0] if order else None)
        todo = len(order)
        # A pre-upgrade sweep can already have passed a queued event.
        # Finish every queued check before declaring the scorecard caught up.
        if sweeping and order and sweep and deadline is not None and not pending:
            sk = next((j for j, e in enumerate(evs) if e >= sweep), len(evs)) % len(evs)
            todo = (sk - k) % len(evs) or len(evs)
        for pos, ev in enumerate(order[:todo]):
            if _past(main_deadline):
                left = todo - pos                       # resumed by the next run (marks committed per event)
                break
            # Skip an event whose records are exactly those of its last full pass: every forecast it could score is
            # already in the scorecard against its current settlement, so the body below would add nothing. The mark
            # is committed with the event's rows, so a run killed mid-way keeps what it finished (settle 1,500 s
            # timeouts, 2026-11-08: each run re-decoded every forecast of the season before its already-scored check).
            sig = signatures.get(scon, ev)
            if ev not in pending and done.get(ev) == sig:
                n_skip += 1
                continue
            # Never use a pre-fix cursor to skip the beginning of a repair.
            resume_sig = sig + "|current" if ev in pending else sig
            by_offer = _settlements_for_event(scon, ev)
            if not by_offer:
                if ev in pending:
                    lcon.execute("DELETE FROM settlement_checks_v1 WHERE event_id=?", (ev,))
                    lcon.commit()
                continue
            n_scored_ev += 1
            current = _current_for_side(by_offer)
            stopped = False
            # inside the event a stopped run left off in, with the event's records unchanged since: its forecasts
            # before that point were all passed by that run (its rows committed before the cursor was saved), so they
            # are not walked again - an event bigger than one budget still finishes
            start = int(meta["resume_rid"]) if (pos == 0 and ev == meta.get("resume_event") and meta.get("resume_rid")
                                                and meta.get("resume_sig") == resume_sig) else 0
            # The window selects newly learned results, not forecast ages. A delayed result or
            # correction must still update an older forecast. Stream this event's forecasts
            # so catching up a long history does not materialize every payload in memory.
            for fr in scon.execute("SELECT rid, record_id, payload FROM records WHERE kind='forecast' AND event_id=? "
                                   "AND rid >= ? ORDER BY rid", (ev, start)):
                if _past(main_deadline):
                    stopped = True                      # rows so far are committed below; no mark for this event
                    # no cursor once the backstop fired: a read it interrupted may have answered None (a forecast
                    # skipped without a row) - the event is walked again from its first forecast
                    cursor = None if fired[0] else (fr["rid"], resume_sig)
                    break
                fc = store._rec(fr)
                fid = fr["record_id"]
                if fc is None or not fc.offer_snapshot_ids or fc.chosen_side is None:
                    continue
                n_fc += 1
                if _reuse_scored(lcon, fid, fc.chosen_side, current):
                    n_fast += 1                         # already scored against its current settlement
                    continue
                offer = store.get(scon, fc.offer_snapshot_ids[0])
                n_offers += 1
                if offer is None:
                    continue
                alls = by_offer.get((offer.platform, offer.offer_id), [])
                sts = [x for x in alls if x.side == fc.chosen_side] or alls  # the other side's record has the value
                if not sts:
                    continue
                cur = max(sts, key=lambda x: x.revision)
                a, d = _score_one(lcon, icon, fid, fc, offer, cur)
                n_new += a
                n_diag += d
            if stopped or fired[0]:                     # (fired: never mark an event a swallowed interrupt touched)
                lcon.commit()
                left = todo - pos
                break
            lcon.execute("INSERT OR REPLACE INTO learn_events (event_id, sig, scored_at) VALUES (?,?,?)",
                         (ev, sig, now_utc()))
            if ev in pending:
                lcon.execute("DELETE FROM settlement_checks_v1 WHERE event_id=?", (ev,))
            lcon.commit()
    except sqlite3.OperationalError as e:
        if "interrupt" not in str(e).lower():
            raise
        interrupted = True                              # the hard backstop: a statement ran past deadline + grace
        lcon.rollback()                                 # the open event's rows and mark go (or stay) together
        left, cursor = max(1, todo - pos), None         # (a rolled-back event restarts from its first forecast)
    if left and not order:
        pass                                            # interrupted before the event list was read: meta unchanged
    else:
        lcon.execute("DELETE FROM learn_meta WHERE key IN ('pending_cutoff', 'resume_event', 'resume_rid', "
                     "'resume_sig', 'sweep_start')")
    if left and order:
        stop_ev = order[pos]
        lcon.executemany("INSERT OR REPLACE INTO learn_meta VALUES (?, ?)",
                         (("pending_cutoff", cutoff), ("resume_event", stop_ev), ("sweep_start", sweep)))
        if not cursor and stop_ev == meta.get("resume_event") and meta.get("resume_rid"):
            # stopped at (or inside, with no cursor of its own) the event the last run left off in: that run's cursor
            # still holds - its rows before it are committed, and the sig is checked again before it is used
            cursor = (meta["resume_rid"], meta.get("resume_sig"))
        if cursor and cursor[1]:
            lcon.executemany("INSERT OR REPLACE INTO learn_meta VALUES (?, ?)",
                             (("resume_rid", str(cursor[0])), ("resume_sig", cursor[1])))
    lcon.commit()
    out = {"scorecard_rows_added": n_new, "diagnostics_added": n_diag, "events_read": len(evs),
           "events_unchanged": n_skip, "events_scored": n_scored_ev, "forecasts_read": n_fc,
           "forecasts_already_scored": n_fast, "offers_read": n_offers, "window_from": cutoff,
           "main_s": round(time.time() - t_start, 1), "retrain": {}}
    if left:
        out.update(partial=True, events_left=left)
    if interrupted:
        out["interrupted"] = True
    _write_state(bool(left), left, now_utc())
    try:                                                # sm-2 shadow scorecard (REGISTER A5); never blocks sm-1
        from . import shadow
        out["shadow"] = shadow.settle(scon, deadline=deadline, fired=lambda: fired[0], signatures=signatures)
        out["signature_reuses"] = signatures.hits
    except Exception as e:                              # noqa: BLE001 (an interrupted statement lands here too)
        out["shadow"] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    finally:
        if hard is not None:
            scon.set_progress_handler(None, 0)
    for sport in ("nba", "nfl"):
        if _past(deadline):                             # a report only (pipeline `learn` runs it with no deadline)
            out["retrain"][sport] = {"due": None, "skipped": "settle-post time budget spent"}
        else:
            out["retrain"][sport] = retrain_due(sport, lcon)
    lcon.close()
    icon.close()
    if log:
        log(out)
    return out


def _score_one(lcon, icon, fid, fc, offer, cur):
    # scored at the FORECAST's own line and side (the settlement records the offer's line at settlement time)
    st_status, st_outcome = settlement.at_line(cur, fc.line, fc.chosen_side)
    r = icon.execute("SELECT pmf_lo, pmf_json FROM inputs WHERE forecast_id=?", (fid,)).fetchone()
    pit = _pit(fc, cur.source_value, json.loads(r[1]) if r and r[1] else None, r[0] if r else None)
    p_side = fc.p_over if fc.chosen_side == "over" else fc.p_under
    lcon.execute("UPDATE scorecard SET superseded=1 WHERE forecast_id=?", (fid,))
    inserted = lcon.execute("INSERT OR IGNORE INTO scorecard VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
                 (fid, cur.settlement_id, fc.model_version, fc.league, fc.stat, fc.event_id, offer.platform,
                  fc.line, fc.chosen_side, p_side, fc.p_over, fc.p_under, fc.p_push, st_status, st_outcome,
                  cur.source_value, pit, fc.forecast_at, cur.settled_at)).rowcount
    # A migration may revisit an already-scored immutable pair to fill the new
    # projection review. Restore that pair as current after superseding others.
    lcon.execute("UPDATE scorecard SET superseded=0 WHERE forecast_id=? AND settlement_id=?",
                 (fid, cur.settlement_id))
    from gradecore.projection_review import review
    pr = None
    if st_status in ('win', 'loss', 'push') and fc.projection_mean is not None and cur.source_value is not None:
        try:
            pr = review(fc.projection_mean, cur.source_value, fc.line)
        except ValueError:
            pass
    lcon.execute("INSERT OR IGNORE INTO projection_reviews VALUES (?,?,?,?,?,?,?,?)",
                 (fid,cur.settlement_id,fc.projection_mean,cur.source_value,
                  pr['error'] if pr else None,pr['absolute_error'] if pr else None,
                  pr['squared_error'] if pr else None,None if pr else 'not_a_scored_point_projection'))
    kinds = []
    if pit is not None and abs(pit - 0.5) >= 0.45:
        kinds.append(("large_miss", f"PIT {pit:.3f}, value {cur.source_value}, line {fc.line}"))
    if cur.status == "void":
        kinds.append(("void", cur.reason or ""))
    if cur.revision > 1:
        kinds.append(("settlement_corrected", f"revision {cur.revision} supersedes {cur.supersedes}"))
    for k, d in kinds:
        lcon.execute("INSERT OR IGNORE INTO diagnostics VALUES (?,?,?,?,?,0)", (fid, cur.settlement_id, k, d[:300],
                                                                                now_utc()))
    return inserted, len(kinds)


_group_key = itemgetter("model_version", "league", "stat")


def _report_rows(con, table, model_version=None, *, projections=True):
    # Shadow tables may have no point estimate; their probability scoring stays
    # unchanged. The champion scorecard gains projection diagnostics separately.
    fields = "model_version, league, stat, event_id, p_side, p_push, status"
    if table == 'scorecard' and projections:
        q = (f"SELECT {fields},pr.error AS projection_error,pr.absolute_error AS projection_absolute_error,"
             "pr.squared_error AS projection_squared_error FROM scorecard LEFT JOIN projection_reviews pr "
             "ON pr.forecast_id=scorecard.forecast_id AND pr.settlement_id=scorecard.settlement_id WHERE superseded=0")
    else:
        q = f"SELECT {fields} FROM {table} WHERE superseded = 0"
    a = []
    if model_version:
        q += " AND model_version = ?"
        a.append(model_version)
    cur = con.execute(q + f" ORDER BY model_version, league, stat, {table}.rowid", a)
    names = [d[0] for d in cur.description]
    return (dict(zip(names, r)) for r in cur)


def scorecard(lcon=None, model_version=None):
    with ExitStack() as stack:
        con = lcon if lcon is not None else stack.enter_context(closing(db()))
        return _scorecard_groups(_report_rows(con, "scorecard", model_version))


def _scorecard_groups(rows):
    out = []
    for (mv, lg, st), group in itertools.groupby(rows, _group_key):
        rs = list(group)
        graded = [r for r in rs if r["status"] in ("win", "loss")]
        p = np.array([r["p_side"] / max(1e-9, 1 - (r["p_push"] or 0)) for r in graded], float)
        hit = np.array([1.0 if r["status"] == "win" else 0.0 for r in graded])
        games = np.array([r["event_id"] for r in graded], dtype=object)
        row = {"model_version": mv, "league": lg, "stat": st, "settled": len(rs), "graded": len(graded),
               "games": len(set(games)), "pushes": sum(r["status"] == "push" for r in rs),
               "voids": sum(r["status"] == "void" for r in rs)}
        projected = [r for r in rs if r.get('projection_error') is not None]
        if projected:
            row['projection'] = {'rows':len(projected),
                'mae':float(np.mean([r['projection_absolute_error'] for r in projected])),
                'rmse':float(np.sqrt(np.mean([r['projection_squared_error'] for r in projected]))),
                'bias':evaluate.boot_mean(np.array([r['projection_error'] for r in projected]),
                                         np.array([r['event_id'] for r in projected],dtype=object))}
        if len(graded):
            pc = np.clip(p, 1e-6, 1 - 1e-6)
            row["mean_p_chosen_given_no_push"] = float(p.mean())
            row["hit_rate"] = float(hit.mean())
            row["hit_minus_p"] = evaluate.boot_mean(hit - p, games)
            row["logloss"] = float(np.mean(-(hit * np.log(pc) + (1 - hit) * np.log(1 - pc))))
            row["brier"] = float(np.mean((p - hit) ** 2))
        out.append(row)
    return out


def _band(p):
    from . import grade_policy
    return grade_policy.band(p) if p is not None else None


def grade_bands(rows):
    """Grade-band validation (REGISTER.md A5 11, sports-gp-1): settled forward props grouped by model version x league
    x stat x band of the chosen side's UNCONDITIONAL probability (the band the grade would be, shown or not).
    Per group: settled, graded (win / loss), pushes, voids, games, mean p (chosen side given no push), hit rate,
    hit - p with a game-clustered bootstrap 95% interval; per (version, league, stat) also an ECE over the bands.
    rows: scorecard dicts (model_version, league, stat, event_id, p_side, p_push, status)."""
    groups = {}
    for r in rows:
        b = _band(r.get("p_side"))
        if b is None:
            continue
        groups.setdefault((r["model_version"], r["league"], r["stat"]), {}).setdefault(b, []).append(r)
    out = []
    for (mv, lg, st), bands in sorted(groups.items()):
        n_all, ece, rows_out = 0, 0.0, []
        for b in ("A", "B", "C", "Lean"):
            rs = bands.get(b, [])
            graded = [r for r in rs if r["status"] in ("win", "loss")]
            row = {"band": b, "settled": len(rs), "graded": len(graded), "pushes": sum(r["status"] == "push" for r in rs),
                   "voids": sum(r["status"] == "void" for r in rs), "games": len({r["event_id"] for r in graded})}
            if graded:
                p = np.array([r["p_side"] / max(1e-9, 1 - (r["p_push"] or 0)) for r in graded], float)
                hit = np.array([1.0 if r["status"] == "win" else 0.0 for r in graded])
                games = np.array([r["event_id"] for r in graded], dtype=object)
                m, lo, hi = evaluate.boot_mean(hit - p, games)
                row.update(mean_p=float(p.mean()), hit_rate=float(hit.mean()), hit_minus_p=m, ci=[lo, hi])
                n_all += len(graded)
                ece += len(graded) * abs(float(hit.mean()) - float(p.mean()))
            rows_out.append(row)
        out.append({"model_version": mv, "league": lg, "stat": st, "graded": n_all,
                    "ece_over_bands": ece / n_all if n_all else None, "bands": rows_out,
                    "policy": "sports-gp-1: A p >= 0.60, B >= 0.5559, C >= 0.5345, Lean below (chosen side, "
                              "unconditional p); hit rate and p conditional on no push; game-clustered 95% intervals",
                    "shown_grade": "withheld until gate F - bands are validated whether or not letters are shown"})
    return out


def _band_rows(stack, rows):
    path = config.DATA_DIR / "model" / "shadow.db"
    if path.exists():
        from . import shadow
        try:
            shadow_db = stack.enter_context(closing(shadow.db(path)))
            shadow_rows = _report_rows(shadow_db, "shadow_scorecard")
            return heapq.merge(rows, shadow_rows, key=_group_key)
        except sqlite3.Error:
            pass
    return rows


def grade_band_report(lcon=None):
    """Grade bands never use point projections, even for the champion."""
    with ExitStack() as stack:
        con = lcon if lcon is not None else stack.enter_context(closing(db()))
        rows = _band_rows(stack, _report_rows(con, "scorecard", projections=False))
        return [result for _, group in itertools.groupby(rows, _group_key) for result in grade_bands(group)]


def admin_sections(lcon=None):
    """One ordered scorecard read for both sections of the hourly report.

    The former second projection join did an indexed lookup per settled
    forecast. Keep one market in memory and preserve the rowid ordering
    within it, including any shadow entries with the same model name.
    """
    scored, bands = [], []
    with ExitStack() as stack:
        con = lcon if lcon is not None else stack.enter_context(closing(db()))
        rows = _band_rows(stack, _report_rows(con, "scorecard"))
        for _, group in itertools.groupby(rows, _group_key):
            batch = list(group)
            # Only the main SELECT includes this column, even on a LEFT
            # JOIN miss. Shadow scores belong exclusively to grade bands.
            scored.extend(_scorecard_groups(r for r in batch if "projection_error" in r))
            bands.extend(grade_bands(batch))
            del batch
    return scored, bands


def forward_gate(lcon=None, *, scored=None):
    """Every market's answer from its first settled prop (owner 2026-12-22: no 300-prop / 100-game wait). The gap between the
    stated chance and the result counts by its games, n / (n + 100)."""
    sc = scorecard(lcon) if scored is None else scored
    by = {(r["model_version"], r["league"], r["stat"]): r for r in sc}
    from .. import capabilities
    _gate_models = capabilities.nba8_models(("sm-1", "mi-1", "mc-1"))       # nba8-1 only while NBA_STATS8 is on
    out = []
    for (mv, lg, st), r in by.items():
        if mv not in _gate_models:
            continue
        res = {"model_version": mv, "league": lg, "stat": st, "graded": r["graded"], "games": r["games"]}
        if not r["graded"]:
            res["state"] = "no settled props yet"
        else:
            hm = r["hit_minus_p"]
            ref = by.get(("sharp-2", lg, st))
            res["calibration_ok"] = abs(autoswitch.shrink(hm[0], r["games"])) <= 0.03
            res["logloss_vs_sharp2"] = (r["logloss"] - ref["logloss"]) if ref and ref.get("logloss") else None
            better = res["logloss_vs_sharp2"] is None or res["logloss_vs_sharp2"] < 0
            res["state"] = "passing" if res["calibration_ok"] and better else "not passing"
        out.append(res)
    return out


def retrain_due(sport, lcon):
    last = lcon.execute("SELECT fitted_at, data_as_of FROM fits WHERE sport=? "
                        "ORDER BY fitted_at DESC, artifact_sha DESC LIMIT 1", (sport,)).fetchone()
    art = forward.load_artifact(sport)
    fitted_at = (last[0] if last else None) or (art or {}).get("fitted_at")
    data_as_of = (last[1] if last else None) or (art or {}).get("data_as_of") or fitted_at
    if not fitted_at:
        return {"due": True, "why": "no artifact yet"}
    days = (parse_utc(now_utc()) - parse_utc(fitted_at)).total_seconds() / 86400
    from . import datasets
    try:
        hcon = datasets.connect(read_only=True)
        tbl = "nba_pg" if sport == "nba" else "nfl_pg"
        new = hcon.execute(f"SELECT COUNT(*) FROM {tbl} p JOIN games g ON g.game_id = p.game_id AND g.league = ? "
                           "WHERE g.start_utc > ?", (sport, data_as_of)).fetchone()[0]
        hcon.close()
    except sqlite3.Error:
        new = None
    due = days >= RETRAIN_DAYS or (new is not None and new >= SAMPLE_TRIGGER[sport])
    return {"due": bool(due), "days_since_fit": round(days, 2), "new_rows": new,
            "rule": f"{RETRAIN_DAYS} days or >= {SAMPLE_TRIGGER[sport]} new player-games"}


def retrain(sport, hcon):
    """Fit a CHALLENGER artifact (same frozen configuration, all data to now). The champion file is untouched."""
    path = config.DATA_DIR / "model" / "challengers" / f"sm1_{sport}_{now_utc().replace(':', '')}.json"
    art = forward.fit(sport, hcon, out_path=path)
    lcon = db()
    lcon.execute("INSERT OR REPLACE INTO fits VALUES (?,?,?,?,?,?)", (sport, art["sha"], art["fitted_at"],
                                                                       art["data_as_of"], None, "challenger"))
    lcon.commit()
    lcon.close()
    rp = config.DATA_DIR / "model" / "challengers" / "registry_runtime.json"
    reg = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {"challengers": []}
    reg["challengers"].append({"sport": sport, "sha": art["sha"], "path": str(path.name),
                               "fitted_at": art["fitted_at"], "promoted": False,
                               "note": "challenger only: the champion is the committed artifact; promotion needs the "
                                       "registered gate + the owner release process"})
    rp.write_text(json.dumps(reg, indent=1, sort_keys=True), encoding="utf-8")
    return {"challenger": art["sha"], "path": str(path)}


def diagnostics(limit=200):
    lcon = db()
    cur = lcon.execute("SELECT * FROM diagnostics WHERE reviewed = 0 ORDER BY created_at DESC LIMIT ?", (limit,))
    names = [d[0] for d in cur.description]
    out = [dict(zip(names, r)) for r in cur.fetchall()]
    lcon.close()
    return out


def _isfinite(x):
    return x is not None and not (isinstance(x, float) and math.isnan(x))
