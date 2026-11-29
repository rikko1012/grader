"""SCOUT_LINE_USUAL (lu-1, CS2): every CS2 board line against the player's usual line, and the pre-game change that explains a move.

Owner 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we grade."
The rules (usual = mean of the last 10 prior closing lines, moved = >= 1.0 and >= 10%, reason codes, member text) are the
shared core's (line_usual.py); this module only builds the CS2 inputs from stores Grader already writes.

What is computed where
- refresh() runs on ONE background thread (start(), launched by server.board_forever), at most every REFRESH_S, never inside the
  graded_board lock and never on a member request. One pass = two bounded bulk reads:
  * closing_lines.db (cl-1, saved once at lock): every cs2 closing row locked in the last WINDOW_D days (indexed on lock_utc);
  * picks.db (the pick log, read-only, query_only): every board row (test 2) whose match starts in that window, with a few
    json_extract'ed factors (p_team_market, standin_for, sniping) and the settled result's source.
  The closing rows are name-keyed (closing_lines.norm(nick)); they are joined to the pick log's BO3.gg player id by
  (name, match slug), else by a name that maps to exactly one id; a name with two ids (namesakes) and no match join is dropped.
- usual line, like-for-like key (player id, stat, maps, platform, line type), standard lines only:
  basis "closing" = prior closing lines (current event excluded under every alias - match id, HLTV id, slug, settle slug -,
  only rows locked before now, stale rows (last sighting > 30 min before lock) left out exactly as the card's "Avg closing line"
  tile leaves them out); basis "pick_log" (fewer than 3 closing events) = the last board line the pick log saw for each prior
  event, logged before that event's start. The pick log keeps one row per distinct line value, logged when that value was
  FIRST seen, so a line that went 18.5 -> 19.5 -> 18.5 reads as 19.5 there; the basis says so and the card labels it.
- reasons (weight 0, never a grade input; each a CHANGE vs the matches behind the usual line, facts known before the match):
  favourite_more / underdog_more  his team's market win chance (factors.p_team_market of this match's latest pick row) vs the
                                  median of the same value in those matches (last forecast before each start), >= 0.10;
  opponent_standin                tonight's opponent fields a player whose forecast says stand-in (BO3.gg lineup check,
                                  benched players are never stand-ins) and at most a minority of those matches had one;
  form_up / form_down             his HLTV-settled output (result.source == "hltv") in his last 5 prior matches of this stat
                                  and maps vs the usual line, by the core's moved thresholds; numbers stated;
  role_up                         headshot line: AWPer (role data, sniping 100) in those matches, rifler (0) tonight;
  slate_repriced                  the core rule over the other players of the same match + platform from this same pass.
  Not built (no stored, as-of data on both sides): format (BO is not saved per prior forecast), team_changed (a change of team
  has no direction of its own), opponent rank, rest.
- card: workspace_api._line_body reads card_block(x, line_history) - a dict lookup plus pure arithmetic, no I/O. When the card
  shows the "Avg closing line" tile (workspace_linehist, the same closing rows matched to his last 10 HLTV results), the usual
  line is taken from THAT tile's rows so the card never shows two numbers; with fewer than 3 tile rows there is no block.
- side store: <CS2_DATA_DIR>/line_usual.db, append-only (triggers refuse UPDATE / DELETE), one row per moved line per event,
  insert-on-change on (sport, key, event, line, dir, codes), written from the background pass only. Admin: admin_doc().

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
REFRESH_S = 180                # one pass at most this often
WINDOW_D = 90                  # prior events read back this far
CLOSING_MAX = 120000           # bounded bulk reads
PICKS_MAX = 250000
FORM_N = 5                     # last HLTV-settled matches compared with the usual line
P_TEAM_DIFF = 0.10
ADMIN_LATEST = 200
UNIT = {"kills": "kills", "hs": "headshots"}

_LOCK = threading.Lock()       # the published index (swapped whole)
_RUN = threading.Lock()        # one pass at a time
_IDX = {"at": 0.0, "rows": {}, "stats": {}}
_THREAD = [None]
_SCHEMA_OK = [None]
_HLTV_RE = re.compile(r"hltv[-:](\d+)")

SCHEMA = """
CREATE TABLE IF NOT EXISTS line_usual (
  id INTEGER PRIMARY KEY, version TEXT, sport TEXT, key TEXT, event TEXT, line REAL, usual REAL, n INTEGER, gap REAL,
  dir TEXT, explained INTEGER, codes TEXT, basis TEXT, book TEXT, row_id TEXT, graded_at TEXT, at TEXT,
  UNIQUE (sport, key, event, line, dir, codes));
