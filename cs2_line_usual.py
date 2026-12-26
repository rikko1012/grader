"""SCOUT_LINE_USUAL (lu-1, CS2): every CS2 board line against the player's usual line, and the pre-game change that explains a move.

Owner 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we grade."
The rules (moved = >= 1.0 and >= 10%, reason codes, member text) are the shared core's (line_usual.py); this module builds the
CS2 inputs from stores Grader already writes. Weight 0: nothing here is read by a side, chance, letter, stake or settlement.

ONE definition, computed ONCE (card, side store and admin list always agree)
- refresh() runs on ONE background thread (start(), launched by server.board_forever). It never rebuilds a board: it reads each
  book's shared graded-board copy only while it is fresh (server.line_usual_rows; a book without a fresh copy keeps its last
  entries, no fresh copy at all = the pass waits, polling every POLL_S), and its first pass waits for the warm start. A member
  request never runs it.
- usual line = the card's own "Avg closing line" tile, computed with the tile's own code on the tile's own inputs:
  workspace_linehist.closing_marks(his HLTV series, its match ids, closing_lines.rows_for(...), stale=closing_lines.is_stale)
  -> avg_l10 / n_l10. The series is the /line card's cached year (workspace_api._history peek: no HLTV read from this thread)
  and the closing rows go through the same shared cache key as the card. basis "closing_tile", stated with >= 3 games.
  * series not cached at this pass (lc-3): the persisted tile baseline of the same like-for-like key (platform, line type,
    player, stat, maps, current event) is used when this pass's closing rows and pick log re-validate it (_base_check: max age
    BASELINE_MAX_S, identity, tile closing rows, newer prior event, prior-event settlement); otherwise unknown - no block and
    nothing written. Only a failed read keeps the previous same-line entry;
  * eligibility (lc-3, lc-4): a prior event settled void or re-listed (settlement_code) never counts; the pick-log basis counts
    scored events only, one per match (its slugs folded to one HLTV key). lc-4 (owner 2026-11-29 item 2): the card's tile and this
    usual line are ONE function (workspace_linehist.eligible_l10) with ONE eligibility lookup (_inel; the card gets the last
    published pass's lookup through tile_ineligible, a dict lookup), so both leave the same games out and show the same mean and
    count ("last N eligible games"); the card guard stays as a safety net (coverage usual_differs_from_tile, 0 on this path);
  * recompute (lc-4 item 8): a row left with no answer (cold year, no valid baseline - e.g. one just invalidated) gets a bounded
    warm read of the year through the card's shared path (warm_fn); "newer_event" means a prior event the baseline did not have
    when it was read live (lc-3 re-fired on a forfeit / unlisted match every cold pass); coverage "recompute" counts it;
  * tile with 1-2 games (the card shows that tile): no block - never a second number beside it;
  * tile with 0 games (the card shows no tile): basis "pick_log" = the last board line the pick log saw for each prior event,
    logged before that event's start (>= 3 events). The pick log keeps one row per distinct line value, logged when that value
    was FIRST seen, so 18.5 -> 19.5 -> 18.5 reads as 19.5 there; the headline says "avg of the last N lines before start".
- card: workspace_api._line_body -> card_block(x, line_history): a dict lookup, no I/O. It serves the pass's block unchanged
  (usual / n / dir / reasons / explained are the side store's), and serves nothing when the line changed since the pass or the
  card's tile now shows another average (a newer closing or series than the pass saw) - until the next pass.
- reasons (weight 0, never a grade input; each a CHANGE vs the matches behind the usual line, facts dated, pre-game):
  favourite_more / underdog_more  the team's market win chance (factors.p_team_market of this match's newest pick row, dated by
                                  that row's logged_at) vs the median of the same value in the usual-line matches, >= 0.10;
  form_up / form_down             HLTV-settled output (result.source == "hltv") in the last 5 prior matches of this stat and
                                  maps vs the usual line, by the core's moved thresholds; numbers and dates stated;
  slate_repriced                  the core rule over the other players of the same match + platform from this same pass.
  Not built: opponent_standin and role_up (picks.factors is frozen at a pick's first log, so a stand-in or role can be stale at
  grade time, and the newest forecast's inputs are a zlib blob per forecast - too heavy for this pass), format (BO is not saved
  per prior forecast), team_changed (a change of team has no direction of its own), opponent rank, rest.
- bulk reads (cached FOLD_S, rebuilt by the pass): picks.db newest PICKS_MAX rows by primary key (ORDER BY id DESC, filtered in
  Python - never a scan of the table), closing_lines.db rows locked in the last WINDOW_D days (indexed on lock_utc) for each
  event's slugs.
- side store: <CS2_DATA_DIR>/line_usual.db, append-only (triggers refuse UPDATE / DELETE). A row is inserted when (sport, key,
  event, line) has no row yet, or when its LATEST row differs in dir, codes, usual, n, gap or explained (A -> B -> A = three
  rows; a line that stops being moved gets a dir NULL row). Rows carry the event start and the pass time. Admin: admin_doc().

- forecast revision (lx-2 amendment 1, item 3): every side row also carries the board row's ORIGINAL side at that pass (side,
  "More" / "Less"), model_version (the board row's graded_model), the pick-log row of this exact line (pick_id: same player id,
  match slug, stat, maps, platform, line type and line, test 2 or on_board) and the forecast revision live at the pass (forecast_id:
  the newest forecasts row of that pick logged by the pass whose line, side and model version all equal the board row's). When no
  forecast matches exactly (not logged yet, forecasts unreadable) revision_src = "board" and revision = "board:<model_version>:
  <graded_at>" (documented fallback; forecast_id NULL). offer_seen_at = the build time of the shared board copy the pass read
  (server.LINE_USUAL_SEEN), lock_at = the row's lock. A change of side, model_version, pick_id or forecast_id appends a row; a side
  is never rewritten afterwards. Reasons are context only: reasons_used = 0 on every row (no model contribution is recorded).
- closing comparison (closing_report, admin only, computed on the background thread at most every CLOSE_S, never on a request):
  "line movement after the grade, relative to the original side". Unit = the latest side row per (sport, key, event, line) written
  before the row's lock with a stored side. Its closing line = the closing_lines.db row of the SAME identity (cl_ident =
  closing_lines.ident(board row) saved at grade time: book, event, player, stat, maps, standard line type). movement = closing -
  line_at_grade; toward_side = movement for More (closing above the graded line = the market moved toward Over), -movement for Less.
  Not available -> status "unavailable" with one of the shared reason codes (never 0 movement); see closing_report().
- coverage (per pass, in memory, admin only): board standard lines seen, with a usual line, moved above / below, explained /
  unexplained, and every line WITHOUT a usual line in exactly one reason bucket (COVERAGE_REASONS).

Flag: SCOUT_LINE_USUAL == "1" (server.DEFAULT_ON sets it; "0" on Render turns it off). Off: no thread, no database, no field.
"""
import heapq
import os
import re
import sqlite3
import statistics
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import line_usual as lu

FLAG = "SCOUT_LINE_USUAL"
VERSION = "lu-1-cs2"
REFRESH_S = 180                # one pass at most this often (the card's line / tile converge within one pass)
POLL_S = 1                     # waiting for a fresh shared board copy / the warm start (a copy is fresh for BOARD_TTL = 5 s)
FOLD_S = 600                   # the two bulk reads are refreshed at most this often
WINDOW_D = 90                  # prior events read back this far
CLOSING_MAX = 120000           # bounded bulk reads
PICKS_MAX = 250000
PICKS_BACK_D = 14              # the id-ordered read stops after OLD_RUN rows in a row logged this long before the window
OLD_RUN = 2000
FORM_N = 5                     # last HLTV-settled matches compared with the usual line
P_TEAM_DIFF = 0.10
ADMIN_LATEST = 200
ADMIN_SCAN = 200000            # the admin summary reads the newest rows only
UNIT = {"kills": "kills", "hs": "headshots"}

_LOCK = threading.Lock()       # the published index (swapped whole)
_RUN = threading.Lock()        # one pass at a time
_IDX = {"at": 0.0, "rows": {}, "stats": {}}
_FOLD = {"at": 0.0, "store": None}
_COV = []                      # the last COVERAGE_KEEP passes' coverage (newest last)
_CLOSE = {"at": 0.0, "doc": None}
_ADMIN = {"at": 0.0, "doc": None, "lock": threading.Lock()}
_THREAD = [None]
_SCHEMA_OK = [None]
_BASE = {"loaded": None, "rows": {}, "stats": {}}   # lc-3: bkey -> the last valid tile baseline (persisted, reloaded on start)
_COV_LOADED = [None]           # the db path the persisted coverage was reloaded from
_RC = {"last_try": {}, "since_start": {}}   # lc-4 item 8: bkey -> last warm read (pass time); cumulative recompute counts
RECOMPUTE_MAX = 30             # warm HLTV-year reads per pass (the shared /line path, one at a time on this thread)
RECOMPUTE_S = 30.0             # ... and at most this much wall time per pass
RETRY_S = 600                  # a key whose warm read gave no series is tried again after this long (others get the budget)
RECHECK_S = 3600               # a valid baseline with a prior event newer than its newest tile game is re-read this often
RECHECK_MAX = 5                # ... at most this many of those per pass (their own cap: they never delay a recovery)
_HLTV_RE = re.compile(r"hltv[-:](\d+)")

SCHEMA = """
CREATE TABLE IF NOT EXISTS line_usual (
  id INTEGER PRIMARY KEY, version TEXT, sport TEXT, key TEXT, event TEXT, line REAL, usual REAL, n INTEGER, gap REAL,
  dir TEXT, explained INTEGER, codes TEXT, basis TEXT, book TEXT, row_id TEXT, graded_at TEXT, start TEXT, at TEXT);
CREATE INDEX IF NOT EXISTS ix_lu_line ON line_usual(sport, key, event, line, id);
CREATE TRIGGER IF NOT EXISTS lu_no_update BEFORE UPDATE ON line_usual BEGIN SELECT RAISE(ABORT, 'line_usual is append-only'); END;
CREATE TRIGGER IF NOT EXISTS lu_no_delete BEFORE DELETE ON line_usual BEGIN SELECT RAISE(ABORT, 'line_usual is append-only'); END;
CREATE TABLE IF NOT EXISTS line_usual_baseline (
  id INTEGER PRIMARY KEY, version TEXT, bkey TEXT, status TEXT, reason TEXT, computed_at TEXT, at TEXT, body TEXT);
CREATE INDEX IF NOT EXISTS ix_lub_key ON line_usual_baseline(bkey, id);
CREATE TRIGGER IF NOT EXISTS lub_no_update BEFORE UPDATE ON line_usual_baseline BEGIN SELECT RAISE(ABORT, 'line_usual_baseline is append-only'); END;
CREATE TRIGGER IF NOT EXISTS lub_no_delete BEFORE DELETE ON line_usual_baseline BEGIN SELECT RAISE(ABORT, 'line_usual_baseline is append-only'); END;
CREATE TABLE IF NOT EXISTS line_usual_coverage (id INTEGER PRIMARY KEY, version TEXT, at TEXT, body TEXT);
CREATE TRIGGER IF NOT EXISTS luc_no_update BEFORE UPDATE ON line_usual_coverage BEGIN SELECT RAISE(ABORT, 'line_usual_coverage is append-only'); END;
CREATE TRIGGER IF NOT EXISTS luc_no_delete BEFORE DELETE ON line_usual_coverage BEGIN SELECT RAISE(ABORT, 'line_usual_coverage is append-only'); END;
CREATE TABLE IF NOT EXISTS line_usual_compare (
  id INTEGER PRIMARY KEY, version TEXT, record TEXT, side_row_id INTEGER, sport TEXT, key TEXT, event TEXT, line REAL, side TEXT,
  status TEXT, reason TEXT, detail TEXT, closing REAL, line_at_grade REAL, movement REAL, toward_side REAL, cl_ident TEXT,
  closing_ident TEXT, grade_seen_at TEXT, side_row_at TEXT, lock_at TEXT, closing_last_seen_at TEXT, closing_lock_utc TEXT,
  compared_at TEXT);
CREATE INDEX IF NOT EXISTS ix_lucmp_unit ON line_usual_compare(side_row_id, id);
CREATE TRIGGER IF NOT EXISTS lucmp_no_update BEFORE UPDATE ON line_usual_compare BEGIN SELECT RAISE(ABORT, 'line_usual_compare is append-only'); END;
CREATE TRIGGER IF NOT EXISTS lucmp_no_delete BEFORE DELETE ON line_usual_compare BEGIN SELECT RAISE(ABORT, 'line_usual_compare is append-only'); END;
"""
# lx-2 amendment 1: the forecast revision + offer identity of each row (ADD COLUMN only; rows written before stay as they were)
REV_COLS = (("side", "TEXT"), ("model_version", "TEXT"), ("pick_id", "INTEGER"), ("forecast_id", "INTEGER"), ("revision", "TEXT"),
            ("revision_src", "TEXT"), ("offer_id", "TEXT"), ("offer_seen_at", "TEXT"), ("lock_at", "TEXT"), ("cl_ident", "TEXT"),
            ("player_key", "TEXT"), ("prop", "TEXT"), ("scope", "TEXT"), ("line_type", "TEXT"), ("variant", "TEXT"),
            ("match_slug", "TEXT"), ("settle_slug", "TEXT"), ("reasons_used", "INTEGER"),
            # lc-3 (owner 2026-11-29 items 2, 3, 5): this row is a usual-line record ("usual_line"); when its tile inputs were read
            # from the live HLTV series (baseline_at) and whether this pass used them live ("series") or the persisted baseline
            # ("baseline"); the prior events the usual line counts and the ones left out as ineligible (event:reason)
            ("record", "TEXT"), ("baseline_at", "TEXT"), ("baseline_src", "TEXT"), ("usual_events", "TEXT"),
            ("excluded_events", "TEXT"),
            # lc-6 (owner 2026-11-30 "one-sided lines"): this offer's side category at the pass (workspace_linehist.offer_category:
            # the feed's listed sides as stored on the board row). A row with it was computed under the side rule (its usual line
            # counts only prior closings of the same category); a row without it (written before) is not in the verified headline
            ("side_category", "TEXT"))
SIDE_COLS = ("version", "sport", "key", "event", "line", "usual", "n", "gap", "dir", "explained", "codes", "basis", "book",
             "row_id", "graded_at", "start", "at") + tuple(c for c, _ in REV_COLS)
CHANGE_COLS = ("dir", "codes", "usual", "n", "gap", "explained",   # a new row when the latest row differs in any of these
               "side", "model_version", "pick_id", "forecast_id", "side_category")
FC_MAX = 60000                 # forecasts rows read per pass (board pick ids only, indexed on pick_id)
FC_CHUNK = 400
SUPPORTED_SCOPES = ("12", "1", "123")   # the card's history rule (workspace_api._history) knows these maps scopes
STANDARD_VARIANTS = ("standard", "promo")   # PrizePicks promo = a standard line with a boosted payout (closing_lines' rule)
COVERAGE_REASONS = ("fewer_than_3_events", "alternate_line", "unsupported_period", "no_history_source", "identity_unresolved",
                    "stale_or_missing_price")
COVERAGE_KEEP = 48             # passes kept in memory for the admin page
CLOSE_S = 600                  # the closing comparison is rebuilt at most this often, on the background thread only
ADMIN_TTL = 300                # the admin route serves a cached document at least this long
CLOSE_REASONS = ("no_closing", "post_lock_only", "alternate_only", "variant_unknown", "event_not_started")   # shared codes
USUAL_LABEL = "current line versus prior games' closing lines (the usual line)"
USUAL_NOTE = ("One record per change of a board line's usual-line block (table line_usual, record = 'usual_line'). at = the pass "
              "that computed it; baseline_at = when its tile inputs (HLTV series + closing rows) were read; start = this event's "
              "start. The prior games are other, completed events; this event's own closing line is never part of it.")
CLOSE_LABEL = ("this pick's original line versus this event's closing line (line movement after the grade, relative to the "
               "original side)")
