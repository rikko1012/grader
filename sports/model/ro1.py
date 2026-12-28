"""ro-1 input recorder (SHADOW CAPTURE ONLY, plan cs2_scout_ops/logs/role_model_1204/PLAN.md sections 4-6, proposed A15).

What it does: inside the existing forward job, after sm-1 stored a market, it writes - for every PrizePicks / Underdog
NBA / NFL offer that got an sm-1 forecast - one append-only row linking THE EXACT LIVE sm-1 FORECAST REVISION (its
forecast id and made_at) to the pregame role inputs that were observable at a stated as-of time:
  pgn-1 archive (pregame_news.db, read-only)  injury report entry, depth chart rank (now and at the previous game),
                                              game injury list + lineup flags (starter / active / did not play),
                                              higher-ranked teammates at the same depth position and their status,
                                              rotation teammates listed Out (NBA)
  own box history (history.db, read-only)     previous game, team games missed since, team change, NBA starter /
                                              minutes of recent games; NFL snap share (TIMING-UNVERIFIED: never a test
                                              input)

Timestamps (owner correction 4, 2026-12-04). Every input carries TWO times:
  source_at    the source's own time when it publishes one (ESPN injury entry `date`, the box game's start), else null
               with the reason in source_at_why. Stored for research only: NEVER used for availability.
  observed_at  when OUR collector first had that content: the pgn-1 row's observed_at (pgn-1 is change-only and stamps a
               row with its write time AFTER the read, so it is never earlier than the fetch), or for box rows the ro-1
               box ledger's first_seen_at (below). Availability = observed_at <= as_of. Never the source date, never the
               game date, never backdated.
  Box ledger   history.db keeps no first-fetch time (INSERT OR REPLACE rewrites games.observed_at / raw.fetched_at on
               every re-read), so ro-1 stamps it itself: ro1_box_seen holds one append-only row per (game, box content
               sha) with first_seen_at = the wall clock AFTER the read that first saw that content. A box game counts for
               an as-of only when its CURRENT content was first seen at or before it (a re-parsed / corrected box gets a
               new row and a new first_seen_at; content changes are re-checked for games started within RESTAMP_DAYS -
               an older in-place correction is not detected, a stated limitation). Box rows with no stamp at or before
               the as-of are left out of every input and summarised under `unverified` (box_unstamped, timing-unverified);
               on the very first run every box game is stamped then, so box inputs become usable from the next run on.
Every input carries its source row (pgn-1 news id or box game id); age = as_of - observed_at (derived at read, so
unchanged inputs dedupe). An input with no row is listed in `missing` = UNKNOWN (never 0, never "healthy").
"not_listed" is written only on a FRESH read of that list (league injury list changed within LIST_MAX_AGE_H, this game's
injury list changed within EVENT_MAX_AGE_H); the read time sits in the row's `reads`. Write-time check: every observed_at
and read time <= as_of < event start, else the row is NOT written (counted).

Capture kinds (both point-in-time):
  revision   as_of = the live revision's own made_at (the forecast's forecast_at) - what that forecast could have known
  update     as_of = this run's forecast_at while the same live revision is still current, written ONLY when the inputs
             changed since the last row for that (revision, offer) - news that arrived after made_at (PLAN step 4)
"Live revision" = the sm-1 forecast the board serves for that offer (newest forecast_at per offer record). A stored
forecast that sm-1 re-made unchanged while a NEWER forecast of the same offer exists (inputs A -> B -> A) is not the
served one: skipped and counted `superseded_link`, never linked.

It changes NOTHING else: no forecast, grade, chance, stake, board, card or member page reads these tables (ro1 is never
imported outside this module and forward.py's shadow hook; test_ro1 pins the board bytes with the switch off and on).
ro1_chances / artifact_sha are NULL on every row and are never filled later (append-only): there is no frozen ro-1
artifact, so every row written now is DEVELOPMENT data (PLAN 6.6). A frozen artifact's chances will go to a separate
append-only table keyed by (ro1_inputs.id, artifact_sha), defined with the A15 freeze; the A15 test clock starts only at
the first row scored by that frozen, registered artifact.

Storage: <SPORTS_DATA_DIR>/model/shadow.db
  ro1_snapshots    one row per distinct player input content (sha), append-only
  ro1_inputs       one row per (live revision, offer, as_of) that changed, append-only (UPDATE / DELETE abort by trigger)
  ro1_box_seen     the box ledger (above), append-only
  ro1_cursor(_rows) per league: the pgn-1 news id high-water mark, its as-of, and the newest league-level injury / depth
                   row per (kind, scope, subject) as of it (derived state, rebuilt from pgn-1 whenever it fails its check)
  ro1_meta         counters (bytes written, every skip / reject counter), bumped in the same transaction as each batch
Incremental:
  revisions  a (revision, offer) is captured once, keyed UNIQUE (sm1_forecast_id, offer_key, as_of): first sight is one
             indexed probe; an update row only when the snapshot sha changed.
  pgn-1      the league injury list and depth charts are read as the cursor's saved state + only the news rows with
             id > the cursor (one rowid-range read), never a rescan of the archive, for every as-of at or after the
             cursor's as-of; an older as-of (catch-up of an old made_at) falls back to the full point-in-time read. The
             cursor advances at close (state + mark in one transaction); its mark row is checked against pgn-1 at load
             (a replaced archive resets it). SPORTS_RO1_CURSOR=0 forces the full read (the differential test pins equal
             rows either way).
  box        only final games within BOX_WINDOW_DAYS are read; the ledger hashes only unstamped games and games started
             within RESTAMP_DAYS (MAX_STAMP_GAMES per run).
Restart-safe: rows are committed in batches of BATCH_ROWS with their bytes_written and counter deltas in the same
transaction; a kill loses at most the open batch (rolled back by SQLite), the next run redoes it (INSERT OR IGNORE on the
UNIQUE keys, change-only updates), a replay of the same run writes nothing. In-memory totals are reloaded after a
rollback. The cursor moves only at close, in one transaction with its state rows.
Bounded:
  per run  SPORTS_RO1_MAX_S (default 30 s per league run, split across markets: each market gets the remaining budget
           / markets left; the ledger / cursor load at start is CHARGED to it afterwards - that load is bounded by
           MAX_STAMP_GAMES, not by time - and the cursor save at close is not charged), SPORTS_RO1_RUN_ROWS (default 20,000 rows) and SPORTS_RO1_RUN_MB (default 25 MB of file growth)
           per league run, MAX_STAMP_GAMES ledger reads; reached -> the rest is skipped and counted (time_skipped /
           run_capped).
  total    SPORTS_RO1_MAX_MB hard cap (default 1000 MB of FILE growth: counted payload bytes x FILE_OVERHEAD, the measured
           index + page overhead pinned by test_run_cost_is_bounded) over ro1_snapshots + ro1_inputs + ro1_box_seen;
           ~0.8 KB of file per offer row x ~11k NBA + ~0.5k NFL sm-1 revisions a day (median, Nov 5-28) plus
           change-only update rows is ~11-13 MB a day, so roughly 2.5 months; reached -> rows skipped and counted
           (budget_skipped), nothing deleted (no retention: append-only research data, the cap is the bound). The cursor
           state is one row per league-level (kind, scope, subject) ever listed (a few thousand), outside the cap.
  locks    ro-1's own shadow.db connection waits at most BUSY_MS for a lock (never shadow.db()'s 30 s); a locked / busy
           write ends the recorder for the run (lock_skipped), no further waits.
  memory   bounded LRU caches (snapshots 4096, box reads 4096, league list / depth chart per as-of 8 / 4, event rows 256);
           the cursor state and the ledger map are one entry per subject / game in the window.
Off switch SPORTS_SHADOW_RO1=0 (default on: capture only, no member or grading effect). Any error -> skipped and
counted; the sm-1 forecast is never affected.

    python -m sports.model.ro1 status        counts (admin, never member-facing)
    python -m sports.model.ro1 audit [--since ISO] [--league nba|nfl] [--max-props N] [--max-mb N] [--out file]
                                             PLAN step 0 coverage audit, read-only, counts only, memory-capped
"""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import sqlite3
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import config, research_recorders

VERSION = "ro-1"
INPUTS_VERSION = "ro1-inputs-2"   # -2: source_at on every input, box observed_at = ro-1 ledger first sight (not deployed: -1)
LEAGUES = ("nba", "nfl")
TARGETS = ("prizepicks", "underdog")
MAX_SNAPSHOT_BYTES = 16000   # worst case (12 higher-ranked + 12 out + 12 unknown teammates) ~10.5 KB: test pinned
MAX_TEAMMATES = 12
LIST_MAX_AGE_H = 24          # a league injury list unchanged for longer than this is not evidence of "not listed"
EVENT_MAX_AGE_H = 6          # a game injury list unchanged for longer than this is not evidence of "not listed"
                             # (pgn-1 reads a game only SPORTS_NEWS_GAME_H = 2 h before its start)
ROTATION_GAMES = 10          # NBA rotation = players in the team's last 10 final games
FILE_OVERHEAD = 1.4          # shadow.db file growth / counted payload bytes (indexes, pages): test_run_cost_is_bounded
BUSY_MS = 2000               # ro-1's own lock wait on shadow.db (the shared shadow.db() helper waits 30 s)
BATCH_ROWS = 250             # rows per committed transaction (a kill loses at most one open batch)
BOX_WINDOW_DAYS = 400        # box history read: final games started within this many days of the run's forecast_at
RESTAMP_DAYS = 3             # box games started this recently are re-hashed every run (late box / stat corrections)
MAX_STAMP_GAMES = 3000       # box games hashed per run at most (first run of a league: its whole window)
BOX_EXTRA = 20               # extra newest rows fetched so unstamped newest games can be dropped without a short read
_OFF = ("0", "false", "no", "off")
COUNTERS = ("unchanged_inputs", "leak_rejected", "budget_skipped", "time_skipped", "lock_skipped", "errors",
            "snapshot_too_big", "no_made_at", "superseded_link", "link_unverified", "team_key_unknown", "run_capped",
            "box_stamped", "box_stamp_capped", "cursor_reset", "cursor_stale")


_clock = time.monotonic       # one seam for the budget tests


def enabled():
    return os.environ.get("SPORTS_SHADOW_RO1", research_recorders.default()).strip().lower() not in _OFF


def max_bytes():
    try:
        return int(float(os.environ.get("SPORTS_RO1_MAX_MB", "1000")) * 1_000_000)
    except ValueError:
        return 1_000_000_000


def max_seconds():
    try:
        return float(os.environ.get("SPORTS_RO1_MAX_S", "30"))
    except ValueError:
        return 30.0


