"""arch-1 (PLAN B5 / WAVE_B_SPEC S13 + S14, SCOUT_ARCHIVE_1220, on unless "0"): the deep line archive of one CS2 board row - DATA
ONLY (Codex's member UI draws it). Contract: cs2_scout_ops/logs/upgrade_1220/archive_api.md. Routes: archive_api.py.

Three answers, each built from what Grader already stored (no new source, no provider request, nothing written):

  line   every app's line (and Underdog payout) over time with its open time (lh-1's tailed move stores: PrizePicks
         pp_lines.jsonl, Underdog ud_moves.db; the row's own open_line / first_seen / moved_at where they hold nothing), the
         Grader's STATED chance at each saved regrade of each app's offer (pick log forecasts: what Grader said then, at the line
         it graded then - never a re-read of an old line with today's model; ec-1 rows mapped to the calibrated chance members
         were shown, through esports_cal.forward_export, the Record's own mapping), the move list (newest first, with the
         direction it moved the line: down = toward Under) and the first app to move (only among apps whose every move is
         stored, and only when the next app moved more than one poll window later - otherwise none is named).
  calls  the Grader's past calls on this player beside the results, read from the Public Record's own stored P1 export with the
         Record's own filters (results_stated: rec-b1 hidden rows, the Map 1 hold, the 57% rule; pushes apart), so the calls
         counted here are exactly the ones the Record counts. Leans ride along marked counted=false. Closing line per call
         from closing_lines (saved at lock); POTD calls flagged from potd.json. A summary only from 5 counted calls (counts).
  odds   this match's series prices over time (moneyline ml_quotes: Polymarket / Kalshi, per team, change points only) and the
         exchange baseline chance logged before the start (ml_forecasts, ml-baseline-1). Exact-score prices: none are stored.

Bounds: <= MAX_POINTS points per series (downsampled; every line / side change kept), <= MAX_EVENTS moves, <= MAX_CALLS calls,
one bounded read per answer inside the route's shared single flight (archive_api: 700 members = one build). Never a grade
input: nothing here is read by the grader, stakes, forecasts, settlement or the record."""
import os
import re
import sys
import threading
import time
from collections import namedtuple
from datetime import datetime, timezone

VERSION = "arch-1"
MAX_POINTS = 200            # per series (spec: bounded payload, <= 200 points per series)
MAX_EVENTS = 200
MAX_CALLS = 200
PICKS_MAX = 40              # lines of one app's offer read (newest first)
FC_MAX = 2000               # forecast rows read across them
POLL_S = 180                # a move seen within this of another app's move: the order between the two is not known
SUMMARY_MIN = 5             # spec S14: the summary only from 5 settled counted calls
CALLS_CHECK_S = 300         # the P1 export is looked at again at most this often
QUOTES_MAX = 20000          # ml_quotes rows read for one match
BASELINE_MAX = 4000
NO_EXACT_SCORE = "No book exact-score prices are stored."

LABEL = {"underdog": "Underdog", "prizepicks": "PrizePicks"}
_LT_LABEL = {"goblin": "Goblin", "demon": "Demon"}
_SIDE = {"More": "over", "Less": "under", "over": "over", "under": "under", "Over": "over", "Under": "under"}


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _ts(s):
    if s is None or s == "":
        return None
    if isinstance(s, (int, float)):
        return float(s)
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if t is not None else None


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _hltv_key(mid):
    s = str(mid or "")
    m = re.fullmatch(r"hltv[-:](\d+)", s)
    return f"hltv:{m.group(1)}" if m else s or None


def _label(book, lt):
    return LABEL.get(book, book) + (f" {_LT_LABEL[lt]}" if lt in _LT_LABEL else "")


# ================================================================================================================ downsampling