CREATE INDEX IF NOT EXISTS ix_lu_unexpl ON line_usual(explained, id);
CREATE TRIGGER IF NOT EXISTS lu_no_update BEFORE UPDATE ON line_usual BEGIN SELECT RAISE(ABORT, 'line_usual is append-only'); END;
CREATE TRIGGER IF NOT EXISTS lu_no_delete BEFORE DELETE ON line_usual BEGIN SELECT RAISE(ABORT, 'line_usual is append-only'); END;
"""
SIDE_COLS = ("version", "sport", "key", "event", "line", "usual", "n", "gap", "dir", "explained", "codes", "basis", "book",
             "row_id", "graded_at", "at")


def enabled():
    return os.environ.get(FLAG) == "1"


def reset():
    """Tests: forget the index."""
    with _LOCK:
        _IDX.update(at=0.0, rows={}, stats={})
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


def _is_stale(lock_t, seen_t):
    import closing_lines as cl
    return lock_t is not None and seen_t is not None and lock_t - seen_t > cl.STALE_S


# ------------------------------------------------------------------------------------------------ bulk reads

def _read_closing(now, path=None):
    import closing_lines as cl
    p = Path(path) if path else cl.db_path()
    if not p.exists():
        return []
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
    try:
        return con.execute(
            "SELECT event_id, match_slug, settle_slug, player_key, prop, scope, book, line_type, line, lock_utc, start_utc, last_seen_at "
            "FROM closing_lines WHERE lock_utc >= ? AND COALESCE(sport, 'cs2') = 'cs2' ORDER BY lock_utc DESC LIMIT ?",   # a cut keeps the newest
            (_iso(now - WINDOW_D * 86400).replace("Z", ""), CLOSING_MAX)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()


def _read_picks(now, con=None):
    """Board rows (test 2) of matches starting in the window, newest facts included. One read, bounded."""
    own = con is None
    if own:
        import picklog
        if not Path(picklog.DB).exists():
            return
        con = picklog._read_db()
    try:   # streamed (a cursor, not fetchall): the pass holds the folded facts, never the raw rows
        yield from con.execute(
            "SELECT player_id, player, team, opponent, match_slug, match_start, prop, COALESCE(scope, '12'), COALESCE(book, 'underdog'), "
            "COALESCE(line_type, 'standard'), line, logged_at, actual, json_extract(result, '$.source'), "
            "json_extract(factors, '$.p_team_market'), json_extract(factors, '$.standin_for'), json_extract(factors, '$.sniping') "
            "FROM picks WHERE test = 2 AND match_start >= ? ORDER BY id DESC LIMIT ?",   # a cut keeps the newest rows
            (_iso(now - WINDOW_D * 86400)[:10], PICKS_MAX))
    except sqlite3.Error:
        return
    finally:
        if own:
            con.close()


# ------------------------------------------------------------------------------------------------ the pass

class _Store:
    """The two reads folded into what the board's rows need (transient: dropped at the end of the pass)."""

    def __init__(self, closing_rows, pick_rows, now):
        self.now = now
        self.name_pid, nick_pids = {}, {}
        self.nick_pids = nick_pids
        self.ev = {}            # (pid, slug) -> facts of the last forecast before start (or the latest so far, for tonight)
        self.standins = {}      # (slug, team_n) -> {stand-in nicks}
        self.outcome = {}       # (pid, prop, scope) -> {slug: (start_t, actual)}  HLTV-settled only
        self.pick_lines = {}    # (pid, prop, scope, book, lt) -> {slug: (logged_t, start_t, line)}
        for (pid, nick, team, opp, slug, ms, prop, scope, book, lt, line, logged, actual, src, p_team, standin, snip) in pick_rows:
            pid, st, lg = _pid(pid), _ts(ms), _ts(logged)
            if pid is None or not slug or st is None or lg is None:
                continue
            nn = _norm(nick)
            self.name_pid[(nn, slug)] = pid
            nick_pids.setdefault(nn, set()).add(pid)
            pre = lg < st
            if pre or st > now:              # a fact counts only when logged before the match (tonight: logged so far)
                if lg <= now:
                    cur = self.ev.get((pid, slug))
                    if cur is None or lg >= cur["lg"]:
                        self.ev[(pid, slug)] = {"lg": lg, "start": st, "team": team, "team_n": _norm(team), "opp": opp,
                                                "opp_n": _norm(opp), "p_team": _num(p_team), "snip": _num(snip),
                                                "nick": nick, "logged": logged}
                    if standin:
                        self.standins.setdefault((slug, _norm(team)), set()).add(nick)
            if pre and lg <= now and st <= now and _num(line) is not None:
                d = self.pick_lines.setdefault((pid, prop, scope, book, lt), {})
                old = d.get(slug)
                if old is None or lg > old[0]:
                    d[slug] = (lg, st, float(line))
            if src == "hltv" and _num(actual) is not None and st <= now:
                self.outcome.setdefault((pid, prop, scope), {})[slug] = (st, float(actual))
        self.closing = {}       # (pid | 'n:'name, prop, scope, book, lt) -> [prior dict]
        for (eid, mslug, sslug, pk, prop, scope, book, lt, line, lock, start, seen) in closing_rows:
            lk, sn = _ts(lock), _ts(seen)
            if lk is None or lk >= now or _num(line) is None or _is_stale(lk, sn):
                continue                      # not locked yet, or the card's tile would leave it off (stale)
            pid = self.name_pid.get((pk, mslug)) or self.name_pid.get((pk, sslug))
            if pid is None:
                ids = nick_pids.get(pk) or set()
                pid = next(iter(ids)) if len(ids) == 1 else None
                if pid is None and len(ids) > 1:
                    continue                  # namesakes and no match join: never mixed
            who = pid if pid is not None else "n:" + pk
            st = _ts(start) or lk
            self.closing.setdefault((who, prop, str(scope or "12"), book, lt or "standard"), []).append(
                {"event": _ekey(eid), "start": _iso(st), "line": float(line), "seen": _iso(sn) if sn else _iso(lk),
                 "line_type": lt, "aliases": {k for k in (_ekey(eid), _ekey(mslug), _ekey(sslug)) if k},
                 "slugs": tuple(s for s in (mslug, sslug) if s)})