def run_rows():
    try:
        return int(os.environ.get("SPORTS_RO1_RUN_ROWS", "20000"))
    except ValueError:
        return 20000


def run_bytes():
    try:
        return int(float(os.environ.get("SPORTS_RO1_RUN_MB", "25")) * 1_000_000)
    except ValueError:
        return 25_000_000


def cursor_on():
    return os.environ.get("SPORTS_RO1_CURSOR", "1").strip().lower() not in _OFF


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def _dt(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _r(x):
    return round(float(x), 9) if isinstance(x, (int, float)) else x


def _raw_event(event_id):
    return str(event_id or "").rsplit(":", 1)[-1]


def _fresh(last, as_of, hours):
    return bool(last and _dt(last) is not None and _dt(last) >= _dt(as_of) - timedelta(hours=hours))


def ruled_out(payload, start_at=None, lineup=None):
    """The av-1 designation rule (sports/availability.py RULED, the same definite bar as the live hold), on one archived
    entry: True = ESPN ruled him out of this game (lineup inactive / did not play, or a RULED fantasyStatus with a return
    date after the game day); False = listed with a designation that is not a ruling (QUESTIONABLE, DOUBTFUL, GTD,
    IR-R ...) or ruled but expected back by this game; None = no designation (a bare "Out" is not a ruling) - unknown.
    A lineup row with active=True is NOT read as "playing" here (whether ESPN fills `active` pregame for the whole roster
    is unmeasured, step 0); the caller stores the raw flags."""
    from .. import availability as av
    if isinstance(lineup, dict) and (lineup.get("active") is False or lineup.get("did_not_play") is True):
        return True
    if not isinstance(payload, dict):
        return None
    fs = str(payload.get("fantasy_status") or "").strip().upper()
    if not fs:
        return None
    if not (fs in av.RULED or fs.startswith("RESERVE")):
        return False
    rd = str(payload.get("return_date") or "").strip()[:10]
    day = av._local_date(start_at) if start_at else None
    if not rd or day is None:
        return None
    return day < rd


def _desig(p):
    """The raw ESPN fields of one entry kept with every derived out/not-out call (so a wrong call is re-derivable)."""
    return {k: (p or {}).get(k) for k in ("status", "fantasy_status", "return_date", "espn_date")}


def _flags(p):
    return {k: (p or {}).get(k) for k in ("starter", "active", "did_not_play")}


# ----------------------------------------------------------------------------------------------------------- schema
SCHEMA = """
CREATE TABLE IF NOT EXISTS ro1_snapshots (inputs_sha TEXT PRIMARY KEY, schema TEXT NOT NULL, league TEXT NOT NULL,
  event_id TEXT NOT NULL, player_id TEXT NOT NULL, inputs TEXT NOT NULL, missing TEXT NOT NULL,
  unverified TEXT NOT NULL, role TEXT NOT NULL, first_as_of TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ro1_inputs (id INTEGER PRIMARY KEY AUTOINCREMENT, league TEXT NOT NULL,
  event_id TEXT NOT NULL, start_at TEXT NOT NULL, player_id TEXT NOT NULL, team TEXT, stat TEXT NOT NULL,
  offer_key TEXT NOT NULL, platform TEXT NOT NULL, line REAL NOT NULL, offer_revision TEXT,
  sm1_forecast_id TEXT NOT NULL, made_at TEXT NOT NULL, as_of TEXT NOT NULL, capture TEXT NOT NULL,
  recorded_at TEXT NOT NULL, inputs_sha TEXT NOT NULL, r_flags TEXT NOT NULL, guard_live TEXT,
  base_chances TEXT NOT NULL, ro1_chances TEXT, model_version TEXT NOT NULL, inputs_version TEXT NOT NULL,
  artifact_sha TEXT, sm1_sha TEXT NOT NULL, reads TEXT, UNIQUE (sm1_forecast_id, offer_key, as_of));
CREATE INDEX IF NOT EXISTS ro1_inputs_event ON ro1_inputs (league, event_id);
CREATE TRIGGER IF NOT EXISTS ro1_inputs_no_update BEFORE UPDATE ON ro1_inputs
  BEGIN SELECT RAISE(ABORT, 'ro1_inputs is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ro1_inputs_no_delete BEFORE DELETE ON ro1_inputs
  BEGIN SELECT RAISE(ABORT, 'ro1_inputs is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ro1_snapshots_no_update BEFORE UPDATE ON ro1_snapshots
  BEGIN SELECT RAISE(ABORT, 'ro1_snapshots is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ro1_snapshots_no_delete BEFORE DELETE ON ro1_snapshots
  BEGIN SELECT RAISE(ABORT, 'ro1_snapshots is append-only'); END;
CREATE TABLE IF NOT EXISTS ro1_meta (k TEXT PRIMARY KEY, v TEXT);
CREATE VIEW IF NOT EXISTS ro1_inputs_full AS SELECT i.*, s.inputs, s.missing, s.unverified, s.role
  FROM ro1_inputs i JOIN ro1_snapshots s ON s.inputs_sha = i.inputs_sha;
CREATE TABLE IF NOT EXISTS ro1_box_seen (id INTEGER PRIMARY KEY AUTOINCREMENT, league TEXT NOT NULL,
  game_id TEXT NOT NULL, start_utc TEXT, box_sha TEXT NOT NULL, n_rows INTEGER NOT NULL, first_seen_at TEXT NOT NULL,
  seed INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ro1_box_seen_game ON ro1_box_seen (league, game_id, id);
CREATE TRIGGER IF NOT EXISTS ro1_box_seen_no_update BEFORE UPDATE ON ro1_box_seen
  BEGIN SELECT RAISE(ABORT, 'ro1_box_seen is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ro1_box_seen_no_delete BEFORE DELETE ON ro1_box_seen
  BEGIN SELECT RAISE(ABORT, 'ro1_box_seen is append-only'); END;
CREATE TABLE IF NOT EXISTS ro1_cursor (league TEXT PRIMARY KEY, as_of TEXT NOT NULL, news_hw INTEGER NOT NULL,
  hw_observed_at TEXT, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ro1_cursor_rows (league TEXT NOT NULL, kind TEXT NOT NULL, scope TEXT NOT NULL,
  subject TEXT NOT NULL, news_id INTEGER NOT NULL, event TEXT NOT NULL, observed_at TEXT NOT NULL, payload TEXT NOT NULL,
  PRIMARY KEY (league, kind, scope, subject));
"""
_OBJECTS = ("ro1_inputs", "ro1_snapshots", "ro1_meta", "ro1_inputs_full", "ro1_box_seen", "ro1_cursor",
            "ro1_cursor_rows")


def db(path=None):
    """ro-1's OWN shadow.db connection: short lock wait (BUSY_MS), never the shared helper's 30 s. Only ro1_* objects
    are created; the file is shared with the other shadow recorders (WAL)."""
    p = Path(path) if path else config.DATA_DIR / "model" / "shadow.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=BUSY_MS / 1000, check_same_thread=False)
    try:
        con.execute(f"PRAGMA busy_timeout = {int(BUSY_MS)}")
        con.execute("PRAGMA journal_mode=WAL")
        if con.execute(f"SELECT COUNT(*) FROM sqlite_master WHERE name IN ({','.join('?' * len(_OBJECTS))})",
                       _OBJECTS).fetchone()[0] < len(_OBJECTS):
            con.executescript(SCHEMA)                    # first run only: no DDL (no write lock) once the tables exist
            con.commit()
    except Exception:
        con.close()
        raise
    return con


def _is_lock(e):
    return isinstance(e, sqlite3.OperationalError) and any(w in str(e).lower() for w in ("locked", "busy"))


def _bump(con, k, n):
    if n:
        con.execute("INSERT INTO ro1_meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = CAST(v AS INTEGER) + ?",
                    (k, str(n), n))


def _meta(con, k):
    r = con.execute("SELECT v FROM ro1_meta WHERE k = ?", (k,)).fetchone()
    return int(r[0]) if r and str(r[0]).lstrip("-").isdigit() else 0


def news_con(path=None):
    """The pgn-1 archive READ-ONLY (mode=ro: no schema script, no WAL switch), or None when it does not exist."""
    from ..pregame_news import db_path
    p = Path(path) if path else db_path()
    if not p.exists():
        return None
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    con.execute("PRAGMA busy_timeout = 5000")
    con.execute("PRAGMA query_only = ON")
    return con


# ------------------------------------------------------------------------------------------------ box ledger
def _box_cols(league):
    return ("nba_pg", "player_id, team, starter, played, min") if league == "nba" else \
        ("nfl_pg", "player_id, team, offense_pct, offense_snaps")


def stamp_box(con, hcon, league, since, max_games=None):
    """The ro-1 box ledger for one league: hash the box rows of every final game started at or after `since` that has no
    stamp yet, plus those started within RESTAMP_DAYS (late box, stat corrections), and append a stamp for each game
    whose content sha differs from its newest stamp, first_seen_at = the wall clock AFTER those reads (the rows were in
    our store by then - never the game date, never the forecast time). One transaction; the caller handles errors.
    -> ({game_id: first_seen_at of its newest stamp}, {"stamped", "capped", "bytes"})."""
    max_games = MAX_STAMP_GAMES if max_games is None else max_games
    newest = {}
    for gid, sha, fs in con.execute(
            "SELECT game_id, box_sha, first_seen_at FROM ro1_box_seen WHERE id IN (SELECT MAX(id) FROM ro1_box_seen "
            "WHERE league = ? AND (start_utc IS NULL OR start_utc >= ?) GROUP BY game_id)", (league, since)):
        newest[gid] = (sha, fs)
    seed = con.execute("SELECT 1 FROM ro1_box_seen WHERE league = ? LIMIT 1", (league,)).fetchone() is None
    recent = _iso(datetime.now(timezone.utc) - timedelta(days=RESTAMP_DAYS))
    cands = [(gid, st) for gid, st in hcon.execute(
        "SELECT game_id, start_utc FROM games WHERE league = ? AND status = 'final' AND start_utc >= ? "
        "ORDER BY start_utc", (league, since)) if gid not in newest or (st or "") >= recent]
    capped = max(0, len(cands) - max_games)
    tbl, cols = _box_cols(league)
    new = []
    for gid, st in cands[:max_games]:
        rows = [tuple(r) for r in hcon.execute(f"SELECT {cols} FROM {tbl} WHERE game_id = ? ORDER BY player_id",
                                                (gid,))]
        if not rows:
            continue                                     # final but no box rows yet: nothing to stamp
        sha = _sha(rows)[:32]
        if gid in newest and newest[gid][0] == sha:
            continue
        new.append((league, gid, st, sha, len(rows)))
    at = _now()                                          # AFTER the reads
    nbytes = 0
    if new:
        con.executemany("INSERT INTO ro1_box_seen (league, game_id, start_utc, box_sha, n_rows, first_seen_at, seed) "
                        "VALUES (?,?,?,?,?,?,?)", [r + (at, int(seed)) for r in new])
        nbytes = int(sum(len(str(x)) for r in new for x in r) + len(new) * (len(at) + 12)) * FILE_OVERHEAD
        _bump(con, "bytes_written", int(nbytes))
        _bump(con, "box_stamped", len(new))
    if capped:
        _bump(con, "box_stamp_capped", capped)
    con.commit()
    seen = {gid: fs for gid, (_, fs) in newest.items()}
    seen.update({r[1]: at for r in new})
    return seen, {"stamped": len(new), "capped": capped, "bytes": int(nbytes)}


def load_seen(con, league, since):
    """{game_id: first_seen_at of its newest stamp} without stamping (read only)."""
    return {gid: fs for gid, fs in con.execute(
        "SELECT game_id, first_seen_at FROM ro1_box_seen WHERE id IN (SELECT MAX(id) FROM ro1_box_seen WHERE "
        "league = ? AND (start_utc IS NULL OR start_utc >= ?) GROUP BY game_id)", (league, since))}


# ------------------------------------------------------------------------------------------ pgn-1 archive cursor
LEAGUE_KINDS = ("injury", "depth")


def _league_filter(kind, league):
    """The exact league-level row filter of each kind (the full point-in-time read uses the same one)."""
    if kind == "injury":
        return "event = '' AND kind = 'injury' AND scope = ?", [f"league:{league}"]
    return "event = '' AND kind = 'depth' AND league = ?", [league]


class Cursor:
    """A league's pgn-1 read state as of `as_of`: every news row with id <= hw was observed at or before as_of, and
    rows[kind][(scope, subject)] is the newest of them per (scope, subject) (tombstones kept). For any as-of >= as_of,
    state + the rows with id > hw observed at or before that as-of = the full point-in-time read, exactly."""

    def __init__(self, league, as_of, hw, hw_observed_at, rows):
        self.league, self.as_of, self.hw, self.hw_observed_at, self.rows = league, as_of, hw, hw_observed_at, rows


def load_cursor(con, ncon, league):
    """The saved cursor, or None (none yet / SPORTS_RO1_CURSOR=0 / it fails its check against the archive: the mark row
    must still exist with the same observed_at - a replaced or rebuilt pgn-1 archive resets it). -> (cursor, reset)."""
    if ncon is None or not cursor_on():
        return None, False
    r = con.execute("SELECT as_of, news_hw, hw_observed_at FROM ro1_cursor WHERE league = ?", (league,)).fetchone()
    if r is None:
        return None, False
    as_of, hw, hwo = r
    if hw:
        m = ncon.execute("SELECT observed_at FROM news WHERE id = ?", (hw,)).fetchone()
        if m is None or m[0] != hwo:
            return None, True
    rows = {k: {} for k in LEAGUE_KINDS}
    for kind, scope, subject, nid, event, obs, payload in con.execute(
            "SELECT kind, scope, subject, news_id, event, observed_at, payload FROM ro1_cursor_rows WHERE league = ?",
            (league,)):
        if kind in rows:
            rows[kind][(scope, subject)] = (nid, subject, event, kind, scope, obs, payload)
    return Cursor(league, as_of, hw, hwo, rows), False


def _mark(ncon, hw_from, as_of):
    """The new high-water mark for `as_of`: the largest id such that every row up to it was observed at or before as_of
    (rows written later with an earlier observed_at land above it and are read as delta next time)."""
    # combined-1204 review: MAX(id) FIRST, then the first late row at or below it. Each autocommit SELECT has its own WAL
    # snapshot, so a pgn-1 row committed between the two reads (observed after as_of) would otherwise become the mark.
    mx = ncon.execute("SELECT MAX(id) FROM news").fetchone()[0] or 0
    first_late = ncon.execute("SELECT MIN(id) FROM news WHERE id > ? AND id <= ? AND observed_at > ?",
                              (hw_from, mx, as_of)).fetchone()[0]
    hw = (first_late - 1) if first_late is not None else mx
    hw = max(hw, hw_from)
    obs = ncon.execute("SELECT observed_at FROM news WHERE id = ?", (hw,)).fetchone() if hw else None
    return hw, (obs[0] if obs else None)


def save_cursor(con, ncon, league, as_of, base):
    """Advance the league's cursor to `as_of` (state rows + mark in the caller's transaction; never moves backwards).
    The caller holds shadow.db's write lock (Recorder._flush opens BEGIN IMMEDIATE), so the stored cursor re-read here is
    the current one: when another run (e.g. a manual `fwd run` beside the scheduled one) saved a newer cursor after this
    one loaded its base, nothing is written and "stale" is returned (counted cursor_stale) - an older run never moves the
    cursor back under the newer run's state rows. -> True (saved) / False (off / older than its own base) / "stale"."""
    if ncon is None or not cursor_on() or _dt(as_of) is None:
        return False
    if base is not None and _dt(as_of) < _dt(base.as_of):
        return False
    cur = con.execute("SELECT as_of, news_hw, hw_observed_at FROM ro1_cursor WHERE league = ?", (league,)).fetchone()
    if cur is not None and cur[1]:
        # a stored mark that fails load_cursor's own check (a replaced / rebuilt pgn-1 archive: ids restart) is no cursor
        # at all - rebuilt below from this archive from id 0, never compared with it
        m = ncon.execute("SELECT observed_at FROM news WHERE id = ?", (cur[1],)).fetchone()
        if m is None or m[0] != cur[2]:
            cur = base = None
    hw_from = base.hw if base is not None else 0
    hw, hwo = _mark(ncon, hw_from, as_of)
    if cur is not None and (base is None or (cur[0], cur[1]) != (base.as_of, base.hw)):
        stored_at = _dt(cur[0])
        if stored_at is None or stored_at > _dt(as_of) or (cur[1] or 0) > hw:
            return "stale"
    if base is None:
        con.execute("DELETE FROM ro1_cursor_rows WHERE league = ?", (league,))
    up = []
    for kind in LEAGUE_KINDS:
        where, args = _league_filter(kind, league)
        # observed_at <= as_of: a second guard (every row up to hw is observed by as_of by construction of the mark)
        q = (f"SELECT MAX(id) FROM news WHERE sport = 'sports' AND {where} AND id > ? AND id <= ? AND observed_at <= ? "
             f"GROUP BY scope, subject")
        ids = [r[0] for r in ncon.execute(q, args + [hw_from, hw, as_of])]
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            up += [(league, k, sc, su, nid, ev, obs, pay) for nid, su, ev, k, sc, obs, pay in ncon.execute(
                f"SELECT id, subject, event, kind, scope, observed_at, payload FROM news WHERE id IN "
                f"({','.join('?' * len(part))})", part)]
    con.executemany("INSERT INTO ro1_cursor_rows (league, kind, scope, subject, news_id, event, observed_at, payload) "
                    "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(league, kind, scope, subject) DO UPDATE SET "
                    "news_id = excluded.news_id, event = excluded.event, observed_at = excluded.observed_at, "
                    "payload = excluded.payload WHERE excluded.news_id > ro1_cursor_rows.news_id", up)
    con.execute("INSERT INTO ro1_cursor (league, as_of, news_hw, hw_observed_at, updated_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(league) DO UPDATE SET as_of = excluded.as_of, news_hw = excluded.news_hw, "
                "hw_observed_at = excluded.hw_observed_at, updated_at = excluded.updated_at",
                (league, as_of, hw, hwo, _now()))
    return True


# ------------------------------------------------------------------------------------------------------ pgn-1 reads
class _Lru(OrderedDict):
    """A true LRU (a hit moves the key to the end)."""

    def __init__(self, cap):
        super().__init__()
        self.cap = cap

    def get_or(self, key, fn):
        if key in self:
            self.move_to_end(key)
            return self[key]
        if len(self) >= self.cap:
            self.popitem(last=False)
        v = self[key] = fn()
        return v


class News:
    """Point-in-time reads of the pgn-1 archive. Separate bounded caches per read kind: the league injury list and the
    whole league depth chart ONE scan per as-of time each (bucketed by team chart in Python), event rows per (event,
    as-of); per-player depth reads are indexed and not cached (the recorder caches the whole player snapshot)."""

    def __init__(self, con, league, base=None):
        self.con, self.league, self.base = con, league, base
        self._inj, self._ev, self._dep = _Lru(8), _Lru(256), _Lru(4)
        self.full_reads = self.delta_reads = 0

    @staticmethod
    def _rows(raw):
        """([row], last) from raw newest-per-group tuples (id, subject, event, kind, scope, observed_at, payload):
        tombstones dropped from the rows, `last` = the newest observed_at INCLUDING tombstones (the archive is
        change-only and append-ordered, so that is the list's last change)."""
        out, last = [], None
        for r in raw:
            last = r[5] if last is None or r[5] > last else last
            try:
                p = json.loads(r[6])
            except ValueError:
                continue
            if isinstance(p, dict) and not p.get("absent"):
                out.append({"news_id": r[0], "subject": r[1], "event": r[2], "kind": r[3], "scope": r[4],
                            "observed_at": r[5], "p": p})
        return out, last

    def _latest(self, where, args, at, group="subject, event"):
        """([row], last) - the newest row per `group` observed at or before `at` - the FULL point-in-time read."""
        if self.con is None:
            return [], None
        q = (f"SELECT id, subject, event, kind, scope, observed_at, payload FROM news WHERE id IN (SELECT MAX(id) FROM "
             f"news WHERE sport = 'sports' AND {where} AND observed_at <= ? GROUP BY {group})")
        return self._rows(self.con.execute(q, list(args) + [at]))

    def _league_latest(self, kind, at):
        """The league injury list / depth charts as of `at`: the cursor's saved state + only the rows above its mark
        observed at or before `at` (one rowid-range read) when `at` is at or after the cursor's as-of; otherwise the full
        point-in-time read. Both give the same rows (test_cursor_and_full_read_write_identical_rows)."""
        where, args = _league_filter(kind, self.league)
        b = self.base
        if self.con is None or b is None or _dt(at) is None or _dt(at) < _dt(b.as_of):
            self.full_reads += 1
            return self._latest(where, args, at, group="scope, subject")
        self.delta_reads += 1
        cur = dict(b.rows.get(kind, {}))
        for r in self.con.execute(f"SELECT id, subject, event, kind, scope, observed_at, payload FROM news WHERE id > ? "
                                  f"AND sport = 'sports' AND {where} AND observed_at <= ? ORDER BY id",
                                  [b.hw] + args + [at]):
            cur[(r[4], r[1])] = tuple(r)
        return self._rows(cur.values())

    def injuries(self, at):
        """(league injury list as of `at` {player: row}, newest change of that list <= at) - one read."""
        def f():
            rows, last = self._league_latest("injury", at)
            return {r["subject"]: r for r in rows}, last
        return self._inj.get_or(at, f)

    def event_rows(self, event_id, at):
        """({(kind, player): row} game_injury + lineup rows of one event as of `at`, {kind: newest change <= at})."""
        raw = _raw_event(event_id)

        def f():
            rows, last = {}, {}
            for kind in ("game_injury", "lineup"):
                rs, last[kind] = self._latest("event = ? AND kind = ?", [raw, kind], at)
                for v in rs:
                    rows[(kind, v["subject"])] = v
            return rows, last
        return self._ev.get_or((raw, at), f)

    def depth_of(self, player_id, at):
        """The player's current depth row as of `at`: the newest row per team chart (scope), tombstones dropped, then
        the most recently observed of those (a traded player's old-team tombstone never hides his new-team row)."""
        if self.con is None:
            return None
        best = None
        for r in self.con.execute("SELECT id, scope, observed_at, payload FROM news WHERE id IN (SELECT MAX(id) FROM news "
                                  "WHERE sport = 'sports' AND subject = ? AND kind = 'depth' AND observed_at <= ? "
                                  "GROUP BY scope)", (str(player_id), at)):
            try:
                p = json.loads(r[3])
            except ValueError:
                continue
            if isinstance(p, dict) and not p.get("absent") and (best is None or (r[2], r[0]) > (best["observed_at"],
                                                                                              best["news_id"])):
                best = {"news_id": r[0], "scope": r[1], "observed_at": r[2], "p": p}
        return best

    def league_depth(self, at):
        """{scope: {player: row}} - the league's every team depth chart as of `at` in ONE scan, newest row per
        (team chart, player): grouped by scope too, so a traded player's old-team tombstone never removes his row from
        his new team's chart."""
        def f():
            rows, _ = self._league_latest("depth", at)
            out = {}
            for r in rows:
                out.setdefault(r["scope"], {})[r["subject"]] = r
            return out
        return self._dep.get_or(at, f)

    def team_depth(self, scope, at):
        return self.league_depth(at).get(scope, {})


# --------------------------------------------------------------------------------------------------- box history
class Box:
    """Point-in-time own box history (history.db, read-only queries). A box game counts for an as-of only when (a) it is
    final and started at least datasets.KNOWN_AFTER_H hours before (sm-1's own rule for a known box row) and (b) the ro-1
    ledger first saw its CURRENT box content at or before the as-of (`seen`: {game_id: first_seen_at}). No stamp -> the
    game is left out and counted as unstamped (timing-unverified), never dated by its start. Only games started at or
    after `since` (BOX_WINDOW_DAYS before the run) are read."""

    def __init__(self, hcon, league, cache_max=4096, seen=None, since=None):
        from . import datasets
        self.hcon, self.league = hcon, league
        self.lag = timedelta(hours=datasets.KNOWN_AFTER_H[league])
        self.seen = dict(seen or {})
        self.since = since or "0000"
        self._c = _Lru(cache_max)
        self._team_games = None
        self.unknown_teams = set()

    def cut(self, at):
        return _iso(_dt(at) - self.lag)

    def stamp(self, gid, at):
        """The ledger's first_seen_at of the game's current content when it is at or before `at`, else None."""
        fs = self.seen.get(gid)
        return fs if fs is not None and _dt(fs) is not None and _dt(fs) <= _dt(at) else None

    def player_games(self, box_pid, at, n=10):
        """(newest n known AND stamped rows of the player [(game_id, start_utc, team, starter, played, min | offense_pct,
        snaps, first_seen_at)], [start_utc of known rows left out because unstamped at `at`])."""
        cut = self.cut(at)

        def f():
            if self.league == "nba":
                q = ("SELECT p.game_id, g.start_utc, p.team, p.starter, p.played, p.min, NULL FROM nba_pg p JOIN games g "
                     "ON g.league = 'nba' AND g.game_id = p.game_id WHERE p.player_id = ? AND g.status = 'final' AND "
                     "g.start_utc <= ? AND g.start_utc >= ? ORDER BY g.start_utc DESC LIMIT ?")
            else:
                q = ("SELECT p.game_id, g.start_utc, p.team, NULL, NULL, p.offense_pct, p.offense_snaps FROM nfl_pg p "
                     "JOIN games g ON g.league = 'nfl' AND g.game_id = p.game_id WHERE p.player_id = ? AND "
                     "g.status = 'final' AND g.start_utc <= ? AND g.start_utc >= ? ORDER BY g.start_utc DESC LIMIT ?")
            ok, left = [], []
            for r in self.hcon.execute(q, (str(box_pid), cut, self.since, n + BOX_EXTRA)):
                fs = self.stamp(r[0], at)
                if fs is None:
                    left.append(r[1])
                elif len(ok) < n:
                    ok.append(tuple(r) + (fs,))
            return ok, left
        return self._c.get_or(("pg", str(box_pid), at, n), f)

    def team_games(self, team, after, at):
        """([(start_utc, game_id, first_seen_at)] of the team's known and stamped final games with after < start <=
        cut(at), [start_utc of such final games with NO stamp at or before `at`]); None when the team key is not in the
        window's history games at all (a key mismatch is UNKNOWN, never "0 games missed") or `after` is older than the
        window (cannot be counted). Any unstamped game in range makes a count unknown (the caller's job): dropping it
        would undercount games missed with a valid-looking observed_at."""
        if self._team_games is None:
            self._team_games = {}
            for gid, st, h, a in self.hcon.execute("SELECT game_id, start_utc, home, away FROM games WHERE league = ? "
                                                   "AND status = 'final' AND start_utc >= ?", (self.league, self.since)):
                self._team_games.setdefault(h, []).append((st, gid))
                self._team_games.setdefault(a, []).append((st, gid))
        if team not in self._team_games:
            self.unknown_teams.add(team)
            return None
        if after is not None and after < self.since:
            return None
        cut = self.cut(at)
        out, unstamped = [], []
        for st, gid in self._team_games[team]:
            if (after is None or st > after) and st <= cut:
                fs = self.stamp(gid, at)
                if fs is not None:
                    out.append((st, gid, fs))
                else:
                    unstamped.append(st)          # final, but its box not seen by ro-1 by `at` (or not crawled yet)
        return out, unstamped

    def rotation(self, team, at):
        """NBA: ({player_id: mean minutes} over the team's last ROTATION_GAMES known and stamped games (played rows
        only), [game ids], newest first_seen_at among them)."""
        cut = self.cut(at)

        def f():
            gids, stamps = [], []
            for gid, in self.hcon.execute(
                    "SELECT game_id FROM games WHERE league = 'nba' AND status = 'final' AND start_utc <= ? AND "
                    "start_utc >= ? AND (home = ? OR away = ?) ORDER BY start_utc DESC LIMIT ?",
                    (cut, self.since, team, team, ROTATION_GAMES + BOX_EXTRA)):
                fs = self.stamp(gid, at)
                if fs is not None and len(gids) < ROTATION_GAMES:
                    gids.append(gid)
                    stamps.append(fs)
            if not gids:
                return {}, [], None
            tot, cnt = {}, {}
            for pid, mins, played in self.hcon.execute(
                    f"SELECT player_id, min, played FROM nba_pg WHERE team = ? AND game_id IN "
                    f"({','.join('?' * len(gids))})", [team] + gids):
                tot[pid] = tot.get(pid, 0.0) + (float(mins) if played and mins is not None else 0.0)
                cnt[pid] = cnt.get(pid, 0) + 1
            return {p: tot[p] / len(gids) for p in tot}, gids, max(stamps)
        return self._c.get_or(("rot", team, at), f)


# ------------------------------------------------------------------------------------------------------- snapshot
def _src(kind, row, source_at=None, why=None):
    """Source row + both times: source_at = the source's own time (research only, NEVER availability; null with the
    reason when the source publishes none), observed_at = when our collector first had that content."""
    out = {"src_kind": kind, "news_id": row["news_id"], "observed_at": row["observed_at"], "source_at": source_at}
    if source_at is None:
        out["source_at_why"] = why or "no source time"
    return out


NO_TIME_DEPTH = "not captured: pgn-1 keeps no source time for depth rows"
NO_TIME_LINEUP = "not captured: pgn-1 keeps no source time for lineup flags"
NO_TIME_ABSENT = "absence from a list has no source time (evidence = reads)"
NO_TIME_DERIVED = "derived from several rows (each keeps its own)"


def _box_in(value, games, *, game_id=None, kind="box", source_at=None):
    """A box-derived input: source_at = the game start (the source's own date), observed_at = the newest ledger
    first_seen_at of the games it reads (never a game date)."""
    return {"value": value, "src_kind": kind, "game_id": game_id, "source_at": source_at,
            "observed_at": max(g[-1] for g in games)}


def snapshot(league, news, box, player_id, box_pid, event_id, start_at, as_of, box_team=None):
    """The point-in-time role inputs of one (player, event) as of `as_of`.
    -> (inputs, missing, unverified, role, reads). inputs = {name: {value, src_kind, news_id | game_id, source_at,
    observed_at}}; no age (derived at read: as_of - observed_at). `reads` = the newest change of the league injury list
    / of this event's game injury list / of its lineup rows as of as_of: the evidence behind every "not_listed" value. It
    is kept OUT of the hashed snapshot (stored per row), so a change to an unrelated player's entry never rewrites every
    player's inputs."""
    inputs, missing, unverified, role = {}, [], [], {}
    # --- league injury report entry
    inj, list_last = news.injuries(as_of)
    fresh = _fresh(list_last, as_of, LIST_MAX_AGE_H)
    row = inj.get(str(player_id))
    if row:
        p = row["p"]
        inputs["injury"] = {"value": {k: p.get(k) for k in ("status", "fantasy_status", "type", "detail", "return_date",
                                                              "espn_date")},
                            **_src("pgn1:injury", row, p.get("espn_date"), "no espn date on this entry")}
        role["injury_out"] = ruled_out(p, start_at)
    elif fresh:
        inputs["injury"] = {"value": "not_listed", "src_kind": "pgn1:injury_list", "news_id": None,
                            "observed_at": None, "source_at": None, "source_at_why": NO_TIME_ABSENT,
                            "evidence": "reads.injury_list_last_change_at"}
        role["injury_out"] = False
    else:
        missing.append("injury")
        role["injury_out"] = None
    # --- game injury list + lineup flags of this event
    ev_rows, ev_last = news.event_rows(event_id, as_of)
    gi = ev_rows.get(("game_injury", str(player_id)))
    lu = ev_rows.get(("lineup", str(player_id)))
    if gi:
        inputs["game_injury"] = {"value": {k: gi["p"].get(k) for k in ("status", "type", "detail", "espn_date")},
                                 **_src("pgn1:game_injury", gi, gi["p"].get("espn_date"), "no espn date on this entry")}
    elif _fresh(ev_last.get("game_injury"), as_of, EVENT_MAX_AGE_H):
        # a game injury list of THIS event was read (a row or a tombstone) and changed recently, without him. An empty
        # list leaves no archive row at all, so it stays unknown until the pgn-1 read heartbeat (PLAN step 1) exists.
        inputs["game_injury"] = {"value": "not_listed", "src_kind": "pgn1:game_injury_list", "news_id": None,
                                 "observed_at": None, "source_at": None, "source_at_why": NO_TIME_ABSENT,
                                 "evidence": "reads.game_injury_last_change_at"}
    else:
        missing.append("game_injury")
    if lu:
        lp = lu["p"]
        inputs["lineup"] = {"value": _flags(lp), **_src("pgn1:lineup", lu, None, NO_TIME_LINEUP)}
        role["starter_now"] = lp.get("starter")
        role["inactive"] = (True if lp.get("active") is False or lp.get("did_not_play") is True
                            else (False if lp.get("active") is True else None))   # starter-only row: unknown
    else:
        missing.append("lineup")
        role["starter_now"], role["inactive"] = None, None
    # --- own box games (ledger-stamped only) and the depth chart: now, and at his previous game
    games, unstamped = box.player_games(box_pid, as_of)
    if unstamped:                                     # known by the game-time rule, but no fetch stamp <= as_of
        unverified.append({"name": "box_unstamped", "value": {"games": len(unstamped), "newest_start": max(unstamped)},
                           "src_kind": "box", "timing": "timing-unverified: box rows with no ro-1 first-seen stamp at "
                                                        "or before as_of (no fetch time); left out of every input"})
    prev = games[0] if games else None
    d = news.depth_of(player_id, as_of)
    if d and d["p"]:
        inputs["depth"] = {"value": {k: d["p"].get(k) for k in ("team", "pos", "depth", "role")},
                           **_src("pgn1:depth", d, None, NO_TIME_DEPTH), "scope": d["scope"]}
        role["depth_rank"], role["depth_pos"] = d["p"].get("depth"), d["p"].get("pos")
    else:
        missing.append("depth")
        role["depth_rank"] = role["depth_pos"] = None
    if prev:
        dp = news.depth_of(player_id, prev[1])
        if dp and dp["p"]:
            inputs["depth_prev_game"] = {"value": {k: dp["p"].get(k) for k in ("team", "pos", "depth")},
                                         **_src("pgn1:depth", dp, None, NO_TIME_DEPTH), "at": prev[1]}
            role["depth_rank_prev"] = dp["p"].get("depth")
        else:
            missing.append("depth_prev_game")
            role["depth_rank_prev"] = None
    else:
        missing.append("depth_prev_game")
        role["depth_rank_prev"] = None
    # --- higher-ranked teammates at the same depth position (their own status as of as_of)
    if d and d["p"] and d["p"].get("depth") is not None:
        mates = []
        for subj, tr in news.team_depth(d["scope"], as_of).items():
            tp = tr["p"]
            if subj == str(player_id) or tp.get("pos") != d["p"].get("pos"):
                continue
            try:
                higher = float(tp.get("depth")) < float(d["p"].get("depth"))
            except (TypeError, ValueError):
                continue
            if not higher:
                continue
            ti = inj.get(subj)
            tl = ev_rows.get(("lineup", subj))
            out = ruled_out(ti["p"] if ti else None, start_at, tl["p"] if tl else None)
            if out is None and ti is None and fresh:
                out = False          # not on a fresh league list (an inactive lineup row already returned True)
            mates.append({"player_id": subj, "depth": tp.get("depth"), "depth_news_id": tr["news_id"],
                          "desig": _desig(ti["p"]) if ti else None,
                          "status_news_id": ti["news_id"] if ti else None,
                          "lineup": _flags(tl["p"]) if tl else None,
                          "lineup_news_id": tl["news_id"] if tl else None, "out": out,
                          "observed_at": max(x for x in (tr["observed_at"], (ti or {}).get("observed_at"),
                                                         (tl or {}).get("observed_at")) if x)})
        mates = sorted(mates, key=lambda m: (m["depth"] if isinstance(m["depth"], (int, float)) else 99,
                                             m["player_id"]))[:MAX_TEAMMATES]
        inputs["higher_rank_teammates"] = {"value": mates, "src_kind": "pgn1:depth+injury+lineup", "news_id": None,
                                           "source_at": None, "source_at_why": NO_TIME_DERIVED,
                                           "observed_at": max([m["observed_at"] for m in mates] + [d["observed_at"]])}
        outs = [m["out"] for m in mates]
        role["higher_rank_out"] = True if any(o is True for o in outs) else (None if any(o is None for o in outs)
                                                                            else False)
    else:
        role["higher_rank_out"] = None
    # --- own box history (PIT_OWN, ledger-stamped games only)
    if prev:
        team = box_team or prev[2]
        inputs["prev_game"] = _box_in({"game_id": prev[0], "team": prev[2]}, [prev], game_id=prev[0],
                                      source_at=prev[1])
        tg = box.team_games(team, prev[1], as_of) if team else None
        if tg is not None:
            missed, tg_unstamped = tg
            if tg_unstamped:                             # a count without them would be low: unknown, never a number
                missing.append("team_games_missed")
                role["team_games_missed"] = None
                unverified.append({"name": "team_games_unstamped", "value": {"games": len(tg_unstamped),
                                                                             "newest_start": max(tg_unstamped)},
                                   "src_kind": "box:games", "timing": "timing-unverified: final team games with no "
                                                                      "ro-1 first-seen box stamp at or before as_of"})
            else:
                inputs["team_games_missed"] = {"value": len(missed), "src_kind": "box:games", "game_id": None,
                                               "source_at": max(m[0] for m in missed) if missed else prev[1],
                                               "observed_at": max([m[2] for m in missed] + [prev[-1]])}
                role["team_games_missed"] = len(missed)
            changed = [g for g in games if g[2] != team]
            role["team_change"] = bool(changed)
            if changed:
                first_new = [g for g in games if g[2] == team]
                inputs["team_change"] = _box_in({"from": changed[0][2], "to": team,
                                                 "first_game_with_team": first_new[-1][1] if first_new else None},
                                                games, game_id=changed[0][0], source_at=changed[0][1])
        else:                                            # team key unknown to the history games: unknown, never 0
            missing.append("team_games_missed")
            role["team_games_missed"] = role["team_change"] = None
        if league == "nba":
            played = [g for g in games if g[4]]
            if played:
                inputs["starter_prev"] = _box_in(played[0][3], played[:1], game_id=played[0][0],
                                                 source_at=played[0][1])
                role["starter_prev"] = played[0][3]
                l3 = [g[5] for g in played[:3] if g[5] is not None]
                l10 = [g[5] for g in played[:10] if g[5] is not None]
                inputs["min_recent"] = _box_in({"l3": round(sum(l3) / len(l3), 3) if l3 else None,
                                                "l10": round(sum(l10) / len(l10), 3) if l10 else None,
                                                "n": len(l10)}, played[:10], game_id=played[0][0],
                                               source_at=played[0][1])
            else:
                missing += ["starter_prev", "min_recent"]
                role["starter_prev"] = None
        else:
            snaps = [g[5] for g in games if g[5] is not None]
            if snaps:
                l3, ew = snaps[:3], snaps[:8]
                unverified.append({"name": "snap_share", "value": {"l3": round(sum(l3) / len(l3), 4),
                                                                   "l8": round(sum(ew) / len(ew), 4), "n": len(ew)},
                                   "src_kind": "nflverse snap_counts", "game_id": games[0][0],
                                   "timing": "retrospective, timing-unverified (no first-fetch stamp; plan step 2)"})
                role["snap_shift_unverified"] = round(sum(l3) / len(l3) - sum(ew) / len(ew), 4)
            else:
                missing.append("snap_share")
                role["snap_shift_unverified"] = None
    else:                                                # every box-derived input unknown (listed, never omitted)
        missing += ["prev_game", "team_games_missed"] + (["starter_prev", "min_recent"] if league == "nba"
                                                         else ["snap_share"])
        role["team_games_missed"] = role["team_change"] = None
        if league == "nba":
            role["starter_prev"] = None
        else:
            role["snap_shift_unverified"] = None
    # --- NBA rotation teammates listed Out (minutes share)
    if league == "nba":
        team = box_team or (prev[2] if prev else None)
        rot, gids, rot_seen = box.rotation(team, as_of) if team else ({}, [], None)
        if rot:
            total = sum(rot.values())
            outs, unknown, unk = [], 0.0, []
            for pid, m in sorted(rot.items(), key=lambda x: (-x[1], x[0])):
                if pid == str(box_pid) or m <= 0:
                    continue
                ti = inj.get(pid)
                tl = ev_rows.get(("lineup", pid))
                o = ruled_out(ti["p"] if ti else None, start_at, tl["p"] if tl else None)
                if o is None and ti is None and fresh:
                    o = False        # not on a fresh league list (an inactive lineup row already returned True)
                if o is None:
                    unknown += m
                    if ti is not None:                          # listed without a ruling: kept raw
                        unk.append({"player_id": pid, "min": round(m, 3), "desig": _desig(ti["p"]),
                                    "status_news_id": ti["news_id"], "observed_at": ti["observed_at"]})
                elif o:
                    outs.append({"player_id": pid, "min": round(m, 3), "desig": _desig(ti["p"]) if ti else None,
                                 "status_news_id": ti["news_id"] if ti else None,
                                 "lineup_news_id": tl["news_id"] if tl else None,
                                 "observed_at": max(x for x in ((ti or {}).get("observed_at"),
                                                                (tl or {}).get("observed_at")) if x)})
            share = round(sum(o["min"] for o in outs) / total, 4) if total > 0 else None
            inputs["teammates_out"] = {"value": {"out": outs[:MAX_TEAMMATES], "unknown": unk[:MAX_TEAMMATES],
                                                 "out_min_share": share,
                                                 "unknown_min_share": round(unknown / total, 4) if total else None,
                                                 "rotation_games": len(gids), "list_fresh": fresh},
                                       "src_kind": "pgn1:injury+lineup x box:minutes", "news_id": None,
                                       "source_at": None, "source_at_why": NO_TIME_DERIVED,
                                       "observed_at": max([o["observed_at"] for o in outs + unk] + [rot_seen])}
            role["teammates_out_share"] = share if unknown == 0 else None     # any unknown status -> unknown share
        else:
            missing.append("teammates_out")
            role["teammates_out_share"] = None
    if league == "nfl":
        from . import espn_features
        if espn_features.enabled():
            role["astra_espn"] = espn_features.from_snapshot(inputs, player_id, box_team, as_of, start_at, ev_rows)
    reads = {"injury_list_last_change_at": list_last, "game_injury_last_change_at": ev_last.get("game_injury"),
             "lineup_last_change_at": ev_last.get("lineup")}
    return inputs, sorted(set(missing)), unverified, role, reads


def check_times(inputs, as_of, start_at, reads=None):
    """The write-time leakage check (PLAN 5): every observed_at (and every read time behind a "not_listed") <= as_of <
    start_at. -> None or the failing name."""
    a, s = _dt(as_of), _dt(start_at)
    if a is None or s is None or not a < s:
        return "as_of_not_before_start"
    for name, t in (reads or {}).items():
        if t is not None and (_dt(t) is None or _dt(t) > a):
            return name
    for name, v in inputs.items():
        ob = v.get("observed_at")
        if ob is not None and (_dt(ob) is None or _dt(ob) > a):
            return name
        for m in (v.get("value") if isinstance(v.get("value"), list) else ()):
            if isinstance(m, dict) and m.get("observed_at") and _dt(m["observed_at"]) > a:
                return name
    return None


def rg_recompute(mu, line, chances):
    """The rg-1203 rule recomputed from the RAW sm-1 chance (the live board holds on its calibrated chance, so this is
    labelled basis raw_sm1). Thresholds read from board_view, the live source of truth; guard flag state recorded."""
    from .. import board_view as bv
    try:
        line = float(line)
        top = max((float(c) for c in chances if isinstance(c, (int, float))), default=None)
        code = None
        if mu is not None and line >= bv.ROLE_MIN_LINE and top is not None and top >= bv.ROLE_P - 1e-12:
            code = "role_low" if mu < bv.ROLE_LOW * line else ("role_high" if mu > bv.ROLE_HIGH * line else None)
        return {"rg_raw": code, "basis": "raw_sm1", "guard_on": bv.role_guard_on()}
    except Exception:                                                 # noqa: BLE001
        return None


# ----------------------------------------------------------------------------------------------------------- record
class _Dead(Exception):
    pass


class Recorder:
    """One per NBA / NFL forecast_league call; market() after sm-1 stored that market's forecasts."""

    def __init__(self, league, hcon, forecast_at, sm1_sha, path=None, news_path=None, n_markets=None):
        t0 = _clock()
        self.league, self.forecast_at, self.sm1_sha = league, forecast_at, sm1_sha
        self.written = {"revision": 0, "update": 0}
        self.counts = {k: 0 for k in COUNTERS}
        self._flushed = {k: 0 for k in COUNTERS}           # counter values already in ro1_meta
        self.skipped = {}
        self.spent = 0.0
        self.dead = None                                     # "lock" | "time": the rest of this run is skipped
        self.n_markets, self.markets_done = n_markets, 0
        self._pending = {"revision": 0, "update": 0, "rows": 0}   # written in the open (uncommitted) batch
        self._run_rows = self._run_bytes = 0
        self.ncon = news_con(news_path)                      # read-only archive first: nothing to leak if db() fails
        try:
            self.con = db(path)
            self._bytes = _meta(self.con, "bytes_written")
        except Exception:
            if self.ncon is not None:
                self.ncon.close()
            raise
        since = _iso((_dt(forecast_at) or datetime.now(timezone.utc)) - timedelta(days=BOX_WINDOW_DAYS))
        seen = {}
        try:                                                 # the box ledger: never breaks the recorder
            if self._bytes >= max_bytes():                  # total cap reached: no new stamps (rows skip too)
                self.skipped["box_ledger"] = "SPORTS_RO1_MAX_MB reached: no new stamps"
                seen = load_seen(self.con, league, since)
            else:
                seen, st = stamp_box(self.con, hcon, league, since)
                self._bytes += st["bytes"]
                self._flushed["box_stamped"] = self.counts["box_stamped"] = st["stamped"]
                self._flushed["box_stamp_capped"] = self.counts["box_stamp_capped"] = st["capped"]
        except Exception as e:                               # noqa: BLE001
            self._rollback()
            if _is_lock(e):
                self.dead = "lock"
            else:
                self.counts["errors"] += 1
            self.skipped["box_ledger"] = f"{type(e).__name__}: {str(e)[:160]}"
            try:
                seen = load_seen(self.con, league, since)
            except Exception:                                # noqa: BLE001
                seen = {}
        self.base = None
        try:                                                 # the pgn-1 cursor: none -> the full point-in-time read
            self.base, reset = load_cursor(self.con, self.ncon, league)
            self.counts["cursor_reset"] += int(reset)
        except Exception as e:                               # noqa: BLE001
            self.counts["errors"] += 1
            self.skipped["cursor"] = f"{type(e).__name__}: {str(e)[:160]}"
        self.news = News(self.ncon, league, base=self.base)
        self.box = Box(hcon, league, seen=seen, since=since)
        self._snap = _Lru(4096)
        self._made = {}
        self.init_s = _clock() - t0
        self.spent += self.init_s                            # the ledger / cursor load count against the run budget

    def _snapshot(self, o, box_pid, box_team, event_id, start_at, as_of):
        def f():
            inputs, missing, unverified, role, reads = snapshot(self.league, self.news, self.box, o.player_id,
                                                                box_pid, event_id, start_at, as_of, box_team)
            body = {"schema": INPUTS_VERSION, "league": self.league, "event_id": event_id, "player_id": o.player_id,
                    "inputs": inputs, "missing": missing, "unverified": unverified, "role": role}
            sha = _sha(body)[:32]                          # reads (list change times) deliberately not hashed
            return sha, body, check_times(inputs, as_of, start_at, reads), reads
        return self._snap.get_or((event_id, o.player_id, as_of), f)

    def _made_at(self, scon, fid, status, fc):
        if status == "inserted":
            return fc.forecast_at
        if fid not in self._made:
            r = scon.execute("SELECT known_at FROM records WHERE record_id = ?", (fid,)).fetchone() if scon else None
            self._made[fid] = r[0] if r else None
        return self._made[fid]

    @staticmethod
    def _newest(icon, rids):
        """{offer record id: (forecast_id, forecast_at)} the newest stored sm-1 forecast of each offer revision - the one
        the board serves (snapshots keeps the newest forecast_at per (offer, model)). One indexed read per 400 ids."""
        out = {}
        rids = sorted(set(rids))
        for i in range(0, len(rids), 400):
            part = rids[i:i + 400]
            for rid, fid, fat in icon.execute(
                    f"SELECT offer_record_id, forecast_id, forecast_at FROM inputs WHERE model_version = 'sm-1' AND "
                    f"offer_record_id IN ({','.join('?' * len(part))})", part):
                if rid not in out or (_dt(fat) or datetime.min.replace(tzinfo=timezone.utc)) > \
                        (_dt(out[rid][1]) or datetime.min.replace(tzinfo=timezone.utc)):
                    out[rid] = (fid, fat)
        return out

    def _flush_counts(self):
        """Counter deltas since the last flush into ro1_meta - inside the caller's open transaction."""
        self.counts["team_key_unknown"] = max(self.counts["team_key_unknown"], len(self.box.unknown_teams))
        for k in COUNTERS:
            d = self.counts[k] - self._flushed[k]
            if d:
                _bump(self.con, k, d)

    def _commit(self):
        """Commit the open batch: its rows, their bytes_written and the counter deltas in ONE transaction."""
        self._flush_counts()
        self.con.commit()
        self._flushed = dict(self.counts)
        self._pending = {"revision": 0, "update": 0, "rows": 0}

    def _rollback(self):
        """Drop the open batch and bring the in-memory totals back to what the database holds."""
        try:
            self.con.rollback()
        except Exception:                                     # noqa: BLE001
            pass
        for k in ("revision", "update"):
            self.written[k] -= self._pending[k]
        self._pending = {"revision": 0, "update": 0, "rows": 0}
        try:
            self._bytes = _meta(self.con, "bytes_written")
        except Exception:                                     # noqa: BLE001
            pass

    def _write(self, o, rid, fid, made_at, as_of, capture, start_at, team, snap, fc):
        sha, body, _, reads = snap
        enc = {k: json.dumps(body[k], sort_keys=True, separators=(",", ":"), default=str)
               for k in ("inputs", "missing", "unverified", "role")}
        size = sum(len(v) for v in enc.values())
        if size > MAX_SNAPSHOT_BYTES:
            self.counts["snapshot_too_big"] += 1
            enc["inputs"] = json.dumps({"truncated": True, "bytes": size, "sha": sha}, separators=(",", ":"))
        if self._bytes >= max_bytes():
            self.counts["budget_skipped"] += 1
            return False
        if self._run_rows >= run_rows() or self._run_bytes >= run_bytes():
            self.counts["run_capped"] += 1
            return False
        n = self.con.execute("INSERT OR IGNORE INTO ro1_snapshots VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (sha, INPUTS_VERSION, self.league, body["event_id"], body["player_id"], enc["inputs"],
                              enc["missing"], enc["unverified"], enc["role"], as_of)).rowcount
        chances = (fc.p_over, fc.p_under, fc.p_over_given_no_push, fc.p_under_given_no_push)
        guard = rg_recompute(fc.projection_mean, o.line, chances)
        # per-offer flags only (H = the rg-1203 rule on this line + chance); the role-change components are raw values in
        # the snapshot's role block - R thresholds are frozen at A15 registration, never here
        r_flags = {"rg_raw": (guard or {}).get("rg_raw")}
        base = {"p_over": _r(fc.p_over), "p_under": _r(fc.p_under), "p_push": _r(fc.p_push),
                "mu": _r(fc.projection_mean), "chosen_side": fc.chosen_side}
        row = (self.league, o.event_id, start_at, o.player_id, team, o.stat, f"{o.platform}:{o.offer_id}",
               o.platform, float(o.line), rid, fid, made_at, as_of, capture, _now(), sha,
               json.dumps(r_flags, sort_keys=True), json.dumps(guard, sort_keys=True) if guard else None,
               json.dumps(base, sort_keys=True, default=float), None, VERSION, INPUTS_VERSION, None, self.sm1_sha,
               json.dumps(reads, sort_keys=True))
        m = self.con.execute("INSERT OR IGNORE INTO ro1_inputs (league, event_id, start_at, player_id, team, stat, "
                             "offer_key, platform, line, offer_revision, sm1_forecast_id, made_at, as_of, capture, "
                             "recorded_at, inputs_sha, r_flags, guard_live, base_chances, ro1_chances, model_version, "
                             "inputs_version, artifact_sha, sm1_sha, reads) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
                             "?,?,?,?,?)", row).rowcount
        added = (sum(len(v) for v in enc.values()) if n else 0) + (sum(len(str(x)) for x in row) if m else 0)
        added = int(added * FILE_OVERHEAD)                  # file growth, not payload (indexes + pages)
        self._bytes += added
        self._run_bytes += added
        _bump(self.con, "bytes_written", added)
        if m:
            self.written[capture] += 1
            self._pending[capture] += 1
            self._pending["rows"] += 1
            self._run_rows += 1
            if self._pending["rows"] >= BATCH_ROWS:
                self._commit()
        return bool(m)

    def market(self, scon, market, items, events, icon=None):
        """items: [(offer record id, offer, (box game id, box player id), box team, sm-1 forecast id, put status,
        sm-1 Forecast)] - sm-1 rows of this market that were stored (inserted) or re-made unchanged. icon = the forward
        job's forecasts.db (saved inputs; read only here) to confirm an unchanged forecast is still the served one.
        Reads only; writes only ro1_* tables, committed every BATCH_ROWS rows. Never raises."""
        if not items:
            self.markets_done += 1                       # an empty market leaves its share to the later ones
            return 0
        if self.dead:
            self.counts["lock_skipped" if self.dead == "lock" else "time_skipped"] += len(items)
            self.markets_done += 1
            return 0
        t = _clock()
        left = max_seconds() - self.spent
        mk_left = max(1, (self.n_markets or 1) - self.markets_done)
        deadline = t + max(0.0, left) / mk_left            # this market's share of what is left of the run budget
        before = self.written["revision"] + self.written["update"]
        todo = []
        try:
            # 1. resolve made_at + the served-revision check, then sort by as-of so every as-of is computed once
            for it in items:
                rid, o, gk, team, fid, status, fc = it
                if o.platform not in TARGETS or status not in ("inserted", "unchanged", "duplicate"):
                    continue
                try:
                    made_at = self._made_at(scon, fid, status, fc)
                except Exception as e:                        # noqa: BLE001
                    self.counts["errors"] += 1
                    self.skipped[market] = f"{type(e).__name__}: {str(e)[:160]}"
                    continue
                if _dt(made_at) is None:
                    self.counts["no_made_at"] += 1               # live revision not in the hot store
                    continue
                todo.append((made_at, str(o.event_id), str(o.player_id), it))
            reuse = [x[3][0] for x in todo if x[3][5] != "inserted"]
            newest = {}
            if reuse and icon is not None:
                try:
                    newest = self._newest(icon, reuse)
                except Exception as e:                        # noqa: BLE001
                    icon = None
                    self.skipped[market] = f"{type(e).__name__}: {str(e)[:160]}"
            todo.sort(key=lambda x: x[:3])
            for i, (made_at, _, _, (rid, o, gk, team, fid, status, fc)) in enumerate(todo):
                if _clock() >= deadline:
                    self.counts["time_skipped"] += len(todo) - i
                    break
                if status != "inserted":
                    if icon is None:
                        self.counts["link_unverified"] += 1      # cannot confirm it is the served revision: skipped
                        continue
                    cur = newest.get(rid)
                    if cur and cur[0] != fid and (_dt(cur[1]) or _dt(made_at)) > _dt(made_at):
                        self.counts["superseded_link"] += 1      # A -> B -> A: the board serves B, never link A
                        continue
                try:
                    ev = events.get(o.event_id)
                    start_at = ev.start_utc if ev else None
                    if _dt(start_at) is None or _dt(made_at) >= _dt(start_at):
                        continue
                    key = f"{o.platform}:{o.offer_id}"
                    last = self.con.execute("SELECT inputs_sha FROM ro1_inputs WHERE sm1_forecast_id = ? AND "
                                            "offer_key = ? ORDER BY id DESC LIMIT 1", (fid, key)).fetchone()
                    if last is None:                              # first sight of this revision: as of its made_at
                        snap = self._snapshot(o, gk[1], team, o.event_id, start_at, made_at)
                        if snap[2]:
                            self.counts["leak_rejected"] += 1
                            continue
                        if not self._write(o, rid, fid, made_at, made_at, "revision", start_at, team, snap, fc):
                            continue                              # not written (cap): no update row on top of nothing
                        last = (snap[0],)
                    if _dt(self.forecast_at) != _dt(made_at) and _dt(self.forecast_at) < _dt(start_at):
                        snap = self._snapshot(o, gk[1], team, o.event_id, start_at, self.forecast_at)
                        if snap[2]:
                            self.counts["leak_rejected"] += 1
                        elif snap[0] != last[0]:
                            self._write(o, rid, fid, made_at, self.forecast_at, "update", start_at, team, snap, fc)
                        else:
                            self.counts["unchanged_inputs"] += 1
                except Exception as e:                            # noqa: BLE001 - one row never stops the rest
                    if _is_lock(e):
                        self.counts["lock_skipped"] += len(todo) - i
                        raise _Dead("lock") from e
                    self.counts["errors"] += 1
                    self.skipped[market] = f"{type(e).__name__}: {str(e)[:160]}"
            self._commit()
        except Exception as e:                                    # noqa: BLE001 - shadow never breaks sm-1
            if isinstance(e, _Dead) or _is_lock(e):
                self.dead = "lock"
            self.skipped[market] = f"{type(e).__name__}: {str(e)[:160]}"
            self._rollback()
        finally:
            self.spent += _clock() - t
            self.markets_done += 1
            if self.dead is None and self.spent >= max_seconds():
                self.dead = "time"
        return self.written["revision"] + self.written["update"] - before

    def _flush(self):
        """The remaining counters + the cursor advance, ONE short transaction (BUSY_MS lock wait at most). The cursor
        moves only here: killed before this, it stays where it was (still consistent with its state rows)."""
        try:
            if self.dead != "lock":
                if not self.con.in_transaction:
                    self.con.execute("BEGIN IMMEDIATE")  # the write lock BEFORE save_cursor re-reads the stored cursor
                if save_cursor(self.con, self.ncon, self.league, self.forecast_at, self.base) == "stale":
                    self.counts["cursor_stale"] += 1
            self._flush_counts()
            self.con.commit()
            self._flushed = dict(self.counts)
        except Exception as e:                                    # noqa: BLE001 - counters / cursor are best effort
            self.counts["errors"] += 1
            self.skipped["close"] = f"{type(e).__name__}: {str(e)[:160]}"
            try:
                self.con.rollback()
            except Exception:                                     # noqa: BLE001
                pass

    def close(self):
        self._flush()
        for c in (self.con, self.ncon):
            try:
                if c is not None:
                    c.close()
            except Exception:                                     # noqa: BLE001
                pass
        return {"model_version": VERSION, "inputs_version": INPUTS_VERSION, "enabled": enabled(),
                "news_archive": self.ncon is not None, "written": dict(self.written), **self.counts,
                "dead": self.dead, "skipped": self.skipped, "spent_s": round(self.spent, 3),
                "init_s": round(self.init_s, 3),
                "bytes_written_total": self._bytes, "budget_bytes": max_bytes(), "run_rows": self._run_rows,
                "run_bytes": self._run_bytes, "cursor": {"used": self.base is not None,
                                                         "full_reads": self.news.full_reads,
                                                         "delta_reads": self.news.delta_reads},
                "box_ledger_games": len(self.box.seen)}