def downsample(points, cap=MAX_POINTS, keys=("line", "side")):
    """Oldest-first points -> at most cap of them. Always kept: the first, the last, and every point whose `keys` differ from the
    point before it (a line move or a side flip is never dropped while there is room). The rest are spread evenly."""
    pts = list(points)
    if len(pts) <= cap:
        return pts
    must = {0, len(pts) - 1}
    for i in range(1, len(pts)):
        if any(pts[i - 1].get(k) != pts[i].get(k) for k in keys):
            must.add(i)
    if len(must) >= cap:                                    # more changes than room: the newest changes win, the first stays
        keep = sorted(must - {0})[-(cap - 1):]
        return [pts[0]] + [pts[i] for i in keep]
    rest = [i for i in range(len(pts)) if i not in must]
    room = cap - len(must)
    step = len(rest) / room
    picked = {rest[int(k * step)] for k in range(room)}
    return [pts[i] for i in sorted(must | picked)]


# ================================================================================================================ chance trail

def rows_to_points(rows):
    """Forecast rows (logged_at, line, pick, p_pick, p_more), any order -> points oldest first {at, line, side, p, p_over}.
    A row without a time, a line, a side or a chance strictly inside (0, 1) is left out (missing is never 0)."""
    out = []
    for r in rows:
        at, line, side, p = r[0], _num(r[1]), _SIDE.get(r[2]), _num(r[3])
        if not at or line is None or side is None or p is None or not 0 < p < 1:
            continue
        po = _num(r[4]) if len(r) > 4 else None
        if po is None or not 0 < po < 1:
            po = p if side == "over" else 1 - p
        out.append({"at": str(at), "line": line, "side": side, "p": p, "p_over": po})
    out.sort(key=lambda p: (_ts(p["at"]) or 0, p["at"]))
    return out


def printed(points, prop, mapper=None):
    """ec-1: each point at the chance members were shown when it was logged (esports_cal.forward_export, the Record's own
    mapping: rows logged after the calibration layer went live get the calibrated chance of the SAME side; earlier rows keep
    their logged chance). Off / no artifact: unchanged. -> new points {at, line, side, p} with p rounded to 0.1%."""
    if mapper is None:
        try:
            import esports_cal
            mapper = esports_cal.forward_export
        except Exception:                                   # noqa: BLE001 - no layer = the logged chance, as the Record reads it
            mapper = None
    rows = [{"logged": p["at"], "prop": prop, "p": p["p_over"]} for p in points]
    if mapper is None:
        mapped = rows
    else:
        try:
            mapped = (mapper({"rows": rows}) or {}).get("rows")
        except Exception:                                   # noqa: BLE001 - the layer is there but failed: no trail at all
            return []
        if mapped is None or len(mapped) != len(points):
            return []
    out = []
    for p, m in zip(points, mapped):
        po = _num(m.get("p"))
        if po is None or not 0 < po < 1:
            continue
        side_p = po if p["side"] == "over" else 1 - po
        out.append({"at": p["at"], "line": p["line"], "side": p["side"], "p": round(side_p, 3)})
    return out


def read_chance(con, slug, player_id, prop, scope, line_type, book):
    """One bounded read of the pick log: every saved forecast of this app's offer (any line it posted) -> raw points."""
    picks = con.execute("SELECT id FROM picks WHERE match_slug = ? AND player_id = ? AND prop = ? AND COALESCE(scope, '12') = ? "
                        "AND COALESCE(line_type, 'standard') = ? AND COALESCE(book, 'underdog') = ? AND test IN (0, 2) "
                        "ORDER BY id DESC LIMIT ?", (slug, player_id, prop, scope, line_type, book, PICKS_MAX)).fetchall()
    ids = [p[0] for p in picks]
    if not ids:
        return []
    q = ",".join("?" * len(ids))
    rows = con.execute(f"SELECT logged_at, line, pick, p_pick, p_more FROM forecasts WHERE pick_id IN ({q}) "
                       f"ORDER BY id DESC LIMIT ?", (*ids, FC_MAX)).fetchall()
    return rows_to_points([tuple(r) for r in rows])


# ================================================================================================================ app series