def _last_events(prior, now_iso):
    """The core's dedupe (latest-seen line per event, standard, started before now), newest MAX_EVENTS, oldest first."""
    per = {}
    for p in prior:
        if not lu.is_standard(p.get("line_type")) or not p.get("start") or p["start"] >= now_iso:
            continue
        cur = per.get(p["event"])
        if cur is None or (p.get("seen") or "") > (cur.get("seen") or ""):
            per[p["event"]] = p
    return sorted(per.values(), key=lambda p: p["start"])[-lu.MAX_EVENTS:]


def _prior_for(store, x, now):
    """(u, basis, used events) for one board row, or (None, None, [])."""
    pid, prop, scope, book, lt = _pid(x.get("player_id")), x.get("prop"), str(x.get("scope") or "12"), _book(x), _line_type(x)
    if not lu.is_standard(lt):
        return None, None, []
    al = _aliases(x)
    slugs_now = {s for s in (x.get("settle_slug"), x.get("match_slug")) if s}
    now_iso = _iso(now)
    who = pid if pid is not None else "n:" + _norm(x.get("nick") or x.get("player"))
    cand = store.closing.get((who, prop, scope, book, lt)) or ()
    nn = _norm(x.get("nick") or x.get("player"))
    if not cand and pid is not None and (store.nick_pids.get(nn) or set()) <= {pid}:
        cand = store.closing.get(("n:" + nn, prop, scope, book, lt)) or ()   # his name, no other id in the pick log
    rows = [p for p in cand if not (p["aliases"] & al) and not (set(p["slugs"]) & slugs_now)]
    used = _last_events(rows, now_iso)
    u = lu.usual(used, now=now_iso)
    if u:
        return u, "closing", used
    if pid is None:
        return None, None, []
    pl = store.pick_lines.get((pid, prop, scope, book, lt)) or {}
    rows = [{"event": s, "start": _iso(st), "line": line, "seen": _iso(lg), "line_type": "standard", "slugs": (s,)}
            for s, (lg, st, line) in pl.items() if s not in slugs_now and _ekey(s) not in al]
    used = _last_events(rows, now_iso)
    u = lu.usual(used, now=now_iso)
    return (u, "pick_log", used) if u else (None, None, [])


