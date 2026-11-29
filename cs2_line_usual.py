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
  * series not cached at this pass = unknown: the row keeps its previous entry (same line only) and nothing is written;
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
_HLTV_RE = re.compile(r"hltv[-:](\d+)")

SCHEMA = """
CREATE TABLE IF NOT EXISTS line_usual (
  id INTEGER PRIMARY KEY, version TEXT, sport TEXT, key TEXT, event TEXT, line REAL, usual REAL, n INTEGER, gap REAL,
  dir TEXT, explained INTEGER, codes TEXT, basis TEXT, book TEXT, row_id TEXT, graded_at TEXT, start TEXT, at TEXT);
CREATE INDEX IF NOT EXISTS ix_lu_line ON line_usual(sport, key, event, line, id);
CREATE TRIGGER IF NOT EXISTS lu_no_update BEFORE UPDATE ON line_usual BEGIN SELECT RAISE(ABORT, 'line_usual is append-only'); END;
CREATE TRIGGER IF NOT EXISTS lu_no_delete BEFORE DELETE ON line_usual BEGIN SELECT RAISE(ABORT, 'line_usual is append-only'); END;
"""
# lx-2 amendment 1: the forecast revision + offer identity of each row (ADD COLUMN only; rows written before stay as they were)
REV_COLS = (("side", "TEXT"), ("model_version", "TEXT"), ("pick_id", "INTEGER"), ("forecast_id", "INTEGER"), ("revision", "TEXT"),
            ("revision_src", "TEXT"), ("offer_id", "TEXT"), ("offer_seen_at", "TEXT"), ("lock_at", "TEXT"), ("cl_ident", "TEXT"),
            ("player_key", "TEXT"), ("prop", "TEXT"), ("scope", "TEXT"), ("line_type", "TEXT"), ("variant", "TEXT"),
            ("match_slug", "TEXT"), ("settle_slug", "TEXT"), ("reasons_used", "INTEGER"))
SIDE_COLS = ("version", "sport", "key", "event", "line", "usual", "n", "gap", "dir", "explained", "codes", "basis", "book",
             "row_id", "graded_at", "start", "at") + tuple(c for c, _ in REV_COLS)
CHANGE_COLS = ("dir", "codes", "usual", "n", "gap", "explained",   # a new row when the latest row differs in any of these
               "side", "model_version", "pick_id", "forecast_id")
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
CLOSE_LABEL = "line movement after the grade, relative to the original side"
CLOSE_NOTE = ("Line points only. toward_side > 0 = the closing line moved toward the side the forecast revision chose at grade time. "
              "This describes the market's later line; it is not a result, a return or a measure of the model's accuracy.")
CLOSE_SAMPLE = 50
UNIT_CHUNK = 500               # side rows (and their closing idents) read per step of the report
FALLBACK_MAX = 2000            # indexed fallback reads per report (an ident with no closing row)


def enabled():
    return os.environ.get(FLAG) == "1"


def reset():
    """Tests: forget the index and the cached bulk reads."""
    with _LOCK:
        _IDX.update(at=0.0, rows={}, stats={})
        del _COV[:]
    _FOLD.update(at=0.0, store=None)
    _CLOSE.update(at=0.0, doc=None)
    _ADMIN.update(at=0.0, doc=None)
    _SCHEMA_OK[0] = None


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
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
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
        try:   # the forecast revision columns (pick side, model version, board provenance); an older pick log lacks some
            cur = con.execute(base.format(", pick, model_version, COALESCE(on_board, 0)"), (PICKS_MAX,))
        except sqlite3.OperationalError:
            cur = con.execute(base.format(", NULL, NULL, 0"), (PICKS_MAX,))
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
            yield r[1:15] + (r[15], r[16], r[17], facts_ok)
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
        self.pick_lines = {}    # (pid, prop, scope, book, lt) -> {slug: (logged_t, start_t, line)}
        self.rev = {}           # (pid, slug, prop, scope, book, lt, line) -> (pick row id, pick side, model_version)
        for row in pick_rows:
            (pid, nick, team, slug, ms, prop, scope, book, lt, line, logged, actual, src, p_team) = row[:14]
            rid, side, mv, facts_ok = row[14:18] if len(row) >= 18 else (None, None, None, True)
            pid, st, lg = _pid(pid), _ts(ms), _ts(logged)
            if pid is None or not slug or st is None or lg is None or (self.pids is not None and pid not in self.pids):
                continue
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
                    d[slug] = (lg, st, float(line))
            if src == "hltv" and _num(actual) is not None and st <= now:
                self.outcome.setdefault((pid, prop, scope), {})[slug] = (st, float(actual))
        self.slugs = {}         # 'hltv:<id>' / event id -> {slugs the pick log may use for it}
        for (eid, mslug, sslug) in closing_rows:
            k = _ekey(eid)
            if k:
                self.slugs.setdefault(k, set()).update(s for s in (mslug, sslug) if s)