def _app(x, now):
    """One app's offer: its series (lh-1 app_series), whether every move of it is stored, its opening."""
    import workspace_linehist as lh
    pts = lh.app_series(x, now)
    full = bool(lh._stored(x))                             # the move store holds this offer (else only open / last are known)
    book, lt = lh._book(x), lh._line_type(x)
    opened = next(({"at": p["at"], "line": p["line"]} for p in pts if p.get("line") is not None), None)
    series = [{"at": p["at"], "line": p.get("line"), "kind": p.get("kind"),
               **({k: p[k] for k in ("higher", "lower") if p.get(k) is not None})} for p in pts]
    return {"platform": book, "line_type": lt, "label": _label(book, lt), "row_id": str(x.get("id")), "current": _num(x.get("line")),
            "opened": opened, "full_series": full, "points": downsample(series, keys=("line", "kind", "higher", "lower")),
            "moves": sum(1 for p in pts if p.get("kind") == "move")}


def events(apps):
    """Every line change of every app, newest first: {at, platform, label, kind (open / move / pulled / payout), from, to,
    dir (up / down), toward (over / under: a line moved up moves toward Over)}."""
    out = []
    for a in apps:
        prev = None
        for p in a["points"]:
            line, kind = p.get("line"), p.get("kind")
            e = {"at": p["at"], "platform": a["platform"], "line_type": a["line_type"], "label": a["label"], "kind": kind, "from": prev, "to": line}
            if kind == "move" and prev is not None and line is not None and line != prev:
                e["dir"] = "up" if line > prev else "down"
                e["toward"] = "over" if line > prev else "under"
            elif kind in ("payout", "price"):               # same line, new payout (Underdog) or price (a sportsbook)
                e.update({k: p[k] for k in ("higher", "lower", "over", "under") if p.get(k) is not None})
            elif kind not in ("open", "pulled", "seen"):
                continue
            out.append(e)
            if line is not None:
                prev = line
    out.sort(key=lambda e: (_ts(e["at"]) or 0), reverse=True)
    return out[:MAX_EVENTS]


def first_to_move(apps, poll_s=POLL_S):
    """The app whose line moved first, or None. Only each platform's own standard line counts (two distinct platforms needed),
    only apps whose every move is stored count (full_series), each must have been
    seen open before that first move, and the next app's first move must come more than one poll window later (two moves
    closer than that: the stores cannot say which came first). {platform, line_type, label, at, from, to, dir, toward,
    followed: [{platform, label, at, lag_s}], basis}."""
    firsts, platforms = [], set()
    for a in apps:
        # one series per platform: its own standard line (a Goblin / Demon line of the same app is not another book)
        if not a.get("full_series") or (a.get("line_type") or "standard") != "standard" or a["platform"] in platforms:
            continue
        platforms.add(a["platform"])
        prev, first = None, None
        for p in a["points"]:
            if p.get("kind") == "move" and prev is not None and p.get("line") is not None and p["line"] != prev:
                first = (p, prev)
                break
            if p.get("line") is not None:
                prev = p["line"]
        firsts.append((a, first))
    moved = sorted([(a, f) for a, f in firsts if f], key=lambda t: _ts(t[1][0]["at"]) or 0)
    if not moved:
        return None
    lead, (p, prev) = moved[0]
    t0 = _ts(p["at"])
    if t0 is None:
        return None
    # compared = the apps already listed when the first move came (an app that opened later could not have moved first)
    firsts = [(a, f) for a, f in firsts if (_ts((a.get("opened") or {}).get("at")) or float("inf")) <= t0]
    if len(firsts) < 2:
        return None
    if len(moved) > 1 and (_ts(moved[1][1][0]["at"]) or 0) - t0 <= poll_s:
        return None
    return {"platform": lead["platform"], "line_type": lead["line_type"], "label": lead["label"], "at": p["at"], "from": prev,
            "to": p["line"], "dir": "up" if p["line"] > prev else "down", "toward": "over" if p["line"] > prev else "under",
            "followed": [{"platform": a["platform"], "line_type": a["line_type"], "label": a["label"], "at": f[0]["at"],
                          "lag_s": int((_ts(f[0]["at"]) or 0) - t0)} for a, f in moved[1:]],
            "basis": f"First stored line move among {len(firsts)} apps with every move stored; a move within {poll_s // 60} "
                     f"minutes of another app's is not ordered."}