def _ctx(store, x, used, now):
    """Everything facts() needs, as plain scalars (kept in memory for the card; a few hundred bytes per row)."""
    pid, prop, scope = _pid(x.get("player_id")), x.get("prop"), str(x.get("scope") or "12")
    slug_now = x.get("settle_slug") or x.get("match_slug")
    tonight = store.ev.get((pid, slug_now)) or store.ev.get((pid, x.get("match_slug"))) or {}
    prior = []
    for p in used:
        f = next((store.ev[(pid, s)] for s in p.get("slugs") or () if (pid, s) in store.ev), None) or {}
        slug = next((s for s in p.get("slugs") or () if (pid, s) in store.ev), None)
        prior.append({"p_team": f.get("p_team"), "snip": f.get("snip"),
                      "opp_standin": bool(slug and f.get("opp_n") and store.standins.get((slug, f["opp_n"])))})
    opp_si = sorted(store.standins.get((slug_now, tonight.get("opp_n")), ())) if tonight.get("opp_n") else []
    al, slugs_now = _aliases(x), {s for s in (x.get("settle_slug"), x.get("match_slug")) if s}
    outs = sorted(((st, v) for s, (st, v) in (store.outcome.get((pid, prop, scope)) or {}).items()
                   if s not in slugs_now and _ekey(s) not in al and st < now), reverse=True)[:FORM_N]
    return {"prop": prop, "team": tonight.get("team") or x.get("team_name") or x.get("team"), "opp": tonight.get("opp"),
            "p_team": tonight.get("p_team"), "p_team_at": tonight.get("logged"), "snip": tonight.get("snip"), "opp_standins": opp_si, "prior": prior,
            "form": [v for _, v in outs], "form_from": outs[-1][0] if outs else None, "form_to": outs[0][0] if outs else None}


def facts(ctx, u):
    """Weight-0 reason facts (line_usual Fact dicts) for one row against the usual block u. Definite numbers only."""
    out, prior = [], ctx.get("prior") or []
    k = len(prior)
    pts = [p["p_team"] for p in prior if _num(p.get("p_team")) is not None]
    t = _num(ctx.get("p_team"))
    if t is not None and len(pts) >= lu.MIN_EVENTS:
        m = statistics.median(pts)
        if abs(t - m) >= P_TEAM_DIFF:
            team = ctx.get("team") or "His team"
            out.append({"code": "favourite_more" if t > m else "underdog_more",
                        "text": f"{team} win chance for this match {t * 100:.0f}% vs a median of {m * 100:.0f}% in his last {len(pts)} matches with a saved line (market price)",
                        "source": "market price", "as_of": ctx.get("p_team_at"), "used": False})
    si = ctx.get("opp_standins") or []
    if si and k and sum(1 for p in prior if p.get("opp_standin")) * 2 < k:
        out.append({"code": "opponent_standin",
                    "text": f"{ctx.get('opp') or 'The opponent'} field {', '.join(si[:2])} as a stand-in for this match (BO3.gg lineup)",
                    "source": "BO3.gg lineup", "used": False})
    form = ctx.get("form") or []
    if len(form) >= lu.MIN_EVENTS and u:
        avg = round(sum(form) / len(form), 1)
        mv = lu.moved(avg, u)
        if mv:
            unit = UNIT.get(ctx.get("prop"), ctx.get("prop") or "")
            out.append({"code": "form_up" if mv == "above" else "form_down",
                        "text": f"Averaged {avg:g} {unit} over his last {len(form)} matches ({_day(ctx['form_from'])} to {_day(ctx['form_to'])}, HLTV) vs his usual line {u['usual']:g}",
                        "source": "HLTV results", "as_of": _iso(ctx["form_to"]), "used": False})
    sn = [p["snip"] for p in prior if p.get("snip") in (0.0, 100.0)]
    if ctx.get("prop") == "hs" and ctx.get("snip") == 0.0 and len(sn) >= lu.MIN_EVENTS and statistics.median(sn) == 100.0:
        out.append({"code": "role_up", "text": "Rifler for this match; AWPer in his last matches with a saved line (role data)",
                    "source": "role data", "used": False})
    return out


