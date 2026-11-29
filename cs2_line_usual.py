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

Flag: SCOUT_LINE_USUAL == "1" (server.DEFAULT_ON sets it; "0" on Render turns it off). Off: no thread, no database, no field.
"""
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
SIDE_COLS = ("version", "sport", "key", "event", "line", "usual", "n", "gap", "dir", "explained", "codes", "basis", "book",
             "row_id", "graded_at", "start", "at")
CHANGE_COLS = ("dir", "codes", "usual", "n", "gap", "explained")   # a new row when the latest row differs in any of these


def enabled():
    return os.environ.get(FLAG) == "1"


def reset():
    """Tests: forget the index and the cached bulk reads."""
    with _LOCK:
        _IDX.update(at=0.0, rows={}, stats={})
    _FOLD.update(at=0.0, store=None)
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
    try:   # streamed (a cursor, not fetchall): the pass holds the folded facts, never the raw rows
        cur = con.execute(
            "SELECT test, player_id, player, team, match_slug, match_start, prop, COALESCE(scope, '12'), COALESCE(book, 'underdog'), "
            "COALESCE(line_type, 'standard'), line, logged_at, actual, json_extract(result, '$.source'), "
            "json_extract(factors, '$.p_team_market') FROM picks ORDER BY id DESC LIMIT ?", (PICKS_MAX,))
        for r in cur:
            lg = _ts(r[11])
            old = old + 1 if lg is not None and lg < stop else 0
            if old >= OLD_RUN:                        # a long run of old rows (one out-of-order row never cuts the read)
                break
            if r[0] != 2:
                continue
            st = _ts(r[5])
            if st is None or st < cut:
                continue
            yield r[1:]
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
        for (pid, nick, team, slug, ms, prop, scope, book, lt, line, logged, actual, src, p_team) in pick_rows:
            pid, st, lg = _pid(pid), _ts(ms), _ts(logged)
            if pid is None or not slug or st is None or lg is None or (self.pids is not None and pid not in self.pids):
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

def refresh(rows_by_book, now=None, picks_con=None, closing_path=None, write=True, hist_fn=None):
    """One pass over the current board rows ({book: [row, ...]}). hist_fn(x) -> the card's tile inputs {"ser", "mids", "closing"}
    with no HLTV read, or None when the series is not cached (workspace_api.line_usual_inputs). Writes the side store FIRST and
    publishes the index only when that succeeded (card and store never part). Returns the pass stats. Never a grade input."""
    now = time.time() if now is None else now
    t0, c0 = time.perf_counter(), time.process_time()
    pids = {_pid(x.get("player_id")) for rows in (rows_by_book or {}).values() for x in rows or () if isinstance(x, dict)}
    store = _fold(now, picks_con, closing_path, pids - {None})
    t_read = time.perf_counter() - t0
    with _LOCK:
        prev = _IDX["rows"]
    pre, carried, gone, unknown = [], {}, [], 0
    for bk, rows in (rows_by_book or {}).items():
        for x in rows or ():
            if not isinstance(x, dict) or _num(x.get("line")) is None or x.get("id") is None:
                continue
            x = x if x.get("book") else dict(x, book=bk)
            try:
                if store.pids is not None and _pid(x.get("player_id")) not in store.pids and x.get("player_id") is not None:
                    raise LookupError("player not in this build of the bulk reads")
                inp = hist_fn(x) if hist_fn else None
                u, basis, prior = _prior_for(store, x, inp, now)
            except Exception:
                u, basis, prior = "unknown", None, None   # a failed read is not an answer: the last one stands
            k = (_book(x), str(x["id"]))
            if u == "unknown":                        # series not cached: the last answer for this line stands, nothing new
                unknown += 1
                e = prev.get(k)
                if e and e["line"] == float(x["line"]):
                    carried[k] = e
                continue
            if u:
                pre.append((x, u, basis, prior))
            elif lu.is_standard(_line_type(x)):
                gone.append(x)                        # no usual line now: a row only if this line had one before
    for k, e in prev.items():                         # a book with no fresh board copy at this pass: its entries stand
        if k[0] not in (rows_by_book or {}):
            carried[k] = e
    slate = {}
    for x, u, _, _ in pre:
        slate.setdefault((_event(x), _book(x)), {})[str(x["id"])] = (float(x["line"]) - u["usual"]) / max(abs(u["usual"]), 1.0)
    out, side, stamp = dict(carried), [], _iso(now)
    for x, u, basis, prior in pre:
        ek = (_event(x), _book(x))
        peers = [g for rid, g in slate.get(ek, {}).items() if rid != str(x["id"])]
        b = lu.block(float(x["line"]), u, facts(_ctx(store, x, prior, now), u), peers, basis=basis, hedge=_hedge())
        if b is None:
            continue
        out[(_book(x), str(x["id"]))] = {"line": float(x["line"]), "block": b}
        side.append(_side_row(x, b, stamp))
    for x in gone:
        side.append(dict(_side_row(x, None, stamp), only_if_exists=True))
    written = 0
    if write and side:
        try:
            written = _write(side)
        except Exception:
            traceback.print_exc()
            return {"version": VERSION, "at": stamp, "error": "side store write failed: index kept"}
    blocks = [v["block"] for v in out.values()]
    stats = {"version": VERSION, "at": stamp, "rows": len(out), "moved": sum(1 for b in blocks if b.get("dir")),
             "explained": sum(1 for b in blocks if b.get("explained")),
             "basis": {s: sum(1 for b in blocks if b["basis"] == s) for s in ("closing_tile", "pick_log")},
             "series_not_cached": unknown, "carried": len(carried), "side_written": written,
             "read_s": round(t_read, 3), "pass_s": round(time.perf_counter() - t0, 3), "cpu_s": round(time.process_time() - c0, 3)}
    with _LOCK:
        _IDX.update(at=now, rows=out, stats=stats)
    return stats


def _side_row(x, b, stamp):
    """One side-store row for this board row's line: b = its block, None = no usual line now (all values NULL)."""
    b = b or {}
    d = b.get("dir")
    return {"version": VERSION, "sport": "cs2", "key": _side_key(x), "event": str(_event(x)), "line": float(x["line"]),
            "usual": b.get("usual"), "n": b.get("n"), "gap": b.get("gap"), "dir": d,
            "explained": int(bool(b.get("explained"))) if d else None,
            "codes": ",".join(r["code"] for r in b.get("reasons") or ()), "basis": b.get("basis"), "book": _book(x),
            "row_id": str(x["id"]), "graded_at": x.get("graded_at"),
            "start": _iso(_ts(x.get("start") or x.get("match_start"))), "at": stamp}


# ------------------------------------------------------------------------------------------------ background thread

def start(rows_fn, hist_fn=None, ready_fn=None):
    """server.board_forever: one daemon thread. rows_fn() -> {book: rows} from the shared graded-board copies, or None when no
    fresh copy exists (the pass waits; it never builds a board). ready_fn() -> False until the warm start finished. A pass at most
    every REFRESH_S. Flag off or already running: nothing."""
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
                            refresh(rows, hist_fn=hist_fn)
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
                cur = {"dir": r["dir"], "codes": r["codes"] or "", "usual": r["usual"], "n": r["n"], "gap": r["gap"], "explained": r["explained"]}
                old = dict(zip(CHANGE_COLS, last))
                old["codes"] = old["codes"] or ""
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