# ================================================================================================================ line answer

def _held(rec):
    sc = (rec or {}).get("scout") or {}
    return bool(sc.get("hold") or sc.get("chance_withheld"))


def verify(rec, x, band):
    """True when the newest saved point at the row's own line is the chance the row prints now (same side, same 0.1%). A row
    that prints no chance, or prints one the saved trail does not end on (a later display layer, a member-typed line in the
    log, a calibration table changed since), gets no band - never a number members were not shown."""
    sc = (rec or {}).get("scout") or {}
    if sc.get("p_side") is None or sc.get("side") not in ("over", "under"):
        return False
    line = _num(x.get("line"))
    mine = [p for p in band if p["line"] == line]
    return bool(mine) and mine[-1]["side"] == sc["side"] and abs(mine[-1]["p"] - round(float(sc["p_side"]), 3)) < 6e-4


def line_doc(srv, x, siblings, now=None, reader=None):
    """tab=line for one CS2 board row. siblings = every app's row of this prop and maps (the row itself included or not)."""
    import workspace_api as wa
    import workspace_linehist as lh
    now = time.time() if now is None else now
    lh.refresh(now)
    rows = []
    for o in [x] + [s for s in siblings or [] if s is not None and s is not x]:
        if not any(r.get("id") == o.get("id") and lh._book(r) == lh._book(o) for r in rows):
            rows.append(o)
    rec = wa.record_of(x)
    held = _held(rec)
    apps, seen = [], set()
    for o in rows:
        k = (lh._book(o), lh._line_type(o))
        if k in seen:
            continue
        seen.add(k)
        a = _app(o, now)
        a["selected"] = o is x
        a["chance"] = []
        apps.append((o, a))
    chance_ok = not held
    if chance_ok:
        con = None
        if not wa._FC_SLOTS.acquire(timeout=1.0):          # the pick-log read slots are busy: a retry, never a band-less answer
            raise RuntimeError("pick log read slots busy")
        try:
            con = reader() if reader else srv.picklog._read_db()
            for o, a in apps:
                orec = wa.record_of(o)
                if _held(orec) or o.get("state") == "SCOUT":
                    continue
                pts = read_chance(con, wa._slug_of(o), o.get("player_id"), o.get("prop"), str(o.get("scope") or "12"),
                                  wa.line_type_of(o), wa._book(o))
                posted = {p["line"] for p in a["points"] if p.get("line") is not None} | {a["current"]}
                band = [p for p in printed(pts, o.get("prop")) if p["line"] in posted]
                a["chance"] = downsample(band) if verify(orec, o, band) else []
        except Exception:                                   # noqa: BLE001 - no read = no band, never a guessed one
            chance_ok = False
            for _, a in apps:
                a["chance"] = []
        finally:
            if con is not None:
                con.close()
            wa._FC_SLOTS.release()
    sc = rec["scout"]
    nowpt = None if held or sc.get("p_side") is None else {"at": _iso(now), "line": _num(x.get("line")), "side": sc.get("side"),
                                                            "p": round(float(sc["p_side"]), 3), "grade": sc.get("grade"),
                                                            "platform": wa._book(x)}
    app_docs = [a for _, a in apps]
    return {"sport": "cs2", "version": VERSION, "tab": "line", "as_of": _iso(now),
            "prop": {"book": wa._book(x), "id": str(x.get("id")), "player": rec["player"]["name"], "player_id": x.get("player_id"),
                     "stat": x.get("prop"), "stat_label": rec["market"]["stat_label"], "period": rec["market"]["period"],
                     "period_label": rec["market"]["period_label"], "line": _num(x.get("line")), "line_type": wa.line_type_of(x),
                     "start": rec["event"]["start_utc"], "lock": rec["event"]["lock_utc"], "event_id": rec["event"]["id"]},
            "apps": app_docs, "now": nowpt, "chance_available": bool(chance_ok and any(a["chance"] for a in app_docs)),
            "events": events(app_docs), "first_to_move": first_to_move(app_docs),
            "books": {"available": False, "series": [], "reason": "No sportsbook player-prop prices are stored for CS2."},
            "limits": {"points_per_series": MAX_POINTS, "events": MAX_EVENTS},
            "basis": {"chance": "The Grader's saved forecast at each regrade of each app's line (the chance members were shown "
                                "then), never recomputed; shown only when the newest one is the chance the row prints now.",
                      "lines": "Every app's stored line moves; an app without a stored move log shows its opening and current line."}}