def refresh(rows_by_book, now=None, picks_con=None, closing_path=None, write=True):
    """One pass over the current board rows ({book: [row, ...]}). Publishes the index; writes moved lines to the side store.
    Returns the pass stats. Never a grade input."""
    now = time.time() if now is None else now
    t0, c0 = time.perf_counter(), time.process_time()
    store = _Store(_read_closing(now, closing_path), _read_picks(now, picks_con), now)
    t_read = time.perf_counter() - t0
    pre = []
    for bk, rows in (rows_by_book or {}).items():
        for x in rows or ():
            if not isinstance(x, dict) or x.get("line") is None or x.get("id") is None:
                continue
            x = x if x.get("book") else dict(x, book=bk)
            try:
                u, basis, used = _prior_for(store, x, now)
            except Exception:
                continue
            if u:
                pre.append((x, u, basis, used))
    slate = {}
    for x, u, _, _ in pre:
        ek = (_ekey(x.get("match_id")) or _ekey(x.get("settle_slug") or x.get("match_slug")), _book(x))
        slate.setdefault(ek, {})[str(x["id"])] = (float(x["line"]) - u["usual"]) / max(abs(u["usual"]), 1.0)
    out, side, stamp = {}, [], _iso(now)
    for x, u, basis, used in pre:
        ctx = _ctx(store, x, used, now)
        ek = (_ekey(x.get("match_id")) or _ekey(x.get("settle_slug") or x.get("match_slug")), _book(x))
        peers = [g for rid, g in slate.get(ek, {}).items() if rid != str(x["id"])]
        b = lu.block(float(x["line"]), u, facts(ctx, u), peers, basis=basis, hedge=_hedge())
        if b is None:
            continue
        out[(_book(x), str(x["id"]))] = {"line": float(x["line"]), "block": b, "ctx": ctx, "peers": peers}
        if b.get("dir"):
            key = "|".join(str(v) for v in (x.get("player_id") or _norm(x.get("nick")), x.get("prop"), x.get("scope") or "12", _book(x), _line_type(x)))
            r = lu.side_row("cs2", key, ek[0], b, stamp)
            r.update(basis=basis, book=_book(x), row_id=str(x["id"]), graded_at=x.get("graded_at"), explained=int(bool(b["explained"])))
            side.append(r)
    written = 0
    if write and side:
        try:
            written = _write(side)
        except Exception:
            traceback.print_exc()
    dirs = [v["block"]["dir"] for v in out.values()]
    stats = {"version": VERSION, "at": stamp, "rows": len(out), "moved": sum(1 for d in dirs if d),
             "explained": sum(1 for v in out.values() if v["block"].get("explained")),
             "basis": {b: sum(1 for v in out.values() if v["block"]["basis"] == b) for b in ("closing", "pick_log")},
             "side_written": written, "read_s": round(t_read, 3), "pass_s": round(time.perf_counter() - t0, 3),
             "cpu_s": round(time.process_time() - c0, 3)}
    del store
    with _LOCK:
        _IDX.update(at=now, rows=out, stats=stats)
    return stats


def _hedge():
    try:
        import card_grade_inputs
        return card_grade_inputs.HEDGE
    except Exception:
        return re.compile(r"\b(unconfirmed|may|likely|pending|unknown|questionable|doubtful|probable|day[-_ ]to[-_ ]day|"
                          r"uncertain|not validated|no bet|not available|yet)\b", re.I)


# ------------------------------------------------------------------------------------------------ background thread

def start(rows_fn):
    """server.board_forever: one daemon thread, a pass every REFRESH_S. rows_fn() -> {book: rows} (the shared graded-board
    copies). Flag off or already running: nothing."""
    if not enabled() or (_THREAD[0] is not None and _THREAD[0].is_alive()):
        return False

    def loop():
        while True:
            try:
                if enabled() and _RUN.acquire(blocking=False):
                    try:
                        refresh(rows_fn())
                    finally:
                        _RUN.release()
            except Exception:
                traceback.print_exc()
            time.sleep(REFRESH_S)
    _THREAD[0] = threading.Thread(target=loop, daemon=True, name="cs2-line-usual")
    _THREAD[0].start()
    return True


# ------------------------------------------------------------------------------------------------ card (no I/O)