def _fold(now, picks_con=None, closing_path=None, pids=None):
    """The folded bulk reads: rebuilt at most every FOLD_S, for the players on the board (tests passing their own databases always
    rebuild). A player who joined the board since waits for the next build (no block without the facts)."""
    if picks_con is None and closing_path is None and _FOLD["store"] is not None and now - _FOLD["at"] < FOLD_S:
        return _FOLD["store"]
    st = _Store(_read_closing(now, closing_path), _read_picks(now, picks_con), now, pids)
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
    """The card's "Avg closing line" tile from its own inputs ({"ser", "mids", "closing"}), with the tile's own code:
    {"avg", "n", "events": [hltv keys of the n games]}."""
    import closing_lines as cl
    import workspace_linehist as wl
    ser, mids, rows = inp.get("ser") or [], inp.get("mids") or [], inp.get("closing") or []
    m = wl.closing_marks(ser, mids, rows, stale=cl.is_stale)
    have = set()
    for c in rows:
        k = wl._hltv_key(c.get("event_id"))
        if k and k not in have and _num(c.get("line")) is not None and not cl.is_stale(c):
            have.add(k)
    events = [wl._hltv_key(mid) for i, (_, mid) in enumerate(list(zip(ser, mids))[:wl.MARKS_MAX]) if i < 10 and wl._hltv_key(mid) in have]
    if len(events) != m["n_l10"]:                     # never a block whose games are not exactly the tile's
        return {"avg": None, "n": None, "events": []}
    return {"avg": m["avg_l10"], "n": m["n_l10"], "events": events}


def _prior_for(store, x, inp, now):
    """(u, basis, prior slug sets) for one board row, (None, None, None) = no block, or "unknown" (series not cached)."""
    if not lu.is_standard(_line_type(x)):
        return None, None, None
    if inp is None:
        return "unknown", None, None
    t = tile(inp)
    if t["n"] is None:
        return None, None, None
    if t["n"] >= lu.MIN_EVENTS:
        prior = [store.slugs.get(k, set()) | {k.replace("hltv:", "hltv-")} for k in t["events"]]
        return {"usual": t["avg"], "n": t["n"]}, "closing_tile", prior
    if t["n"] > 0:
        return None, None, None                       # the card shows a 1-2 game tile: never a second number beside it
    pid = _pid(x.get("player_id"))
    if pid is None:
        return None, None, None
    al = _aliases(x)
    slugs_now = {s for s in (x.get("settle_slug"), x.get("match_slug")) if s}
    pl = store.pick_lines.get((pid, x.get("prop"), str(x.get("scope") or "12"), _book(x), _line_type(x))) or {}
    rows = [{"event": s, "start": _iso(st), "line": line, "seen": _iso(lg), "line_type": "standard"}
            for s, (lg, st, line) in pl.items() if s not in slugs_now and _ekey(s) not in al]
    u = lu.usual(rows, now=_iso(now))
    if not u:
        return None, None, None
    used = sorted((r for r in rows if r["start"] < _iso(now)), key=lambda r: r["start"])[-lu.MAX_EVENTS:]
    return u, "pick_log", [{r["event"]} for r in used]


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
                        "text": f"{team} win chance for this match {t * 100:.0f}% vs a median of {m * 100:.0f}% in "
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