# ================================================================================================================ calls (P1 index)

_IDX = {"key": None, "checked": 0.0, "by_id": {}, "at": None, "rule": None, "lock": threading.Lock()}


def reset():
    with _IDX["lock"]:
        _IDX.update(key=None, checked=0.0, by_id={}, at=None, rule=None)


def _filtered(export):
    """The Record's own row filters (results_stated.rule_picks): rec-b1 hidden rows out, the Map 1 hold. -> (rows, pushes)."""
    import results_stated as rs
    rows = [r for r in (export or {}).get("rows") or [] if not rs.hidden_from_members(r)]
    pushes = list((export or {}).get("pushes") or [])
    if rs.map1_staked_settled(export) < rs.MAP1_RESULTS_MIN_STAKED:
        rows = [r for r in rows if (r.get("scope") or "12") != "1"]
        pushes = [r for r in pushes if (r.get("scope") or "12") != "1"]
    return rows, pushes


def _call(r, push, meta):
    """One call row from one P1 row (+ its pick-log identity)."""
    import results_stated as rs
    from grader import grade_from_p
    p = _num(r.get("p"))
    side = None if p is None else ("over" if p >= 0.5 else "under")
    side_p = None if p is None else max(p, 1 - p)
    letter = None if side_p is None else grade_from_p(side_p)
    line = _num(r.get("line")) if not push else _num(meta.get("line"))
    actual = _num(r.get("actual")) if not push else line
    if push:
        result, won = "push", None
    elif r.get("over") in (0, 1):
        result = "over" if r["over"] else "under"
        won = None if side is None else (result == side)
    else:
        result, won = None, None
    counted = side_p is not None and side_p >= rs.RULE and (push or r.get("over") in (0, 1))
    return {"date": str(r.get("start") or "")[:10], "start": r.get("start"), "match": r.get("match"), "opponent": meta.get("opponent") or None,
            "team": meta.get("team") or None, "stat": r.get("prop"), "scope": r.get("scope") or "12",
            "market": f"{rs.STAT.get(r.get('prop'), r.get('prop'))} {rs.SCOPE.get(r.get('scope') or '12', r.get('scope'))}",
            "book": r.get("book") or meta.get("book"), "line": line, "actual": actual,
            "call": None if side is None else {"side": side, "p": round(side_p, 3), "letter": letter if letter != "C" else "Lean"},
            "result": result, "grader_side_won": won, "counted": bool(counted), "pick_id": meta.get("pick_id"),
            "player_id": meta.get("player_id"), "nick": meta.get("nick"), "logged": r.get("logged")}


def _meta_for(con, fids):
    """forecast id -> pick-log identity (player id, nick, team, opponent, book, line, pick id): primary-key reads in chunks."""
    out, fids = {}, [f for f in fids if f is not None]
    for i in range(0, len(fids), 500):
        part = fids[i:i + 500]
        q = ",".join("?" * len(part))
        for fid, line, pid, nick, team, opp, book, pk in con.execute(
                f"SELECT f.id, f.line, p.player_id, p.player, p.team, p.opponent, p.book, p.id FROM forecasts f "
                f"JOIN picks p ON p.id = f.pick_id WHERE f.id IN ({q})", part):
            out[fid] = {"line": line, "player_id": pid, "nick": nick, "team": team, "opponent": opp, "book": book, "pick_id": pk}
    return out