def get(x):
    """The block computed for this exact row and line by the last pass, else None."""
    if not enabled() or not isinstance(x, dict):
        return None
    with _LOCK:
        e = _IDX["rows"].get((_book(x), str(x.get("id"))))
    if not e or _num(x.get("line")) is None or float(x["line"]) != e["line"]:
        return None
    return e


def _tile_u(lh):
    """The card's "Avg closing line" tile as a usual block: the closing marks of his last 10 HLTV results (marks are in bar order,
    the first closing_n_l10 are the last-10 ones). None when the card shows no tile."""
    if not isinstance(lh, dict) or _num(lh.get("avg_closing_l10")) is None:
        return None
    n = int(lh.get("closing_n_l10") or 0)
    lines = [m.get("closing") for m in (lh.get("closing_marks") or [])[:n] if _num(m.get("closing")) is not None]
    if len(lines) != n:
        return {"usual": None, "n": n}
    return {"usual": round(sum(lines) / n, 2), "n": n, "lines": lines}


def card_block(x, lh=None):
    """doc["line_vs_usual"] for the CS2 card, or None. Pure: the last pass's entry for this row + the card's own tile."""
    e = get(x)
    if e is None:
        return None
    b, tu = e["block"], _tile_u(lh)
    if tu is not None:                       # the card shows the tile: one number on the card, from the tile's rows
        if tu.get("usual") is None or tu["n"] < lu.MIN_EVENTS:
            return None
        if tu["usual"] != b["usual"] or tu["n"] != b["n"] or b["basis"] != "closing":
            b = lu.block(e["line"], tu, facts(e["ctx"], tu), e["peers"], basis="closing_tile", hedge=_hedge())
    b = dict(b, reasons=[dict(r) for r in b["reasons"]])
    unit = UNIT.get(x.get("prop"), "")
    if b["basis"] == "pick_log":
        h = None
        if b.get("dir"):
            h = (f"Line {b['line']:g} is {abs(b['gap']):g}{(' ' + unit) if unit else ''} {b['dir']} his usual {b['usual']:g} "
                 f"(avg of his last {b['n']} lines before start)")
    else:
        h = lu.headline(b, unit=unit)
    b["headline"] = h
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


def _write(rows):
    con = _connect()
    try:
        cur = con.executemany(f"INSERT OR IGNORE INTO line_usual ({', '.join(SIDE_COLS)}) VALUES ({', '.join('?' * len(SIDE_COLS))})",
                              [tuple(r.get(c) for c in SIDE_COLS) for r in rows])
        con.commit()
        return cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else len(rows)
    finally:
        con.close()


def admin_doc():
    """GET /admin/line_usual.json: counts by sport / direction / explained (one per moved line: its latest row), unexplained rate
    per sport, the latest 200
    unexplained moved lines, and the last pass's stats. Read-only, bounded."""
    with _LOCK:
        stats = dict(_IDX["stats"])
    doc = {"version": VERSION, "flag": enabled(), "last_pass": stats, "counts": [], "unexplained_rate": {}, "latest_unexplained": []}
    p = db_path()
    if not p.exists():
        return doc
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        # one count per moved LINE (sport, key, event, line): its latest row (a reason that comes and goes is one line, not two)
        doc["counts"] = [dict(r) for r in con.execute(
            "SELECT sport, dir, explained, COUNT(*) AS n FROM line_usual WHERE id IN (SELECT MAX(id) FROM line_usual "
            "GROUP BY sport, key, event, line) GROUP BY sport, dir, explained ORDER BY sport, dir, explained")]
        doc["rows_total"] = con.execute("SELECT COUNT(*) FROM line_usual").fetchone()[0]
        tot = {}
        for r in doc["counts"]:
            t = tot.setdefault(r["sport"], [0, 0])
            t[0] += r["n"]
            t[1] += r["n"] if not r["explained"] else 0
        doc["unexplained_rate"] = {s: {"moved": a, "unexplained": b, "rate": round(b / a, 4) if a else None} for s, (a, b) in tot.items()}
        doc["latest_unexplained"] = [dict(r) for r in con.execute(
            "SELECT * FROM line_usual WHERE explained = 0 ORDER BY id DESC LIMIT ?", (ADMIN_LATEST,))]
    except sqlite3.Error as e:
        doc["error"] = type(e).__name__
    finally:
        con.close()
    return doc