def rows(path=None, league=None, limit=1000):
    """Read helper (admin / research): ro1_inputs_full rows with age_s per input derived as as_of - observed_at."""
    p = Path(path) if path else config.DATA_DIR / "model" / "shadow.db"
    if not p.exists():
        return []
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'ro1_inputs_full'").fetchone():
            return []
        q = "SELECT * FROM ro1_inputs_full" + (" WHERE league = ?" if league else "") + " ORDER BY id LIMIT ?"
        out = []
        for r in con.execute(q, ([league] if league else []) + [limit]):
            d = dict(r)
            inp = json.loads(d["inputs"])
            a = _dt(d["as_of"])
            reads = json.loads(d["reads"]) if d.get("reads") else {}
            for v in inp.values():
                if not isinstance(v, dict):
                    continue
                ob = v.get("observed_at") or reads.get(str(v.get("evidence") or "").split(".", 1)[-1])
                if ob and _dt(ob):
                    v["age_s"] = int((a - _dt(ob)).total_seconds())
            d["inputs"] = inp
            for k in ("missing", "unverified", "role", "r_flags", "guard_live", "base_chances", "reads"):
                d[k] = json.loads(d[k]) if d.get(k) else None
            out.append(d)
        return out
    finally:
        con.close()


def status(path=None):
    out = {"model_version": VERSION, "inputs_version": INPUTS_VERSION, "enabled": enabled(),
           "display": "never (shadow capture only)", "artifact": None, "counts": {}, "meta": {}}
    p = Path(path) if path else config.DATA_DIR / "model" / "shadow.db"
    if not p.exists():
        return out
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'ro1_inputs'").fetchone():
            return out
        for lg, cap, n, ev, first, last in con.execute(
                "SELECT league, capture, COUNT(*), COUNT(DISTINCT event_id), MIN(recorded_at), MAX(recorded_at) "
                "FROM ro1_inputs GROUP BY 1, 2"):
            out["counts"][f"{lg}:{cap}"] = {"rows": n, "events": ev, "first": first, "last": last}
        out["snapshots"] = con.execute("SELECT COUNT(*) FROM ro1_snapshots").fetchone()[0]
        out["meta"] = {k: v for k, v in con.execute("SELECT k, v FROM ro1_meta")}
    finally:
        con.close()
    return out