_CALL_FIELDS = ("date", "start", "match", "opponent", "team", "stat", "scope", "market", "book", "line", "actual", "side", "p",
                "letter", "result", "grader_side_won", "counted", "pick_id", "player_id", "nick", "logged")
CallT = namedtuple("CallT", _CALL_FIELDS)        # ~17k Record rows on live (Dec 20): one compact tuple each, shared strings


def _compact(c):
    call = c.pop("call") or {}
    c.update(side=call.get("side"), p=call.get("p"), letter=call.get("letter"))
    for k in ("date", "stat", "scope", "market", "book", "result", "side", "letter"):
        if isinstance(c.get(k), str):
            c[k] = sys.intern(c[k])
    return CallT(**c)


def call_dict(t):
    """The member row of one indexed call."""
    d = t._asdict()
    side, p, letter = d.pop("side"), d.pop("p"), d.pop("letter")
    d["call"] = None if side is None else {"side": side, "p": p, "letter": letter}
    return d


def build_index(export, reader):
    """{pick-log player id: [calls]} (newest first) from the Record's export. reader() -> a pick-log read connection."""
    rows, pushes = _filtered(export)
    con = reader()
    try:
        meta = _meta_for(con, [r.get("forecast_id") for r in rows + pushes])
    finally:
        con.close()
    by_id = {}
    for r, push in [(r, False) for r in rows] + [(r, True) for r in pushes]:
        m = meta.get(r.get("forecast_id"))
        if not m:
            continue
        c = _compact(_call(r, push, m))
        if m.get("player_id") is not None:
            by_id.setdefault(str(m["player_id"]), []).append(c)
    for v in by_id.values():
        v.sort(key=lambda c: (str(c.start or ""), str(c.logged or "")), reverse=True)
    return by_id


def _export_key(srv):
    """(at, bytes) of the stored export, read in SQLite (json_extract) without loading it into Python, or None (then the export
    itself is read). The index is rebuilt only when this changes: once per learning cycle, never per request."""
    try:
        import learning
        from pathlib import Path
        path = Path(learning.DB_PATH)
        if not path.exists():
            return None
        import sqlite3
        con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            r = con.execute("SELECT json_extract(v, '$.at'), length(v) FROM meta WHERE k = 'p1_units'").fetchone()
        finally:
            con.close()
        return tuple(r) if r and r[0] else None
    except Exception:                                       # noqa: BLE001
        return None


def p1_index(srv, reader=None, now=None):
    """The per-process call index, rebuilt only when the Record's export changes (looked at every CALLS_CHECK_S, one builder;
    other callers use the index as it stands)."""
    now = time.time() if now is None else now
    if now - _IDX["checked"] < CALLS_CHECK_S and _IDX["key"] is not None:
        return _IDX
    if not _IDX["lock"].acquire(timeout=20):
        if _IDX["key"] is None:                            # never built: a retry (503), never an empty list as an answer
            raise RuntimeError("calls index is being built")
        return _IDX
    try:
        if now - _IDX["checked"] < CALLS_CHECK_S and _IDX["key"] is not None:
            return _IDX
        key = _export_key(srv)
        if key is None or key != _IDX["key"]:
            read = getattr(srv, "_p1_export_printed", None) or srv._p1_export   # ec-1: the chance members were shown
            export = read()
            if key is None:
                key = ("loaded", (export or {}).get("at"), len((export or {}).get("rows") or []), len((export or {}).get("pushes") or []))
            if key != _IDX["key"]:
                by_id = build_index(export, reader or srv.picklog._read_db)
                import results_stated as rs
                _IDX.update(key=key, by_id=by_id, at=(export or {}).get("at"),
                            rule=f"The favoured side when its printed chance was {round(rs.RULE * 100)}% or more")
            del export
        _IDX["checked"] = now
        return _IDX
    finally:
        _IDX["lock"].release()


