"""lu-1 for NBA / NFL: the line vs the player's usual line, and the dated pre-game CHANGE that points the way it moved.

Owner 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we grade."
Weight 0: nothing here is read by a side, chance, letter, stake, units, settlement, record, forecast id or model tag. The
definitions are the shared core's (sports/line_usual.py = the esports line_usual.py word for word; the sports package never
imports an esports module - sports/tests/test_line_vs_usual.py checks the two files are identical).

Three parts, all in the WORKER (members only read the prebuilt player file):

1. Closings index (fill(): a bounded step of the existing settle-post job, sports/worker._post_settle - a scheduler job of its
   own moved the replayed board / prebuilt cadence, sports/tests/test_sports_stall_1108.py; manual: python -m
   sports.line_vs_usual fill nba nfl): <SPORTS_DATA_DIR>/line_usual.db table `closings`, one row
   per (platform, offer identity, event) - the CLOSING line of that offer = the last non-late revision known at or before the
   game's REAL start (canonical event record, a delayed game carries its new start), by the settled-pick note's rule
   (sports/line_moves.of_rows: nothing when the first revision came after the start, when more revisions exist than were
   read, or when a different line shows after the start). Only pick'em boards (PrizePicks / Underdog), only standard lines
   (stored variant standard / balanced - never goblin / demon / alternate / one-sided / Kalshi rungs / promotional; PrizePicks
   one-sided lines read one_sided through capabilities.variant_of). Underdog rows stored before the S1/S2 fix of 2026-11-06
   read 'balanced' even when one side was listed, so an Underdog closing counts only when its closing revision, or an earlier
   pre-start non-late revision at the same line, offered both the Over and the Under (a side suspended at the lock keeps
   the closing; a line one-sided at every revision at that line is never a usual line). An event is read once it started
   SETTLE_H ago (its post-start revisions are in) and marked done in `closings_done`; a pass stops at its time budget and
   the next one resumes (rows are INSERT OR IGNORE). An event that the deadline stops while it was the FIRST event of its
   pass AND had spent at least TRY_SHARE of a slice of at least MIN_TRY_S seconds on its own reads (a pass cut short by
   the event listing or a tiny manual --budget never counts) records an attempt in `closings_tries`; after MAX_TRIES such
   attempts it is marked done
   with skipped = 1 (counted as "skipped" in the pass summary and the admin route), so one slow event never stalls the
   older ones behind it. The same pass walks back LOOKBACK_D days, newest first, so the first passes are the bounded
   one-time backfill (archived offers read through records_all and the archive's bounded LRU, exactly as line_moves
   reads them).

2. Board pass (BoardPass, inside snapshots.build): per offered standard pick'em line on the board (game not started), the
   usual line = line_usual.usual() over that key's closings (same player id / stat / scope / platform, current event
   excluded, events started before now), and the facts - each a CHANGE between tonight and the exact games behind the usual
   line, from data known before the game as of this build:
     teammate_out      a current teammate ESPN has definitely ruled out of tonight's game (the av-1 ruling: status out / IR /
                       suspended with ESPN's own designation and a return date after the game, or the NFL inactive list),
                       whose CURRENT injury record (the one the ruling is read from) was observed before both the build and
                       the start - not the first-ever listing: earlier revisions are not read - and who played in at least
                       half of those games (game store box scores)
     player_returning  the player missed the last RETURN_MISSED+ games (box-score did-not-play) after those games
     role_up           started each of the last 3 completed games vs started at most a third of those games (game store starter flag)
     minutes_up        NBA minutes over the last 3 games vs those games
     usage_up          NBA FGA + 0.44 FTA + TOV per game / NFL targets, carries or pass attempts over the last 3 vs those games
     form_up/form_down the average over the last FORM_N games vs the usual line
     rest_change       NBA second night of a back-to-back tonight vs rested in those games (or the reverse)
     pace_up/pace_down game total tonight vs the median total of those games (ESPN pickcenter as of each start)
     favourite_more /  the team's moneyline win chance tonight vs the median in those games (same rows)
     underdog_more
     team_changed      NOT emitted (no data-derived direction: copying the move's direction would explain every trade)
     slate_repriced    the platform moved most other lines on this game the same way (line_usual.slate_shift)
   Box-score facts (form / minutes / usage / returning / rest / team) read only snapshots.player_games rows - final stat
   observations known at or before the build (obs.final, known_at <= now) of games that started before the build - and
   _facts re-checks start and observed_at against the build time; the game-store fact (role_up) reads only completed games
   (completed = 1) that started before the build.
   The block (line_usual.block) goes into the player file as `line_vs_usual` (a list of {"p", "e", "stat", "scope", "b"}) for
   MOVED lines only (dir set: an unmoved line has nothing to show, so it stays out of the member /api/sports/player payload;
   the side store still logs it); the board rows and quotes are never touched. Member text = fixed templates of numbers and
   dates, gender-neutral, filtered by HEDGE. Every reason has used = False: no lu-1 fact is proven to be an input of the
   model version live on the board row (owner grading-factor rule: weight 0 until a walk-forward test passes).

3. Side store (BoardPass.finish): table `side` in the same file, append-only (triggers abort UPDATE / DELETE). The shared
   lu-1 rule: a row is INSERTED when no row exists yet for (sport, key, event, line) or when the LATEST row for it differs in
   any of dir, codes, usual, n, gap, explained - so A -> B -> A writes three rows and the latest row always equals what the
   card shows now; a line that stops being moved gets a row too (dir NULL). key = platform|player|stat|scope. Rows carry the
   event start (ISO, `start`) and the pass time (`at`), plus - for the research/eval_1129/PREREG_LX2.md join - the forecast
   attached to that quote at that pass (`forecast_id`, `model_version`) and that forecast's board lean (`model_side`,
   results_public.lean_side: over / under / NULL, the rule the record scores). Those three are NOT part of the change test
   (the shared rule), so the latest row's forecast_id is the one attached when that state was first recorded: the
   registration takes the model's live side from the line's settled record (sport record by platform, event, player, stat,
   scope, line) and uses the row's forecast_id only as a cross-check. Summaries (admin route /api/sports/admin/line_usual,
   sports/api_line_usual.py) read the latest row per (sport, key, event, line).
   2026-11-29 (PREREG_LX2_AMEND1 #3-#7): a new row also carries the GRADED quote's own offer_id, offer_revision,
   offer_observed_at and variant (columns added by ADD COLUMN; older rows keep NULL, never updated). model_side is computed
   once, at that pass, from that forecast revision's own saved chances - the original side, never recomputed. Table side_fc
   (append-only) keeps every forecast revision attached to a logged line (forecast id, model version, its side, forecast_at,
   for_revision, offer id / revision / observed time, pass time) whenever it differs from that line's latest side_fc row,
   so a later revision never rewrites an earlier one. The player file entry names the forecast it was built beside ("f");
   the card shows the block only beside that same forecast (workspace_sports.line_vs_usual).

4. Closing comparison (compare_done, run by fill after each pass's events, own store only; label "line movement after the
   grade, relative to the original side"). For each logged line of a READ event: its latest side row graded before the
   event's real start, with the original side stored on that row, against the verified closing of the SAME offer
   (platform, offer id, event, player, stat, scope, standard variant; known at or before the real start; never a later
   price, never another offer id). movement = closing - line at grade; toward_side = movement for an Over, -movement for
   an Under. No closing = status 'unavailable' with a reason (no_closing / post_lock_only / alternate_only / variant_unknown
   / ambiguous / graded_after_lock; fill records why an offer had no closing in closings_miss), never 0 movement; a row
   whose forecast had no side is 'excluded' (no_original_side). Rows are written once per (side row, CMP_RULE) and frozen;
   a corrected rule appends under a new tag. The admin route only aggregates them (unavailable / pending / not started
   counted apart). It describes line movement, nothing more: it is not evidence of returns, and a reason is not evidence of
   better forecasts. The lx-2 study is observational (no automatic promotion); W48 and earlier weeks are development
   evidence, not a holdout.

5. Coverage (BoardPass, admin only): per pass the unique pick'em lines seen, standard lines, with a usual line, moved
   above / below, explained / unexplained, and lines without a usual line by reason (COVERAGE_REASONS), in the manifest
   and in table `coverage` (appended when the counts change).

Reasons are context: every reason is weight 0 and no forecast revision records a contribution from any of them
(forecast_view "contributions" is None), so nothing here says a reason influenced a projection.

SCOUT_LINE_USUAL: on unless set to "0". Off = no closings pass, no player-file key, no side row, no manifest key.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from . import availability, capabilities, config, line_moves, line_usual, store

FLAG = "SCOUT_LINE_USUAL"
VERSION = line_usual.VERSION
PICKEM = ("prizepicks", "underdog")
STD_VARIANTS = ("standard", "balanced")         # stored variants that are a pick'em board's standard line
SETTLE_H = 3.0                                  # an event's closings are read this long after its real start
LOOKBACK_D = float(os.environ.get("SCOUT_LINE_USUAL_LOOKBACK_D", "45"))
PASS_BUDGET_S = 150.0
EVENTS_PER_PASS = 60
PROGRESS_OPS = 20000                            # SQLite VM steps between deadline checks
MAX_TRIES = 3                                   # passes an event may stop as its pass's first event before it is skipped
MIN_TRY_S, TRY_SHARE = 10.0, 0.5                # an attempt = the event alone used >= half of a slice of >= 10 s
SEEN_COMMIT = 25                                # lf-2: identities read between commits of an event's progress
PRIOR_READ = 40                                 # closings read per key (newest first) - usual() keeps the last 10
SIDE_MAX_ROWS = 2_000_000                       # the side store stops growing here (admin shows it)
MISS_MAX_ROWS = 3_000_000                       # closings_miss / side_fc / closing_cmp / coverage stop growing here
CMP_RULE = "lc-1"                               # closing comparison rule tag (a corrected rule appends under a new tag)
CMP_EVENTS_PER_PASS = 200                       # read events compared per fill pass (the rest next pass)
CMP_ROWS_MAX = 20000                            # side rows read per event (bounded)
CMP_SHARE = 0.1                                 # share of a fill pass reserved (first) for the comparison of read events
CMP_LABEL = "line movement after the grade, relative to the original side"
CMP_REASONS = ("no_closing", "post_lock_only", "alternate_only", "variant_unknown", "ambiguous", "graded_after_lock")
COVERAGE_REASONS = ("fewer_than_3_events", "alternate_line", "unsupported_period", "no_history_source", "identity_unresolved",
                    "stale_or_missing_price")
# member pages never show unsure wording: the esports card_grade_inputs.HEDGE word for word (parity test)
HEDGE = re.compile(r"\b(unconfirmed|may|likely|pending|unknown|questionable|doubtful|probable|day[-_ ]to[-_ ]day|uncertain|not validated|no bet|not available|yet)\b", re.I)

# frozen thresholds (2026-11-29, before any lu-1 row was saved)
RECENT_N = 3
FORM_N = 5
FORM_ABS, FORM_REL = 1.0, 0.15
MIN_ABS, MIN_REL = 4.0, 0.15
USAGE_REL = 0.20
USAGE_ABS = {"usg": 2.0, "targets": 2.0, "rush_att": 3.0, "pass_att": 5.0}
ROLE_MAX_SHARE = 1.0 / 3.0
B2B_DAYS = 1.6
REST_DAYS = 2.0
B2B_RARE, B2B_COMMON = 0.2, 0.5
TEAM_SHARE = 0.5
MATE_SHARE, MATE_MIN = 0.5, 2
RETURN_MISSED = 2
PACE_ABS = {"nba": 6.0, "nfl": 3.0}
WIN_DIFF = 0.10
MIN_GAMES = 3                                   # those-games side of a comparison needs at least this many games
NFL_OPP = (("rec", "targets", "Targets"), ("rush", "rush_att", "Carries"), ("pass", "pass_att", "Pass attempts"))

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS closings (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, platform TEXT NOT NULL, offer_id TEXT NOT NULL,
         player_id TEXT NOT NULL, stat TEXT NOT NULL, scope TEXT NOT NULL, variant TEXT, event_id TEXT NOT NULL,
         start TEXT NOT NULL, line REAL NOT NULL, known_at TEXT NOT NULL, revision INTEGER NOT NULL, filled_at TEXT NOT NULL,
         UNIQUE (platform, offer_id, event_id))""",
    "CREATE INDEX IF NOT EXISTS closings_key ON closings (player_id, stat, scope, platform, start)",
    """CREATE TABLE IF NOT EXISTS closings_done (
         league TEXT NOT NULL, event_id TEXT NOT NULL, start TEXT NOT NULL, offers INTEGER NOT NULL,
         closings INTEGER NOT NULL, done_at TEXT NOT NULL, skipped INTEGER NOT NULL DEFAULT 0,
         PRIMARY KEY (league, event_id))""",
    """CREATE TABLE IF NOT EXISTS closings_tries (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, event_id TEXT NOT NULL, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS closings_tries_ev ON closings_tries (league, event_id)",
    # lf-2: identities of an event already read (closing written, or no closing / alternate / other game) - a pass that the
    # deadline stops mid-event keeps its progress and the next pass resumes after them (an event is never re-read from 0)
    """CREATE TABLE IF NOT EXISTS closings_seen (
         league TEXT NOT NULL, event_id TEXT NOT NULL, source TEXT NOT NULL, source_key TEXT NOT NULL, at TEXT NOT NULL,
         PRIMARY KEY (league, event_id, source, source_key))""",
    """CREATE TABLE IF NOT EXISTS side (
         id INTEGER PRIMARY KEY, version TEXT NOT NULL, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL,
         start TEXT, platform TEXT, player_id TEXT, stat TEXT, scope TEXT, line REAL NOT NULL, usual REAL, n INTEGER,
         gap REAL, dir TEXT, explained INTEGER, codes TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, forecast_id TEXT,
         model_version TEXT, model_side TEXT, offer_id TEXT, offer_revision INTEGER, offer_observed_at TEXT, variant TEXT)""",
    "CREATE INDEX IF NOT EXISTS side_key ON side (sport, event, key, line, id)",
    "CREATE INDEX IF NOT EXISTS side_at ON side (sport, at)",
    "CREATE INDEX IF NOT EXISTS side_start ON side (sport, start)",
    "CREATE INDEX IF NOT EXISTS closings_ev ON closings (league, event_id)",
    # every forecast revision attached to a logged line, with the side THAT revision chose when it was graded (the six-field
    # side rule ignores forecast fields, so a new forecast on an unchanged state is kept here, never by rewriting a side row)
    """CREATE TABLE IF NOT EXISTS side_fc (
         id INTEGER PRIMARY KEY, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL, line REAL NOT NULL,
         forecast_id TEXT, model_version TEXT, model_side TEXT, forecast_at TEXT, for_revision INTEGER, offer_id TEXT,
         offer_revision INTEGER, offer_observed_at TEXT, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS side_fc_key ON side_fc (sport, event, key, line, id)",
    # why an offer identity of a read event has no closing (written by fill from the reads it already made)
    """CREATE TABLE IF NOT EXISTS closings_miss (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, platform TEXT NOT NULL, offer_id TEXT NOT NULL, event_id TEXT NOT NULL,
         player_id TEXT, stat TEXT, scope TEXT, variant TEXT, reason TEXT NOT NULL, filled_at TEXT NOT NULL,
         UNIQUE (platform, offer_id, event_id))""",
    "CREATE INDEX IF NOT EXISTS closings_miss_ev ON closings_miss (league, event_id)",
    # the closing comparison of each logged line, written ONCE per (side row, rule) after the event's closings were read;
    # a corrected rule appends rows under its own tag (never an UPDATE)
    """CREATE TABLE IF NOT EXISTS closing_cmp (
         id INTEGER PRIMARY KEY, rule TEXT NOT NULL, side_id INTEGER NOT NULL, sport TEXT NOT NULL, key TEXT NOT NULL,
         event TEXT NOT NULL, platform TEXT, player_id TEXT, stat TEXT, scope TEXT, line REAL NOT NULL, start TEXT,
         graded_at TEXT, forecast_id TEXT, model_version TEXT, model_side TEXT, offer_id TEXT, offer_revision INTEGER,
         offer_observed_at TEXT, dir TEXT, explained INTEGER, codes TEXT, status TEXT NOT NULL, reason TEXT, detail TEXT,
         closing REAL, closing_known_at TEXT, closing_revision INTEGER, closing_offer_id TEXT, movement REAL,
         toward_side REAL, fc_revisions INTEGER, fc_sides TEXT, computed_at TEXT NOT NULL, UNIQUE (side_id, rule))""",
    "CREATE INDEX IF NOT EXISTS closing_cmp_ev ON closing_cmp (sport, event)",
    "CREATE INDEX IF NOT EXISTS closing_cmp_start ON closing_cmp (rule, sport, start)",
    # board coverage per pass (insert-on-change of the counts), admin only
    """CREATE TABLE IF NOT EXISTS coverage (
         id INTEGER PRIMARY KEY, sport TEXT NOT NULL, at TEXT NOT NULL, counts TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS coverage_sport ON coverage (sport, id)",
) + tuple(f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op} BEFORE {op.upper()} ON {t} BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END"
          for t in ("closings", "closings_done", "closings_tries", "closings_seen", "side", "side_fc", "closings_miss", "closing_cmp", "coverage")
          for op in ("update", "delete"))
# columns added after the first lu-1 build: a store made before them gains them (ADD COLUMN is not an UPDATE)
ADDED = (("closings_done", "skipped", "INTEGER NOT NULL DEFAULT 0"), ("side", "forecast_id", "TEXT"),
         ("side", "model_version", "TEXT"), ("side", "model_side", "TEXT"), ("side", "offer_id", "TEXT"),
         ("side", "offer_revision", "INTEGER"), ("side", "offer_observed_at", "TEXT"), ("side", "variant", "TEXT"))


def enabled():
    return os.environ.get(FLAG, "1").strip() != "0"


def db_path() -> Path:
    return Path(os.environ.get("SCOUT_LINE_USUAL_DB") or config.DATA_DIR / "line_usual.db")


def connect(read_only=False):
    p = db_path()
    if read_only:
        if not p.exists():
            return None
        con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=10, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout = 10000")
        return con
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    for t, c, decl in ADDED:
        if con.execute(f"SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '{t}'").fetchone() and \
                c not in {r[1] for r in con.execute(f"PRAGMA table_info({t})")}:
            con.execute(f"ALTER TABLE {t} ADD COLUMN {c} {decl}")
    for s in SCHEMA:
        con.execute(s)
    con.commit()
    return con


def _iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt(s):
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _g(x):
    return f"{x:.1f}".rstrip("0").rstrip(".") if _num(x) else str(x)


# ------------------------------------------------------------------------------------------------------ 1. closings index
def _events_to_fill(con, league, now, done):
    """(event_id, start) of the league's games that started between LOOKBACK_D days and SETTLE_H hours ago, newest first,
    not done yet. The canonical ESPN event record carries the real start (a delayed game its new start)."""
    from .snapshots import _latest
    t = _dt(now)
    lo, hi = _iso(t - timedelta(days=LOOKBACK_D)), _iso(t - timedelta(hours=SETTLE_H))
    out = []
    for _, e, _ in _latest(con, "event", "league = ?", [league], now):
        if e.start_source != "espn" or not e.start_utc or not (lo <= e.start_utc <= hi):
            continue
        if e.status in ("postponed", "cancelled") or e.event_id in done:
            continue
        out.append((e.event_id, e.start_utc))
    return sorted(out, key=lambda x: x[1], reverse=True)


def closing_of(rows, start):
    """The closing revision row of one offer identity (rows oldest first: rid, revision, line, late, known_at), or None.
    line_moves.of_rows decides whether the closing line is certain; the row returned is the last non-late revision known
    at or before the start (a late revision is never a closing)."""
    if line_moves.of_rows(rows, start) is None:
        return None
    st = line_moves._ts(start)
    pre = [r for r in rows if not r["late"] and r["line"] is not None and line_moves._ts(r["known_at"]) is not None
           and line_moves._ts(r["known_at"]) <= st]
    return pre[-1] if pre else None


def two_sided(d):
    """True when the stored offer payload offers BOTH the Over and the Under (its 'sides' list)."""
    on = {s.get("side") for s in (d.get("sides") or ()) if isinstance(s, dict) and s.get("offered")}
    return {"over", "under"} <= on


def _two_sided_before(scon, rows, c, start):
    """An Underdog closing whose own revision does not offer both sides (a side suspended at the lock, or a one-sided line
    stored 'balanced' before the S1/S2 fix) still counts when an earlier pre-start, non-late revision AT THE SAME LINE
    offered both. Bounded: at most the revisions already read for this identity (line_moves.REVS_MAX)."""
    st = line_moves._ts(start)
    for r in reversed(rows):
        if r["rid"] == c["rid"] or r["late"] or r["line"] != c["line"]:
            continue
        t = line_moves._ts(r["known_at"])
        if t is None or t > st:
            continue
        pr = scon.execute("SELECT payload FROM records_all WHERE rid = ?", (r["rid"],)).fetchone()
        try:
            d = store._unpack(pr[0]) if pr else None
        except (ValueError, TypeError, OSError):
            d = None
        if isinstance(d, dict) and two_sided(d):
            return True
    return False


def no_close_reason(rows, start):
    """Why line_moves.of_rows gave no closing: 'post_lock_only' when no non-late revision was known at or before the start
    (every line of this offer was recorded after the lock), else 'uncertain' (more revisions than read, the first revision
    missing, or a different line after the start)."""
    st = line_moves._ts(start)
    pre = [r for r in rows if not r["late"] and r["line"] is not None and line_moves._ts(r["known_at"]) is not None
           and st is not None and line_moves._ts(r["known_at"]) <= st]
    return "uncertain" if pre else "post_lock_only"


def _payload(scon, rid):
    pr = scon.execute("SELECT payload FROM records_all WHERE rid = ?", (rid,)).fetchone()
    try:
        return store._unpack(pr[0]) if pr else None
    except (ValueError, TypeError, OSError):
        return None


def _fill_event(scon, lcon, league, eid, start, now, deadline):
    """-> (identities, closings of this event) when every identity of the event has been read, or {"stopped": True,
    "progress": n} when the deadline stopped it (lf-2: the n identities read this pass are kept in closings_seen, committed
    every SEEN_COMMIT, and the next pass resumes after them - an event is never read again from its first identity).
    An identity with a known player / stat and no closing gets one closings_miss row (alternate / variant_unknown /
    post_lock_only / uncertain) from the payloads this pass reads anyway - the closing comparison's reason codes. The
    closings written are exactly as before."""
    idents = scon.execute(
        "SELECT source, source_key FROM records_meta_all WHERE kind = 'offer' AND event_id = ? AND platform IN "
        f"({','.join('?' * len(PICKEM))}) GROUP BY source, source_key", (eid, *PICKEM)).fetchall()
    seen = {(r[0], r[1]) for r in lcon.execute("SELECT source, source_key FROM closings_seen WHERE league = ? AND event_id = ?",
                                               (league, eid))}
    misses, marks, progress = [], [], 0

    def flush():
        if misses and (lcon.execute("SELECT MAX(id) FROM closings_miss").fetchone()[0] or 0) < MISS_MAX_ROWS:
            lcon.executemany("INSERT OR IGNORE INTO closings_miss (league, platform, offer_id, event_id, player_id, stat, "
                             "scope, variant, reason, filled_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                             [(league, src, key, eid, d["player_id"], d["stat"], d.get("scope") or "full_game", v, why, now)
                              for src, key, d, v, why in misses])
        if marks:
            lcon.executemany("INSERT OR IGNORE INTO closings_seen (league, event_id, source, source_key, at) VALUES (?,?,?,?,?)",
                             [(league, eid, src, key, now) for src, key in marks])
        lcon.commit()
        misses.clear()
        marks.clear()

    for src, key in idents:
        if (src, key) in seen:
            continue
        if time.time() > deadline:
            flush()
            return {"stopped": True, "progress": progress}
        try:
            _fill_identity(scon, lcon, league, eid, start, now, src, key, misses)
        except sqlite3.OperationalError as ex:          # the SQLite deadline interrupt inside this identity's reads
            if "interrupt" not in str(ex).lower():
                raise
            flush()
            return {"stopped": True, "progress": progress}
        marks.append((src, key))
        progress += 1
        if len(marks) >= SEEN_COMMIT:
            flush()
    flush()
    n = lcon.execute("SELECT COUNT(*) FROM closings WHERE league = ? AND event_id = ?", (league, eid)).fetchone()[0]
    return len(idents), n


def _fill_identity(scon, lcon, league, eid, start, now, src, key, misses):
    """Read one offer identity of the event: its closing row (written) or its reason for having none (appended to misses)."""
    rows = [dict(r) for r in scon.execute(
        "SELECT rid, revision, line, late, known_at, event_id FROM records_all WHERE kind = 'offer' AND source = ? AND "
        "source_key = ? ORDER BY revision LIMIT ?", (src, key, line_moves.REVS_MAX))]
    if not rows or next((r["event_id"] for r in reversed(rows) if r.get("event_id")), None) != eid:
        return                                          # the identity's newest revision belongs to another game
    c = closing_of(rows, start)
    if c is None:
        d = _payload(scon, rows[-1]["rid"])             # one read of the newest revision: why there is no closing
        if isinstance(d, dict) and d.get("player_id") and d.get("stat") and d.get("event_id") == eid:
            v = capabilities.variant_of(d)
            why = ("alternate" if d.get("promotional") or (v is not None and v not in STD_VARIANTS)
                   else "variant_unknown" if v is None else no_close_reason(rows, start))
            misses.append((src, key, d, v, why))
        return
    d = _payload(scon, c["rid"])
    if not isinstance(d, dict) or not d.get("player_id") or not d.get("stat"):
        return
    v = capabilities.variant_of(d)
    if d.get("promotional") or v not in STD_VARIANTS or d.get("event_id") != eid:
        if d.get("event_id") == eid:                    # goblin / demon / alternate / one-sided / promo: never a usual line
            misses.append((src, key, d, v, "variant_unknown" if v is None and not d.get("promotional") else "alternate"))
        return
    if src == "underdog" and not two_sided(d) and not _two_sided_before(scon, rows, c, start):
        misses.append((src, key, d, v, "alternate"))
        return                                          # one side offered at the close (an old 'balanced' one-sided row)
    lcon.execute(
        "INSERT OR IGNORE INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, line, "
        "known_at, revision, filled_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (league, src, key, d["player_id"], d["stat"], d.get("scope") or "full_game", d.get("variant"), eid, start,
         float(c["line"]), c["known_at"], int(c["revision"]), now))


def fill(league, now=None, budget_s=PASS_BUDGET_S, max_events=EVENTS_PER_PASS, scon=None, lcon=None):
    """One bounded, resumable pass for one league. -> summary dict."""
    if not enabled():
        return {"league": league, "on": False}
    from .contracts import now_utc
    now = now or now_utc()
    t0 = time.time()
    deadline = t0 + budget_s
    own_s, own_l = scon is None, lcon is None
    scon = scon or store.connect(read_only=True)
    lcon = lcon or connect()
    out = {"league": league, "on": True, "events": 0, "offers": 0, "closings": 0, "stopped": False, "skipped": 0,
           "idents_read": 0}
    try:                                                # reserved slice first: events read by earlier passes are compared
        out["compared"] = compare_done(lcon, league, now, t0 + CMP_SHARE * budget_s)   # even when the reads use the rest
    except Exception as ex:                             # noqa: BLE001 - own store only; never breaks the closings pass
        out["compared"], out["compare_error"] = 0, f"{type(ex).__name__}: {str(ex)[:120]}"
    out["compare_s"] = round(time.time() - t0, 2)
    # a hard stop inside any one statement too (an archived offer's revisions decode files): SQLite interrupts it at the deadline
    scon.set_progress_handler(lambda: 1 if time.time() > deadline else 0, PROGRESS_OPS)
    try:
        done = {r[0] for r in lcon.execute("SELECT event_id FROM closings_done WHERE league = ?", (league,))}
        t_l = time.time()
        todo = _events_to_fill(scon, league, now, done)
        out["listing_s"] = round(time.time() - t_l, 2)
        out["pending"] = len(todo)
        for i, (eid, start) in enumerate(todo[:max_events]):
            t_ev = time.time()
            try:
                res = _fill_event(scon, lcon, league, eid, start, now, deadline)
            except sqlite3.OperationalError as ex:
                if "interrupt" not in str(ex).lower():
                    raise
                res = None                              # stopped at the deadline: this event resumes next pass
            if res is None or isinstance(res, dict):
                out["stopped"] = True
                prog = (res or {}).get("progress") or 0
                out["idents_read"] += prog
                out["stopped_event"] = {"event_id": eid, "progress": prog}
                # one attempt only when this event itself used a real share of a real slice, did not finish AND read no
                # identity this pass (lf-2: an event that is still making progress is resumed, never skipped)
                if i == 0 and prog == 0 and budget_s >= MIN_TRY_S and time.time() - t_ev >= TRY_SHARE * budget_s:
                    lcon.execute("INSERT INTO closings_tries (league, event_id, at) VALUES (?,?,?)", (league, eid, now))
                    tries = lcon.execute("SELECT COUNT(*) FROM closings_tries WHERE league = ? AND event_id = ?",
                                         (league, eid)).fetchone()[0]
                    if tries >= MAX_TRIES:              # bounded: skip it so the older events behind it get read
                        lcon.execute("INSERT OR IGNORE INTO closings_done (league, event_id, start, offers, closings, "
                                     "done_at, skipped) VALUES (?,?,?,?,?,?,1)", (league, eid, start, 0, 0, now))
                        out["skipped"] += 1
                lcon.commit()
                break
            lcon.execute("INSERT OR IGNORE INTO closings_done (league, event_id, start, offers, closings, done_at) "
                         "VALUES (?,?,?,?,?,?)", (league, eid, start, res[0], res[1], now))
            lcon.commit()
            out["events"] += 1
            out["offers"] += res[0]
            out["closings"] += res[1]
            out["idents_read"] += res[0]
    except sqlite3.OperationalError as ex:              # the event listing itself ran past the deadline
        if "interrupt" not in str(ex).lower():
            raise
        out["stopped"] = True
    finally:
        scon.set_progress_handler(None, 0)
        try:                                            # then this pass's newly read events, in the time left
            out["compared"] += compare_done(lcon, league, now, deadline)
        except Exception as ex:                         # noqa: BLE001
            out["compare_error"] = f"{type(ex).__name__}: {str(ex)[:120]}"
        if own_s:
            scon.close()
        if own_l:
            lcon.close()
    out["seconds"] = round(time.time() - t0, 2)
    return out


# ------------------------------------------------------------------------------------------------------- 2. board pass
def prior_rows(lcon, pid, stat, scope, platform, before):
    return [{"event": r["event_id"], "start": r["start"], "line": r["line"], "seen": r["known_at"], "line_type": r["variant"]}
            for r in lcon.execute("SELECT event_id, start, line, known_at, variant FROM closings WHERE player_id = ? AND "
                                  "stat = ? AND scope = ? AND platform = ? AND start < ? ORDER BY start DESC LIMIT ?",
                                  (pid, stat, scope, platform, before, PRIOR_READ))]


def usual_events(prior, current_event, now):
    """The event ids behind line_usual.usual() for the same arguments, oldest first (the same filter, dedupe and cut)."""
    per = {}
    for p in prior or ():
        ev, st = p.get("event"), p.get("start")
        if ev is None or not _num(p.get("line")) or not st or not line_usual.is_standard(p.get("line_type")):
            continue
        if current_event is not None and str(ev) == str(current_event):
            continue
        if now is not None and st >= now:
            continue
        per[str(ev)] = st
    return [e for e, _ in sorted(per.items(), key=lambda x: x[1])][-line_usual.MAX_EVENTS:]


def _espn(x):
    return str(x).rsplit(":", 1)[-1] if x else None


def _win_prob(row, home):
    """No-vig moneyline win chance of the home (home=True) or away team from one pickcenter row, or None."""
    def imp(ml):
        if not _num(ml) or ml == 0:
            return None
        return 100.0 / (ml + 100.0) if ml > 0 else -ml / (-ml + 100.0)
    h, a = imp(row.get("home_ml")), imp(row.get("away_ml"))
    if h is None or a is None or h + a <= 0:
        return None
    p = h / (h + a)
    return p if home else 1.0 - p


class GameStore:
    """Bounded reads of the game store (sports/games): starter / played flags and the pickcenter row as of a time. Every read
    is one indexed query; a missing or failing store answers nothing (no fact), never an error."""

    def __init__(self, league):
        self.league, self.db = league, None
        try:
            if os.environ.get("SPORTS_DB_DSN") or (config.DATA_DIR / "games.db").exists():
                from .games import store as game_store
                self.db = game_store.connect()
        except Exception:                               # noqa: BLE001
            self.db = None
        self._pc, self._games = {}, {}

    def close(self):
        try:
            if self.db is not None:
                self.db.close()
        except Exception:                               # noqa: BLE001
            pass

    def player_rows(self, pid, before, limit=40):
        """[{event, start, starter, played, team}] newest first, COMPLETED games (completed = 1) that started before
        `before` (a game in progress never feeds a fact)."""
        if self.db is None:
            return []
        try:
            return [{"event": r["event_id"], "start": r["start"], "starter": r["starter"], "played": r["played"],
                     "team": r["team_id"]}
                    for r in self.db.all("SELECT p.event_id, p.starter, p.played, p.team_id, g.start FROM sports_game_players p "
                                         "JOIN sports_game_games g ON g.league = p.league AND g.event_id = p.event_id "
                                         "WHERE p.league = ? AND p.athlete_id = ? AND g.start < ? AND g.completed = 1 "
                                         "ORDER BY g.start DESC LIMIT ?",
                                         (self.league, _espn(pid), before, limit))]
        except Exception:                               # noqa: BLE001
            return []

    def played(self, athletes, events):
        """{(espn athlete id, espn event id): played flag} for these players in these games."""
        out = {}
        if self.db is None or not athletes or not events:
            return out
        ev, ath = sorted(events), sorted(athletes)
        try:
            for i in range(0, len(ev), 200):
                part = ev[i:i + 200]
                for r in self.db.all(f"SELECT event_id, athlete_id, played FROM sports_game_players WHERE league = ? AND "
                                     f"event_id IN ({','.join('?' * len(part))}) AND athlete_id IN ({','.join('?' * len(ath))})",
                                     (self.league, *part, *ath)):
                    out[(str(r["athlete_id"]), str(r["event_id"]))] = r["played"]
        except Exception:                               # noqa: BLE001
            return {}
        return out

    def game(self, espn_event):
        if espn_event in self._games:
            return self._games[espn_event]
        g = None
        if self.db is not None:
            try:
                g = self.db.one("SELECT home_id, away_id, start FROM sports_game_games WHERE league = ? AND event_id = ?",
                                (self.league, espn_event))
            except Exception:                           # noqa: BLE001
                g = None
        self._games[espn_event] = g
        return g

    def pickcenter(self, espn_event, cut):
        """The newest priced pickcenter row observed at or before `cut` (never after the game's start), or None."""
        k = (espn_event, cut)
        if k in self._pc:
            return self._pc[k]
        row = None
        if self.db is not None:
            try:
                from .game_lines import _row
                for s in self.db.all("SELECT observed_at, data FROM sports_game_snapshots WHERE league = ? AND event_id = ? "
                                     "AND kind = 'pickcenter' AND late = 0 AND observed_at <= ? ORDER BY id DESC LIMIT 12",
                                     (self.league, espn_event, cut)):
                    try:
                        r = _row(json.loads(s["data"]))
                    except (TypeError, ValueError):
                        continue
                    if any(r[x] is not None for x in ("spread", "total", "home_ml", "away_ml")):
                        row = dict(r, observed_at=s["observed_at"])
                        break
            except Exception:                           # noqa: BLE001
                row = None
        self._pc[k] = row
        return row


def _mean(xs):
    xs = [x for x in xs if _num(x)]
    return sum(xs) / len(xs) if xs else None


def _usage(league, stat, parts):
    if league == "nba":
        f, ft, to = parts.get("fga"), parts.get("fta"), parts.get("tov")
        return ("usg", f + 0.44 * ft + to) if all(_num(x) for x in (f, ft, to)) else ("usg", None)
    for pre, part, _ in NFL_OPP:
        if stat.startswith(pre):
            return part, parts.get(part)
    return None, None


class BoardPass:
    """One board build's lu-1 work (snapshots.build). Holds one read-only closings connection and one game-store connection
    for the whole build; per player it returns the player file's `line_vs_usual` list and collects the side rows."""

    def __init__(self, league, now, events, teams, cur_team, team_players, inj_cur, av_desig, av_lineup, names):
        self.league, self.now = league, now
        self.events, self.teams, self.cur_team, self.team_players = events, teams, cur_team, team_players
        self.inj_cur, self.av_desig, self.av_lineup, self.names = inj_cur, av_desig or {}, av_lineup or {}, names
        self.t0 = time.time()
        self.keys = {}               # (pid, stat, scope, platform, eid, line) -> (prior usual dict, usual events)
        self.fc = {}                 # same key -> (forecast_id, model_version, lean side) of that quote at this pass
        self.offer = {}              # same key -> offer identity + forecast revision of that quote at this pass (offer_of)
        # admin coverage of this pass (unique lines): standard pick'em lines seen, with a usual line, and why not
        self.cov = {"lines_seen": 0, "standard_lines": 0, "with_usual": 0, "above": 0, "below": 0, "explained": 0,
                    "unexplained": 0, "without_usual": {r: 0 for r in COVERAGE_REASONS}}
        self._cov_seen = set()
        self.peers = defaultdict(lambda: defaultdict(list))   # (eid, platform) -> pid -> [rel gap of each of his lines]
        self.side = []
        self.stats = {"lines": 0, "with_usual": 0, "moved": 0, "explained": 0, "codes": defaultdict(int)}
        self.gs = None
        self.played_idx = {}
        self.state = "ok"
        self._by_pid = None
        self.spent = 0.0                                # seconds inside this pass's own calls (load + player + finish)

    # -- pre-pass: every usual line on the board (the slate re-pricing check needs the peers' gaps first)
    def load(self, markets_rows, forecasts=None):
        """forecasts: the build's forecast views by id (only read for the side rows' forecast_id / model_side)."""
        t0 = time.time()
        try:
            return self._load(markets_rows, forecasts or {})
        finally:
            self.spent += time.time() - t0

    def _load(self, markets_rows, forecasts):
        lcon = connect(read_only=True)
        if lcon is None:
            self.state = "no closings yet"
            return self
        try:
            for row in markets_rows.values():
                ev = self.events.get(row["event_id"])
                if ev is not None and ev[1].start_utc <= self.now:
                    continue                            # started games: no block, no side row (pre-start values only)
                scope = row.get("scope") or "full_game"
                # coverage only (admin): pick'em alternates / promotional lines never get a usual line
                for q in (row.get("alternates") or []) + (row.get("promotional") or []):
                    if q.get("platform") in PICKEM:
                        self._cov_line(("alt", row.get("player_id"), row.get("stat"), scope, q.get("platform"),
                                        row.get("event_id"), q.get("line"), q.get("variant")), "alternate_line")
                for q in row["quotes"]:
                    if q["platform"] not in PICKEM:
                        continue
                    if q.get("variant") not in STD_VARIANTS or q.get("promotional"):
                        self._cov_line(("alt", row.get("player_id"), row.get("stat"), scope, q["platform"],
                                        row.get("event_id"), q.get("line"), q.get("variant")), "alternate_line")
                        continue
                    if ev is None or not row.get("player_id") or not row.get("stat"):
                        self._cov_line(("std", row.get("player_id"), row.get("stat"), scope, q["platform"],
                                        row.get("event_id"), q.get("line")), "identity_unresolved")
                        continue
                    if not _num(q.get("line")):
                        self._cov_line(("std", row["player_id"], row["stat"], scope, q["platform"], row["event_id"],
                                        q.get("line")), "stale_or_missing_price")
                        continue
                    self.stats["lines"] += 1
                    k = (row["player_id"], row["stat"], scope, q["platform"], row["event_id"],
                         float(q["line"]))
                    if k in self.keys or k in self.fc:
                        continue
                    self.fc[k] = forecast_of(q, forecasts)
                    self.offer[k] = offer_of(q, forecasts)
                    prior = prior_rows(lcon, k[0], k[1], k[2], k[3], self.now)
                    u = line_usual.usual(prior, current_event=k[4], now=self.now)
                    if not u:
                        n_ev = len(usual_events(prior, k[4], self.now))
                        offered = any(s.get("offered") for s in q.get("sides") or () if isinstance(s, dict))
                        self._cov_line(("std",) + k, "stale_or_missing_price" if q.get("sides") is not None and not offered
                                       else "unsupported_period" if scope != "full_game"
                                       else "no_history_source" if n_ev == 0 else "fewer_than_3_events")
                        continue
                    self._cov_line(("std",) + k, None)
                    evs = usual_events(prior, k[4], self.now)
                    self.keys[k] = (u, evs, {p["event"]: p["start"] for p in prior})
                    self.stats["with_usual"] += 1
                    self.peers[(k[4], k[3])][k[0]].append((k[5] - u["usual"]) / max(abs(u["usual"]), 1.0))
        finally:
            lcon.close()
        if self.keys:
            self.gs = GameStore(self.league)
            self._load_mates()
        return self

    def _cov_line(self, ident, reason):
        """Count one unique line of this pass for the admin coverage: ident[0] 'std' (a standard pick'em line) or 'alt'
        (alternate / promotional); reason None = it has a usual line, else one of COVERAGE_REASONS."""
        if ident in self._cov_seen:
            return
        self._cov_seen.add(ident)
        self.cov["lines_seen"] += 1
        if ident[0] == "std":
            self.cov["standard_lines"] += 1
        if reason is None:
            self.cov["with_usual"] += 1
        else:
            self.cov["without_usual"][reason] += 1

    def _definite_out(self, mate, eid, start):
        """(av code, first seen, listed date) when ESPN has definitely ruled this teammate out of tonight's game and that
        was first seen before both the build and the start, else None (an entry seen after the start is never used)."""
        rec = self.inj_cur.get(mate)
        lineup = self.av_lineup.get((mate, _espn(eid)))
        code = availability.ruling(rec, self.av_desig.get(mate), start, lineup)
        if code is None:
            return None
        if code == "av_inactive":
            seen = (lineup or {}).get("observed_at")
            listed = seen
        else:
            seen = getattr(rec, "observed_at", None)
            listed = getattr(rec, "as_of", None) or seen
        if not seen or seen > self.now or seen >= start:
            return None                                 # first listed after the build / the start: never a pre-game fact
        return code, seen, str(listed)[:10]

    def _load_mates(self):
        """Played flags of every definitely-out current teammate in the games behind his teammates' usual lines."""
        need_ev, need_ath = set(), set()
        for (pid, _, _, _, eid, _), (_, evs, _) in self.keys.items():
            tid = self.cur_team.get(pid)
            start = self.events[eid][1].start_utc
            for mate in self.team_players.get(tid, ()):
                if mate != pid and self._definite_out(mate, eid, start):
                    need_ath.add(_espn(mate))
                    need_ev.update(_espn(e) for e in evs)
        if need_ath:
            self.played_idx = self.gs.played(need_ath, need_ev)

    # -- per player (inside the build's player loop, after his history is read)
    def player(self, pid, games):
        if not self.keys:
            return []
        t0 = time.time()
        try:
            return self._player(pid, games)
        finally:
            self.spent += time.time() - t0

    def _player(self, pid, games):
        if self._by_pid is None:
            self._by_pid = defaultdict(list)
            for k in self.keys:
                self._by_pid[k[0]].append(k)
        mine = self._by_pid.get(pid)
        if not mine:
            return []
        gs_rows = self.gs.player_rows(pid, self.now) if self.gs is not None else []
        out = []
        # facts only for his NEXT game: "his last 3 games" / rest / the injury report describe the game before any other on
        # the slate (NFL looks 8 days ahead); a later game shows its gap and the slate check only
        nxt = min((self.events[k[4]][1].start_utc, k[4]) for k in mine)[1]
        for k in sorted(mine, key=lambda k: (k[4], k[1], k[2], k[3], k[5])):
            u, evs, starts = self.keys[k]
            direction = line_usual.moved(k[5], u)
            facts = self._facts(k, u, evs, starts, games, gs_rows, direction) if direction and k[4] == nxt else []
            # one gap per OTHER player (the median of his lines), so "N other players" counts players, not lines
            peers = [median(gs) for p, gs in (self.peers.get((k[4], k[3])) or {}).items() if p != pid and gs]
            b = line_usual.block(k[5], u, facts, peers, basis=f"{k[3]} closing lines", hedge=HEDGE)
            if not b:
                continue
            self.side.append((k, b))                    # every line with a usual line, moved or not
            if not b["dir"]:
                continue                                # nothing to show: kept out of the member player file
            # "f": the forecast attached to this quote at this build - the card shows the block only beside that same
            # forecast revision (workspace_sports.line_vs_usual), so reasons never sit beside a later forecast
            out.append({"p": k[3], "e": k[4], "stat": k[1], "scope": k[2], "f": (self.fc.get(k) or (None,))[0], "b": b})
            if b["dir"]:
                self.stats["moved"] += 1
                self.cov[b["dir"]] += 1
                self.cov["explained" if b["explained"] else "unexplained"] += 1
                if b["explained"]:
                    self.stats["explained"] += 1
                for r in b["reasons"]:
                    self.stats["codes"][r["code"]] += 1
        return out

    def _facts(self, k, u, evs, starts, games, gs_rows, direction):
        pid, stat, scope, platform, eid, line = k
        lg = self.league
        start = self.events[eid][1].start_utc
        evset = set(evs)
        n = len(evs)
        facts = []

        def add(code, text, source, as_of=None, points=None):
            # used = False: no lu-1 fact is proven to be an input of the model version live on the board row
            f = {"code": code, "text": text, "source": source, "as_of": as_of, "used": False}
            if points:
                f["points"] = points
            facts.append(f)

        # box scores before tonight, newest first: only games that started before THIS BUILD and whose final stats were
        # observed by it (player_games keeps final observations known at or before the build; re-checked here)
        before = [g for g in games if g["start_utc"] < start and g["start_utc"] < self.now
                  and (not g.get("observed_at") or g["observed_at"] <= self.now)]
        played = [g for g in before if g["participation"] == "played"]
        those = [g for g in played if g["event_id"] in evset]

        # teammate_out
        tid = self.cur_team.get(pid)
        for mate in sorted(self.team_players.get(tid, ())):
            if mate == pid:
                continue
            got = self._definite_out(mate, eid, start)
            if not got:
                continue
            code, seen, listed = got
            fl = [self.played_idx.get((_espn(mate), _espn(e))) for e in evs]
            k_played = sum(1 for x in fl if x == 1)
            if k_played >= max(MATE_MIN, math.ceil(MATE_SHARE * n)):
                add("teammate_out", f"{self.names(mate)}: {availability.TEXT[code[3:]]}, listed {listed}; played in "
                                    f"{k_played} of the {n} games behind the usual line",
                    "ESPN game-day list" if code == "av_inactive" else "ESPN injury report", seen)

        # player_returning
        miss = 0
        for g in before:
            if g["participation"] == "did_not_play":
                miss += 1
            else:
                break
        if miss >= RETURN_MISSED and evs and all(starts.get(e, "") < before[miss - 1]["start_utc"] for e in evs):
            add("player_returning", f"Missed the last {miss} games ({before[miss - 1]['start_utc'][:10]} to "
                                    f"{before[0]['start_utc'][:10]})", "box scores", before[0]["start_utc"])

        # role_up (game store starter flags)
        gp = [r for r in gs_rows if r["played"] == 1 and r["start"] and r["start"] < start]
        last = gp[:RECENT_N]
        th = [r for r in gp if _espn(r["event"]) in {_espn(e) for e in evs} and r["starter"] is not None]
        if len(last) == RECENT_N and all(r["starter"] == 1 for r in last) and len(th) >= MIN_GAMES:
            s = sum(1 for r in th if r["starter"] == 1)
            if s <= ROLE_MAX_SHARE * len(th):
                add("role_up", f"Started the last {RECENT_N} games; started {s} of the {len(th)} games behind the usual line",
                    "box scores", last[0]["start"])

        recent = played[:RECENT_N]
        if len(recent) == RECENT_N and len(those) >= MIN_GAMES:
            # minutes_up (NBA)
            if lg == "nba":
                a, b = _mean([g["parts"].get("min") for g in recent]), _mean([g["parts"].get("min") for g in those])
                if a is not None and b is not None and a - b >= MIN_ABS and a >= b * (1 + MIN_REL):
                    add("minutes_up", f"{_g(a)} minutes a game over the last {RECENT_N} vs {_g(b)} in the games behind the "
                                      f"usual line", "box scores", recent[0]["start_utc"])
            # usage_up
            part, _ = _usage(lg, stat, {})
            if part:
                ra = _mean([_usage(lg, stat, g["parts"])[1] for g in recent])
                rb = _mean([_usage(lg, stat, g["parts"])[1] for g in those])
                if ra is not None and rb is not None and ra - rb >= USAGE_ABS[part] and ra >= rb * (1 + USAGE_REL):
                    label = "FGA + 0.44 FTA + turnovers" if part == "usg" else next(x[2] for x in NFL_OPP if x[1] == part)
                    add("usage_up", f"{label}: {_g(ra)} a game over the last {RECENT_N} vs {_g(rb)} in the games behind the "
                                    f"usual line", "box scores", recent[0]["start_utc"])

        # form_up / form_down
        vals = [g["values"].get(stat) for g in played[:FORM_N]] if scope == "full_game" else []
        vals = [v for v in vals if _num(v)]
        if len(vals) == FORM_N:
            m = sum(vals) / FORM_N
            d = max(FORM_ABS, FORM_REL * abs(u["usual"]))
            if m >= u["usual"] + d:
                add("form_up", f"Averaged {_g(m)} over the last {FORM_N} games vs the usual line {_g(u['usual'])}",
                    "box scores", played[0]["start_utc"])
            elif m <= u["usual"] - d:
                add("form_down", f"Averaged {_g(m)} over the last {FORM_N} games vs the usual line {_g(u['usual'])}",
                    "box scores", played[0]["start_utc"])

        # rest_change (NBA back-to-back)
        if lg == "nba" and played:
            rest = (_dt(start) - _dt(played[0]["start_utc"])).total_seconds() / 86400.0
            seq = sorted(played, key=lambda g: g["start_utc"])
            b2b = []
            for i, g in enumerate(seq):
                if g["event_id"] in evset and i > 0:
                    b2b.append((_dt(g["start_utc"]) - _dt(seq[i - 1]["start_utc"])).total_seconds() / 86400.0 < B2B_DAYS)
            if len(b2b) >= MIN_GAMES:
                share = sum(b2b) / len(b2b)
                if rest < B2B_DAYS and share <= B2B_RARE:
                    add("rest_change", f"Second night of a back-to-back (last game {played[0]['start_utc'][:10]}); "
                                       f"{sum(b2b)} of the {len(b2b)} games behind the usual line were", "schedule",
                        played[0]["start_utc"], points="down")
                elif rest >= REST_DAYS and share >= B2B_COMMON:
                    add("rest_change", f"{_g(rest)} days of rest; {sum(b2b)} of the {len(b2b)} games behind the usual line "
                                       f"were the second night of a back-to-back", "schedule", played[0]["start_utc"],
                        points="up")

        # team_changed: NOT emitted. A team change has no direction of its own in the data here; giving it the direction the
        # line moved would make it explain every move of a traded player (an invented reason, the LoL review's blocking
        # finding). It comes back only with a data-derived direction and its own dated as_of.

        # pace / favourite (ESPN pickcenter as of each start)
        if self.gs is not None and tid:
            e = self.events[eid][1]
            day = availability._local_date(start) or start[:10]
            tonight = self.gs.pickcenter(_espn(eid), self.now)
            home = tid == e.home_team_id
            if tonight and tid in (e.home_team_id, e.away_team_id):
                prov = tonight.get("provider") or "ESPN"
                past = []
                for pe in evs:
                    g = self.gs.game(_espn(pe))
                    st = starts.get(pe)
                    if not g or not st:
                        continue
                    pc = self.gs.pickcenter(_espn(pe), st)
                    mine = [x for x in gs_rows if _espn(x["event"]) == _espn(pe)]
                    team = str(mine[0]["team"]) if mine and mine[0]["team"] else None
                    if pc is None or team is None or _espn(team) not in (str(g["home_id"]), str(g["away_id"])):
                        continue
                    past.append((pc, _espn(team) == str(g["home_id"])))
                tot = [pc["total"] for pc, _ in past if _num(pc.get("total"))]
                if _num(tonight.get("total")) and len(tot) >= MIN_GAMES:
                    m = median(tot)
                    if tonight["total"] - m >= PACE_ABS[lg]:
                        add("pace_up", f"Game total {_g(tonight['total'])} on {day} ({prov}) vs {_g(m)} median in the "
                                       f"{len(tot)} games behind the usual line", "ESPN pickcenter", tonight["observed_at"])
                    elif m - tonight["total"] >= PACE_ABS[lg]:
                        add("pace_down", f"Game total {_g(tonight['total'])} on {day} ({prov}) vs {_g(m)} median in the "
                                         f"{len(tot)} games behind the usual line", "ESPN pickcenter", tonight["observed_at"])
                wp = _win_prob(tonight, home)
                pw = [w for w in (_win_prob(pc, h) for pc, h in past) if w is not None]
                if wp is not None and len(pw) >= MIN_GAMES:
                    m = median(pw)
                    if wp - m >= WIN_DIFF:
                        add("favourite_more", f"Team win chance {wp * 100:.0f}% on {day} (moneyline, {prov}) vs {m * 100:.0f}% "
                                              f"median in the {len(pw)} games behind the usual line", "ESPN pickcenter",
                            tonight["observed_at"])
                    elif m - wp >= WIN_DIFF:
                        add("underdog_more", f"Team win chance {wp * 100:.0f}% on {day} (moneyline, {prov}) vs {m * 100:.0f}% "
                                             f"median in the {len(pw)} games behind the usual line", "ESPN pickcenter",
                            tonight["observed_at"])
        return facts

    # -- 3. side store
    def finish(self):
        """Append the side rows (insert-on-change) in one transaction. Never raises. -> manifest summary."""
        t0 = time.time()
        if self.gs is not None:
            self.gs.close()
        wrote, err = 0, None
        try:
            if self.side:
                wrote = write_side(self.league, self.side, self.events, self.now, self.fc, self.offer)
        except Exception as ex:                        # noqa: BLE001 - the side store never breaks a build
            err = f"{type(ex).__name__}: {str(ex)[:120]}"
        cov = dict(self.cov, without_usual=dict(self.cov["without_usual"]))
        try:
            if self.state == "ok":
                write_coverage(self.league, cov, self.now)
        except Exception:                               # noqa: BLE001 - admin coverage never breaks a build
            pass
        self.spent += time.time() - t0
        st = dict(self.stats, codes=dict(self.stats["codes"]))
        return {"version": VERSION, "state": self.state, **st, "side_rows": wrote, "coverage": cov,
                **({"side_error": err} if err else {}), "seconds": round(self.spent, 3)}


def _key(k):
    return f"{k[3]}|{k[0]}|{k[1]}|{k[2]}"


def forecast_of(q, forecasts):
    """(forecast_id, model_version, model_side) of the forecast attached to this board quote, or (None, None, None).
    model_side = the board lean of that forecast (results_public.lean_side, the rule the record scores): over / under / None.
    Computed ONCE, at this pass, from that forecast revision's own saved chances: the ORIGINAL side, never recomputed later."""
    fid = q.get("forecast_id")
    f = forecasts.get(fid) if fid else None
    if not isinstance(f, dict):
        return (fid, None, None)
    try:
        from .results_public import lean_side
        side = lean_side({"p_over": f.get("p_over"), "p_under": f.get("p_under"), "mean": f.get("projection_mean"),
                          "line": f.get("line"), "model": f.get("model_version")})
    except Exception:                                   # noqa: BLE001 - a side row never breaks a build
        side = None
    return (fid, f.get("model_version"), side)


def offer_of(q, forecasts=None):
    """The graded quote's own identity at this pass: {offer_id, offer_revision, offer_observed_at, variant} of THAT offer
    (the board quote, not the forecast's offer: one forecast can serve several offers at one line), plus the attached
    forecast's forecast_at / for_revision (kept apart)."""
    f = (forecasts or {}).get(q.get("forecast_id")) if q.get("forecast_id") else None
    f = f if isinstance(f, dict) else {}
    rev = q.get("revision")
    return {"offer_id": q.get("offer_id"), "offer_revision": int(rev) if isinstance(rev, int) and not isinstance(rev, bool) else None,
            "offer_observed_at": q.get("observed_at"), "variant": q.get("variant"), "forecast_at": f.get("forecast_at"),
            "for_revision": f.get("for_revision") if isinstance(f.get("for_revision"), int) else None}


def _f(x):
    return None if x is None else float(x)


def _state(dir_, codes, usual, n, gap, explained):
    """The six fields the shared side-store rule compares (latest row vs this pass), normalised the same way on both sides."""
    return (dir_ or None, codes or "", _f(usual), None if n is None else int(n), _f(gap),
            None if explained is None else int(bool(explained)))


def _cols(con, table):
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


def write_side(league, items, events, now, fcs=None, offers=None):
    """items: [(key tuple, block)]; fcs: key tuple -> (forecast_id, model_version, model_side); offers: key tuple ->
    offer_of(). The shared lu-1 side-store rule: a row is INSERTED when (league, key, event, line) has no row yet or when
    its LATEST row differs in any of dir, codes, usual, n, gap, explained (A -> B -> A = three rows; a line that stops being
    moved gets a dir NULL row). Every line with a usual line is logged, moved or not (PREREG_LX2 scores all seen lines).
    A new row carries the forecast attached at this pass, its original side and the graded offer's own id / revision /
    observed time. side_fc gets a row whenever the forecast revision, its side or the offer revision attached to a logged
    line differs from that line's latest side_fc row - so every forecast revision and the side it chose at its grade time
    is kept even while the six-field state does not change. Never UPDATE / DELETE. Bounded: one read of the rows of the
    board's events (the newest per line wins), one transaction, nothing once SIDE_MAX_ROWS exist."""
    fcs, offers = fcs or {}, offers or {}
    lcon = connect()
    try:
        if (lcon.execute("SELECT MAX(id) FROM side").fetchone()[0] or 0) >= SIDE_MAX_ROWS:
            return 0
        evs = sorted({k[4] for k, _ in items})
        last, last_fc = {}, {}
        for i in range(0, len(evs), 400):
            part = evs[i:i + 400]
            qs = ','.join('?' * len(part))
            for r in lcon.execute(f"SELECT key, event, line, dir, codes, usual, n, gap, explained FROM side WHERE sport = ? "
                                  f"AND event IN ({qs}) ORDER BY id", (league, *part)):
                last[(r["key"], r["event"], float(r["line"]))] = _state(r["dir"], r["codes"], r["usual"], r["n"], r["gap"],
                                                                         r["explained"])
            for r in lcon.execute(f"SELECT key, event, line, forecast_id, model_version, model_side, offer_revision FROM "
                                  f"side_fc WHERE sport = ? AND event IN ({qs}) ORDER BY id", (league, *part)):
                last_fc[(r["key"], r["event"], float(r["line"]))] = (r["forecast_id"], r["model_version"], r["model_side"],
                                                                      r["offer_revision"])
        rows, fc_rows = [], []
        for k, b in items:
            row = line_usual.side_row(league, _key(k), k[4], b, now)
            ident = (row["key"], row["event"], float(row["line"]))
            fid, mv, side = fcs.get(k) or (None, None, None)
            off = offers.get(k) or {}
            fst = (fid, mv, side, off.get("offer_revision"))
            if last_fc.get(ident) != fst and (fid is not None or ident in last_fc):
                last_fc[ident] = fst
                fc_rows.append((league, row["key"], row["event"], row["line"], fid, mv, side, off.get("forecast_at"),
                                off.get("for_revision"), off.get("offer_id"), off.get("offer_revision"),
                                off.get("offer_observed_at"), now))
            st = _state(row["dir"], row["codes"], row["usual"], row["n"], row["gap"], row["explained"])
            if last.get(ident) == st:
                continue                                # the latest row already says this
            last[ident] = st
            rows.append((row["version"], league, row["key"], row["event"], events[k[4]][1].start_utc, k[3], k[0], k[1], k[2],
                         row["line"], row["usual"], row["n"], row["gap"], row["dir"], st[5], row["codes"], now, fid, mv,
                         side, off.get("offer_id"), off.get("offer_revision"), off.get("offer_observed_at"),
                         off.get("variant")))
        if rows or fc_rows:
            with lcon:
                if rows:
                    lcon.executemany("INSERT INTO side (version, sport, key, event, start, platform, player_id, stat, scope, "
                                     "line, usual, n, gap, dir, explained, codes, at, forecast_id, model_version, model_side, "
                                     "offer_id, offer_revision, offer_observed_at, variant) "
                                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                if fc_rows and (lcon.execute("SELECT MAX(id) FROM side_fc").fetchone()[0] or 0) < MISS_MAX_ROWS:
                    lcon.executemany("INSERT INTO side_fc (sport, key, event, line, forecast_id, model_version, model_side, "
                                     "forecast_at, for_revision, offer_id, offer_revision, offer_observed_at, at) "
                                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", fc_rows)
        return len(rows)
    finally:
        lcon.close()


def write_coverage(league, counts, now):
    """Admin coverage of one board pass: appended when the counts differ from the sport's latest coverage row."""
    lcon = connect()
    try:
        body = json.dumps(counts, sort_keys=True, separators=(",", ":"))
        last = lcon.execute("SELECT counts FROM coverage WHERE sport = ? ORDER BY id DESC LIMIT 1", (league,)).fetchone()
        if last and last[0] == body:
            return 0
        if (lcon.execute("SELECT MAX(id) FROM coverage").fetchone()[0] or 0) >= MISS_MAX_ROWS:
            return 0
        with lcon:
            lcon.execute("INSERT INTO coverage (sport, at, counts) VALUES (?,?,?)", (league, now, body))
        return 1
    finally:
        lcon.close()


# ------------------------------------------------------------------------------------------------ closing comparison
def toward(side, movement):
    """Movement of the line after the grade in the direction of the ORIGINAL side. movement = closing - line at grade.
    Over: a closing line ABOVE the graded line means the market moved toward Over -> +movement. Under: a closing line BELOW
    the graded line means the market moved toward Under -> -movement. 0 = the line did not move (a real, available 0)."""
    if side == "over":
        return movement + 0.0
    if side == "under":
        return -movement + 0.0                          # + 0.0: an unmoved Under line is 0.0, never -0.0
    return None


def _ts(s):
    return line_moves._ts(s)


def compare_event(lcon, league, eid, real_start, skipped, now):
    """The closing comparison rows of one READ event (closings_done): for each logged line (sport, key, event, line) its
    LATEST side row graded before the event's real start (closings_done.start: a delayed game carries its new start), with
    the ORIGINAL side stored on that row, against the verified closing of the SAME offer (platform, offer id, event, player,
    stat, scope, standard variant) known at or before that start. Nothing recorded after the start is ever used. Status
    'available' (closing, movement, toward_side) or 'unavailable' with a reason (CMP_REASONS), or 'excluded' /
    no_original_side (the forecast revision had no side: kept out of every movement number, counted apart)."""
    st = _ts(real_start)
    side = [dict(r) for r in lcon.execute("SELECT * FROM side WHERE sport = ? AND event = ? ORDER BY id LIMIT ?",
                                          (league, eid, CMP_ROWS_MAX))]
    latest, post = {}, {}
    for r in side:
        ident = (r["key"], float(r["line"]))
        if st is not None and _ts(r["at"]) is not None and _ts(r["at"]) < st:
            latest[ident] = r
        else:
            post[ident] = r
    closings = [dict(r) for r in lcon.execute("SELECT * FROM closings WHERE league = ? AND event_id = ?", (league, eid))]
    misses = [dict(r) for r in lcon.execute("SELECT * FROM closings_miss WHERE league = ? AND event_id = ?", (league, eid))]
    fcs = defaultdict(list)
    for r in lcon.execute("SELECT key, line, forecast_id, model_side, at FROM side_fc WHERE sport = ? AND event = ? ORDER BY id",
                          (league, eid)):
        if st is not None and _ts(r["at"]) is not None and _ts(r["at"]) < st:
            fcs[(r["key"], float(r["line"]))].append(r)
    out = []
    for ident in sorted(set(latest) | set(post)):
        r = latest.get(ident)
        res = {"status": "unavailable", "reason": None, "detail": None, "closing": None, "closing_known_at": None,
               "closing_revision": None, "closing_offer_id": None, "movement": None, "toward_side": None}
        if r is None:
            r = post[ident]
            res["reason"] = "graded_after_lock"         # every row of this line was written at or after the real start
        elif r.get("model_side") not in ("over", "under"):
            res.update(status="excluded", reason="no_original_side")
        elif skipped:
            res.update(reason="no_closing", detail="event_skipped")
        else:
            same = [c for c in closings if c["platform"] == r["platform"] and c["player_id"] == r["player_id"]
                    and c["stat"] == r["stat"] and c["scope"] == r["scope"] and c["variant"] in STD_VARIANTS]
            oid = r.get("offer_id")
            cand = [c for c in same if c["offer_id"] == oid] if oid else same
            if len(cand) == 1:
                c = cand[0]
                kt = _ts(c["known_at"])
                if kt is None or st is None or kt > st or (_ts(c["start"]) is not None and kt > _ts(c["start"])):
                    res["reason"] = "post_lock_only"
                else:
                    mv = round(float(c["line"]) - float(r["line"]), 4)
                    res.update(status="available", closing=float(c["line"]), closing_known_at=c["known_at"],
                               closing_revision=c["revision"], closing_offer_id=c["offer_id"], movement=mv,
                               toward_side=toward(r["model_side"], mv))
            elif len(cand) > 1:
                res.update(reason="ambiguous", detail=f"{len(cand)} standard closings for this key")
            else:
                ms = [m for m in misses if m["platform"] == r["platform"] and (m["offer_id"] == oid if oid else (
                    m["player_id"] == r["player_id"] and m["stat"] == r["stat"] and m["scope"] == r["scope"]))]
                why = {m["reason"] for m in ms}
                res["reason"] = ("post_lock_only" if "post_lock_only" in why else "variant_unknown" if "variant_unknown" in why
                                 else "alternate_only" if why == {"alternate"} else "no_closing")
                if res["reason"] == "no_closing":
                    res["detail"] = ("closing_uncertain" if "uncertain" in why else "other_offer_only" if same
                                     else "no_offer_read")
        hist = fcs.get(ident) or []
        sides = sorted({h["model_side"] for h in hist if h["model_side"]})
        out.append((CMP_RULE, r["id"], league, r["key"], eid, r.get("platform"), r.get("player_id"), r.get("stat"),
                    r.get("scope"), float(r["line"]), real_start, r["at"], r.get("forecast_id"), r.get("model_version"),
                    r.get("model_side"), r.get("offer_id"), r.get("offer_revision"), r.get("offer_observed_at"), r["dir"],
                    r["explained"], r["codes"], res["status"], res["reason"], res["detail"], res["closing"],
                    res["closing_known_at"], res["closing_revision"], res["closing_offer_id"], res["movement"],
                    res["toward_side"], len({h["forecast_id"] for h in hist if h["forecast_id"]}), ",".join(sides), now))
    return out


CMP_COLS = ("rule, side_id, sport, key, event, platform, player_id, stat, scope, line, start, graded_at, forecast_id, "
            "model_version, model_side, offer_id, offer_revision, offer_observed_at, dir, explained, codes, status, reason, "
            "detail, closing, closing_known_at, closing_revision, closing_offer_id, movement, toward_side, fc_revisions, "
            "fc_sides, computed_at")


def compare_done(lcon, league, now, deadline=None, max_events=CMP_EVENTS_PER_PASS):
    """Worker step (inside fill, own store only): the closing comparison of the READ events (closings_done) that have side
    rows and no comparison under CMP_RULE yet, newest first, at most max_events per pass and stopping at the deadline. Each
    event is written once in one transaction (INSERT OR IGNORE per (side row, rule)): frozen afterwards. -> events done."""
    if (lcon.execute("SELECT MAX(id) FROM closing_cmp").fetchone()[0] or 0) >= MISS_MAX_ROWS:
        return 0
    todo = lcon.execute(
        "SELECT d.event_id, d.start, d.skipped FROM closings_done d WHERE d.league = ? AND EXISTS (SELECT 1 FROM side s "
        "WHERE s.sport = d.league AND s.event = d.event_id) AND NOT EXISTS (SELECT 1 FROM closing_cmp c WHERE c.rule = ? "
        "AND c.sport = d.league AND c.event = d.event_id) ORDER BY d.start DESC LIMIT ?",
        (league, CMP_RULE, max_events)).fetchall()
    n = 0
    for eid, start, skipped in todo:
        if deadline is not None and time.time() > deadline:
            break
        rows = compare_event(lcon, league, eid, start, bool(skipped), now)
        if rows:
            with lcon:
                lcon.executemany(f"INSERT OR IGNORE INTO closing_cmp ({CMP_COLS}) VALUES ({','.join('?' * 33)})", rows)
        n += 1
    return n


def _stats(xs):
    xs = [x for x in xs if _num(x)]
    if not xs:
        return {"n": 0, "mean": None, "median": None, "toward": 0, "zero": 0, "away": 0}
    return {"n": len(xs), "mean": round(sum(xs) / len(xs), 4), "median": round(median(xs), 4),
            "toward": sum(1 for x in xs if x > 0), "zero": sum(1 for x in xs if x == 0), "away": sum(1 for x in xs if x < 0)}


def closing_summary(lcon, since, now, latest_rows, done):
    """Admin aggregate of the frozen comparison rows (CMP_RULE, events that started since `since`) plus the logged lines
    whose comparison does not exist yet: event_not_started (start after now) and pending_fill (started, closings not read
    yet). Per sport: available / unavailable by reason / excluded, toward_side mean / median with n, by dir x explained."""
    out = {"label": CMP_LABEL, "rule": CMP_RULE,
           "definition": "movement = closing line - line at grade (same platform, offer id, event, player, stat, period, "
                         "standard line; closing known at or before the real start); toward_side = movement for an Over, "
                         "-movement for an Under (positive = the line moved the way of the original side). Unavailable "
                         "lines are never counted as 0. This is a description of line movement, not a measure of returns.",
           "sports": {}}
    if "closing_cmp" not in {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
        return out
    per = {}

    def sp(s):
        return per.setdefault(s, {"available": 0, "unavailable": {r: 0 for r in CMP_REASONS}, "excluded_no_original_side": 0,
                                  "event_not_started": 0, "pending_fill": 0, "unavailable_detail": {}, "by_platform": {},
                                  "_all": [], "_cell": defaultdict(list),
                                  "_side": defaultdict(list)})
    for r in lcon.execute("SELECT sport, platform, status, reason, detail, dir, explained, model_side, toward_side FROM closing_cmp WHERE "
                          "rule = ? AND start >= ? LIMIT 500000", (CMP_RULE, since)):
        d = sp(r["sport"])
        pl = d["by_platform"].setdefault(r["platform"] or "", {"available": 0, "unavailable": 0, "excluded": 0,
                                                                "_t": []})
        pl[r["status"] if r["status"] in ("available", "excluded") else "unavailable"] += 1
        if r["status"] == "available":
            pl["_t"].append(r["toward_side"])
        elif r["status"] == "unavailable" and r["detail"]:
            d["unavailable_detail"][r["detail"]] = d["unavailable_detail"].get(r["detail"], 0) + 1
        if r["status"] == "available":
            d["available"] += 1
            d["_all"].append(r["toward_side"])
            cell = f"{r['dir'] or 'not_moved'}|{'explained' if r['explained'] == 1 else 'unexplained' if r['dir'] else '-'}"
            d["_cell"][cell].append(r["toward_side"])
            d["_side"][r["model_side"]].append(r["toward_side"])
        elif r["status"] == "excluded":
            d["excluded_no_original_side"] += 1
        else:
            d["unavailable"][r["reason"] if r["reason"] in CMP_REASONS else "no_closing"] += 1
    for r in latest_rows:
        if (r["start"] or "") > now:
            sp(r["sport"])["event_not_started"] += 1
        elif r["event"] not in done.get(r["sport"], ()):
            sp(r["sport"])["pending_fill"] += 1
    for s, d in per.items():
        out["sports"][s] = {k: v for k, v in d.items() if not k.startswith("_")}
        out["sports"][s]["toward_side"] = _stats(d["_all"])
        out["sports"][s]["by_dir_explained"] = {c: _stats(v) for c, v in sorted(d["_cell"].items())}
        out["sports"][s]["by_original_side"] = {c: _stats(v) for c, v in sorted(d["_side"].items())}
        out["sports"][s]["by_platform"] = {p_: dict({k: v for k, v in x.items() if k != "_t"}, toward_side=_stats(x["_t"]))
                                           for p_, x in sorted(d["by_platform"].items())}
    return out


def coverage_summary(lcon, history=12):
    """Latest board-pass coverage per sport plus the last `history` coverage rows (admin only)."""
    out = {}
    if "coverage" not in {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
        return out
    for sport in ("nba", "nfl"):
        rows = lcon.execute("SELECT at, counts FROM coverage WHERE sport = ? ORDER BY id DESC LIMIT ?",
                            (sport, int(history))).fetchall()
        if rows:
            out[sport] = {"latest": dict(json.loads(rows[0]["counts"]), at=rows[0]["at"]),
                          "history": [dict(json.loads(r["counts"]), at=r["at"]) for r in rows[1:]]}
    return out


# ------------------------------------------------------------------------------------------------------------- admin
LATEST_SQL = ("WITH latest AS (SELECT MAX(id) AS id FROM side WHERE sport IN ('nba', 'nfl') AND "
              "start >= ? GROUP BY sport, key, event, line) SELECT s.* FROM side s JOIN latest ON latest.id = s.id")


def admin_summary(limit=50, days=30):
    """Bounded read for /api/sports/admin/line_usual over the lines of games that started in the last `days` (or later):
    per sport the LATEST side row per (sport, key, event, line) - lines, moved, explained / unexplained, the unexplained rate,
    the reason-code counts - plus the rows appended, the latest unexplained moved lines (at most `limit`), the closings
    index size per league (events done / skipped after MAX_TRIES), the frozen closing comparison (closing_summary: line
    movement after the grade, relative to the original side; coverage counts apart) and the board coverage per pass.
    Reasons are context (weight 0): no forecast revision records a contribution from any of them."""
    lcon = connect(read_only=True)
    if lcon is None:
        return {"version": VERSION, "on": enabled(), "db": False}
    try:
        now_dt = datetime.now(timezone.utc)
        since, now = _iso(now_dt - timedelta(days=days)), _iso(now_dt)
        out = {"version": VERSION, "on": enabled(), "db": True, "since": since, "rule": "latest row per (sport, key, event, line)",
               "reasons_role": "context, weight 0 - no recorded contribution to any projection", "sports": {}, "closings": {}}
        codes = defaultdict(lambda: defaultdict(int))
        unex, latest_rows = [], []
        for r in lcon.execute(LATEST_SQL, (since,)):
            latest_rows.append({"sport": r["sport"], "event": r["event"], "start": r["start"]})
            d = out["sports"].setdefault(r["sport"], {"lines": 0, "moved": 0, "explained": 0, "unexplained": 0})
            d["lines"] += 1
            if r["dir"] is None:
                continue
            d["moved"] += 1
            if r["explained"] == 1:
                d["explained"] += 1
            else:
                d["unexplained"] += 1
                unex.append(r)
            for c in (r["codes"] or "").split(","):
                if c:
                    codes[r["sport"]][c] += 1
        for sp, d in out["sports"].items():
            d["unexplained_rate"] = round(d["unexplained"] / d["moved"], 4) if d["moved"] else None
            d["codes"] = dict(codes.get(sp) or {})
        for r in lcon.execute("SELECT sport, COUNT(*) n, MIN(at) first, MAX(at) last FROM side WHERE "
                              "sport IN ('nba', 'nfl') AND start >= ? GROUP BY sport", (since,)):
            out["sports"].setdefault(r["sport"], {}).update(rows=r["n"], first=r["first"], last=r["last"])
        unex.sort(key=lambda r: r["id"], reverse=True)
        keep = ("sport", "key", "event", "start", "platform", "player_id", "stat", "scope", "line", "usual", "n", "gap", "dir",
                "at", "forecast_id", "model_version", "model_side", "offer_id", "offer_revision", "offer_observed_at")
        out["latest_unexplained"] = [{k: (r[k] if k in r.keys() else None) for k in keep} for r in unex[:int(limit)]]
        for r in lcon.execute("SELECT league, COUNT(*) n, MIN(start) first, MAX(start) last FROM closings GROUP BY league"):
            out["closings"][r["league"]] = {"rows": r["n"], "first_start": r["first"], "last_start": r["last"]}
        done = defaultdict(set)
        for r in lcon.execute("SELECT league, event_id FROM closings_done WHERE start >= ?", (since,)):
            done[r["league"]].add(r["event_id"])
        for r in lcon.execute("SELECT league, COUNT(*) n, SUM(skipped) sk FROM closings_done GROUP BY league"):
            out["closings"].setdefault(r["league"], {}).update(events_done=r["n"], events_skipped=r["sk"] or 0)
        out["closing_comparison"] = closing_summary(lcon, since, now, latest_rows, done)
        if out["closing_comparison"]["sports"] or latest_rows:
            cmp_ev = defaultdict(set)
            if "closing_cmp" in {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
                for r in lcon.execute("SELECT DISTINCT sport, event FROM closing_cmp WHERE rule = ? AND start >= ?",
                                      (CMP_RULE, since)):
                    cmp_ev[r["sport"]].add(r["event"])
            for r in latest_rows:                       # read, not compared yet (the next fill pass compares them)
                if r["event"] in done.get(r["sport"], ()) and r["event"] not in cmp_ev.get(r["sport"], ()):
                    d = out["closing_comparison"]["sports"].setdefault(r["sport"], {})
                    d["pending_compare"] = d.get("pending_compare", 0) + 1
        out["coverage"] = coverage_summary(lcon)
        return out
    finally:
        lcon.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sports.line_vs_usual")
    ap.add_argument("cmd", choices=("fill", "stats"))
    ap.add_argument("leagues", nargs="*", default=["nba", "nfl"])
    ap.add_argument("--budget", type=float, default=PASS_BUDGET_S)
    ap.add_argument("--now")
    a = ap.parse_args(argv)
    if a.cmd == "stats":
        print(json.dumps(admin_summary(), indent=1, default=str))
        return 0
    if not enabled():
        print(json.dumps({"on": False}))
        return 0
    per = a.budget / max(1, len(a.leagues))
    for lg in a.leagues:
        print(json.dumps(fill(lg, now=a.now, budget_s=per)))
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