def _no_usual_reason(store, x, inp):
    """Why a board row has no usual line at this pass: one of COVERAGE_REASONS (the coverage buckets, admin only)."""
    if not lu.is_standard(_line_type(x)) or _variant(x) not in STANDARD_VARIANTS:
        return "alternate_line"
    if str(x.get("scope") or "12") not in SUPPORTED_SCOPES:
        return "unsupported_period"
    if _cl_ident(x) is None:
        return "identity_unresolved"
    if inp is None:
        return "no_history_source"
    t = tile(inp)
    if t["n"] is None:
        return "no_history_source"                    # the tile's games and its closing rows did not line up exactly
    if 0 < t["n"] < lu.MIN_EVENTS:
        return "fewer_than_3_events"
    if _pid(x.get("player_id")) is None:
        return "identity_unresolved"                  # the pick-log basis needs the player id
    return "fewer_than_3_events"


def _cov_new():
    return {"lines_seen": 0, "standard_seen": 0, "with_usual": 0, "moved_above": 0, "moved_below": 0, "explained": 0,
            "unexplained": 0, "without_usual": {r: 0 for r in COVERAGE_REASONS},
            "detail": {"series_not_cached": 0, "series_not_cached_carried": 0, "read_failed": 0}}


def _cov_total(cov):
    tot = _cov_new()
    for cb in cov.values():
        for k, v in cb.items():
            if isinstance(v, dict):
                for a, n in v.items():
                    tot[k][a] = tot[k].get(a, 0) + n
            else:
                tot[k] += v
    return tot