# ---------------------------------------------------------------------------------------------- step 0 audit
def _q(xs, ps=(0.1, 0.25, 0.5, 0.75, 0.9)):
    xs = sorted(x for x in xs if x is not None)
    return {"n": len(xs), **{f"q{int(p * 100):02d}": round(xs[min(len(xs) - 1, int(p * len(xs)))], 1) for p in ps}} \
        if xs else {"n": 0}


def _rss_mb():
    try:
        with open("/proc/self/statm") as fh:
            return int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6
    except (OSError, ValueError, AttributeError):
        return None


class _OverMemory(Exception):
    pass


AUDIT_KEYS = ("depth_at_made", "injury_listed_at_made", "injury_list_fresh_24h", "own_lineup_prestart",
              "own_lineup_at_made", "own_starter_flag_prestart", "event_lineup_prestart", "made_after_first_lineup",
              "made_after_first_game_injury")


def audit(data_dir=None, news_path=None, since="2026-11-05T00:00:00Z", leagues=LEAGUES, max_props=50000,
          max_mb=400):
    """PLAN step 0 coverage audit - READ-ONLY, COUNTS ONLY (no outcome, settlement or grade is read).
    Population per league: the LAST sm-1 revision of every PrizePicks / Underdog offer identity (platform, offer id)
    made since `since` (model/forecasts.db inputs = stored revisions; sm-1 never forecasts a started event), at most
    `max_props` per league. Reports: pgn-1 rows per kind per day; per prop the depth / injury-list / lineup evidence
    observed at or before that revision's made_at and before the start, with ages (time since the row last CHANGED -
    the archive is change-only); per game the lineup / game-injury reads before the start, their lead, and whether ESPN
    filled starter flags pregame; the share of props whose last revision was made AFTER the event's first lineup read
    (step 4); the lag from an injury designation change to the next depth-chart change of that player.
    Memory: per identity only (record id, made_at, has_side); per prop only counters and three float lists; process
    RSS checked every 500 props - above `max_mb` the league stops and is reported `stopped_over_memory` (partial)."""
    from .. import store
    from .. import availability as av
    root = Path(data_dir) if data_dir else config.DATA_DIR
    ncon = news_con(news_path)
    out = {"schema": "ro1-audit-2", "since": since, "generated_at": _now(), "news_archive": ncon is not None,
           "read_only": True, "outcomes_read": False, "max_props": max_props, "max_mb": max_mb, "leagues": {}}
    if ncon is None:
        return out
    out["pgn1_meta"] = {k: v for k, v in ncon.execute("SELECT k, v FROM meta")}
    fdb = root / "model" / "forecasts.db"
    icon = sqlite3.connect(fdb.resolve().as_uri() + "?mode=ro", uri=True) if fdb.exists() else None

    def mem_check():
        rss = _rss_mb()
        if rss is not None and max_mb and rss > max_mb:
            raise _OverMemory(round(rss, 1))
    try:
        with store.opened(root / "canonical.db", read_only=True) as scon:
            for lg in leagues:
                L = out["leagues"][lg] = {}
                per_day = {}
                for kind, day, n in ncon.execute("SELECT kind, substr(observed_at, 1, 10), COUNT(*) FROM news WHERE "
                                                 "sport = 'sports' AND league = ? AND observed_at >= ? GROUP BY 1, 2",
                                                 (lg, since)):
                    per_day.setdefault(kind, {})[day] = n
                L["rows_per_kind"] = {k: {"total": sum(v.values()), "days": len(v), "per_day": _q(list(v.values()))}
                                      for k, v in per_day.items()}
                if icon is None:
                    L["props"] = "no forecasts.db"
                    continue
                last = {}                                      # identity -> (record id, made_at, has_side)
                for rid, fat, pol in icon.execute("SELECT offer_record_id, forecast_at, policy_json FROM inputs WHERE "
                                                  "model_version = 'sm-1' AND league = ? AND forecast_at >= ?",
                                                  (lg, since)):
                    parts = str(rid).split(":")
                    ident = ":".join(parts[1:-2]) if len(parts) > 3 else str(rid)   # offer:<platform>:<id>:rN:<h>
                    if ident in last and fat <= last[ident][1]:
                        continue
                    try:
                        side = (json.loads(pol) or {}).get("chosen_side") if pol else None
                    except ValueError:
                        side = None
                    last[ident] = (rid, fat, side is not None)
                L["identities"] = len(last)
                # explicit: a cut population covers only the FIRST-SEEN identities (oldest weeks), never the whole span
                L["truncated"] = len(last) > max_props
                starts = {e.event_id: e.start_utc for _, e in store.events(scon, lg)}
                news = News(ncon, lg)
                ev_cache, games = {}, {}
                cnt = {k: [0, 0] for k in AUDIT_KEYS}          # [all, with side]
                n_all = n_side = 0
                leads, dep_ages, list_ages = [], [], []
                try:
                    for i, (rid, made, has_side) in enumerate(itertools.islice(last.values(), max_props)):
                        if i % 500 == 0:
                            mem_check()
                        r = scon.execute("SELECT event_id, player_id, platform, stat, line FROM records WHERE "
                                         "record_id = ?", (rid,)).fetchone() or store._archive().row_by_record_id(scon,
                                                                                                                  rid)
                        if r is None or r["platform"] not in TARGETS:
                            continue
                        start = starts.get(r["event_id"])
                        if not start or not made < start:
                            continue
                        raw = _raw_event(r["event_id"])
                        if raw not in ev_cache:
                            first, starter_filled, pl, nrows = {}, False, {}, 0
                            for kind, subj, obs, payload in ncon.execute(
                                    "SELECT kind, subject, observed_at, payload FROM news WHERE sport = 'sports' AND "
                                    "event = ? AND kind IN ('lineup', 'game_injury') AND observed_at < ? "
                                    "ORDER BY observed_at", (raw, start)):
                                nrows += 1
                                first.setdefault(kind, obs)
                                if kind == "lineup":
                                    try:
                                        p = json.loads(payload)
                                    except ValueError:
                                        p = {}
                                    pl.setdefault(subj, []).append((obs, p.get("starter")))
                                    starter_filled = starter_filled or p.get("starter") is not None
                            ev_cache[raw] = (first, pl)
                            lead = {k: (_dt(start) - _dt(v)).total_seconds() / 60 for k, v in first.items()}
                            games[raw] = (lead.get("lineup"), lead.get("game_injury"), starter_filled, nrows)
                        first, pl = ev_cache[raw]
                        dep = news.depth_of(r["player_id"], made)           # per-scope newest (traded players)
                        inj = ncon.execute("SELECT observed_at, payload FROM news WHERE sport = 'sports' AND subject = ? "
                                           "AND kind = 'injury' AND observed_at <= ? ORDER BY observed_at DESC, id DESC "
                                           "LIMIT 1", (r["player_id"], made)).fetchone()
                        inj_listed = bool(inj) and not (json.loads(inj[1]) or {}).get("absent")
                        lst = ncon.execute("SELECT MAX(observed_at) FROM news WHERE sport = 'sports' AND event = '' AND "
                                           "kind = 'injury' AND scope = ? AND observed_at <= ?",
                                           (f"league:{lg}", made)).fetchone()[0]
                        own = pl.get(r["player_id"], [])
                        flags = {"depth_at_made": dep is not None, "injury_listed_at_made": inj_listed,
                                 "injury_list_fresh_24h": _fresh(lst, made, LIST_MAX_AGE_H),
                                 "own_lineup_prestart": bool(own), "own_lineup_at_made": any(o <= made for o, _ in own),
                                 "own_starter_flag_prestart": any(f is not None for _, f in own),
                                 "event_lineup_prestart": "lineup" in first,
                                 "made_after_first_lineup": "lineup" in first and made >= first["lineup"],
                                 "made_after_first_game_injury": "game_injury" in first and made >= first["game_injury"]}
                        n_all += 1
                        n_side += 1 if has_side else 0
                        for k, v in flags.items():
                            if v:
                                cnt[k][0] += 1
                                cnt[k][1] += 1 if has_side else 0
                        leads.append((_dt(start) - _dt(made)).total_seconds() / 60)
                        if dep is not None:
                            dep_ages.append((_dt(made) - _dt(dep["observed_at"])).total_seconds() / 3600)
                        if lst:
                            list_ages.append((_dt(made) - _dt(lst)).total_seconds() / 3600)
                except _OverMemory as e:
                    L["stopped_over_memory"] = {"rss_mb": e.args[0], "props_done": n_all}
                L["props"] = {"n": n_all, "with_side": n_side,
                              "share_all": {k: round(c[0] / n_all, 4) if n_all else None for k, c in cnt.items()},
                              "share_with_side": {k: round(c[1] / n_side, 4) if n_side else None
                                                  for k, c in cnt.items()},
                              "last_revision_lead_min": _q(leads), "depth_age_h_at_made": _q(dep_ages),
                              "injury_list_age_h_at_made": _q(list_ages)}
                del leads, dep_ages, list_ages, last
                gs = list(games.values())
                L["games"] = {"n": len(gs),
                              "with_lineup_prestart": sum(1 for g in gs if g[0] is not None),
                              "with_game_injury_prestart": sum(1 for g in gs if g[1] is not None),
                              "starter_filled_prestart": sum(1 for g in gs if g[2]),
                              "first_lineup_lead_min": _q([g[0] for g in gs]),
                              "first_game_injury_lead_min": _q([g[1] for g in gs])}
                lags, never, prev = [], 0, {}
                for subj, obs, payload in ncon.execute(
                        "SELECT subject, observed_at, payload FROM news WHERE sport = 'sports' AND league = ? AND "
                        "kind = 'injury' AND observed_at >= ? ORDER BY subject, observed_at, id", (lg, since)):
                    try:
                        st = str((json.loads(payload) or {}).get("fantasy_status") or "").strip().upper()
                    except ValueError:
                        continue
                    ruled = st in av.RULED or st.startswith("RESERVE")
                    was = prev.get(subj)
                    prev[subj] = ruled
                    if was is None or was or not ruled:          # only a change INTO a ruling designation
                        continue
                    d = ncon.execute("SELECT observed_at FROM news WHERE sport = 'sports' AND subject = ? AND kind = "
                                     "'depth' AND observed_at > ? ORDER BY observed_at LIMIT 1", (subj, obs)).fetchone()
                    if d and _dt(d[0]) - _dt(obs) <= timedelta(days=7):
                        lags.append((_dt(d[0]) - _dt(obs)).total_seconds() / 3600)
                    else:
                        never += 1
                L["depth_change_after_ruled_out_h"] = {**_q(lags), "no_depth_change_within_7d": never}
    finally:
        if icon is not None:
            icon.close()
        ncon.close()
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="python -m sports.model.ro1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    au = sub.add_parser("audit")
    au.add_argument("--since", default="2026-11-05T00:00:00Z")
    au.add_argument("--league", choices=LEAGUES, action="append",
                    help="one league per run keeps memory lowest (repeatable; default both)")
    au.add_argument("--max-props", type=int, default=50000)
    au.add_argument("--max-mb", type=float, default=400, help="stop a league above this process RSS (partial result)")
    au.add_argument("--out")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(status(), indent=1, default=str))
    elif a.cmd == "audit":
        res = json.dumps(audit(since=a.since, leagues=tuple(a.league or LEAGUES), max_props=a.max_props,
                               max_mb=a.max_mb), indent=1, default=str)
        if a.out:
            Path(a.out).write_text(res, encoding="utf-8")
        print(res)


if __name__ == "__main__":
    main()