CLOSE_NOTE = ("Line points only. toward_side > 0 = the closing line moved toward the side the forecast revision chose at grade time. "
              "This describes the market's later line; it is not a result, a return or a measure of the model's accuracy.")
CLOSE_SAMPLE = 50
BASELINE_MAX_S = 12 * 3600     # lc-3: a persisted tile baseline is never served older than this (from its computed_at)
BASE_SCAN = 50000              # baseline rows read back on start (newest first, bounded)
BASE_REASONS = ("expired", "identity_changed", "tile_rows_changed", "newer_event", "settlement_changed", "scope_changed",
                "sides_changed")
INELIGIBLE = ("void", "rescheduled")   # a prior event with one of these pick-log settlements never counts in the usual line
UNIT_CHUNK = 500               # side rows (and their closing idents) read per step of the report
FALLBACK_MAX = 2000            # indexed fallback reads per report (an ident with no closing row)


def enabled():
    return os.environ.get(FLAG) == "1"


def reset():
    """Tests: forget the index and the cached bulk reads."""
    with _LOCK:
        _IDX.update(at=0.0, rows={}, stats={}, store=None)
        del _COV[:]
    _RC["last_try"].clear()
    _RC["since_start"].clear()
    _FOLD.update(at=0.0, store=None)
    _LATE.clear()
    _LATE_CAP[0] = None
    _CLOSE.update(at=0.0, doc=None)
    _ADMIN.update(at=0.0, doc=None)
    _SCHEMA_OK[0] = None
    _BASE.update(loaded=None, rows={}, stats={})
    _COV_LOADED[0] = None
    _COV_LAST[0] = None


def db_path():
    return Path(os.environ.get("CS2_DATA_DIR") or Path(__file__).resolve().parent) / "line_usual.db"


# ------------------------------------------------------------------------------------------------ small helpers

def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _ts(s):
    if s in (None, ""):
        return None
    if isinstance(s, (int, float)):
        return float(s)
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _iso(t):
    """One ISO format for every time handed to line_usual.usual (it compares strings)."""
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t is not None else None