def _potd_keys(reader):
    """{(match slug, stat, maps, player id)} of the frozen CS2 Picks of the Day (potd.json; resolved through their pick ids)."""
    try:
        import potd
        ids = [((p.get("settle") or {}).get("pick_id")) for p in potd.picks("cs2")]
    except Exception:                                       # noqa: BLE001
        return set()
    ids = [i for i in ids if isinstance(i, int)]
    if not ids:
        return set()
    con = reader()
    try:
        q = ",".join("?" * len(ids))
        return {(m, pr, s or "12", str(pid)) for m, pr, s, pid in
                con.execute(f"SELECT match_slug, prop, scope, player_id FROM picks WHERE id IN ({q})", ids)}
    finally:
        con.close()


def _closing_by(nick, calls):
    """{(hltv key, stat, maps, book): closing line} for the markets these calls cover (closing_lines.rows_for: one indexed,
    bounded read per player / stat / maps / app; a stale closing is left off)."""
    try:
        import closing_lines as cl
    except Exception:                                       # noqa: BLE001
        return {}
    out = {}
    for prop, scope, book in sorted({(c["stat"], c["scope"], c.get("book") or "underdog") for c in calls})[:8]:
        for r in cl.rows_for(cl.norm(nick), prop, scope, book, "standard"):
            k = (_hltv_key(r.get("event_id")), prop, scope, book)
            if k not in out and _num(r.get("line")) is not None and not cl.is_stale(r):
                out[k] = {"closing": _num(r["line"]), "opened": _num(r.get("open_line"))}
    return out


def calls_doc(srv, x, reader=None, now=None):
    """tab=calls for the board row's own player."""
    import workspace_api as wa
    idx = p1_index(srv, reader, now)
    pid, nick = x.get("player_id"), wa._nick(x)
    # by the pick log's player id only (a name match could attach a namesake's calls; older rows logged under another id stay
    # unlinked - an under-count, never a wrong row)
    got = {id(c): c for c in idx["by_id"].get(str(pid), [])} if pid is not None else {}
    calls = [call_dict(c) for c in sorted(got.values(), key=lambda c: (str(c.start or ""), str(c.logged or "")), reverse=True)]
    rd = reader or srv.picklog._read_db
    potd = _potd_keys(rd)
    closing = _closing_by(nick, calls[:MAX_CALLS])
    out = []
    for c in calls[:MAX_CALLS]:
        d = {k: v for k, v in c.items() if k not in ("pick_id", "player_id", "nick", "logged")}
        d["potd"] = (c.get("match"), c.get("stat"), c.get("scope"), str(c.get("player_id"))) in potd
        cl = closing.get((_hltv_key(c.get("match")), c.get("stat"), c.get("scope"), c.get("book") or "underdog"))
        d["closing"] = cl["closing"] if cl else None
        d["opened"] = cl["opened"] if cl and cl.get("opened") is not None and cl["opened"] != cl["closing"] else None
        out.append(d)
    counted = [c for c in calls if c["counted"]]
    settled = [c for c in counted if c["result"] in ("over", "under")]
    summary = None
    if len(settled) >= SUMMARY_MIN:
        lines = [c["line"] for c in settled if c["line"] is not None]
        acts = [c["actual"] for c in settled if c["actual"] is not None]
        summary = {"calls": len(settled), "grader_side": sum(1 for c in settled if c["grader_side_won"]),
                   "other_side": sum(1 for c in settled if c["grader_side_won"] is False),
                   "pushes": sum(1 for c in counted if c["result"] == "push"),
                   "avg_line": round(sum(lines) / len(lines), 2) if lines else None,
                   "avg_result": round(sum(acts) / len(acts), 2) if acts else None}
    return {"sport": "cs2", "version": VERSION, "tab": "calls", "as_of": idx.get("at"), "player": {"id": pid, "name": nick},
            "rule": idx.get("rule"), "calls": out, "total": len(calls), "trimmed": max(0, len(calls) - MAX_CALLS),
            "summary": summary, "summary_min": SUMMARY_MIN, "record": {"sport": "cs2", "path": "/record"},
            "basis": "The Public Record's own stored calls (same rows, same rule, pushes apart); a call under the rule is shown "
                     "as counted=false. Closing line = the app's line saved at lock."}