def refresh(rows_by_book, now=None, picks_con=None, closing_path=None, write=True, hist_fn=None, seen=None):
    """One pass over the current board rows ({book: [row, ...]}). hist_fn(x) -> the card's tile inputs {"ser", "mids", "closing"}
    with no HLTV read, or None when the series is not cached (workspace_api.line_usual_inputs). seen: {book: build time of the shared
    board copy read} (the offer's observed time). Writes the side store FIRST and publishes the index only when that succeeded (card
    and store never part). Returns the pass stats (with this pass's coverage). Never a grade input."""
    now = time.time() if now is None else now
    t0, c0 = time.perf_counter(), time.process_time()
    pids = {_pid(x.get("player_id")) for rows in (rows_by_book or {}).values() for x in rows or () if isinstance(x, dict)}
    store = _fold(now, picks_con, closing_path, pids - {None})
    t_read = time.perf_counter() - t0
    with _LOCK:
        prev = _IDX["rows"]
    pre, carried, gone, unknown = [], {}, [], 0
    cov = {bk: _cov_new() for bk in (rows_by_book or {})}

    def bump(c, reason, detail=None):
        c["without_usual"][reason] += 1
        if detail:
            c["detail"][detail] += 1
    for bk, rows in (rows_by_book or {}).items():
        c = cov[bk]
        for x in rows or ():
            if not isinstance(x, dict):
                continue
            c["lines_seen"] += 1
            x = x if x.get("book") else dict(x, book=bk)
            std = lu.is_standard(_line_type(x)) and _variant(x) in STANDARD_VARIANTS
            c["standard_seen"] += int(std)
            if _num(x.get("line")) is None or x.get("id") is None:
                bump(c, "stale_or_missing_price" if std else "alternate_line")
                continue
            inp, failed = None, False
            try:
                if store.pids is not None and _pid(x.get("player_id")) not in store.pids and x.get("player_id") is not None:
                    raise LookupError("player not in this build of the bulk reads")
                inp = hist_fn(x) if hist_fn else None
                u, basis, prior = _prior_for(store, x, inp, now)
            except Exception:
                u, basis, prior, failed = "unknown", None, None, True   # a failed read is not an answer: the last one stands
            k = (_book(x), str(x["id"]))
            if u == "unknown":                        # series not cached: the last answer for this line stands, nothing new
                unknown += 1
                e = prev.get(k)
                if e and e["line"] == float(x["line"]):
                    carried[k] = e
                bump(c, "no_history_source", "read_failed" if failed else
                     "series_not_cached_carried" if k in carried else "series_not_cached")
                continue
            if u:
                pre.append((x, u, basis, prior))
                continue
            if lu.is_standard(_line_type(x)):
                gone.append(x)                        # no usual line now: a row only if this line had one before
            try:
                bump(c, _no_usual_reason(store, x, inp))
            except Exception:
                bump(c, "no_history_source", "read_failed")
    for k, e in prev.items():                         # a book with no fresh board copy at this pass: its entries stand
        if k[0] not in (rows_by_book or {}):
            carried[k] = e
    slate = {}
    for x, u, _, _ in pre:
        slate.setdefault((_event(x), _book(x)), {})[str(x["id"])] = (float(x["line"]) - u["usual"]) / max(abs(u["usual"]), 1.0)
    fc, picks_of = None, {}
    if write:                                         # the forecast revision of each line written (side store only)
        picks_of = {id(x): _pick_of(store, x) for x in [p[0] for p in pre] + gone}
        try:
            fc = _read_forecasts([p[0] for p in picks_of.values() if p], now, picks_con)
        except Exception:
            fc = None
    out, side, stamp, seen = dict(carried), [], _iso(now), seen or {}
    for x, u, basis, prior in pre:
        ek = (_event(x), _book(x))
        peers = [g for rid, g in slate.get(ek, {}).items() if rid != str(x["id"])]
        b = lu.block(float(x["line"]), u, facts(_ctx(store, x, prior, now), u), peers, basis=basis, hedge=_hedge())
        c = cov.setdefault(_book(x), _cov_new())
        if b is None:
            c["without_usual"]["no_history_source"] += 1
            continue
        c["with_usual"] += 1
        if b.get("dir"):
            c["moved_" + b["dir"]] += 1
            c["explained" if b.get("explained") else "unexplained"] += 1
        out[(_book(x), str(x["id"]))] = {"line": float(x["line"]), "block": b}
        if write:
            side.append(_side_row(x, b, stamp, revision(x, picks_of.get(id(x)), fc), seen.get(_book(x))))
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
    blocks = [v["block"] for v in out.values()]
    coverage = dict(_cov_total(cov), sport="cs2", at=stamp, by_book=cov, forecasts_read=fc is not None)
    stats = {"version": VERSION, "at": stamp, "rows": len(out), "moved": sum(1 for b in blocks if b.get("dir")),
             "explained": sum(1 for b in blocks if b.get("explained")),
             "basis": {s: sum(1 for b in blocks if b["basis"] == s) for s in ("closing_tile", "pick_log")},
             "series_not_cached": unknown, "carried": len(carried), "side_written": written,
             "read_s": round(t_read, 3), "pass_s": round(time.perf_counter() - t0, 3), "cpu_s": round(time.process_time() - c0, 3),
             "coverage": coverage,
             "revision_src": {k: sum(1 for r in side if r.get("revision_src") == k) for k in ("forecast", "board")}}
    with _LOCK:
        _IDX.update(at=now, rows=out, stats=stats)
        _COV.append(coverage)
        del _COV[:-COVERAGE_KEEP]
    return stats


def _side_row(x, b, stamp, rev=None, seen_t=None):
    """One side-store row for this board row's line: b = its block, None = no usual line now (all block values NULL). rev = its
    forecast revision (revision()), seen_t = when the board copy holding this offer was built."""
    b = b or {}
    d = b.get("dir")
    rev = rev or revision(x, None, None)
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
            "reasons_used": sum(1 for r in b.get("reasons") or () if r.get("used"))}


# ------------------------------------------------------------------------------------------------ background thread

def start(rows_fn, hist_fn=None, ready_fn=None, seen_fn=None):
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
                            refresh(rows, hist_fn=hist_fn, seen=seen_fn() if seen_fn else None)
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
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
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
    except sqlite3.Error as e:
        doc["error"] = type(e).__name__
    finally:
        con.close()
    return doc


# ------------------------------------------------------------------------------------------------ closing comparison (admin only)