def _day(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%b %d").replace(" 0", " ")


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _ekey(e):
    """'hltv-123', 'hltv:123' -> 'hltv:123' (closing_lines._hltv_key's rule); anything else as is."""
    s = str(e or "")
    m = _HLTV_RE.fullmatch(s)
    return f"hltv:{m.group(1)}" if m else (s or None)


def _book(x):
    return x.get("book") or "underdog"


def _line_type(x):
    if _book(x) == "prizepicks" and x.get("odds_type") in ("goblin", "demon"):
        return x["odds_type"]
    return "standard"


def _pid(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _aliases(x):
    """Every name the current event goes by in the two stores (match id, HLTV id, slug, settle slug)."""
    out = set()
    for v in (x.get("match_id"), x.get("match_slug"), x.get("settle_slug")):
        k = _ekey(v)
        if k:
            out.add(k)
    return out


def _event(x):
    return _ekey(x.get("match_id")) or _ekey(x.get("settle_slug") or x.get("match_slug"))


def _side_key(x):
    return "|".join(str(v) for v in (x.get("player_id") or _norm(x.get("nick")), x.get("prop"), x.get("scope") or "12", _book(x),
                                     _line_type(x)))


# ------------------------------------------------------------------------------------------------ bulk reads

def _read_closing(now, path=None):
    """Each prior cs2 event's slugs (closing_lines.db, indexed on lock_utc, bounded): joins a tile game to its pick-log rows."""
    import closing_lines as cl
    p = Path(path) if path else cl.db_path()
    if not p.exists():
        return []
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        return con.execute(
            "SELECT event_id, match_slug, settle_slug FROM closing_lines WHERE lock_utc >= ? AND COALESCE(sport, 'cs2') = 'cs2' "
            "ORDER BY lock_utc DESC LIMIT ?",
            (_iso(now - WINDOW_D * 86400).replace("Z", ""), CLOSING_MAX)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()


def _read_picks(now, con=None):
    """Board rows (test 2) of matches starting in the window: the newest PICKS_MAX rows by primary key, filtered here (no scan of
    the table, json_extract on the rows read only). Stops once rows were logged PICKS_BACK_D days before the window."""
    own = con is None
    if own:
        import picklog
        if not Path(picklog.DB).exists():
            return
        con = picklog._read_db()
    cut = now - WINDOW_D * 86400
    stop, old = cut - PICKS_BACK_D * 86400, 0
    base = ("SELECT test, player_id, player, team, match_slug, match_start, prop, COALESCE(scope, '12'), COALESCE(book, 'underdog'), "
            "COALESCE(line_type, 'standard'), line, logged_at, actual, json_extract(result, '$.source'), "
            "json_extract(factors, '$.p_team_market'), id{} FROM picks ORDER BY id DESC LIMIT ?")
    try:   # streamed (a cursor, not fetchall): the pass holds the folded facts, never the raw rows
        have = {c[1] for c in con.execute("PRAGMA table_info(picks)")}
        # the forecast revision columns (pick side, model version, board provenance) and (lc-3) the settlement: status plus the
        # reschedule evidence picklog stores with it (result.schedule: decision, re-listed starts); an older pick log lacks some
        extra = (", pick, model_version, COALESCE(on_board, 0)" if {"pick", "model_version", "on_board"} <= have else ", NULL, NULL, 0")
        extra += (", status" if "status" in have else ", NULL")
        extra += (", json_extract(result, '$.schedule.decision'), json_array_length(json_extract(result, '$.schedule.relisted'))"
                  if "result" in have else ", NULL, NULL")
        cur = con.execute(base.format(extra), (PICKS_MAX,))
        for r in cur:
            lg = _ts(r[11])
            old = old + 1 if lg is not None and lg < stop else 0
            if old >= OLD_RUN:                        # a long run of old rows (one out-of-order row never cuts the read)
                break
            facts_ok = r[0] == 2                      # the facts keep their rule (board rows, test 2) exactly as before
            if not facts_ok and r[18] not in (1, 2):  # a board row a member opened (test 2 -> 0, on_board kept): revision only
                continue
            st = _ts(r[5])
            if st is None or st < cut:
                continue
            yield r[1:15] + (r[15], r[16], r[17], facts_ok, r[19], r[20], r[21])
    except sqlite3.Error:
        return
    finally:
        if own:
            con.close()


class _Store:
    """The two reads folded into what the board's rows need, for the players on the board when it was built (kept for FOLD_S:
    a few small tuples per pick row of those players only)."""

    def __init__(self, closing_rows, pick_rows, now, pids=None):
        self.now = now
        self.pids = None if pids is None else frozenset(pids)
        self.ev = {}            # (pid, slug) -> (logged_t, p_team, team, logged ISO) of the newest row logged before start / so far
        self.outcome = {}       # (pid, prop, scope) -> {slug: (start_t, actual)}  HLTV-settled only
        self.pick_lines = {}    # (pid, prop, scope, book, lt) -> {slug: (logged_t, start_t, line, pick row id)}
        self.qcat = {}          # lc-6: pick row id -> side category of its stored board quote (forecasts.quote), read on demand
        self.picks_con = None   # lc-6: the pick log connection the fold read (tests); None = picklog's own reader
        self.late_done = set()  # r5 settlement: tile games older than the fold window whose pick-log rows this fold read
        self.late = {"games": 0, "slugs": 0, "rows": 0, "capped": 0, "kept": 0, "unread": 0}
        self.rev = {}           # (pid, slug, prop, scope, book, lt, line) -> (pick row id, pick side, model_version)
        self.status = {}        # lc-3: (pid, slug, prop, scope, book) -> settlement of that event ("void" / "rescheduled" / "played" / "open")
        self.starts = {}        # lc-3: pid -> {slug: start} of every event of his read (a newer event voids a persisted baseline)
        for row in pick_rows:
            (pid, nick, team, slug, ms, prop, scope, book, lt, line, logged, actual, src, p_team) = row[:14]
            rid, side, mv, facts_ok = row[14:18] if len(row) >= 18 else (None, None, None, True)
            pstat, sdec, reln = row[18:21] if len(row) >= 21 else (None, None, None)
            pid, st, lg = _pid(pid), _ts(ms), _ts(logged)
            if pid is None or not slug or st is None or lg is None or (self.pids is not None and pid not in self.pids):
                continue
            sk = (pid, slug, prop, str(scope), book)
            code = settlement_code(pstat, sdec, reln)
            if _RANK[code] > _RANK[self.status.get(sk, "open")]:
                self.status[sk] = code
            else:
                self.status.setdefault(sk, code)
            self.starts.setdefault(pid, {})[slug] = st
            if rid is not None and _num(line) is not None and lg <= now:
                rk = (pid, slug, prop, str(scope), book, lt if lt in ("goblin", "demon") else "standard", float(line))
                if rk not in self.rev or rid > self.rev[rk][0]:    # one pick row per line value; the newest if ever two
                    self.rev[rk] = (rid, side, mv)
            if not facts_ok:
                continue
            pre = lg < st
            if (pre or st > now) and lg <= now:      # a fact counts only when logged before the match (tonight: logged so far)
                cur = self.ev.get((pid, slug))
                if cur is None or lg >= cur[0]:
                    self.ev[(pid, slug)] = (lg, _num(p_team), team, logged)
            if pre and lg <= now and st <= now and _num(line) is not None:
                d = self.pick_lines.setdefault((pid, prop, scope, book, lt), {})
                old = d.get(slug)
                if old is None or lg > old[0]:
                    d[slug] = (lg, st, float(line), rid)
            if src == "hltv" and _num(actual) is not None and st <= now:
                self.outcome.setdefault((pid, prop, scope), {})[slug] = (st, float(actual))
        self.slugs = {}         # 'hltv:<id>' / event id -> {slugs the pick log may use for it}
        self.canon = {}         # lc-4: slug -> its event's HLTV key (the reverse of slugs; a slug of two events keeps the first)
        for (eid, mslug, sslug) in closing_rows:
            k = _ekey(eid)
            if k:
                self.slugs.setdefault(k, set()).update(s for s in (mslug, sslug) if s)
                for s in (mslug, sslug):
                    if s:
                        self.canon.setdefault(s, k)


_RANK = {"open": 0, "played": 1, "rescheduled": 2, "void": 3}


def settlement_code(status, schedule_decision=None, relisted_n=None):
    """lc-3 (item 2): one pick-log row's settlement as an eligibility code. The exact rules:
    - "void"        status 'void' (picklog: forfeit / no maps / BO1 for Maps 1-2 / sat out / never found in VOID_AFTER_D days), or
                    result.schedule.decision 'void' (played outside the platform's reschedule window);
    - "rescheduled" result.schedule.relisted is not empty (the platform re-listed the line at another start: the closing line
                    saved for that event can be the pre-reschedule one);
    - "played"      status 'settled' or 'push' (a result was found and scored);
    - "open"        anything else (not settled yet, or no status column).
    Across the rows of one (player, event, stat, maps, platform) the worst code wins: void > rescheduled > played > open."""
    if status == "void" or schedule_decision == "void":
        return "void"
    if isinstance(relisted_n, (int, float)) and relisted_n > 0:
        return "rescheduled"
    if status in ("settled", "push"):
        return "played"
    return "open"


def _fold(now, picks_con=None, closing_path=None, pids=None):
    """The folded bulk reads: rebuilt at most every FOLD_S, for the players on the board (tests passing their own databases always
    rebuild). A player who joined the board since waits for the next build (no block without the facts)."""
    if picks_con is None and closing_path is None and _FOLD["store"] is not None and now - _FOLD["at"] < FOLD_S:
        return _FOLD["store"]
    st = _Store(_read_closing(now, closing_path), _read_picks(now, picks_con), now, pids)
    st.picks_con = picks_con
    if picks_con is None and closing_path is None:
        _FOLD.update(at=now, store=st)
    return st


# ------------------------------------------------------------------------------------------------ forecast revision

def _read_forecasts(pick_ids, now, con=None):
    """{pick_id: (forecast id, line, pick, model_version)} of the NEWEST forecasts row logged by now for each board pick id: indexed
    (forecasts_pick), chunked, at most FC_MAX rows, no input blobs. None = the forecasts table could not be read (the revision then
    falls back to the board row, documented)."""
    ids = sorted({i for i in pick_ids if isinstance(i, int)})
    if not ids:
        return {}
    own = con is None
    if own:
        import picklog
        if not Path(picklog.DB).exists():
            return None
        con = picklog._read_db()
    out, seen, stamp = {}, 0, _iso(now)
    try:
        for i in range(0, len(ids), FC_CHUNK):
            part = ids[i:i + FC_CHUNK]
            for fid, pk, logged, line, side, mv in con.execute(
                    f"SELECT id, pick_id, logged_at, line, pick, model_version FROM forecasts WHERE pick_id IN "
                    f"({','.join('?' * len(part))}) ORDER BY id", part):
                seen += 1
                if seen > FC_MAX:
                    return out
                lg = _ts(logged)
                if lg is not None and _iso(lg) <= stamp:
                    out[pk] = (fid, _num(line), side, mv)
    except sqlite3.Error:
        return None
    finally:
        if own:
            con.close()
    return out


def _pick_of(store, x):
    """The pick-log row of this exact board line: (pick row id, side, model_version) or None."""
    pid = _pid(x.get("player_id"))
    if pid is None:
        return None
    for s in (x.get("settle_slug"), x.get("match_slug")):
        hit = s and store.rev.get((pid, s, x.get("prop"), str(x.get("scope") or "12"), _book(x), _line_type(x), float(x["line"])))
        if hit:
            return hit
    return None


def revision(x, pick, fc):
    """The forecast revision of one board row at this pass: {pick_id, forecast_id, revision, revision_src, side, model_version}.
    forecast_id only when the newest forecast of the pick has the board row's exact line, side and model version."""
    side, mv = x.get("side"), x.get("graded_model")
    pick_id = pick[0] if pick else None
    f = (fc or {}).get(pick_id) if pick_id is not None else None
    if f and f[1] is not None and f[1] == float(x["line"]) and side and f[2] == side and mv and f[3] == mv:
        return {"pick_id": pick_id, "forecast_id": f[0], "revision": f"forecast:{f[0]}", "revision_src": "forecast", "side": side,
                "model_version": mv}
    return {"pick_id": pick_id, "forecast_id": None, "revision": f"board:{mv or ''}:{x.get('graded_at') or ''}",
            "revision_src": "board", "side": side, "model_version": mv}


def _variant(x):
    """The offer's market variant as the feed named it: 'standard' / 'promo' / 'goblin' / 'demon' / 'alt' / another feed label."""
    ot = x.get("odds_type")
    if isinstance(ot, str) and ot:
        return ot.lower()
    return "alt" if x.get("alt") else "standard"


def _cl_ident(x):
    try:
        import closing_lines as cl
        return cl.ident(x)
    except Exception:
        return None


def _player_key(x):
    try:
        import closing_lines as cl
        return cl.norm(x.get("nick") or x.get("player")) or None
    except Exception:
        return None


# ------------------------------------------------------------------------------------------------ the usual line

def tile(inp):
    """The card's "Avg closing line" tile from its own inputs ({"ser", "mids", "closing"}), with the tile's own code
    (workspace_linehist.eligible_l10 - lc-4: the ONE function the card's tile and this usual line both call):
    {"avg", "n", "events": [hltv keys of the n games], "lines": [the closing line of each, same order], "dates", "excluded"}.
    inp["ineligible"] = _inel(store, x) (set by _tile_for: the same lookup the card's tile gets from tile_ineligible; the
    one-argument signature is kept)."""
    import closing_lines as cl
    import workspace_linehist as wl
    e = wl.eligible_l10(inp.get("ser") or [], inp.get("mids") or [], inp.get("closing") or [], stale=cl.is_stale,
                        ineligible=inp.get("ineligible"))
    return {"avg": e["avg"], "n": e["n"], "events": e["events"], "lines": e["lines"], "dates": e["dates"],
            "excluded": e["excluded"]}


# ------------------------------------------------------------------------------------------------ lc-3: eligibility (item 2)

def _tile_slugs(store, k):
    """Every name a tile game (an HLTV key) goes by in the pick log."""
    return store.slugs.get(k, set()) | {k.replace("hltv:", "hltv-")}


def _event_status(store, pid, slugs, x):
    """The worst settlement code of this player's pick-log rows for one prior event (this stat, maps and platform), or None
    (no pick-log row)."""
    if pid is None:
        return None
    best = None
    for sl in slugs:
        c = store.status.get((pid, sl, x.get("prop"), str(x.get("scope") or "12"), _book(x)))
        if c is not None and (best is None or _RANK[c] > _RANK[best]):
            best = c
    return best


def _inel(store, x):
    """lc-4: the eligibility lookup of one board row's tile games: hltv key -> "void" / "rescheduled" (INELIGIBLE) or None. Memory
    only (the folded pick log). The pass passes it to tile(); the card's tile gets the same function from tile_ineligible()."""
    pid = _pid(x.get("player_id"))

    def look(k):
        code = _event_status(store, pid, _tile_slugs(store, k), x)
        return code if code in INELIGIBLE else None
    return look


def tile_ineligible(x):
    """workspace_linehist.block (the card's tile, member path): the lookup of the LAST PUBLISHED pass's folded pick log for this row
    - a dict lookup, no I/O. None (flag off, no pass yet) = no settlement code for this row (workspace_linehist.sided still
    applies the lc-6 side rule while the flag is on)."""
    if not enabled() or not isinstance(x, dict):
        return None
    with _LOCK:
        store = _IDX.get("store")
    if store is None or (store.pids is not None and _pid(x.get("player_id")) not in store.pids):
        return None                                   # nothing checked for this player: the tile stays as before (no "eligible")
    return _inel(store, x)


def _u_dates(u, dates):
    """The usual line's prior-game range from its games' series dates ("first" / "last" = the as-of date of the block)."""
    ds = sorted(d for d in dates or () if isinstance(d, str) and len(d) >= 10)
    if ds:
        u.update(first=ds[0], last=ds[-1])
    return u


def _eligible_tile(store, x, t):
    """The usual line from the tile's games that are eligible. A live tile is already eligible (tile() leaves out the games this
    pass's pick log settled void or re-listed: settlement_code), so this returns exactly the tile's avg / n - the number the card's
    tile shows (one function, workspace_linehist.eligible_l10). A persisted baseline is re-checked against this pass's pick log: a
    game that became ineligible since is left out here too (the mean of the rest, rounded as the tile; >= MIN_EVENTS).
    -> (usual dict or None, events used, [(event, code) left out])."""
    pid = _pid(x.get("player_id"))
    events, lines, dates = list(t.get("events") or ()), t.get("lines"), list(t.get("dates") or ())
    keep, excluded = [], list(t.get("excluded") or ())
    for i, k in enumerate(events):
        code = _event_status(store, pid, _tile_slugs(store, k), x)
        if code in INELIGIBLE:
            excluded.append((k, code))
        else:
            keep.append(i)
    if len(keep) == len(events):
        if t["n"] < lu.MIN_EVENTS:
            return None, events, excluded
        return _u_dates({"usual": t["avg"], "n": t["n"]}, dates), events, excluded
    used = [events[i] for i in keep]
    if not isinstance(lines, (list, tuple)) or len(lines) != len(events) or len(keep) < lu.MIN_EVENTS:
        return None, used, excluded
    kl = [float(lines[i]) for i in keep]
    return (_u_dates({"usual": round(sum(kl) / len(kl), 2), "n": len(kl)}, [dates[i] for i in keep if i < len(dates)]),
            used, excluded)


PICK_QUOTE_MAX = 400           # lc-6: pick rows whose stored quote one pass reads (pick-log basis rows only; cached per fold)


def quote_category(q, book=None):
    """lc-6: the side category one stored forecast quote states (forecasts.quote, written by server.py with each forecast
    revision): its "over_available" / "under_available" - the adapter's own listed-sides flags on the graded board row
    (prizepicks.py / underdog.py), the flags closing_lines._offered writes a closing row's over_offered / under_offered from.
    A flag the quote does not carry as a boolean falls back to the pl-2 anchor record of the same offer (anchors.target
    over_offered / under_offered, when it is a boolean); otherwise that side is not established (None). Tri-state: never
    inferred from a payout or from what an older filter allowed. q: the parsed quote dict or its JSON text. book: the graded
    offer's platform (else the quote's anchors.target book); an Underdog one-side quote is unverified
    (workspace_linehist.book_category: Underdog's adapter keeps only active options)."""
    if isinstance(q, str):
        try:
            import json
            q = json.loads(q)
        except ValueError:
            q = None
    if not isinstance(q, dict):
        return lu.UNVERIFIED_SIDES
    tgt = ((q.get("anchors") or {}).get("target") if isinstance(q.get("anchors"), dict) else None) or {}
    tgt = tgt if isinstance(tgt, dict) else {}

    def flag(avail, offered):
        v = q.get(avail)
        if isinstance(v, bool):
            return v
        v = tgt.get(offered)
        return v if isinstance(v, bool) else None
    import workspace_linehist as wl
    return wl.book_category(book or tgt.get("book"),
                            lu.side_category(flag("over_available", "over_offered"), flag("under_available", "under_offered")))


def _pick_cats(store, rows, book=None):
    """lc-6: {pick row id: side category} for the pick-log basis lines `rows` ({"_rid", "line", "_st"}): the newest forecast of that
    pick logged before the event's start at the same line that has a stored board quote (forecasts.quote), read by pick_id
    (indexed, chunked, at most PICK_QUOTE_MAX new ids per call; cached on the fold). No quote -> not in the answer (unverified)."""
    want = {r["_rid"]: r for r in rows if isinstance(r.get("_rid"), int)}
    todo = [i for i in want if i not in store.qcat][:PICK_QUOTE_MAX]
    if todo:
        con, own = store.picks_con, False
        try:
            if con is None:
                import picklog
                if not Path(picklog.DB).exists():
                    raise LookupError("no pick log")
                con, own = picklog._read_db(), True
            if "quote" in {c[1] for c in con.execute("PRAGMA table_info(forecasts)")}:
                best = {}
                for i in range(0, len(todo), FC_CHUNK):
                    part = todo[i:i + FC_CHUNK]
                    for pk, logged, line, q in con.execute(
                            f"SELECT pick_id, logged_at, line, quote FROM forecasts WHERE pick_id IN ({','.join('?' * len(part))}) "
                            "AND quote IS NOT NULL ORDER BY id", part):
                        r, lg = want.get(pk), _ts(logged)
                        if r is None or lg is None or lg >= r["_st"] or _num(line) is None or float(line) != float(r["line"]):
                            continue
                        best[pk] = q                    # ascending id: the newest qualifying quote wins
                for pk in todo:
                    store.qcat[pk] = quote_category(best[pk], book) if pk in best else None
            else:
                store.qcat.update({pk: None for pk in todo})
        except (sqlite3.Error, LookupError):
            pass                                        # unreadable: nothing cached, the lines stay unverified this pass
        finally:
            if own and con is not None:
                con.close()
    return {i: store.qcat.get(i) for i in want}


LATE_MAX = 400                 # r5: old tile games whose pick-log rows one fold reads (the newest 10 games of each board row)
LATE_REREAD_S = 6 * 3600       # r5: past LATE_MAX known games, a game is read again once its last read is this old (rotation)
LATE_KEEP = 20000              # r5: old games whose last read is kept between folds (the oldest read is dropped first)
_LATE = {}                     # (pid, hltv key, prop, scope, book, line type) -> {"at", "slugs", "status": {status key: code}}
_LATE_CAP = [None]             # when the last fold reached LATE_MAX with a game still due (rotation from then on)


def _late_apply(store, k, hit):
    for sl in hit["slugs"]:
        store.slugs.setdefault(k, set()).add(sl)
        store.canon.setdefault(sl, k)
    for sk, code in hit["status"].items():
        if _RANK[code] > _RANK[store.status.get(sk, "open")]:
            store.status[sk] = code
        else:
            store.status.setdefault(sk, code)


def _late_fill(store, x, closing, now):
    """r5 (owner 2026-11-30: settlement corrections at any age): the fold reads the pick log of the last WINDOW_D days (re-read
    in full every FOLD_S, so a correction inside it is seen within FOLD_S whatever its age). A tile game that locked BEFORE that
    window would have no settlement and count as eligible; this reads exactly those games' slugs (closing_lines, indexed on
    ix_cl_player) and their pick-log rows (picks_match), folded into the same store.status the tile, the block and the card's
    lookup read. Bounded: at most LATE_MAX game reads per fold. Each read is kept (_LATE, at most LATE_KEEP games) and applied
    on later folds, so the cap never turns a read game back into an unread one; while at most LATE_MAX old games are known and
    no fold reached the cap within LATE_REREAD_S, every one is read again each fold (a correction is seen within FOLD_S); else
    the reads rotate - a game is read when never read or once its last read is LATE_REREAD_S old - so a correction to any of
    them is seen within LATE_REREAD_S plus the folds the rotation needs. late_games counts reads, kept reads applied, capped and unread games.
    Background pass only - the card path stays a dict lookup."""
    import workspace_linehist as wl
    cut = now - WINDOW_D * 86400
    pid = _pid(x.get("player_id"))
    if pid is None:
        return
    base = (x.get("prop"), str(x.get("scope") or "12"), _book(x), _line_type(x))
    old = []
    for c in closing[:60]:
        k, lk = wl._hltv_key(c.get("event_id")), _ts(c.get("lock_utc"))
        if k and lk is not None and lk < cut and (pid, k) + base not in store.late_done and k not in old:
            old.append(k)
    if not old:
        return
    # few old games known and no cap reached lately: every one is read each fold; else rotation (due = never read, or old read)
    every = len(_LATE) <= LATE_MAX and (_LATE_CAP[0] is None or now - _LATE_CAP[0] >= LATE_REREAD_S)
    todo = []
    for k in old:
        gk = (pid, k) + base
        store.late_done.add(gk)
        hit = _LATE.get(gk)
        due = hit is None or every or now - hit["at"] >= LATE_REREAD_S
        if due and store.late["games"] < LATE_MAX:
            store.late["games"] += 1
            todo.append(k)
            continue
        if due:
            store.late["capped"] += 1
            _LATE_CAP[0] = now
        if hit is not None:
            store.late["kept"] += 1
            _late_apply(store, k, hit)
        else:
            store.late["unread"] += 1                 # never read yet: counts as before r5 until its read (next folds)
    if not todo:
        return
    got = {k: {"at": now, "slugs": {k.replace("hltv:", "hltv-")}, "status": {}} for k in todo}
    try:
        import closing_lines as cl
        p = cl.db_path()
        if p.exists():
            import sqlite_ro
            ccon = sqlite_ro.ro_connect(p, timeout=5)  # escaped file URI (a '#' or '%' in the path)
            try:
                for eid, ms, ss in ccon.execute(
                        "SELECT event_id, match_slug, settle_slug FROM closing_lines WHERE player_key = ? AND prop = ? AND scope = ? "
                        "AND book = ? AND line_type = ? AND lock_utc < ? LIMIT 200",
                        (cl.norm(x.get("nick") or x.get("player")), base[0], base[1], base[2], base[3], _iso(cut).replace("Z", ""))):
                    k = _ekey(eid)
                    if k in got:
                        got[k]["slugs"].update(sl for sl in (ms, ss) if sl)
            finally:
                ccon.close()
        con, own = store.picks_con, False
        if con is None:
            import picklog
            if not Path(picklog.DB).exists():
                return
            con, own = picklog._read_db(), True
        try:
            have = {c[1] for c in con.execute("PRAGMA table_info(picks)")}
            cols = ("player_id, match_slug, prop, COALESCE(scope, '12'), COALESCE(book, 'underdog'), "
                    + ("status" if "status" in have else "NULL") + ", "
                    + ("json_extract(result, '$.schedule.decision'), json_array_length(json_extract(result, '$.schedule.relisted'))"
                       if "result" in have else "NULL, NULL"))
            by_slug = {sl: k for k, g in got.items() for sl in g["slugs"]}
            sl = sorted(by_slug)
            store.late["slugs"] += len(sl)
            for i in range(0, len(sl), 200):
                part = sl[i:i + 200]
                for rpid, slug, prop, scope, book, st, dec, reln in con.execute(
                        f"SELECT {cols} FROM picks WHERE match_slug IN ({','.join('?' * len(part))})", part):
                    if _pid(rpid) != pid or slug not in by_slug:
                        continue
                    store.late["rows"] += 1
                    sk, code = (pid, slug, prop, str(scope), book), settlement_code(st, dec, reln)
                    stt = got[by_slug[slug]]["status"]
                    if _RANK[code] > _RANK[stt.get(sk, "open")]:
                        stt[sk] = code
                    else:
                        stt.setdefault(sk, code)
        finally:
            if own:
                con.close()
    except sqlite3.Error:
        for k in todo:                                # unreadable: the kept read (if any) stands this fold
            hit = _LATE.get((pid, k) + base)
            if hit is not None:
                _late_apply(store, k, hit)
        return
    for k, g in got.items():
        _LATE[(pid, k) + base] = g
        _late_apply(store, k, g)
    if len(_LATE) > LATE_KEEP:
        for gk in sorted(_LATE, key=lambda q: _LATE[q]["at"])[:len(_LATE) - LATE_KEEP]:
            del _LATE[gk]


def _canon(store, s):
    """One prior event's ONE name (lc-4 item 7): the HLTV key closing_lines.db joins to that slug, else the slug's own HLTV key
    ('hltv-123' -> 'hltv:123'), else the slug. Two slugs of one match (a slug switch, match vs settle slug) count once."""
    return store.canon.get(s) or _ekey(s)


def _prior_for(store, x, t, now):
    """(u, basis, prior slug sets, info) for one board row from its tile t (tile() or a validated baseline). u None = no block.
    info = {"events": the prior events counted, "excluded": [(event, code)] left out as ineligible, "n_prior": the number of
    DISTINCT eligible prior games behind this row (the tile's games, or the pick-log basis's scored events; item 7)}."""
    info = {"events": [], "excluded": [], "n_prior": None}
    if not lu.is_standard(_line_type(x)) or t is None or t["n"] is None:
        return None, None, None, info
    if t["n"] >= lu.MIN_EVENTS:
        u, used, excl = _eligible_tile(store, x, t)
        info.update(events=used, excluded=excl, n_prior=len(used))
        if u is None:
            return None, None, None, info
        return u, "closing_tile", [_tile_slugs(store, k) for k in used], info
    if t["n"] > 0:
        info.update(excluded=list(t.get("excluded") or ()), n_prior=t["n"])
        return None, None, None, info                 # the card shows a 1-2 game tile: never a second number beside it
    info["excluded"] = list(t.get("excluded") or ())
    pid = _pid(x.get("player_id"))
    if pid is None:
        return None, None, None, info
    al = _aliases(x)
    slugs_now = {s for s in (x.get("settle_slug"), x.get("match_slug")) if s}
    pl = store.pick_lines.get((pid, x.get("prop"), str(x.get("scope") or "12"), _book(x), _line_type(x))) or {}
    per = {}                                          # one entry per prior EVENT (canonical name), all its slugs
    for s, (lg, st, line, rid) in pl.items():
        ev = _canon(store, s)
        if s in slugs_now or _ekey(s) in al or ev in al:
            continue
        g = per.setdefault(ev, {"slugs": set(), "best": None})
        g["slugs"].add(s)
        if g["best"] is None or lg > g["best"][0]:
            g["best"] = (lg, st, line, rid)
    rows = []
    for ev, g in per.items():
        lg, st, line, rid = g["best"]
        code = _event_status(store, pid, g["slugs"], x)
        if code != "played":                          # the pick-log basis has no HLTV proof of play: a scored result is it
            if st < now:
                info["excluded"].append((ev, code or "open"))
            continue
        rows.append({"event": ev, "start": _iso(st), "line": line, "seen": _iso(lg), "line_type": "standard", "_slugs": g["slugs"],
                     "_rid": rid, "_st": st})
    # lc-6: a usual line only from prior lines of this offer's side category. A pick-log line's sides come from its OWN stored
    # record: the board quote saved with that pick's forecast revision (quote_category: forecasts.quote over_available /
    # under_available, logged before the event's start at the same line). A line with no such quote is unverified_sides and never
    # counts (kept as stored).
    cats = _pick_cats(store, rows, _book(x))
    for r in rows:
        r["category"] = cats.get(r["_rid"])
    cat, kept = _offer_category(x), []
    for r in rows:
        why = lu.side_exclusion(cat, r.get("category"))
        if why:
            if r["start"] < _iso(now):
                info["excluded"].append((r["event"], why))
            continue
        kept.append(r)
    rows = kept
    info["n_prior"] = sum(1 for r in rows if r["start"] < _iso(now))
    u = lu.usual(rows, now=_iso(now))
    if not u:
        return None, None, None, info
    used = sorted((r for r in rows if r["start"] < _iso(now)), key=lambda r: r["start"])[-lu.MAX_EVENTS:]
    info["events"] = [r["event"] for r in used]
    return u, "pick_log", [set(r["_slugs"]) for r in used], info


# ------------------------------------------------------------------------------------------------ lc-3: persisted baselines (item 3)
#
# Why coverage fell (prod 2026-11-29: with_usual 175 -> 67 between the 19:02Z and 19:06Z passes, and again 176 -> 85 between
# 21:19Z and 21:23Z, both in one process - the second pass carried 104 / 91 rows from the first): the pass reads the card's HLTV
# year with peek=True (never an HLTV read from this thread) and that cache entry (ws_hist) lives HISTORY_TTL = 600 s. The board's
# hits fill reads the year once per new or moved row and keeps rows whose line did not move, so after a (re)start every row is
# warm for ~10 minutes, then only rows whose card a member opened (or whose line moved) are warm again. Every other row was
# "series not cached": its last same-line answer was carried with no age limit (series_not_cached_carried) or it had none.
# The fix keeps the tile's inputs per like-for-like key, persisted, re-validated each pass without the series.

def _bkey(x):
    """The like-for-like key of a tile baseline: platform, line type, player, stat, maps and the current event (the tile's prior
    games are the ones before this event)."""
    who = _pid(x.get("player_id"))
    return "|".join(str(v) for v in ("cs2", _book(x), _line_type(x), who if who is not None else _norm(x.get("nick") or x.get("player")),
                                     x.get("prop"), str(x.get("scope") or "12"), _event(x)))


def _who(x):
    return _norm(x.get("nick") or x.get("player")), _norm(x.get("team_name") or x.get("team"))


def _mids10(inp):
    import workspace_linehist as wl
    return [wl._hltv_key(m) for m in (inp.get("mids") or [])[:10] if wl._hltv_key(m)]


def _closing_fp(rows, mids):
    """The tile's closing rows (every row of the tile's last 10 games, in read order) as a short fingerprint."""
    import hashlib
    import workspace_linehist as wl
    want = set(mids)
    sel = [(wl._hltv_key(c.get("event_id")), c.get("line"), c.get("last_seen_at"), c.get("lock_utc")) for c in rows or ()
           if wl._hltv_key(c.get("event_id")) in want]
    return hashlib.sha1(repr(sel).encode()).hexdigest()[:20]


def _newest_day(rec):
    d = str(rec.get("newest") or "")[:10]
    return _ts(d) if len(d) == 10 else None


OTHERS_MAX = 400               # lc-4: prior events outside the tile kept per baseline (newest first)


def _others(store, x, closing, mids, now):
    """lc-4 (item 8): the prior events this player had when the tile was read live but that are NOT among its 10 games - closing
    rows of other matches (a forfeit, a game HLTV has not listed, a game older than the window) and pick-log events not mapped to
    a tile game. Only an event outside this set is a NEWER event later (the lc-3 rule re-fired on these on every cold pass, so a
    recomputed baseline was dropped again at once). -> (sorted names, [(name, its lock / start time)] newest first)."""
    import workspace_linehist as wl
    al, slugs_now = _aliases(x), {s for s in (x.get("settle_slug"), x.get("match_slug")) if s}
    have = {}
    for c in closing or ():
        k, lk = wl._hltv_key(c.get("event_id")), _ts(c.get("lock_utc"))
        if k and k not in mids and k not in al and lk is not None and lk < now:
            have[k] = max(have.get(k, 0), lk)
    pid = _pid(x.get("player_id"))
    mapped = set().union(*(_tile_slugs(store, k) for k in mids)) if mids else set()
    for sl, st in ((store.starts.get(pid) or {}).items() if pid is not None else ()):
        if sl in slugs_now or _ekey(sl) in al or sl in mapped or _canon(store, sl) in mids or st >= now:
            continue
        have["pick:" + sl] = max(have.get("pick:" + sl, 0), st)
    top = sorted(have.items(), key=lambda kv: kv[1], reverse=True)[:OTHERS_MAX]
    return sorted(k for k, _ in top), top


def _base_new(store, x, inp, t, now):
    ser = inp.get("ser") or []
    nick, team = _who(x)
    mids = _mids10(inp)
    others, top = _others(store, x, inp.get("closing"), set(mids), now)
    newest = (ser[0] or {}).get("date") if ser else None
    day = _ts(str(newest)[:10]) if newest and len(str(newest)) >= 10 else None
    return {"rule": "lc-4", "others": others, "dates": list(t.get("dates") or ()),
            "excluded": [list(e) for e in t.get("excluded") or ()],
            "recheck": bool(day is not None and any(v >= day for _, v in top)),
            "bkey": _bkey(x), "event": _event(x), "player_id": _pid(x.get("player_id")), "nick": nick, "team": team,
            "book": _book(x), "line_type": _line_type(x), "prop": x.get("prop"), "scope": str(x.get("scope") or "12"),
            "avg": t["avg"], "n": t["n"], "events": list(t["events"]), "lines": list(t.get("lines") or ()),
            "mids": mids, "newest": (ser[0] or {}).get("date") if ser else None,
            "closing_fp": _closing_fp(inp.get("closing"), mids),
            "closing_max_lock": max((c.get("lock_utc") or "" for c in inp.get("closing") or ()), default="") or None,
            "pick_max_start": _iso(max((st for st in (store.starts.get(_pid(x.get("player_id"))) or {}).values() if st < now),
                                       default=None)),
            "elig": {k: _event_status(store, _pid(x.get("player_id")), _tile_slugs(store, k), x)
                     for k in list(t["events"]) + [e[0] for e in t.get("excluded") or ()]},
            "category": _offer_category(x),           # lc-6: the offer's side category the tile was computed for
            "computed_at": _iso(now), "confirmed_at": _iso(now), "source": "hltv_year_cache + closing_lines.rows_for"}


_BASE_SAME = ("avg", "n", "events", "lines", "mids", "newest", "closing_fp", "closing_max_lock", "pick_max_start", "elig", "nick", "team",
              "player_id", "others", "dates", "excluded", "category")


def _base_put(store, x, inp, t, now, pending):
    """A live tile (series cached): keep it as this key's baseline. A new or changed baseline is appended; an unchanged one is
    re-confirmed in memory, and appended again only when its stored confirmation is half of BASELINE_MAX_S old (bounded writes)."""
    rec = _base_new(store, x, inp, t, now)
    old = _BASE["rows"].get(rec["bkey"])
    if old is not None and all(old.get(f) == rec.get(f) for f in _BASE_SAME):
        rec["computed_at"] = old.get("computed_at") or rec["computed_at"]
        rec["_stored_confirmed"] = old.get("_stored_confirmed")
        rec.update({f: old[f] for f in _BASE_SAME if f in old})     # mem-1223: equal values, and already shared with the other lines
        _BASE["rows"][rec["bkey"]] = rec
        if now - (_ts(old.get("_stored_confirmed")) or 0) < BASELINE_MAX_S / 2:
            return rec
    rec["_stored_confirmed"] = rec["confirmed_at"]
    _BASE["rows"][rec["bkey"]] = rec
    pending.append(("valid", None, rec))
    return rec


def _base_check(store, rec, x, rows, now):
    """None = this baseline still describes the tile the card would show; else the invalidation reason (BASE_REASONS):
    expired             its last live confirmation is older than BASELINE_MAX_S;
    identity_changed    the board row's player id, name, team, platform, line type, stat or maps differ from the baseline's;
    tile_rows_changed   the closing rows of its 10 games differ (a new, relinked or corrected closing row);
    newer_event         a prior event of this player not among its games: a closing row locked after the newest one it saw or
                        on / after its newest game's day, or a pick-log event that started after the newest one it saw or from
                        the day after its newest game;
    settlement_changed  one of its games moved in or out of eligibility (settled void or re-listed since; open -> played is not
                        a change);
    sides_changed       lc-6: the offer's side category differs from the one the baseline was computed for, or (a baseline stored
                        before lc-6, no category) one of its counted games' closing rows is of another / an unestablished category."""
    if now - (_ts(rec.get("confirmed_at")) or 0) > BASELINE_MAX_S:
        return "expired"
    nick, team = _who(x)
    if (rec.get("player_id") != _pid(x.get("player_id")) or rec.get("nick") != nick or rec.get("team") != team
            or rec.get("book") != _book(x) or rec.get("line_type") != _line_type(x) or rec.get("prop") != x.get("prop")
            or rec.get("scope") != str(x.get("scope") or "12")):
        return "identity_changed"
    if _closing_fp(rows, rec.get("mids") or []) != rec.get("closing_fp"):
        return "tile_rows_changed"
    if _sides_moved(rec, x, rows):
        return "sides_changed"
    import workspace_linehist as wl
    day, mids, al = _newest_day(rec), set(rec.get("mids") or ()), _aliases(x)
    if rec.get("rule") == "lc-4":                     # lc-4: newer = a prior event it did not have when read live
        others, now_others = set(rec.get("others") or ()), _others(store, x, rows, mids, now)[0]
        if any(o not in others for o in now_others):
            return "newer_event"
        return _settlement_moved(store, rec, x)
    known = _ts(rec.get("closing_max_lock"))
    for c in rows or ():
        k, lk = wl._hltv_key(c.get("event_id")), _ts(c.get("lock_utc"))
        if not k or k in mids or k in al or lk is None or lk >= now:
            continue
        if known is None or lk > known or (day is not None and lk >= day):   # written since, or after its newest game
            return "newer_event"
    pid = _pid(x.get("player_id"))
    slugs_now = {s for s in (x.get("settle_slug"), x.get("match_slug")) if s}
    mapped = set().union(*(_tile_slugs(store, k) for k in mids)) if mids else set()
    known_pick = _ts(rec.get("pick_max_start"))
    for sl, st in ((store.starts.get(pid) or {}).items() if pid is not None else ()):
        if sl in slugs_now or _ekey(sl) in al or sl in mapped or st >= now:
            continue
        if known_pick is None or st > known_pick or (day is not None and st >= day + 86400):
            return "newer_event"                      # started since it was computed, or the day after its newest game
    return _settlement_moved(store, rec, x)


def _offer_category(x):
    import workspace_linehist as wl
    return wl.offer_category(x)


def _sides_moved(rec, x, rows):
    """lc-6: True when this baseline no longer describes the side rule's tile: another offer category, or a counted game whose
    closing row (the tile's own first usable row of that match) fails the side rule for this offer."""
    import workspace_linehist as wl
    if rec.get("category") is not None and rec["category"] != _offer_category(x):
        return True
    look = wl.side_lookup(x, rows, _closing_stale)
    return any(look(k) for k in rec.get("events") or ())


def _settlement_moved(store, rec, x):
    pid = _pid(x.get("player_id"))
    for k, code in (rec.get("elig") or {}).items():   # in / out of the usual line, not the raw code (open -> played is no change)
        if (_event_status(store, pid, _tile_slugs(store, k), x) in INELIGIBLE) != (code in INELIGIBLE):
            return "settlement_changed"
    return None


def _base_load():
    """Background thread, once per process (and per database): the latest baseline row of each key among the newest BASE_SCAN
    rows; an invalidated one is not loaded."""
    p = db_path()
    if _BASE["loaded"] == str(p):
        return
    _BASE["loaded"] = str(p)
    if not p.exists():
        return
    import json
    n = 0
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        top = con.execute("SELECT COALESCE(MAX(id), 0) FROM line_usual_baseline").fetchone()[0]
        for status, body in con.execute(
                "SELECT status, body FROM line_usual_baseline WHERE id IN (SELECT MAX(id) FROM line_usual_baseline WHERE id > ? "
                "GROUP BY bkey)", (top - BASE_SCAN,)):
            if status != "valid":
                continue
            rec = json.loads(body)                    # its age is checked by each pass (_base_check: expired)
            rec["_stored_confirmed"] = rec.get("confirmed_at")
            _BASE["rows"].setdefault(rec["bkey"], rec)
            n += 1
    except (sqlite3.Error, ValueError, KeyError):
        pass                                          # a store from before lc-3 (no table yet): nothing to reload
    finally:
        con.close()
    _base_share()
    _BASE["stats"]["loaded"] = n


def _base_share():
    """One player's lines have the same games, days and fingerprints: equal parts are kept once (they are never written to)."""
    import spent
    spent.equal(list(_BASE["rows"].values()), (), _BASE_SAME)


def _base_write(pending, now):
    """Append the pass's new / re-confirmed / invalidated baselines (one transaction)."""
    if not pending:
        return 0
    import json
    con = _connect()
    try:
        con.executemany("INSERT INTO line_usual_baseline (version, bkey, status, reason, computed_at, at, body) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        [(VERSION, r["bkey"], st, why, r.get("computed_at"), _iso(now),
                          json.dumps({k: v for k, v in r.items() if not k.startswith("_")}, sort_keys=True, separators=(",", ":")))
                         for st, why, r in pending])
        con.commit()
        return len(pending)
    finally:
        con.close()


def _tile_for(store, x, inp, now, pending):
    """(tile, src, detail): src "series" (the card's cached year, live), "baseline" (the persisted tile, re-validated against this
    pass's closing rows and pick log), "unknown" (no usable answer: detail says why) or "n/a" (not a standard line).
    inp: hist_fn's answer - {"ser", "mids", "closing"} live, {"cold": True, "closing": rows} when the year is not cached, None
    when nothing could be read."""
    if not lu.is_standard(_line_type(x)):
        return None, "n/a", None
    if isinstance(inp, dict) and isinstance(inp.get("closing"), list):
        _late_fill(store, x, inp["closing"], now)     # r5: a tile game older than the fold window still gets its settlement
    if inp is not None and not inp.get("cold"):
        import workspace_linehist as wl              # lc-6: settlement first, then the side category (the card's own lookup)
        t = tile(dict(inp, ineligible=wl.sided(x, inp.get("closing") or [], _inel(store, x), stale=_closing_stale)))
        if t["n"] is not None:
            _base_put(store, x, inp, t, now, pending)
        return t, "series", None
    rec = _BASE["rows"].get(_bkey(x))
    if rec is None:
        return None, "unknown", "series_not_cached"
    if inp is None or not isinstance(inp.get("closing"), list):
        return None, "unknown", "series_not_cached"   # nothing to re-validate against: not served, not invalidated
    why = _base_check(store, rec, x, inp["closing"], now)
    if why:
        _BASE["rows"].pop(rec["bkey"], None)
        pending.append(("invalidated", why, rec))
        _BASE["stats"][why] = _BASE["stats"].get(why, 0) + 1
        return None, "unknown", "baseline_" + why
    return {"avg": rec["avg"], "n": rec["n"], "events": list(rec["events"]), "lines": list(rec.get("lines") or ()),
            "dates": list(rec.get("dates") or ()), "excluded": [tuple(e) for e in rec.get("excluded") or ()],
            "baseline_at": rec.get("confirmed_at"), "_rec": rec}, "baseline", None


def _ctx(store, x, prior, now):
    """Everything facts() needs, as plain scalars (kept in memory for the pass; a few hundred bytes per row)."""
    pid, prop, scope = _pid(x.get("player_id")), x.get("prop"), str(x.get("scope") or "12")
    tonight = store.ev.get((pid, x.get("settle_slug"))) or store.ev.get((pid, x.get("match_slug"))) or (None, None, None, None)
    pts = []
    for slugs in prior or ():
        f = next((store.ev[(pid, s)] for s in sorted(slugs) if (pid, s) in store.ev), None)
        pts.append(f[1] if f else None)
    al, slugs_now = _aliases(x), {s for s in (x.get("settle_slug"), x.get("match_slug")) if s}
    outs = sorted(((st, v) for s, (st, v) in (store.outcome.get((pid, prop, scope)) or {}).items()
                   if s not in slugs_now and _ekey(s) not in al and st < now), reverse=True)[:FORM_N]
    return {"prop": prop, "team": tonight[2] or x.get("team_name") or x.get("team"), "p_team": tonight[1], "p_team_at": tonight[3],
            "prior_p_team": pts, "form": [v for _, v in outs], "form_from": outs[-1][0] if outs else None,
            "form_to": outs[0][0] if outs else None}


def facts(ctx, u):
    """Weight-0 reason facts (line_usual Fact dicts) for one row against the usual block u. Definite, dated numbers only."""
    out = []
    pts = [p for p in ctx.get("prior_p_team") or () if _num(p) is not None]
    t = _num(ctx.get("p_team"))
    if t is not None and len(pts) >= lu.MIN_EVENTS and ctx.get("p_team_at"):
        m = statistics.median(pts)
        if abs(t - m) >= P_TEAM_DIFF:
            team = ctx.get("team") or "Team"
            out.append({"code": "favourite_more" if t > m else "underdog_more",
                        "text": f"{team} win chance for this match {t * 100:.1f}% vs a median of {m * 100:.1f}% in "
                                f"{len(pts)} of the matches behind the usual line (market price)",
                        "source": "market price", "as_of": ctx.get("p_team_at"), "used": False})
    form = ctx.get("form") or []
    if len(form) >= lu.MIN_EVENTS and u:
        avg = round(sum(form) / len(form), 1)
        mv = lu.moved(avg, u)
        if mv:
            unit = UNIT.get(ctx.get("prop"), ctx.get("prop") or "")
            out.append({"code": "form_up" if mv == "above" else "form_down",
                        "text": f"Averaged {avg:g} {unit} over the last {len(form)} matches ({_day(ctx['form_from'])} to "
                                f"{_day(ctx['form_to'])}, HLTV) vs the usual line {u['usual']:g}",
                        "source": "HLTV results", "as_of": _iso(ctx["form_to"]), "used": False})
    return out


def _hedge():
    try:
        import card_grade_inputs
        return card_grade_inputs.HEDGE
    except Exception:
        return re.compile(r"\b(unconfirmed|may|likely|pending|unknown|questionable|doubtful|probable|day[-_ ]to[-_ ]day|"
                          r"uncertain|not validated|no bet|not available|yet)\b", re.I)


def headline(b, unit=""):
    """The member sentence for a moved block (neutral wording; the pick-log basis names its own sample)."""
    if not b or not b.get("dir"):
        return None
    if b.get("basis") == "pick_log":
        return (f"Line {b['line']:g} is {abs(b['gap']):g}{(' ' + unit) if unit else ''} {b['dir']} usual {b['usual']:g} "
                f"(avg of the last {b['n']} lines before start)")
    return lu.headline(b, unit=unit)


# ------------------------------------------------------------------------------------------------ the pass

def _no_usual_reason(store, x, t, info=None):
    """Why a board row has no usual line at this pass: (one of COVERAGE_REASONS, detail or None) (the coverage buckets, admin only)."""
    if not lu.is_standard(_line_type(x)) or _variant(x) not in STANDARD_VARIANTS:
        return "alternate_line", None
    if str(x.get("scope") or "12") not in SUPPORTED_SCOPES:
        return "unsupported_period", None
    if _cl_ident(x) is None:
        return "identity_unresolved", None
    if t is None or t["n"] is None:
        return "no_history_source", None              # the tile's games and its closing rows did not line up exactly
    excl = bool((info or {}).get("excluded"))
    if 0 < t["n"] < lu.MIN_EVENTS:
        return "fewer_than_3_events", ("after_ineligible_excluded" if excl else None)
    if t["n"] >= lu.MIN_EVENTS:
        return "fewer_than_3_events", ("after_ineligible_excluded" if excl else None)
    if _pid(x.get("player_id")) is None:
        return "identity_unresolved", None            # the pick-log basis needs the player id
    return "fewer_than_3_events", ("after_ineligible_excluded" if excl else None)


COV_DETAIL = ("series_not_cached", "series_not_cached_carried", "read_failed", "after_ineligible_excluded") + tuple(
    "baseline_" + r for r in BASE_REASONS)


def _cov_new():
    return {"lines_seen": 0, "standard_seen": 0, "with_usual": 0, "moved_above": 0, "moved_below": 0, "explained": 0,
            "unexplained": 0, "without_usual": {r: 0 for r in COVERAGE_REASONS},
            "detail": {d: 0 for d in COV_DETAIL},
            # lc-3: where each usual line's tile came from (with_usual = series + baseline; never a manufactured row)
            "with_usual_by_source": {"series": 0, "baseline": 0},
            "with_usual_by_basis": {"closing_tile": 0, "pick_log": 0},
            "ineligible_events_excluded": {c: 0 for c in INELIGIBLE + ("open",) + lu.SIDE_EXCLUSIONS},
            # lc-6: the board's standard lines by their own side category (the usual line counts only prior closings of it)
            "lines_by_side_category": {c: 0 for c in lu.SIDE_CATEGORIES},
            "usual_differs_from_tile": 0}


def _cov_total(cov):
    tot = _cov_new()
    for cb in cov.values():
        for k, v in cb.items():
            if k == "keys":                           # lc-4: per-book key counts (totalled by _keys_total: unique, not summed)
                continue
            if isinstance(v, dict):
                for a, n in v.items():
                    tot[k][a] = tot[k].get(a, 0) + n
            else:
                tot[k] += v
    return tot


def _keys_total(cov, players, keys):
    """Item 7, all platforms: unique players with a standard board line, unique like-for-like keys (player, stat, maps, platform,
    standard line), and each key's DISTINCT eligible prior games (events - never closing rows, revisions, books or markets) as a
    distribution; not_read = no HLTV year and no valid baseline at this pass (never counted as 0 games)."""
    dist = {"0": 0, "1": 0, "2": 0, "3+": 0, "not_read": 0}
    for bk in keys:
        for d, n in cov[bk]["keys"]["prior_games"].items():
            dist[d] += n
    return {"players": len(set().union(*players.values())) if players else 0, "keys": sum(len(k) for k in keys.values()),
            "prior_games": dist, "qualifying_keys": sum(cov[bk]["keys"]["qualifying_keys"] for bk in keys),
            "rule": "per key: the number of distinct prior games behind its usual line (the tile's eligible games, one per HLTV match; "
                    "or the pick-log basis's scored events, one per match whatever its slugs); a key qualifies with >= 3 "
                    "(lu.MIN_EVENTS, unchanged) and a usual line on the board."}


def _games_seen(acc, inp, t):
    """Item 7 evidence: closing rows of the games the tile counted vs those games (several rows of one match count once)."""
    import workspace_linehist as wl
    ev = set((t or {}).get("events") or ())
    acc["closing_rows_of_counted_games"] += sum(1 for c in inp.get("closing") or () if wl._hltv_key(c.get("event_id")) in ev)
    acc["distinct_games_counted"] += len(ev)


def refresh(rows_by_book, now=None, picks_con=None, closing_path=None, write=True, hist_fn=None, seen=None, warm_fn=None):
    """One pass over the current board rows ({book: [row, ...]}). hist_fn(x) -> the card's tile inputs {"ser", "mids", "closing"}
    with no HLTV read, {"cold": True, "closing": rows} when the series is not cached (workspace_api.line_usual_inputs), or None.
    seen: {book: build time of the shared board copy read} (the offer's observed time). warm_fn(x) (lc-4 item 8) -> the same inputs
    read through the card's shared HLTV-year path (workspace_api.line_usual_inputs(warm=True)): called for a row left with no
    usual-line answer (cold year, no valid baseline - e.g. one just invalidated) and, hourly, for a baseline that has a prior event
    newer than its newest tile game; bounded per pass (RECOMPUTE_MAX reads, RECOMPUTE_S), retried after RETRY_S. Writes the side
    store FIRST and publishes
    the index only when that succeeded (card and store never part). Returns the pass stats (with this pass's coverage). Never a
    grade input."""
    now = time.time() if now is None else now
    t0, c0 = time.perf_counter(), time.process_time()
    if write:
        try:
            _base_load()                              # lc-3: the persisted baselines and coverage, once per process
            _cov_load()
        except Exception:
            traceback.print_exc()
    pids = {_pid(x.get("player_id")) for rows in (rows_by_book or {}).values() for x in rows or () if isinstance(x, dict)}
    store = _fold(now, picks_con, closing_path, pids - {None})
    t_read = time.perf_counter() - t0
    with _LOCK:
        prev = _IDX["rows"]
    pre, carried, gone, unknown, pending = [], {}, [], 0, []
    cov = {bk: _cov_new() for bk in (rows_by_book or {})}
    rc = {"due": 0, "attempted": 0, "recovered": 0, "recovered_with_usual": 0, "read_failed": 0, "rechecked": 0,
          "capped": 0, "still_pending": 0, "recheck_reads": 0}
    rc_t0 = time.perf_counter()
    keys = {bk: {} for bk in (rows_by_book or {})}    # item 7: like-for-like key -> distinct eligible prior games (max over its lines)
    players = {bk: set() for bk in (rows_by_book or {})}
    games_seen = {"closing_rows_of_counted_games": 0, "distinct_games_counted": 0}
    recovered_rows = set()

    def warm(x, src, t):
        """One bounded warm read for a row that needs it (item 8). -> live inputs or None."""
        if warm_fn is None:
            return None
        bk_ = _bkey(x)
        last = _RC["last_try"].get(bk_)
        if src == "unknown":
            due = last is None or now - last >= RETRY_S
        elif src == "baseline":
            due = bool(((t or {}).get("_rec") or {}).get("recheck")) and (last is None or now - last >= RECHECK_S)
        else:
            return None
        if not due:
            return None
        rc["due"] += 1
        if (rc["attempted"] - rc["recheck_reads"] >= RECOMPUTE_MAX or time.perf_counter() - rc_t0 >= RECOMPUTE_S
                or (src == "baseline" and rc["recheck_reads"] >= RECHECK_MAX)):
            rc["capped"] += 1
            return None
        rc["attempted"] += 1
        rc["recheck_reads"] += int(src == "baseline")
        _RC["last_try"][bk_] = now
        try:
            w = warm_fn(x)
        except Exception:
            w = None
        if not isinstance(w, dict) or w.get("cold"):
            rc["read_failed"] += 1
            return None
        return w

    def bump(c, reason, detail=None):
        c["without_usual"][reason] += 1
        if detail:
            c["detail"][detail] = c["detail"].get(detail, 0) + 1
    for bk, rows in (rows_by_book or {}).items():
        c = cov[bk]
        for x in rows or ():
            if not isinstance(x, dict):
                continue
            c["lines_seen"] += 1
            x = x if x.get("book") else dict(x, book=bk)
            std = lu.is_standard(_line_type(x)) and _variant(x) in STANDARD_VARIANTS
            c["standard_seen"] += int(std)
            if std:
                cat_ = _offer_category(x)
                c["lines_by_side_category"][cat_] = c["lines_by_side_category"].get(cat_, 0) + 1
            if _num(x.get("line")) is None or x.get("id") is None:
                bump(c, "stale_or_missing_price" if std else "alternate_line")
                continue
            t, src, why, failed, info = None, None, None, False, {"events": [], "excluded": []}
            try:
                if store.pids is not None and _pid(x.get("player_id")) not in store.pids and x.get("player_id") is not None:
                    raise LookupError("player not in this build of the bulk reads")
                inp = hist_fn(x) if hist_fn else None
                t, src, why = _tile_for(store, x, inp, now, pending)
                w = warm(x, src, t) if src in ("unknown", "baseline") else None
                if w is not None:                     # lc-4 item 8: the recompute (a live tile now; stored as its baseline)
                    was = "recovered" if src == "unknown" else "rechecked"
                    inp = w
                    t, src, why = _tile_for(store, x, w, now, pending)
                    rc[was] += 1
                    if was == "recovered":
                        recovered_rows.add(id(x))
                if src == "series" and isinstance(inp, dict):
                    _games_seen(games_seen, inp, t)
                if src == "unknown":
                    u = "unknown"
                else:
                    u, basis, prior, info = _prior_for(store, x, t, now)
            except Exception:
                u, failed = "unknown", True           # a failed read is not an answer: the last one stands (same line)
            k = (_book(x), str(x["id"]))
            if std:
                players[bk].add(_pid(x.get("player_id")) or _norm(x.get("nick") or x.get("player")))
                kk = _side_key(x)
                n_prior = None if u == "unknown" else info.get("n_prior")
                if kk not in keys[bk] or (n_prior is not None and (keys[bk][kk] is None or n_prior > keys[bk][kk])):
                    keys[bk][kk] = n_prior
            for _, code in info["excluded"]:
                c["ineligible_events_excluded"][code] = c["ineligible_events_excluded"].get(code, 0) + 1
            if u == "unknown":                        # no live series and no valid baseline: nothing new, nothing written
                unknown += 1
                rc["still_pending"] += 1
                e = prev.get(k) if failed else None
                if e and e["line"] == float(x["line"]):
                    carried[k] = e
                bump(c, "no_history_source", "read_failed" if failed else (why or "series_not_cached"))
                continue
            if u:
                meta = {"src": src,
                        "baseline_at": (t or {}).get("baseline_at") if src == "baseline" else _iso(now),
                        "baseline_src": src, "events": info["events"], "excluded": info["excluded"],
                        "tile": ((t or {}).get("avg"), (t or {}).get("n"))}
                pre.append((x, u, basis, prior, meta))
                continue
            if lu.is_standard(_line_type(x)):
                gone.append(x)                        # no usual line now: a row only if this line had one before
            try:
                reason, det = _no_usual_reason(store, x, t, info)
                bump(c, reason, det)
            except Exception:
                bump(c, "no_history_source", "read_failed")
    for k, e in prev.items():                         # a book with no fresh board copy at this pass: its entries stand
        if k[0] not in (rows_by_book or {}):
            carried[k] = e
    slate = {}
    for x, u, _, _, _ in pre:
        slate.setdefault((_event(x), _book(x)), {})[str(x["id"])] = (float(x["line"]) - u["usual"]) / max(abs(u["usual"]), 1.0)
    fc, picks_of = None, {}
    if write:                                         # the forecast revision of each line written (side store only)
        picks_of = {id(x): _pick_of(store, x) for x in [p[0] for p in pre] + gone}
        try:
            fc = _read_forecasts([p[0] for p in picks_of.values() if p], now, picks_con)
        except Exception:
            fc = None
    out, side, stamp, seen = dict(carried), [], _iso(now), seen or {}
    for x, u, basis, prior, meta in pre:
        ek = (_event(x), _book(x))
        peers = [g for rid, g in slate.get(ek, {}).items() if rid != str(x["id"])]
        b = lu.block(float(x["line"]), u, facts(_ctx(store, x, prior, now), u), peers, basis=basis, hedge=_hedge())
        c = cov.setdefault(_book(x), _cov_new())
        if b is None:
            c["without_usual"]["no_history_source"] += 1
            continue
        c["with_usual"] += 1
        c.setdefault("_q", set()).add(_side_key(x))
        if id(x) in recovered_rows:
            rc["recovered_with_usual"] += 1
        c["with_usual_by_source"][meta["src"]] = c["with_usual_by_source"].get(meta["src"], 0) + 1
        c["with_usual_by_basis"][basis] = c["with_usual_by_basis"].get(basis, 0) + 1
        if basis == "closing_tile" and (u["usual"], u["n"]) != meta["tile"]:
            c["usual_differs_from_tile"] += 1         # lc-4 safety net: 0 on the normal path (one eligible baseline, eligible_l10)
        if b.get("dir"):
            c["moved_" + b["dir"]] += 1
            c["explained" if b.get("explained") else "unexplained"] += 1
        out[(_book(x), str(x["id"]))] = {"line": float(x["line"]), "block": b, "src": meta["src"], "baseline_at": meta["baseline_at"]}
        if write:
            side.append(_side_row(x, b, stamp, revision(x, picks_of.get(id(x)), fc), seen.get(_book(x)), meta))
    if write:
        for x in gone:
            side.append(dict(_side_row(x, None, stamp, revision(x, picks_of.get(id(x)), fc), seen.get(_book(x))),
                             only_if_exists=True))
    written = 0
    if write and side:
        try:
            written = _write(side)
        except Exception:
            traceback.print_exc()
            return {"version": VERSION, "at": stamp, "error": "side store write failed: index kept"}
    for bk_, r_ in list(_BASE["rows"].items()):       # memory stays bounded: a baseline past its max age is dropped
        if now - (_ts(r_.get("confirmed_at")) or 0) > BASELINE_MAX_S:
            _BASE["rows"].pop(bk_, None)
    if any(st == "valid" for st, _, _ in pending):
        _base_share()
    base_written = 0
    if write:
        try:
            base_written = _base_write(pending, now)
        except Exception:
            traceback.print_exc()
    blocks = [v["block"] for v in out.values()]
    for k_ in ("attempted", "recovered", "recovered_with_usual", "rechecked", "read_failed", "capped"):
        _RC["since_start"][k_] = _RC["since_start"].get(k_, 0) + rc[k_]
    seen_now = {_bkey(x if x.get("book") else dict(x, book=bk)) for bk, rows in (rows_by_book or {}).items() for x in rows or ()
                if isinstance(x, dict)}
    for bk_ in [b_ for b_ in _RC["last_try"] if b_ not in seen_now]:   # bounded: keys no longer on the board are forgotten
        _RC["last_try"].pop(bk_, None)
    rc["since_start"] = dict(_RC["since_start"])
    rc["limits"] = {"reads_per_pass": RECOMPUTE_MAX, "seconds_per_pass": RECOMPUTE_S, "retry_s": RETRY_S, "recheck_s": RECHECK_S,
                    "recheck_reads_per_pass": RECHECK_MAX}
    rc["rule"] = ("A row with no usual-line answer (HLTV year not cached and no valid baseline, e.g. one just invalidated) gets one "
                  "warm read of the year through the card's shared path, bounded per pass and retried after retry_s; a valid "
                  "baseline with a prior event newer than its newest tile game is re-read every recheck_s. still_pending = rows "
                  "left without an answer after this pass; recovered = rows that got a live tile from the warm read.")
    for bk, c in cov.items():
        q = c.pop("_q", set())
        kd = keys.get(bk) or {}
        dist = {"0": 0, "1": 0, "2": 0, "3+": 0, "not_read": 0}
        for v in kd.values():
            dist["not_read" if v is None else "3+" if v >= lu.MIN_EVENTS else str(v)] += 1
        c["keys"] = {"players": len(players.get(bk) or ()), "keys": len(kd), "prior_games": dist, "qualifying_keys": len(q)}
    coverage = dict(_cov_total(cov), sport="cs2", at=stamp, by_book=cov, forecasts_read=fc is not None)
    coverage["keys"] = _keys_total(cov, players, keys)
    coverage["keys"].update(games_seen)
    coverage["keys"]["qualifying_lines"] = coverage["with_usual"]
    coverage["keys"]["moved_lines"] = coverage["moved_above"] + coverage["moved_below"]
    coverage["recompute"] = rc
    coverage["settlement_read"] = {"window_days": WINDOW_D, "fold_s": FOLD_S, "rows_max": PICKS_MAX, "late_games": dict(store.late),
                                   "late_max": LATE_MAX, "late_reread_s": LATE_REREAD_S, "late_known": len(_LATE),
                                   "rule": ("the pick log of the last window_days is re-read in full every fold_s (a correction "
                                            "at any age inside it is seen within fold_s); a tile game that locked before the "
                                            "window has its own pick-log rows read by slug (late_games: at most late_max reads per "
                                            "fold, every known old game each fold while late_known <= late_max, else rotating - "
                                            "never-read games first, then reads older than late_reread_s; a kept read is applied "
                                            "until its next read), so no age limit applies to a counted game")}
    stats = {"version": VERSION, "at": stamp, "rows": len(out), "moved": sum(1 for b in blocks if b.get("dir")),
             "explained": sum(1 for b in blocks if b.get("explained")),
             "basis": {s: sum(1 for b in blocks if b["basis"] == s) for s in ("closing_tile", "pick_log")},
             "series_not_cached": unknown, "carried": len(carried), "side_written": written,
             "baselines": {"held": len(_BASE["rows"]), "written": base_written, "loaded_on_start": _BASE["stats"].get("loaded", 0),
                           "invalidated_since_start": {r: _BASE["stats"].get(r, 0) for r in BASE_REASONS},
                           "max_age_s": BASELINE_MAX_S},
             "read_s": round(t_read, 3), "pass_s": round(time.perf_counter() - t0, 3), "cpu_s": round(time.process_time() - c0, 3),
             "coverage": coverage,
             "revision_src": {k: sum(1 for r in side if r.get("revision_src") == k) for k in ("forecast", "board")}}
    with _LOCK:
        _IDX.update(at=now, rows=out, stats=stats, store=store)   # store: the card tile's eligibility lookup (tile_ineligible)
        _COV.append(coverage)
        del _COV[:-COVERAGE_KEEP]
    if write:
        try:
            _cov_write(coverage)
        except Exception:
            traceback.print_exc()
    return stats


_COV_LAST = [None]             # the last coverage body stored (a pass equal to it is not stored again)


def _cov_body(c):
    import json
    body = {k: v for k, v in c.items() if k != "at"}
    if isinstance(body.get("recompute"), dict):       # lc-4: cumulative counters never make two equal passes differ
        body["recompute"] = {k: v for k, v in body["recompute"].items() if k != "since_start"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"))


def _cov_load():
    """Background thread, once per process: the last COVERAGE_KEEP stored coverage passes (each marked restored) before this one."""
    p = db_path()
    if _COV_LOADED[0] == str(p):
        return
    _COV_LOADED[0] = str(p)
    if not p.exists():
        return
    import json
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        got = [json.loads(b) for (b,) in con.execute("SELECT body FROM line_usual_coverage ORDER BY id DESC LIMIT ?", (COVERAGE_KEEP,))]
        ats = [a for (a,) in con.execute("SELECT at FROM line_usual_coverage ORDER BY id DESC LIMIT ?", (COVERAGE_KEEP,))]
    except (sqlite3.Error, ValueError):
        return
    finally:
        con.close()
    old = [dict(b, at=a, restored=True) for b, a in zip(reversed(got), reversed(ats))]
    if old:
        _COV_LAST[0] = _cov_body(old[-1])
    with _LOCK:
        _COV[:0] = old
        del _COV[:-COVERAGE_KEEP]


def _cov_write(cov):
    """Append this pass's coverage when it differs from the last one stored (bounded: equal passes add nothing)."""
    body = _cov_body(cov)
    if body == _COV_LAST[0]:
        return 0
    con = _connect()
    try:
        con.execute("INSERT INTO line_usual_coverage (version, at, body) VALUES (?, ?, ?)", (VERSION, cov.get("at"), body))
        con.commit()
    finally:
        con.close()
    _COV_LAST[0] = body
    return 1


def _side_row(x, b, stamp, rev=None, seen_t=None, meta=None):
    """One side-store row for this board row's line: b = its block, None = no usual line now (all block values NULL). rev = its
    forecast revision (revision()), seen_t = when the board copy holding this offer was built, meta = where its tile came from
    (lc-3: baseline_at / baseline_src, the prior events counted and the ones left out)."""
    b = b or {}
    d = b.get("dir")
    rev = rev or revision(x, None, None)
    meta = meta or {}
    return {"version": VERSION, "sport": "cs2", "key": _side_key(x), "event": str(_event(x)), "line": float(x["line"]),
            "usual": b.get("usual"), "n": b.get("n"), "gap": b.get("gap"), "dir": d,
            "explained": int(bool(b.get("explained"))) if d else None,
            "codes": ",".join(r["code"] for r in b.get("reasons") or ()), "basis": b.get("basis"), "book": _book(x),
            "row_id": str(x["id"]), "graded_at": x.get("graded_at"),
            "start": _iso(_ts(x.get("start") or x.get("match_start"))), "at": stamp,
            "side": rev["side"], "model_version": rev["model_version"], "pick_id": rev["pick_id"], "forecast_id": rev["forecast_id"],
            "revision": rev["revision"], "revision_src": rev["revision_src"],
            "offer_id": str(x.get("market_id") or x.get("id") or "") or None, "offer_seen_at": _iso(seen_t) if seen_t else None,
            "lock_at": x.get("lock_at") or _iso(_ts(x.get("start") or x.get("match_start"))), "cl_ident": _cl_ident(x),
            "player_key": _player_key(x), "prop": x.get("prop"), "scope": str(x.get("scope") or "12"), "line_type": _line_type(x),
            "variant": _variant(x), "match_slug": x.get("match_slug"), "settle_slug": x.get("settle_slug"),
            "reasons_used": sum(1 for r in b.get("reasons") or () if r.get("used")),
            "record": "usual_line", "baseline_at": meta.get("baseline_at") if b else None,
            "baseline_src": meta.get("baseline_src") if b else None,
            "usual_events": ",".join(str(e) for e in meta.get("events") or ()) or None,
            "excluded_events": ",".join(f"{e}:{c}" for e, c in meta.get("excluded") or ()) or None,
            "side_category": _offer_category(x)}


# ------------------------------------------------------------------------------------------------ background thread

def start(rows_fn, hist_fn=None, ready_fn=None, seen_fn=None, warm_fn=None):
    """server.board_forever: one daemon thread. rows_fn() -> {book: rows} from the shared graded-board copies, or None when no
    fresh copy exists (the pass waits; it never builds a board). ready_fn() -> False until the warm start finished. seen_fn() ->
    {book: build time} of the copies rows_fn just returned. A pass at most every REFRESH_S; after a pass, the closing comparison
    when it is CLOSE_S old (this thread only - never a request). Flag off or already running: nothing."""
    if not enabled() or (_THREAD[0] is not None and _THREAD[0].is_alive()):
        return False

    def loop():
        last = 0.0
        while True:
            try:
                if enabled() and time.time() - last >= REFRESH_S and (ready_fn is None or ready_fn()):
                    rows = rows_fn()
                    if rows is not None and _RUN.acquire(blocking=False):
                        try:
                            refresh(rows, hist_fn=hist_fn, seen=seen_fn() if seen_fn else None, warm_fn=warm_fn)
                            if time.time() - _CLOSE["at"] >= CLOSE_S:
                                close_refresh()
                        finally:
                            _RUN.release()
                            last = time.time()
            except Exception:
                traceback.print_exc()
                last = time.time()
            time.sleep(POLL_S)
    _THREAD[0] = threading.Thread(target=loop, daemon=True, name="cs2-line-usual")
    _THREAD[0].start()
    return True


# ------------------------------------------------------------------------------------------------ card (no I/O)

def get(x):
    """The entry computed for this exact row and line by the last pass, else None."""
    if not enabled() or not isinstance(x, dict):
        return None
    with _LOCK:
        e = _IDX["rows"].get((_book(x), str(x.get("id"))))
    if not e or _num(x.get("line")) is None or float(x["line"]) != e["line"]:
        return None
    return e


def card_block(x, lh=None):
    """doc["line_vs_usual"] for the CS2 card, or None. Pure: the last pass's block for this row and line, unchanged (the side
    store's latest row holds the same usual / n / dir / explained), plus its headline. lh = the card's line_history: when the
    card shows an "Avg closing line" tile, the block is served only if it IS that tile's number (else None until the next pass)."""
    e = get(x)
    if e is None:
        return None
    b = e["block"]
    if isinstance(lh, dict) and _num(lh.get("avg_closing_l10")) is not None:
        if b.get("basis") != "closing_tile" or b["usual"] != _num(lh["avg_closing_l10"]) or b["n"] != lh.get("closing_n_l10"):
            return None
    b = dict(b, reasons=[dict(r) for r in b["reasons"]])
    b["headline"] = headline(b, unit=UNIT.get(x.get("prop"), ""))
    return b


# ------------------------------------------------------------------------------------------------ side store + admin

def _connect():
    p = db_path()
    con = sqlite3.connect(str(p), timeout=10)
    if _SCHEMA_OK[0] != str(p):
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        have = {r[1] for r in con.execute("PRAGMA table_info(line_usual)")}
        for col, typ in REV_COLS:                     # lx-2 amendment 1 columns: ADD COLUMN only, rows written before untouched
            if col not in have:
                con.execute(f"ALTER TABLE line_usual ADD COLUMN {col} {typ}")
        have = {r[1] for r in con.execute("PRAGMA table_info(line_usual_compare)")}
        for col, typ in CMP_COLS_ADD:                 # lc-4 item 3: the comparison's rule tag + eligibility (ADD COLUMN only)
            if col not in have:
                con.execute(f"ALTER TABLE line_usual_compare ADD COLUMN {col} {typ}")
        con.commit()
        _SCHEMA_OK[0] = str(p)
    return con


def _same(a, b):
    if a is None or b is None:
        return a is b
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        try:
            return float(a) == float(b)
        except (TypeError, ValueError):
            return False
    return a == b


def _write(rows):
    """Insert-on-change against the LATEST row of each (sport, key, event, line); returns the rows inserted."""
    con = _connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        new = []
        for r in rows:
            last = con.execute(f"SELECT {', '.join(CHANGE_COLS)} FROM line_usual WHERE sport = ? AND key = ? AND event = ? AND line = ? "
                               "ORDER BY id DESC LIMIT 1", (r["sport"], r["key"], r["event"], r["line"])).fetchone()
            if last is None:
                if r.get("only_if_exists"):
                    continue
            else:
                cur = {c: r.get(c) for c in CHANGE_COLS}
                cur["codes"] = cur["codes"] or ""
                old = dict(zip(CHANGE_COLS, last))
                old["codes"] = old["codes"] or ""
                for c in ("pick_id", "forecast_id"):  # an id unreadable at this pass (read failed / not logged yet) is no change
                    if cur[c] is None and old[c] is not None and _same(cur["side"], old["side"]) and                             _same(cur["model_version"], old["model_version"]):
                        cur[c] = old[c]
                if all(_same(cur[c], old[c]) for c in CHANGE_COLS):
                    continue
            new.append(tuple(r.get(c) if c != "codes" else (r.get("codes") or "") for c in SIDE_COLS))
        if new:
            con.executemany(f"INSERT INTO line_usual ({', '.join(SIDE_COLS)}) VALUES ({', '.join('?' * len(SIDE_COLS))})", new)
        con.commit()
        return len(new)
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def admin_doc():
    """GET /admin/line_usual.json: counts by sport / direction / explained (one per moved line: its LATEST row, dir set), the
    unexplained rate per sport, the latest 200 unexplained moved lines (latest rows only) and the last pass's stats. Read-only,
    bounded to the newest ADMIN_SCAN rows."""
    with _LOCK:
        stats = dict(_IDX["stats"])
    doc = {"version": VERSION, "flag": enabled(), "last_pass": stats, "counts": [], "unexplained_rate": {}, "latest_unexplained": []}
    p = db_path()
    if not p.exists():
        return doc
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        top = con.execute("SELECT COALESCE(MAX(id), 0) FROM line_usual").fetchone()[0]
        latest = ("SELECT MAX(id) FROM line_usual WHERE id > ? GROUP BY sport, key, event, line")
        floor = top - ADMIN_SCAN
        doc["counts"] = [dict(r) for r in con.execute(
            f"SELECT sport, dir, explained, COUNT(*) AS n FROM line_usual WHERE id IN ({latest}) AND dir IS NOT NULL "
            "GROUP BY sport, dir, explained ORDER BY sport, dir, explained", (floor,))]
        doc["rows_total"] = top
        tot = {}
        for r in doc["counts"]:
            t = tot.setdefault(r["sport"], [0, 0])
            t[0] += r["n"]
            t[1] += r["n"] if not r["explained"] else 0
        doc["unexplained_rate"] = {s: {"moved": a, "unexplained": b, "rate": round(b / a, 4) if a else None} for s, (a, b) in tot.items()}
        doc["latest_unexplained"] = [dict(r) for r in con.execute(
            f"SELECT * FROM line_usual WHERE id IN ({latest}) AND dir IS NOT NULL AND explained = 0 ORDER BY id DESC LIMIT ?",
            (floor, ADMIN_LATEST))]
        try:
            doc["moved_lines"] = _moved_split(con, latest, floor)
        except sqlite3.Error as e:                     # a store from before lc-6 (no side_category column yet)
            doc["moved_lines"] = {"error": type(e).__name__}
    except sqlite3.Error as e:
        doc["error"] = type(e).__name__
    finally:
        con.close()
    return doc


SIDE_RULE = ("lc-6 (owner 2026-11-30): a usual line counts only prior closings of the offer's own side category, each closing's "
             "category read from its own stored record (closing_lines over_offered / under_offered, written at lock from the feed's "
             "listed sides); a pick-log prior line counts only with the board quote saved with that pick's forecast revision "
             "(forecasts.quote over_available / under_available, logged before the start at the same line) of the same category - "
             "without one it is unverified_sides and left out. An Underdog record listing one side is unverified_sides (Underdog's "
             "adapter keeps only active options: a one-listed line and a suspended side look the same). A moved line is VERIFIED when its "
             "latest record was computed under this rule (side_category stored); a record written before it is kept unchanged and "
             "left out of the verified headline and its denominator (reason computed_before_side_rule).")


def _moved_split(con, latest, floor):
    """lc-6 owner audit: moved lines (latest record per line, dir set) split into the verified headline (computed under the side
    rule) and the uncertain ones (written before it), by sport, with the excluded count and reason."""
    out = {"rule": SIDE_RULE, "verified": {}, "excluded": {}}
    for sp, cat, expl, n in con.execute(
            f"SELECT sport, side_category, explained, COUNT(*) FROM line_usual WHERE id IN ({latest}) AND dir IS NOT NULL "
            "GROUP BY sport, side_category, explained", (floor,)):
        if cat in lu.SIDE_CATEGORIES[:3]:
            v = out["verified"].setdefault(sp, {"moved": 0, "unexplained": 0, "by_side_category": {}})
            v["moved"] += n
            v["unexplained"] += 0 if expl else n
            v["by_side_category"][cat] = v["by_side_category"].get(cat, 0) + n
        else:
            e = out["excluded"].setdefault(sp, {})
            why = "computed_before_side_rule" if cat is None else lu.UNVERIFIED_SIDES
            e[why] = e.get(why, 0) + n
    for v in out["verified"].values():
        v["unexplained_rate"] = round(v["unexplained"] / v["moved"], 4) if v["moved"] else None
    return out


# ------------------------------------------------------------------------------------------------ closing comparison (admin only)

CLOSE_DETAIL = ("identity_unresolved", "fallback_ambiguous", "fallback_capped", "stale_closing", "closing_before_grade", "no_seen_time")
# lc-4 item 3 (owner 2026-11-29): a unit whose own event was not a completed, scored outcome is EXCLUDED from the comparison (status
# "excluded", reason "ineligible_outcome", detail one of EXCLUDE_DETAIL), with the rule tag on its record; the rows recorded before
# stay as they were (a new record is appended when a unit's result changes).
CMP_RULE = "lc-4-cs2"
CMP_COLS_ADD = (("rule", "TEXT"), ("eligibility", "TEXT"),
                # lc-6: the side categories of the graded offer and of the closing row, and the check (verified / uncertain / differs)
                ("graded_category", "TEXT"), ("closing_category", "TEXT"), ("sides_check", "TEXT"))
EXCLUDE_DETAIL = ("void_no_maps", "void_maps_played", "void_reschedule_window", "rescheduled")
EXCLUDE_RULE = ("A unit counts only when the pick log scored its own event for this player, stat, maps and platform, or has not "
                "settled it yet. Excluded (status excluded, reason ineligible_outcome): void_no_maps = settled void with no map "
                "played (forfeit / match not played / never found within the void window); void_maps_played = settled void after maps "
                "were played (BO1 for Maps 1-2, the player sat out, Maps 1-3 with no map 3); void_reschedule_window = played outside the "
                "platform's reschedule window; rescheduled = the platform re-listed the line at another start. The pick log stores no "
                "finer reason than these fields (picks.status, picks.actual_maps, result.schedule). Across the rows of one event the "
                "worst code wins (settlement_code).")
VS_CLV = ("Same sign convention as closing_lines.clv_report (closing - line for More, line - closing for Less). Differences: the unit "
          "here is the lu-1 side-store row (the board grade's side and forecast revision at the last pass before lock), not every "
          "pick-log line; the join is the closing row of the exact identity saved at grade time (closing_lines.ident), with "
          "clv_report's slug / start-minute rule only as a fallback that must find exactly one row (clv_report takes the first); no "
          "30-day / 50,000-row window (the closing row is read by its identity for every unit in the scanned side rows); a "
          "stale closing (last pre-lock sighting > 30 min before lock) is unavailable here (clv_report counts it in and flags it); "
          "missing closings are counted as unavailable, never dropped or scored 0; member research lines are not included.")
_SIDE_READ = ("id", "sport", "key", "event", "line", "dir", "explained", "codes", "side", "model_version", "pick_id", "forecast_id",
              "revision", "revision_src", "offer_id", "offer_seen_at", "lock_at", "start", "at", "graded_at", "cl_ident", "player_key",
              "prop", "scope", "book", "line_type", "variant", "match_slug", "settle_slug", "side_category")
# lc-6: a unit's sides check (core line_usual.sides_check) and why an uncertain one is uncertain
UNCERTAIN_REASONS = ("graded_sides_not_recorded", "closing_sides_not_recorded", "neither_recorded")
SIDES_RULE = ("lc-6: a unit is compared only with a closing of the SAME side category (two_sided_standard / one_sided_over / "
              "one_sided_under), each read from its own stored record: the graded offer's from its side row (side_category, stored "
              "from lc-6 on) or, for an earlier row, the board quote saved with its forecast revision (quote_category: forecasts.quote "
              "over_available / under_available; a side the quote does not state is not established); the closing's from its closing_lines row "
              "(over_offered / under_offered); an Underdog record listing one side does not establish its sides (active options "
              "only). Different categories: excluded (reason side_category_differs - a one-sided offer is "
              "never a line move of a two-sided one). Either record not establishing its sides: uncertain - kept with its values, "
              "counted apart (uncertain), never in the verified available count, toward_side or their denominator.")


def _quote_sides(pcon, fids, books=None):
    """{forecast id: side category} from the board quote saved with each forecast revision (quote_category: the adapter's
    over_available / under_available as graded). Indexed by primary key, chunked. A quote that does not state a side ->
    unverified."""
    out = {}
    ids = sorted({int(f) for f in fids if isinstance(f, int)})
    if pcon is None or not ids:
        return out
    try:
        if "quote" not in {c[1] for c in pcon.execute("PRAGMA table_info(forecasts)")}:
            return out
        for i in range(0, len(ids), UNIT_CHUNK):
            part = ids[i:i + UNIT_CHUNK]
            for fid, q in pcon.execute(f"SELECT id, quote FROM forecasts WHERE id IN ({','.join('?' * len(part))})", part):
                if q:
                    out[fid] = quote_category(q, (books or {}).get(fid))
    except sqlite3.Error:
        return out
    return out


def _closing_cat(c):
    import workspace_linehist as wl
    return wl.closing_category(c) if c else None


def _stat(vals):
    if not vals:
        return {"n": 0, "mean": None, "median": None, "toward": 0, "unchanged": 0, "against": 0}
    return {"n": len(vals), "mean": round(sum(vals) / len(vals), 3), "median": round(statistics.median(vals), 3),
            "toward": sum(1 for v in vals if v > 0), "unchanged": sum(1 for v in vals if v == 0), "against": sum(1 for v in vals if v < 0)}


def _closing_stale(c):
    import closing_lines as cl
    return cl.is_stale(c)


def compare(u, c, now):
    """One unit (a side-store row as a dict, with its stored original side) against its closing row c (or None). Pure.
    available: closing, line_at_grade, movement = closing - line_at_grade, toward_side = movement for More (the closing line above
    the graded line = the market moved toward Over), -movement for Less. Else unavailable with one shared reason code."""
    lock = _ts(u.get("lock_at") or u.get("start"))
    graded = _ts(u.get("offer_seen_at")) or _ts(u.get("at"))
    out = {"status": "unavailable", "reason": None, "detail": None}
    variant = (u.get("variant") or "").lower()
    if lock is None or now < lock:
        out["reason"] = "event_not_started"
    elif not lu.is_standard(u.get("line_type")) or variant in ("goblin", "demon", "alt", "alternate"):
        out["reason"] = "alternate_only"
    elif variant not in STANDARD_VARIANTS:
        out["reason"] = "variant_unknown"
    elif c is None:
        out.update(reason="no_closing", detail="identity_unresolved" if not u.get("cl_ident") else u.get("_miss"))
    else:
        seen_last, c_lock = _ts(c.get("last_seen_at")), _ts(c.get("lock_utc"))
        if seen_last is None:
            out.update(reason="no_closing", detail="no_seen_time")
        elif seen_last > lock or (c_lock is not None and seen_last > c_lock):
            out["reason"] = "post_lock_only"              # never a line recorded after lock
        elif _closing_stale(c):
            out.update(reason="no_closing", detail="stale_closing")
        elif graded is not None and seen_last < graded:
            out.update(reason="no_closing", detail="closing_before_grade")   # its last sighting predates the grade: not "after"
        elif _num(c.get("line")) is None:
            out["reason"] = "no_closing"
        else:
            mv = round(float(c["line"]) - float(u["line"]), 2)
            out = {"status": "available", "reason": None, "detail": None, "closing": float(c["line"]), "line_at_grade": float(u["line"]),
                   "movement": mv, "toward_side": mv if u["side"] == "More" else -mv}
    return out


def _unit_ids(con, doc):
    """Phase 1 (minimal columns, streamed): {hash of (sport, key, event, line): id of its latest pre-lock row with a stored side}.
    Small ints only - the report never holds the side rows themselves."""
    top = con.execute("SELECT COALESCE(MAX(id), 0) FROM line_usual").fetchone()[0]
    latest = {}
    for rid, sport, key, event, line, side, at, lock_at, start in con.execute(
            "SELECT id, sport, key, event, line, side, at, lock_at, start FROM line_usual WHERE id > ? ORDER BY id", (top - ADMIN_SCAN,)):
        if not side:
            doc["excluded"]["rows_without_side"] += 1
            continue
        lock, t = _ts(lock_at or start), _ts(at)
        if lock is None or t is None:
            doc["excluded"]["rows_without_lock_time"] += 1
            continue
        if t >= lock:
            doc["excluded"]["rows_written_at_or_after_lock"] += 1
            continue
        latest[hash((sport, key, event, line))] = rid            # ascending id: the latest pre-lock row wins
    doc["side_rows_scanned_from_id"] = max(top - ADMIN_SCAN, 0)
    return sorted(latest.values())


_CL_COLS = ("ident", "offer_id", "book", "event_id", "match_slug", "settle_slug", "player_key", "prop", "scope", "line_type", "line",
            "open_line", "lock_utc", "start_utc", "first_seen_at", "last_seen_at", "captured_at", "over_offered", "under_offered")


def _closing_by_ident(ccon, idents):
    if ccon is None or not idents:
        return {}
    q = f"SELECT {', '.join(_CL_COLS)} FROM closing_lines WHERE ident IN ({','.join('?' * len(idents))})"
    return {r["ident"]: dict(r) for r in ccon.execute(q, list(idents))}


def _closing_fallback(ccon, u):
    """clv_report's rule (same book / player / stat / maps / line type, exact slug, else the same start minute) as one indexed
    (ix_cl_player), bounded read; a row only when exactly one matches."""
    lock = _ts(u["lock_at"] or u["start"])
    rows = [dict(r) for r in ccon.execute(
        f"SELECT {', '.join(_CL_COLS)} FROM closing_lines WHERE player_key = ? AND prop = ? AND scope = ? AND book = ? AND line_type = ? "
        "AND lock_utc >= ? AND lock_utc <= ? AND COALESCE(sport, 'cs2') = ? LIMIT 20",
        (u["player_key"], u["prop"], str(u["scope"]), u["book"], u["line_type"], _iso_cl(lock - 86400), _iso_cl(lock + 86400),
         u["sport"]))]
    slugs = {u.get("match_slug"), u.get("settle_slug")} - {None, ""}
    same = [r for r in rows if slugs & {r.get("match_slug"), r.get("settle_slug")}]
    st = _ts(u["start"])
    if not same and st is not None:
        same = [r for r in rows if _ts(r.get("start_utc")) is not None and int(_ts(r["start_utc"]) // 60) == int(st // 60)]
    if len(same) == 1:
        return same[0]
    if same:
        u["_miss"] = "fallback_ambiguous"
    return None


def _iso_cl(t):
    import closing_lines as cl
    return cl._iso(t)


_CMP_COLS = ("version", "record", "side_row_id", "sport", "key", "event", "line", "side", "status", "reason", "detail", "closing",
             "line_at_grade", "movement", "toward_side", "cl_ident", "closing_ident", "grade_seen_at", "side_row_at", "lock_at",
             "closing_last_seen_at", "closing_lock_utc", "compared_at", "rule", "eligibility", "graded_category", "closing_category",
             "sides_check")
_CMP_SAME = ("status", "reason", "detail", "closing", "closing_ident", "sides_check")


def _cmp_row(u, c, e, now):
    """One closing-comparison record (table line_usual_compare, record = 'closing_comparison'): this unit's original line and side
    against this event's closing line. Its own timestamps: grade_seen_at (the offer the grade saw), side_row_at (the usual-line
    record it comes from), lock_at, closing_last_seen_at / closing_lock_utc (the closing row), compared_at (this report)."""
    c = c or {}
    return {"version": VERSION, "record": "closing_comparison", "side_row_id": u["id"], "sport": u["sport"], "key": u["key"],
            "event": u["event"], "line": u["line"], "side": u["side"], "status": e["status"], "reason": e.get("reason"),
            "detail": e.get("detail"), "closing": e.get("closing"), "line_at_grade": e.get("line_at_grade"),
            "movement": e.get("movement"), "toward_side": e.get("toward_side"), "cl_ident": u.get("cl_ident"),
            "closing_ident": c.get("ident"), "grade_seen_at": u.get("offer_seen_at"), "side_row_at": u.get("at"),
            "lock_at": u.get("lock_at"), "closing_last_seen_at": c.get("last_seen_at"), "closing_lock_utc": c.get("lock_utc"),
            "compared_at": _iso(now), "rule": CMP_RULE, "eligibility": u.get("_elig"), "graded_category": u.get("_gcat"),
            "closing_category": u.get("_ccat"), "sides_check": e.get("sides_check")}


def _cmp_write(rows):
    """Append the comparison records whose result changed since the latest record of the same unit (side_row_id). A unit whose
    event has not started is not recorded (nothing to compare yet)."""
    rows = [r for r in rows if r["reason"] != "event_not_started"]
    if not rows:
        return 0
    con = _connect()
    try:
        ids = sorted({r["side_row_id"] for r in rows})
        last = {}
        for i in range(0, len(ids), UNIT_CHUNK):
            part = ids[i:i + UNIT_CHUNK]
            for r in con.execute(f"SELECT side_row_id, {', '.join(_CMP_SAME)} FROM line_usual_compare WHERE id IN (SELECT MAX(id) FROM "
                                 f"line_usual_compare WHERE side_row_id IN ({','.join('?' * len(part))}) GROUP BY side_row_id)", part):
                last[r[0]] = r[1:]
        new = [r for r in rows if r["side_row_id"] not in last
               or not all(_same(a, r[c]) for a, c in zip(last[r["side_row_id"]], _CMP_SAME))]
        if new:
            con.executemany(f"INSERT INTO line_usual_compare ({', '.join(_CMP_COLS)}) VALUES ({', '.join('?' * len(_CMP_COLS))})",
                            [tuple(r[c] for c in _CMP_COLS) for r in new])
        con.commit()
        return len(new)
    finally:
        con.close()


def settlement_detail(status, schedule_decision=None, relisted_n=None, actual_maps=None):
    """lc-4 item 3: settlement_code plus the finer exclusion detail the stored fields support (EXCLUDE_DETAIL), or None."""
    code = settlement_code(status, schedule_decision, relisted_n)
    if code == "void":
        if status != "void":
            return code, "void_reschedule_window"
        return code, "void_maps_played" if actual_maps not in (None, "", "[]", "null") else "void_no_maps"
    return code, ("rescheduled" if code == "rescheduled" else None)


_DET_RANK = {None: 0, "rescheduled": 1, "void_reschedule_window": 2, "void_maps_played": 3, "void_no_maps": 4}


def _unit_pid(u):
    return _pid(str(u.get("key") or "").split("|", 1)[0])


def _read_settlements(units, pcon):
    """{(player id, slug, prop, scope, book): (code, detail)} for the units' events: one indexed read (picks_match) per chunk of
    slugs, every row of those matches, folded to the worst code per (player, event, stat, maps, platform). None = unreadable."""
    slugs = sorted({sl for u in units for sl in (u.get("match_slug"), u.get("settle_slug")) if sl})
    if not slugs or pcon is None:
        return {}
    have = {c[1] for c in pcon.execute("PRAGMA table_info(picks)")}
    cols = ("player_id, match_slug, prop, COALESCE(scope, '12'), COALESCE(book, 'underdog'), "
            + ("status" if "status" in have else "NULL") + ", "
            + ("json_extract(result, '$.schedule.decision'), json_array_length(json_extract(result, '$.schedule.relisted'))"
               if "result" in have else "NULL, NULL") + ", " + ("actual_maps" if "actual_maps" in have else "NULL"))
    out = {}
    for i in range(0, len(slugs), 200):
        part = slugs[i:i + 200]
        for pid, sl, prop, scope, book, st, dec, reln, maps in pcon.execute(
                f"SELECT {cols} FROM picks WHERE match_slug IN ({','.join('?' * len(part))})", part):
            k = (_pid(pid), sl, prop, str(scope), book)
            code, det = settlement_detail(st, dec, reln, maps)
            old = out.get(k)
            if old is None or (_RANK[code], _DET_RANK.get(det, 0)) > (_RANK[old[0]], _DET_RANK.get(old[1], 0)):
                out[k] = (code, det)
    return out


def _unit_eligibility(u, sett):
    """(code, detail) of this unit's own event from the settlement fold (worst over its match and settle slugs), or (None, None)."""
    if sett is None:
        return None, None
    pid, best = _unit_pid(u), None
    for sl in {u.get("match_slug"), u.get("settle_slug")} - {None, ""}:
        got = sett.get((pid, sl, u.get("prop"), str(u.get("scope") or "12"), u.get("book")))
        if got and (best is None or (_RANK[got[0]], _DET_RANK.get(got[1], 0)) > (_RANK[best[0]], _DET_RANK.get(best[1], 0))):
            best = got
    return best if best else (None, None)


def closing_report(now=None, closing_path=None, write=False, picks_con=None):
    """The closing comparison: every side-store unit (latest row per (sport, key, event, line) written before its lock, with a stored
    original side) against the verified closing line of the same identity. Bounded and streamed: phase 1 keeps one int per unit; phase 2
    reads the unit rows UNIT_CHUNK at a time with their closing rows by the UNIQUE ident (indexed IN) and, for an ident with no row, at
    most FALLBACK_MAX indexed fallback reads. Holds aggregates and the newest CLOSE_SAMPLE entries only. Admin only (close_refresh)."""
    import closing_lines as cl
    now = time.time() if now is None else now
    doc = {"version": VERSION, "label": CLOSE_LABEL, "note": CLOSE_NOTE, "generated": _iso(now), "record": "closing_comparison",
           "records": "table line_usual_compare (append-only; one row per unit whose result changed, once its event started)",
           "timestamps": {"grade_seen_at": "when the board copy holding the graded offer was built",
                          "side_row_at": "the usual-line pass whose stored side this unit uses",
                          "lock_at": "the event's lock", "closing_last_seen_at": "the closing line's last pre-lock sighting",
                          "compared_at": "this report"},
           "reason_codes": list(CLOSE_REASONS),
           "detail_codes": list(CLOSE_DETAIL), "vs_clv_report": VS_CLV, "by_sport": {}, "units": 0,
           "rule": CMP_RULE, "exclusion_rule": EXCLUDE_RULE, "exclusion_detail_codes": list(EXCLUDE_DETAIL),
           "sides_rule": SIDES_RULE, "uncertain_reasons": list(UNCERTAIN_REASONS),
           "excluded": {"rows_without_side": 0, "rows_written_at_or_after_lock": 0, "rows_without_lock_time": 0, "unknown_side": 0},
           "sample": []}
    p = db_path()
    if not p.exists():
        return doc
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    cp = Path(closing_path) if closing_path else cl.db_path()
    ccon = None
    if cp.exists():
        ccon = sqlite3.connect(cp.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        ccon.row_factory = sqlite3.Row
    vals, cells, sample, fallbacks, recorded, uvals = {}, {}, [], 0, 0, {}
    pcon, own_p = picks_con, False
    if pcon is None:
        try:
            import picklog
            if Path(picklog.DB).exists():
                pcon, own_p = picklog._read_db(), True
        except Exception:
            pcon = None
    doc["eligibility_read"] = pcon is not None
    try:
        ids = _unit_ids(con, doc)
        doc["units"] = len(ids)
        for i in range(0, len(ids), UNIT_CHUNK):
            part = ids[i:i + UNIT_CHUNK]
            units = [dict(zip(_SIDE_READ, r)) for r in con.execute(
                f"SELECT {', '.join(_SIDE_READ)} FROM line_usual WHERE id IN ({','.join('?' * len(part))})", part)]
            try:
                found = _closing_by_ident(ccon, {u["cl_ident"] for u in units if u["cl_ident"]})
            except sqlite3.Error as e:
                doc["closing_error"], found = type(e).__name__, {}
            out_rows = []
            try:
                sett = _read_settlements(units, pcon) if pcon is not None else None
            except sqlite3.Error as e:
                doc["eligibility_error"], sett = type(e).__name__, None
            qcat = _quote_sides(pcon, [u["forecast_id"] for u in units if not u.get("side_category")],
                                {u["forecast_id"]: u.get("book") for u in units if not u.get("side_category")})
            for u in units:
                if u["side"] not in ("More", "Less"):
                    doc["excluded"]["unknown_side"] += 1
                    continue
                c = found.get(u["cl_ident"]) if u["cl_ident"] else None
                if c is None and u["cl_ident"] and ccon is not None:
                    if fallbacks < FALLBACK_MAX:
                        fallbacks += 1
                        try:
                            c = _closing_fallback(ccon, u)
                        except sqlite3.Error:
                            c = None
                    else:
                        u["_miss"] = "fallback_capped"
                e = compare(u, c, now)
                code, det = _unit_eligibility(u, sett)
                u["_elig"] = code
                if code in INELIGIBLE and e.get("reason") != "event_not_started":
                    e = {"status": "excluded", "reason": "ineligible_outcome", "detail": det or code}
                # lc-6: the side categories of both records (each from its own stored record, never from a filter)
                gcat = u.get("side_category") or qcat.get(u.get("forecast_id")) or lu.UNVERIFIED_SIDES
                ccat = _closing_cat(c)
                u["_gcat"], u["_ccat"] = gcat, ccat
                if ccat is not None and e.get("reason") != "event_not_started":
                    chk = lu.sides_check(gcat, ccat)
                    if chk == "differs" and e["status"] == "available":
                        e = {"status": "excluded", "reason": "side_category_differs", "detail": f"{gcat}|{ccat}"}
                    e = dict(e, sides_check=chk)
                if write:
                    out_rows.append(_cmp_row(u, c, e, now))
                sp = doc["by_sport"].setdefault(u["sport"], {"units": 0, "available": 0,
                                                             "unavailable": {k: 0 for k in CLOSE_REASONS},
                                                             "unavailable_detail": {k: 0 for k in CLOSE_DETAIL},
                                                             "excluded": {k: 0 for k in EXCLUDE_DETAIL},
                                                             "side_category_differs": {},
                                                             "uncertain": {"units": 0,
                                                                           "by_reason": {k: 0 for k in UNCERTAIN_REASONS}}})
                sp["units"] += 1
                if e["status"] == "excluded" and e["reason"] == "side_category_differs":
                    sp["side_category_differs"][e["detail"]] = sp["side_category_differs"].get(e["detail"], 0) + 1
                elif e["status"] == "excluded":
                    sp["excluded"][e["detail"]] = sp["excluded"].get(e["detail"], 0) + 1
                elif e["status"] == "available" and e.get("sides_check") != "verified":
                    # lc-6: uncertain historical comparison - reported apart, never in the verified headline / denominator
                    un = sp["uncertain"]
                    un["units"] += 1
                    why = ("neither_recorded" if gcat == lu.UNVERIFIED_SIDES and ccat == lu.UNVERIFIED_SIDES else
                           "graded_sides_not_recorded" if gcat == lu.UNVERIFIED_SIDES else "closing_sides_not_recorded")
                    un["by_reason"][why] += 1
                    uvals.setdefault(u["sport"], []).append(e["toward_side"])
                elif e["status"] == "available":
                    sp["available"] += 1
                    cell = f"{u['dir'] or 'not_moved'}|{('explained' if u['explained'] else 'unexplained') if u['dir'] else 'n/a'}"
                    vals.setdefault(u["sport"], []).append(e["toward_side"])
                    cells.setdefault(u["sport"], {}).setdefault(cell, []).append(e["toward_side"])
                else:
                    sp["unavailable"][e["reason"]] += 1
                    if e.get("detail"):
                        sp["unavailable_detail"][e["detail"]] += 1
                item = (u["id"], u, c, e)
                if len(sample) < CLOSE_SAMPLE:
                    heapq.heappush(sample, item[:1] + (id(u),) + item[1:])
                elif u["id"] > sample[0][0]:
                    heapq.heapreplace(sample, item[:1] + (id(u),) + item[1:])
            if write and out_rows:
                try:
                    recorded += _cmp_write(out_rows)
                except sqlite3.Error as e:
                    doc["record_error"] = type(e).__name__
    except sqlite3.Error as e:
        doc["error"] = type(e).__name__                   # e.g. a side store from before the revision columns
        return doc
    finally:
        con.close()
        if ccon is not None:
            ccon.close()
        if own_p and pcon is not None:
            pcon.close()
    doc["fallback_reads"] = fallbacks
    doc["records_appended"] = recorded
    for s, sp in doc["by_sport"].items():
        sp["unavailable_total"] = sum(sp["unavailable"].values())
        sp["excluded_total"] = sum(sp["excluded"].values()) + sum(sp["side_category_differs"].values())
        sp["toward_side"] = _stat(vals.get(s, []))      # verified comparisons only (lc-6)
        sp["uncertain"]["toward_side"] = _stat(uvals.get(s, []))
        sp["by_dir_explained"] = {k: _stat(v) for k, v in sorted(cells.get(s, {}).items())}
    doc["sample"] = [_sample(u, c, e) for _, _, u, c, e in sorted(sample, key=lambda t: t[0], reverse=True)]
    return doc


def _sample(u, c, e):
    c = c or {}
    return dict(e, sport=u["sport"], key=u["key"], event=u["event"], side=u["side"], dir=u["dir"], explained=u["explained"],
                codes=u["codes"], revision=u["revision"], revision_src=u["revision_src"], forecast_id=u["forecast_id"],
                pick_id=u["pick_id"], model_version=u["model_version"], graded_at=u["graded_at"], offer_seen_at=u["offer_seen_at"],
                side_row_at=u["at"], side_row_id=u["id"], lock_at=u["lock_at"], offer_id=u["offer_id"],
                closing_ident=c.get("ident"), closing_offer_id=c.get("offer_id"), closing_first_seen_at=c.get("first_seen_at"),
                closing_last_seen_at=c.get("last_seen_at"), closing_lock_utc=c.get("lock_utc"), closing_captured_at=c.get("captured_at"))


def close_refresh(now=None):
    """Background thread only: rebuild the cached closing comparison (a failure is reported, never raised)."""
    now = time.time() if now is None else now
    try:
        doc = closing_report(now, write=True)
    except Exception as e:      # noqa: BLE001 - diagnostics say so, never stop the pass
        doc = {"version": VERSION, "label": CLOSE_LABEL, "error": f"closing comparison failed: {type(e).__name__}"}
    _CLOSE.update(at=time.time(), doc=doc)
    return doc


def admin_cached(ttl=ADMIN_TTL):
    """GET /admin/line_usual.json: admin_doc() rebuilt by one caller at most every `ttl` seconds, plus the in-memory coverage of the
    last passes and the closing comparison the background thread computed (never computed on a request)."""
    with _ADMIN["lock"]:
        if _ADMIN["doc"] is None or time.time() - _ADMIN["at"] > ttl:
            try:
                d = admin_doc()
            except Exception as e:  # noqa: BLE001
                d = {"version": VERSION, "error": f"line usual summary failed: {type(e).__name__}"}
            _ADMIN.update(doc=d, at=time.time())
        doc = dict(_ADMIN["doc"], cached_at=_iso(_ADMIN["at"]))
    with _LOCK:
        doc["coverage"] = {"latest": _COV[-1] if _COV else None, "passes": list(_COV),
                           "note": "Per pass: the last COVERAGE_KEEP passes, stored (line_usual_coverage; a pass equal to the "
                                   "previous one is not stored again) and reloaded on restart (restored = true). Every board line "
                                   "is in exactly one place: with a usual line, or in one without_usual reason. with_usual_by_source: "
                                   "series = the card's cached HLTV year at this pass, baseline = the persisted tile re-validated "
                                   "this pass (never older than baseline max_age_s); with_usual_by_basis: closing_tile / pick_log."}
        held, bstats = len(_BASE["rows"]), dict(_BASE["stats"])
    doc["usual_line"] = {"label": USUAL_LABEL, "record": "usual_line", "records": "table line_usual", "note": USUAL_NOTE,
                         "last_pass_at": (doc.get("last_pass") or {}).get("at"),
                         "eligibility": ("A prior event counts only when completed: a tile game is HLTV-played and is left out when "
                                         "the pick log settled this player's line on it void or it was re-listed (rescheduled); the "
                                         "pick-log basis counts only events with a scored result (settled / push), one per match. "
                                         "lc-4: the card's Avg closing line tile applies the same rule with the same function "
                                         "(workspace_linehist.eligible_l10), so both show one mean over the same last N eligible games. "
                                         "lc-6: a game also counts only when its closing is of the offer's own side category "
                                         "(workspace_linehist.sided: the tile, the usual line and L10 vs closing share that lookup); "
                                         "moved_lines splits the verified headline from records written before the side rule."),
                         "baselines": {"held": held, "loaded_on_start": bstats.get("loaded", 0), "max_age_s": BASELINE_MAX_S,
                                       "invalidated_since_start": {r: bstats.get(r, 0) for r in BASE_REASONS},
                                       "records": "table line_usual_baseline (append-only)"}}
    doc["comparisons"] = ("Two different comparisons: usual_line = the current line versus prior games' closing lines; "
                          "closing_comparison = this pick's original line versus this event's closing line. Separate records, "
                          "labels and timestamps; neither is a grade input, a result or a measure of accuracy.")
    doc["reasons_role"] = ("Every reason is context (weight 0, used = false): no model contribution is recorded for any forecast "
                           "revision, so no reason is described as having influenced a projection.")
    doc["closing_comparison"] = _CLOSE["doc"] if _CLOSE["doc"] is not None else {"label": CLOSE_LABEL, "status": "not computed yet (background pass)"}
    return doc