# ================================================================================================================ odds (series)

def _ml_db():
    try:
        import moneyline
        return moneyline.db_path()
    except Exception:                                       # noqa: BLE001
        from pathlib import Path
        return Path(os.environ.get("CS2_DATA_DIR") or Path(__file__).resolve().parent) / ".cache" / "ml_snapshots.db"


def _ro(path):
    import sqlite3
    if not path.exists():
        return None
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)


def quote_series(rows):
    """ml_quotes rows (platform, received_ts, team_name, prob, bid, ask, usable) oldest first -> {(platform, team): [{at, p}]}:
    usable rows only, p = the quote's chance (else the bid / ask midpoint), change points only."""
    out = {}
    for platform, at, team, prob, bid, ask, usable in rows:
        if not usable or not team:
            continue
        p = _num(prob)
        if p is None and _num(bid) is not None and _num(ask) is not None:
            p = (float(bid) + float(ask)) / 2
        if p is None or not 0 < p < 1:
            continue
        s = out.setdefault((platform, team), [])
        p = round(p, 3)
        if s and s[-1]["p"] == p:
            continue
        s.append({"at": at, "p": p})
    return out


def odds_doc(srv, x, now=None, path=None):
    """tab=odds: this match's series prices over time + the exchange baseline logged before the start."""
    import workspace_api as wa
    now = time.time() if now is None else now
    mid, kind = wa.event_id(x)
    rec = wa.record_of(x)
    doc = {"sport": "cs2", "version": VERSION, "tab": "odds", "as_of": _iso(now), "match_id": mid if kind == "canonical" else None,
           "teams": rec["event"]["teams"], "start": rec["event"]["start_utc"], "series": [], "baseline": [],
           "exact_score": {"available": False, "reason": NO_EXACT_SCORE},
           "limits": {"points_per_series": MAX_POINTS}}
    if kind != "canonical":
        doc["reason"] = "This match has no canonical id, so no stored price is tied to it."
        return doc
    con = _ro(path or _ml_db())
    if con is None:
        return doc
    try:
        rows = con.execute("SELECT platform, received_ts, team_name, prob, bid, ask, usable FROM ml_quotes WHERE match_id = ? "
                           "ORDER BY received_ts LIMIT ?", (mid, QUOTES_MAX)).fetchall()
        base = con.execute("SELECT logged_ts, prob_a, team_a, team_b, platform, available FROM ml_forecasts WHERE match_id = ? "
                           "AND model_version = 'ml-baseline-1' ORDER BY logged_ts LIMIT ?", (mid, BASELINE_MAX)).fetchall()
    finally:
        con.close()
    start = _ts(rec["event"]["start_utc"])
    for (platform, team), pts in sorted(quote_series(rows).items()):
        doc["series"].append({"platform": platform, "label": {"polymarket": "Polymarket", "kalshi": "Kalshi"}.get(platform, platform),
                              "team": team, "points": downsample(pts, keys=("p",))})
    bl = []
    for at, pa, ta, tb, platform, avail in base:
        p = _num(pa)
        if not avail or p is None or not 0 < p < 1 or (start is not None and (_ts(at) or 0) > start):
            continue
        if bl and bl[-1]["p_a"] == round(p, 3) and bl[-1]["team_a"] == ta:
            continue
        bl.append({"at": at, "team_a": ta, "team_b": tb, "p_a": round(p, 3), "platform": platform})
    doc["baseline"] = downsample(bl, keys=("p_a", "team_a"))
    doc["basis"] = ("Exchange prices saved for this match (each team's own market, change points only) and the exchange "
                    "baseline chance logged before the start (ml-baseline-1). Not a Grader grade.")
    return doc