CLOSE_DETAIL = ("identity_unresolved", "fallback_ambiguous", "fallback_capped", "stale_closing", "closing_before_grade", "no_seen_time")
VS_CLV = ("Same sign convention as closing_lines.clv_report (closing - line for More, line - closing for Less). Differences: the unit "
          "here is the lu-1 side-store row (the board grade's side and forecast revision at the last pass before lock), not every "
          "pick-log line; the join is the closing row of the exact identity saved at grade time (closing_lines.ident), with "
          "clv_report's slug / start-minute rule only as a fallback that must find exactly one row (clv_report takes the first); no "
          "30-day / 50,000-row window (the closing row is read by its identity for every unit in the scanned side rows); a "
          "stale closing (last pre-lock sighting > 30 min before lock) is unavailable here (clv_report counts it in and flags it); "
          "missing closings are counted as unavailable, never dropped or scored 0; member research lines are not included.")
_SIDE_READ = ("id", "sport", "key", "event", "line", "dir", "explained", "codes", "side", "model_version", "pick_id", "forecast_id",
              "revision", "revision_src", "offer_id", "offer_seen_at", "lock_at", "start", "at", "graded_at", "cl_ident", "player_key",
              "prop", "scope", "book", "line_type", "variant", "match_slug", "settle_slug")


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
            "open_line", "lock_utc", "start_utc", "first_seen_at", "last_seen_at", "captured_at")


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


def closing_report(now=None, closing_path=None):
    """The closing comparison: every side-store unit (latest row per (sport, key, event, line) written before its lock, with a stored
    original side) against the verified closing line of the same identity. Bounded and streamed: phase 1 keeps one int per unit; phase 2
    reads the unit rows UNIT_CHUNK at a time with their closing rows by the UNIQUE ident (indexed IN) and, for an ident with no row, at
    most FALLBACK_MAX indexed fallback reads. Holds aggregates and the newest CLOSE_SAMPLE entries only. Admin only (close_refresh)."""
    import closing_lines as cl
    now = time.time() if now is None else now
    doc = {"version": VERSION, "label": CLOSE_LABEL, "note": CLOSE_NOTE, "generated": _iso(now), "reason_codes": list(CLOSE_REASONS),
           "detail_codes": list(CLOSE_DETAIL), "vs_clv_report": VS_CLV, "by_sport": {}, "units": 0,
           "excluded": {"rows_without_side": 0, "rows_written_at_or_after_lock": 0, "rows_without_lock_time": 0, "unknown_side": 0},
           "sample": []}
    p = db_path()
    if not p.exists():
        return doc
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
    cp = Path(closing_path) if closing_path else cl.db_path()
    ccon = None
    if cp.exists():
        ccon = sqlite3.connect(f"file:{cp}?mode=ro", uri=True, timeout=5)
        ccon.row_factory = sqlite3.Row
    vals, cells, sample, fallbacks = {}, {}, [], 0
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
                sp = doc["by_sport"].setdefault(u["sport"], {"units": 0, "available": 0,
                                                             "unavailable": {k: 0 for k in CLOSE_REASONS},
                                                             "unavailable_detail": {k: 0 for k in CLOSE_DETAIL}})
                sp["units"] += 1
                if e["status"] == "available":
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
    except sqlite3.Error as e:
        doc["error"] = type(e).__name__                   # e.g. a side store from before the revision columns
        return doc
    finally:
        con.close()
        if ccon is not None:
            ccon.close()
    doc["fallback_reads"] = fallbacks
    for s, sp in doc["by_sport"].items():
        sp["unavailable_total"] = sum(sp["unavailable"].values())
        sp["toward_side"] = _stat(vals.get(s, []))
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
        doc = closing_report(now)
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
                           "note": "Per pass, in memory since the last restart. Every board line is in exactly one place: with a "
                                   "usual line, or in one without_usual reason."}
    doc["reasons_role"] = ("Every reason is context (weight 0, used = false): no model contribution is recorded for any forecast "
                           "revision, so no reason is described as having influenced a projection.")
    doc["closing_comparison"] = _CLOSE["doc"] if _CLOSE["doc"] is not None else {"label": CLOSE_LABEL, "status": "not computed yet (background pass)"}
    return doc
