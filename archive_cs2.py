"""arch-1 (PLAN B5 / WAVE_B_SPEC S13 + S14, SCOUT_ARCHIVE_1220, on unless "0"): the deep line archive of one CS2 board row - DATA
ONLY (Codex's member UI draws it). Contract: cs2_scout_ops/logs/upgrade_1220/archive_api.md. Routes: archive_api.py.

Three answers, each built from what Grader already stored (no new source, no provider request, nothing written):

  line   every app's line (and Underdog payout) over time with its open time (lh-1's tailed move stores: PrizePicks
         pp_lines.jsonl, Underdog ud_moves.db; the row's own open_line / first_seen / moved_at where they hold nothing), the
         Grader's STATED chance at each saved regrade of each app's offer (pick log forecasts: what Grader said then, at the line
         it graded then - never a re-read of an old line with today's model; ec-1 rows mapped to the calibrated chance members
         were shown, through esports_cal.forward_export, the Record's own mapping), the move list (newest first, with the
         direction it moved the line: down = toward Under) and the first app to move (only among apps whose every move is
         stored, and only when every other app is proven to have still stood at its old line when that move was read -
         first_to_move - otherwise none is named).
  calls  the Grader's past calls on this player beside the results, read from the Public Record's own stored P1 export with the
         Record's own filters (results_stated: rec-b1 hidden rows, the Map 1 hold, the 57% rule; pushes apart), so the calls
         counted here are exactly the ones the Record counts. Leans ride along marked counted=false. Closing line per call
         from closing_lines (saved at lock); POTD calls flagged from potd.json. A summary only from 5 counted calls (counts).
  odds   this match's series prices over time (moneyline ml_quotes: Polymarket / Kalshi, per team, change points only) and the
         exchange baseline chance logged before the start (ml_forecasts, ml-baseline-1). Exact-score prices: none are stored.

Bounds: <= MAX_POINTS points per series (downsampled; every line / side change kept), <= MAX_EVENTS moves, <= MAX_CALLS calls,
one bounded read per answer inside the route's shared single flight (archive_api: 700 members = one build). Never a grade
input: nothing here is read by the grader, stakes, forecasts, settlement or the record."""
import json
import math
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
# review #4: a move is stamped with Grader's READ time, so it happened up to one read gap earlier. The longest gap between two
# reads of each CS2 feed: PrizePicks REFRESH 120 s, up to 600 s on failures (prizepicks.next_wait / _provider_delay cap);
# Underdog REFRESH 300 s, up to BACKOFF_MAX 600 s. 60 s slack for the refresh thread itself.
READ_GAP_S = {"prizepicks": 660, "underdog": 660}
SUMMARY_MIN = 5             # spec S14: the summary only from 5 settled counted calls
CALLS_CHECK_S = 300         # the P1 export is looked at again at most this often
QUOTES_MAX = 20000          # ml_quotes rows read for one match
BASELINE_MAX = 4000
SOURCE_SWITCH = "2026-12-05T00:00:00+00:00"   # BO3.gg removed (HLTV-only): older pick-log player ids may be BO3.gg ids
NO_EXACT_SCORE = "No book exact-score prices are stored."

_READ_SLOTS = threading.BoundedSemaphore(2)     # pick-log reads of archive builds (review #10: not the card's _FC_SLOTS)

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
    """Forecast rows (logged_at, line, pick, p_pick[, ...]), any order -> points oldest first {at, line, side, p, p_over}.
    A row without a time, a line, a side or a chance strictly inside (0, 1) is left out (missing is never 0).
    p_over is ALWAYS the logged side chance read from the Over (p_pick, or 1 - p_pick for an Under) - never the logged p_more:
    on a whole-number line the push share makes 1 - p_more differ from the p_pick members were shown (review #5: a 26.0 Under
    logged at 58.0% with p_more 0.36 must print 58.0%, not 64.0%)."""
    out = []
    for r in rows:
        at, line, side, p = r[0], _num(r[1]), _SIDE.get(r[2]), _num(r[3])
        if not at or line is None or side is None or p is None or not 0 < p < 1:
            continue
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
        if m.get("cal_v") is None and abs(side_p - p["p"]) > 5e-4:
            continue                                        # not calibrated, yet not the logged side chance: never printed
        out.append({"at": p["at"], "line": p["line"], "side": p["side"], "p": round(side_p, 3)})
    return out


# review #11: the band reads board grades only (recap.board_line: test 2, or test 0 with board provenance - a member-typed line
# is never in it) of exactly this platform (no COALESCE: a NULL-book member row is not an Underdog board grade)
_BOARD_SQL = "(test = 2 OR (test = 0 AND on_board = 1))"


def read_chance(con, slug, player_id, prop, scope, line_type, book):
    """One bounded read of the pick log: every saved forecast of this app's offer (any line it posted) -> raw points."""
    picks = con.execute("SELECT id FROM picks WHERE match_slug = ? AND player_id = ? AND prop = ? AND COALESCE(scope, '12') = ? "
                        f"AND COALESCE(line_type, 'standard') = ? AND book = ? AND {_BOARD_SQL} "
                        "ORDER BY id DESC LIMIT ?", (slug, player_id, prop, scope, line_type, book, PICKS_MAX)).fetchall()
    ids = [p[0] for p in picks]
    if not ids:
        return []
    q = ",".join("?" * len(ids))
    rows = con.execute(f"SELECT logged_at, line, pick, p_pick FROM forecasts WHERE pick_id IN ({q}) "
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


def _proven_after(a, first, t0, prev_line, gap, now):
    """True when app a's line provably still stood at its old line when the leader's move was read (t0): a stored reading of a at
    that old line at or after t0 (an Underdog payout change, a sportsbook price change - a read that saw the old line), or -
    where the platform's longest read gap is known - its own first move read more than that gap after t0 (no move: now more
    than that gap after t0). A move is stamped with the time Grader READ it, so it happened up to one read gap earlier."""
    t_move = _ts(first[0]["at"]) if first else None
    for p in a["points"]:
        t = _ts(p.get("at"))
        if t is None or t < t0 or (t_move is not None and t >= t_move):
            continue
        if p.get("line") is not None and p["line"] == prev_line:
            return True
    if gap is None:
        return False
    if t_move is not None:
        return t_move - t0 > gap
    return now is not None and now - t0 > gap


def first_to_move(apps, gaps=None, now=None):
    """The app whose line moved first, or None. Only each platform's own standard line counts (two distinct platforms needed),
    only apps whose every move is stored count (full_series), each must have been seen open before that first move, and EVERY
    other compared app must be proven to have still stood at its old line when the leader's move was read (_proven_after:
    a stored reading at the old line after it, or a first move later than that platform's longest read gap; gaps =
    {platform: seconds}, a platform without a known bound needs the stored reading). Otherwise none is named.
    {platform, line_type, label, at, from, to, dir, toward, followed: [{platform, label, at, lag_s}], basis}."""
    gaps = READ_GAP_S if gaps is None else gaps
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
    for a, f in firsts:
        if a is lead:
            continue
        old = f[1] if f else next((q["line"] for q in reversed(a["points"]) if q.get("line") is not None
                                   and (_ts(q.get("at")) or 0) <= t0), None)
        if old is None or not _proven_after(a, f, t0, old, gaps.get(a["platform"]), now):
            return None
    return {"platform": lead["platform"], "line_type": lead["line_type"], "label": lead["label"], "at": p["at"], "from": prev,
            "to": p["line"], "dir": "up" if p["line"] > prev else "down", "toward": "over" if p["line"] > prev else "under",
            "followed": [{"platform": a["platform"], "line_type": a["line_type"], "label": a["label"], "at": f[0]["at"],
                          "lag_s": int((_ts(f[0]["at"]) or 0) - t0)} for a, f in moved[1:]],
            "basis": f"First stored line move among {len(firsts)} apps; every other app was still read at its old line after "
                     f"it, or moved later than its longest gap between reads."}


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
        # review #10: the archive's OWN two read slots - never one of the card's shared /line slots (wa._FC_SLOTS), so archive
        # builds cannot make /line answer "busy" or card warm skip
        if not _READ_SLOTS.acquire(timeout=1.0):           # busy: a retry, never a band-less answer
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
            _READ_SLOTS.release()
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
            "events": events(app_docs), "first_to_move": first_to_move(app_docs, READ_GAP_S, now),
            "books": {"available": False, "series": [], "reason": "No sportsbook player-prop prices are stored for CS2."},
            "limits": {"points_per_series": MAX_POINTS, "events": MAX_EVENTS},
            "basis": {"chance": "The Grader's saved forecast at each regrade of each app's line (the chance members were shown "
                                "then), never recomputed; shown only when the newest one is the chance the row prints now.",
                      "lines": "Every app's stored line moves; an app without a stored move log shows its opening and current line."}}


# ================================================================================================================ calls (P1 index)

_IDX = {"key": None, "checked": 0.0, "by_id": {}, "markets": None, "at": None, "rule": None, "lock": threading.Lock(), "epoch": 0}
_FLIGHT = {"gate": threading.Lock(), "event": None, "market": None, "retry": 0.}
_MEMBER_WAIT = .32


class CallsPending(RuntimeError):
    """An archive read is already running. Its completion is not an empty record."""

# sel-1 (letter_containment, CS2_SEL1, live main 003d64298 since 2026-12-18 03:02 UTC): CS2 kills letters show as Lean on the board.
# A display layer (the logged grade keeps the model's letter), so a call logged after it is shown as Lean - by its logged time,
# never by today's flag. Counting is unchanged (the Record counts by the chance, not the letter).
SEL1_FROM = "2026-12-18T03:02:00+00:00"
_HLTVP = re.compile(r"hltvp-(\d+)")


def reset():
    with _IDX["lock"]:
        _IDX.update(key=None, checked=0.0, by_id={}, markets=None, at=None, rule=None, epoch=_IDX["epoch"] + 1)
        with _FLIGHT["gate"]:
            _FLIGHT["retry"] = 0.


def _filtered(export):
    """The Record's own row filters (results_stated.rule_picks): rec-b1 hidden rows out, the Map 1 hold. -> (rows, pushes)."""
    import results_stated as rs
    rows = [r for r in (export or {}).get("rows") or [] if not rs.hidden_from_members(r)]
    pushes = list((export or {}).get("pushes") or [])
    if rs.map1_staked_settled(export) < rs.MAP1_RESULTS_MIN_STAKED:
        rows = [r for r in rows if (r.get("scope") or "12") != "1"]
        pushes = [r for r in pushes if (r.get("scope") or "12") != "1"]
    return rows, pushes


def _sel1_held(prop, logged):
    try:
        import letter_containment as lc
        stats = lc.SEL_STATS.get("cs2", ())
    except Exception:                                       # noqa: BLE001
        stats = ("kills",)
    return prop in stats and str(logged or "") >= SEL1_FROM


def _stamp(value):
    """Only timestamps with an explicit UTC offset can identify a pregame forecast."""
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (OverflowError, ValueError):
        return None


_SWITCH = _stamp(SOURCE_SWITCH)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _verified_result(m, event):
    """Replay the approved scope reader over the saved HLTV settlement, never over team names."""
    from scope import scope_total
    try:
        outcome = json.loads(m["detail"])
    except (TypeError, ValueError, UnicodeError):
        return None
    if (not isinstance(outcome, dict) or outcome.get("source") != "hltv" or outcome.get("identity") != "hltv id"
            or str(outcome.get("hltv_match")) != event or outcome.get("rule_pending") or outcome.get("forfeited_maps")):
        return None
    per_map = outcome.get("per_map")
    if not isinstance(per_map, list) or not 1 <= len(per_map) <= 5:
        return None
    maps = []
    for n, pair in enumerate(per_map, 1):
        if not isinstance(pair, list) or len(pair) != 2:
            return None
        kills, hs = pair
        if type(kills) is not int or kills < 0 or (hs is not None and (type(hs) is not int or not 0 <= hs <= kills)):
            return None
        maps.append({"number": n, "kills": kills, "headshots": hs})
    total, used = scope_total(maps, m["scope"], m["stat"])
    if total is None or outcome.get("maps_used") != used:
        return None
    return total if _number(m["actual"]) and total == m["actual"] else None


def _call(r, push, m, *, pending=None, game=None, at=None):
    """One verified P1 forecast joined to its own published line and scoped result."""
    import results_stated as rs
    ref = re.fullmatch(r"hltv-([1-9][0-9]{0,14})", str(m["slug"]))
    # picklog test=2 is a board grade. Opening one rewrites test to 0 but keeps on_board=1.
    # Exclude owner tests (1), private member lines (0) and inferred legacy provenance (on_board=2).
    board = m["test"] == 2 or (m["test"] == 0 and m["on_board"] == 1)
    if (not ref or _hltv_key(r.get("match")) != _hltv_key(m["slug"]) or not board
            or m["player_slug"] != f'hltvp-{m["player_id"]}'
            or m["status"] not in ("settled", "push") or m["line_type"] != "standard"
            or not re.fullmatch(r"[1-9][0-9]{0,14}", str(m["player_id"])) or not m["nick"]
            or not m["team"] or not m["opponent"] or _norm(m["team"]) == _norm(m["opponent"])
            or m["stat"] not in rs.STAT or m["stat"] != r.get("prop")
            or m["scope"] not in rs.SCOPE or m["scope"] != r.get("scope")
            or not m["book"] or r.get("book", m["book"] if push else None) != m["book"]):
        return None
    start, logged = _stamp(r.get("start")), _stamp(r.get("logged"))
    first = _stamp(m["first_logged"])
    if (not start or not logged or not first or not _SWITCH <= first <= logged < start
            or (start - logged).total_seconds() < 1800 or logged != _stamp(m["logged"])
            or start != _stamp(m["start"]) or start != _stamp(m["forecast_start"])):
        return None
    line, p = m["line"], r.get("p")
    if (not _number(line) or line <= 0 or line != m["pick_line"] or not _number(p) or not 0 < p < 1
            or r.get("line", line if push else None) != line):
        return None
    side = "over" if p >= .5 else "under"
    stated = max(p, 1 - p)
    # A post-processing change in side cannot be attributed to the saved recommendation.
    if _SIDE.get(m["side"]) != side or not _number(m["p_pick"]) or not 0 < m["p_pick"] < 1:
        return None
    raw = r.get("p_raw", p)
    forecast = m["p_more"] if m["p_more"] is not None else (m["p_pick"] if side == "over" else 1 - m["p_pick"])
    if not _number(raw) or not _number(forecast) or not 0 < raw < 1 or abs(raw - forecast) > 1e-6:
        return None
    actual = _verified_result(m, ref[1])
    if actual is None and pending is not None:
        pending.defer(r, push, m, ref[1])
    if actual is None and game is not None:
        from archive_cs2_pairs import confirmed
        actual = confirmed(m, ref[1], game, at)
    if (actual is None or push != (actual == line) or (m["status"] == "push") != push or (not push and
            (not _number(r.get("actual")) or actual != r["actual"] or r.get("over") != int(actual > line)))):
        return None
    result = "push" if push else "over" if actual > line else "under"
    counted = stated >= rs.RULE
    grade = m["grade"]
    saved = (counted and not _sel1_held(m["stat"], logged.isoformat())
             and "p_raw" not in r and not r.get("cal_v") and grade in rs.LETTERS
             and _number(m["units"]) and m["units"] > 0
             and abs(m["p_pick"] - stated) <= 1e-6)
    return {"date": start.date().isoformat(), "start": start.isoformat(), "match": m["slug"],
            "opponent": m["opponent"], "team": m["team"], "stat": m["stat"], "scope": m["scope"],
            "market": f"{rs.STAT[m['stat']]} {rs.SCOPE[m['scope']]}", "book": m["book"], "line_type": m["line_type"],
            "line": line, "actual": actual, "call": {"side": side, "p": round(stated, 3),
            "grade_saved": saved, "letter": grade if saved else None}, "result": result,
            "grader_side_won": None if push else result == side, "counted": counted,
            "pick_id": m["pick_id"], "forecast_id": r["forecast_id"], "player_source": "hltv",
            "player_id": m["player_id"], "nick": m["nick"], "logged_at": logged.isoformat()}


def _meta_for(con, fids):
    """Bounded, indexed reads of just the exact pick and selected forecast."""
    out = {}
    for i in range(0, len(fids), 500):
        part = fids[i:i + 500]
        q = ",".join("?" * len(part))
        cur = con.execute(
            "SELECT f.id AS fid,f.line,f.match_start AS forecast_start,f.logged_at AS logged,f.pick AS side,"
            "f.p_pick,f.p_more,f.grade,f.units,p.player_id,p.slug AS player_slug,p.player AS nick,p.team,p.opponent,p.book,p.id AS pick_id,"
            "p.logged_at AS first_logged,p.match_slug AS slug,p.match_start AS start,p.prop AS stat,p.scope,"
            "p.line_type,p.line AS pick_line,p.status,p.actual,p.result AS detail,p.test,p.on_board,"
            "p.actual_maps,p.settled_at,p.lambda FROM forecasts f "
            f"JOIN picks p ON p.id=f.pick_id WHERE f.id IN ({q})", part)
        columns = [d[0] for d in cur.description]
        for row in cur:
            out[row[0]] = dict(zip(columns, row))
    return out


_CALL_FIELDS = ("date", "start", "match", "opponent", "team", "stat", "scope", "market", "book", "line_type", "line",
                "actual", "side", "p", "letter", "grade_saved", "result", "grader_side_won", "counted", "pick_id",
                "forecast_id", "player_source", "player_id", "nick", "logged_at")
CallT = namedtuple("CallT", _CALL_FIELDS)


def _compact(c):
    c.update(c.pop("call"))
    for k in ("date", "stat", "scope", "market", "book", "result", "side", "letter"):
        if isinstance(c.get(k), str):
            c[k] = sys.intern(c[k])
    return CallT(**c)


def call_dict(t):
    """Only send a stored letter when the underlying forecast agrees with the printed call."""
    d = t._asdict()
    d["call"] = {key: d.pop(key) for key in ("side", "p", "letter", "grade_saved")}
    d.pop("nick")
    return d


def _candidate(r):
    """Reject only rows that cannot pass _call, regardless of the metadata.

    Run after both the whole-record Map 1 hold and duplicate forecast check.
    Unit deduplication still includes every platform, direction and push.
    """
    if not re.fullmatch(r"hltv[-:][1-9][0-9]{0,14}", str(r.get("match"))):
        return False
    logged, start = _stamp(r.get("logged")), _stamp(r.get("start"))
    return bool(logged and start and logged >= _SWITCH and (start - logged).total_seconds() >= 1800)


def build_index(export, reader, *, market=None):
    """Only canonical, unique P1 units. A market always covers all players and books."""
    rows, pushes = _filtered(export)
    pending = {}
    for group, push in ((rows, False), (pushes, True)):
        for r in group:
            fid = r.get("forecast_id")
            if type(fid) is int and fid > 0:
                pending[fid] = None if fid in pending else (r, push)
    units = {}
    from archive_cs2_pairs import Index
    by_id = Index(_stamp((export or {}).get("at")))
    con = reader()
    try:
        ids = [fid for fid, pair in pending.items() if pair and _candidate(pair[0])]
        for start in range(0, len(ids), 500):
            part = ids[start:start + 500]
            if market is not None:
                # _call requires this exact pair, and the unit key includes both.
                # Keep every book, player and push, even without a stored pick key.
                # Filter only after global duplicate and Map 1 checks. Keep the
                # original batch boundaries for equal start / logged timestamps.
                part = [fid for fid in part if (pending[fid][0].get("prop"), pending[fid][0].get("scope")) == market]
            if not part:
                continue
            for fid, m in _meta_for(con, part).items():
                call = _call(*pending[fid], m, pending=by_id)
                if not call:
                    continue
                key = (call["player_id"], call["match"], call["stat"], call["scope"])
                units[key] = None if key in units else _compact(call)
    finally:
        con.close()
    for key, call in units.items():
        if call:
            by_id.setdefault(str(call.player_id), []).append(call)
        elif key[3] == "12":
            # Two verified calls already collide. No later proof can repair it.
            by_id.pairs.get((str(key[0]), key[2]), {}).pop(int(key[1][5:]), None)
    for calls in by_id.values():
        calls.sort(key=lambda c: (c.start, c.logged_at), reverse=True)
    by_id.log_size(market)
    return by_id


# review #6: only the fields the calls index reads, pulled in SQLite (json_each + one multi-path json_extract per row), never the
# whole ~29 MB export loaded into Python (~97 MB of objects at the live 17k rows of ~1.7 KB). Fields: the Record's filters
# (results_stated.hidden_from_members: lm0 live_source + logged; map1_staked_settled: scope, units, forecast_id), the ec-1
# mapping (logged, prop, p) and the call row itself.
_ROW_PATHS = ("match", "p", "over", "actual", "line", "prop", "scope", "start", "logged", "units", "forecast_id", "book")
_PUSH_PATHS = ("match", "p", "prop", "scope", "start", "logged", "units", "forecast_id", "book")


def thin_export(path):
    """The stored P1 export (learning meta 'p1_units') with only the fields above: {"at", "rows", "pushes"} or {}."""
    import sqlite3
    from pathlib import Path
    path = Path(path)
    if not path.exists():
        return {}
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone():
            return {}
        con.execute("BEGIN")  # one read snapshot for rows, pushes and publication time
        at = con.execute("SELECT json_extract(v, '$.at') FROM meta WHERE k = 'p1_units'").fetchone()
        if at is None:
            return {}
        out = {"at": at[0]}
        for key, paths in (("rows", _ROW_PATHS), ("pushes", _PUSH_PATHS)):
            sel = ", ".join(f"'$.{k}'" for k in paths)
            lst = []
            for vals, lt, lv in con.execute(
                    f"SELECT json_extract(j.value, {sel}), json_type(j.value, '$.lm0'), "
                    f"CASE json_type(j.value, '$.lm0') WHEN 'object' THEN json_extract(j.value, '$.lm0.live_source') "
                    f"WHEN 'text' THEN json_extract(j.value, '$.lm0') END "
                    f"FROM meta, json_each(meta.v, '$.{key}') j WHERE meta.k = 'p1_units'"):
                d = dict(zip(paths, json.loads(vals)))
                if key == "pushes" and d.get("book") is None:
                    d.pop("book", None)
                if lt == "object":
                    d["lm0"] = {"live_source": lv}
                elif lt == "text":
                    d["lm0"] = lv
                lst.append(d)
            out[key] = lst
        return out
    finally:
        con.close()


def _load_export(srv):
    """The thin export at the chance members were shown (ec-1: esports_cal.forward_export, the Record's own mapping)."""
    import learning
    import esports_cal
    return esports_cal.forward_export(thin_export(learning.DB_PATH))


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


def _current_index(now, market=None):
    # A new database at boot may not have received its first export yet.
    index = _IDX.copy()
    ttl = CALLS_CHECK_S if index["at"] else 3.
    if index["key"] is None or not 0 <= now - index["checked"] < ttl:
        return None
    if index["markets"] is not None:
        if market not in index["markets"]:
            return None
        index["by_id"] = index["markets"][market]
    return index


def p1_index(srv, reader=None, now=None, *, require_generation=False, market=None):
    """Synchronous builder. The member route bounds the entire read, including the key lookup."""
    live_clock = now is None
    now = time.time() if live_clock else now
    if (current := _current_index(now, market)) is not None:
        return current
    if not _IDX["lock"].acquire(timeout=0):
        raise CallsPending("calls index is being built")
    try:
        if (current := _current_index(now, market)) is not None:
            return current
        stored_key = key = _export_key(srv)
        missing = _IDX["markets"] is not None and market not in _IDX["markets"]
        if key is None or key != _IDX["key"] or missing:
            if key != _IDX["key"]:
                _IDX["checked"] = float("-inf")
            export = _load_export(srv)
            if (_IDX["at"] or key is not None) and not (export or {}).get("at"):
                raise RuntimeError("record temporarily unavailable")
            if require_generation and (export or {}).get("at") and (
                    stored_key is None or stored_key[0] != export["at"]):
                raise RuntimeError("record version unavailable")
            if key is None:
                key = ("loaded", (export or {}).get("at"), len((export or {}).get("rows") or []), len((export or {}).get("pushes") or []))
            if key != _IDX["key"] or missing:
                by_id = build_index(export, reader or srv.picklog._read_db, market=market)
                # Learning can replace the source while the pick log is being
                # read. Never mark a mixed read fresh for another five minutes.
                # A long read may itself span the entire check period. Time
                # freshness from the final probe of the same publication.
                if live_clock:
                    now = time.time()
                if stored_key != _export_key(srv):
                    raise RuntimeError("record changed while reading")
                import results_stated as rs
                # Merge only complete markets from one checked publication.
                # Never let a scoped index answer a different market as empty.
                markets = None
                if market is not None:
                    markets = dict(_IDX["markets"] or {}) if key == _IDX["key"] else {}
                    markets[market] = by_id
                _IDX.update(key=key, by_id=by_id if market is None else {}, markets=markets, at=(export or {}).get("at"),
                            rule=f"The favoured side when its printed chance was {round(rs.RULE * 100)}% or more")
            del export
        # The same empty export is checked every three seconds. Keep a single
        # shared response until a real publication arrives or reset invalidates it.
        _IDX.update(checked=now, epoch=_IDX["epoch"] + int(bool(_IDX["at"])))
        return _current_index(now, market)
    except Exception:
        # A source change or failure while adding a second market must
        # require a new version check before serving any older view.
        _IDX["checked"] = float("-inf")
        raise
    finally:
        _IDX["lock"].release()


def _finish_index(srv, done, market):
    # All SQLite readers are opened and closed on this thread. Never retain
    # a request, a handler, or an exception traceback with the large export.
    ok = False
    try:
        p1_index(srv, require_generation=True, market=market)
        ok = True
    except Exception:  # noqa: BLE001 - repeatable read failure, not data
        pass
    finally:
        with _FLIGHT["gate"]:
            _FLIGHT.update(event=None, market=None, retry=0. if ok else time.monotonic() + 1.)
            done.set()


def _member_index(srv, market):
    """One refresh per process across every offer. Keep member threads free on cold disk."""
    with _FLIGHT["gate"]:
        if (current := _current_index(time.time(), market)) is not None:
            return current
        done = _FLIGHT["event"]
        if done is not None and _FLIGHT["market"] != market:
            raise CallsPending("another market is being built")
        if done is None:
            if time.monotonic() < _FLIGHT["retry"]:
                raise RuntimeError("calls index unavailable")
            done = threading.Event()
            loader = threading.Thread(target=_finish_index, args=(srv, done, market), daemon=True, name="cs2-past-calls")
            loader.start()
            _FLIGHT.update(event=done, market=market)
    if not done.wait(_MEMBER_WAIT):
        raise CallsPending("calls index is being built")
    current = _current_index(time.time(), market)
    if current is None:
        raise RuntimeError("calls index unavailable")
    return current


def _potd_keys(reader):
    """Only an exact frozen pick ID can identify a Pick of the Day."""
    try:
        import potd
        return {pid for p in potd.picks("cs2")
                if type(pid := (p.get("settle") or {}).get("pick_id")) is int and pid > 0}
    except Exception:
        return set()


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


def calls_generation(x):
    """A cached member answer cannot outlive either source."""
    if (x.get("scope") or "12") != "12":
        return ()
    epoch = _IDX["epoch"]
    idx = _current_index(time.time(), (x.get("prop"), "12"))
    if idx is None or not idx["at"]:
        return ("cold", epoch)
    from archive_cs2_pairs import snapshot
    return "ready", idx["key"], snapshot(idx["by_id"], x.get("player_id"), x.get("prop"))[1]


def _player_calls(index, pid, stat, scope, book):
    direct = index.get(str(pid), [])
    if scope == "12" and getattr(index, "room", 0) < 0:
        # We discarded the supplemental index as a unit. The verified
        # direct records remain useful but no longer prove a complete sample.
        return direct, True, ()
    waiting = getattr(index, "pairs", {}).get((str(pid), stat))
    if not waiting or scope != "12":
        return direct, False, ()
    from archive_cs2_pairs import snapshot
    games, generation = snapshot(index, pid, stat)
    if not generation:
        return direct, False, ()
    units = {c.match: c for c in direct if (c.stat, c.scope) == (stat, scope)}
    partial = False
    for mid, rows in waiting.items():
        game = games.get(mid, (None, None))[1]
        unresolved = None
        for row in rows:
            r, push, m = json.loads(row)
            call = _call(r, push, m, game=game, at=index.at) if game else None
            if not call:
                partial |= m["book"] == book
                unresolved = m["slug"]
                continue
            key = call["match"]
            units[key] = None if key in units else _compact(call)
        # A different book could invalidate the surviving call, even if
        # its unresolved row came before the proof for this match.
        if unresolved is not None:
            survivor = units.get(unresolved)
            partial |= bool(survivor and survivor.book == book)
    out = sorted((c for c in units.values() if c), key=lambda c: (c.start, c.logged_at), reverse=True)
    return out, partial, generation


def calls_doc(srv, x, reader=None, now=None, *, bounded=False):
    """Verified identity and exact board market only. No cross-source name aliasing."""
    import workspace_api as wa
    pid, nick = x.get("player_id"), wa._nick(x)
    book, stat, scope = wa._book(x), x.get("prop"), x.get("scope") or "12"
    active = _stamp(x.get("start"))
    if (not re.fullmatch(r"[1-9][0-9]{0,14}", str(pid)) or not _norm(nick) or book not in wa.BOOKS
            or not re.fullmatch(r"hltv[-:][1-9][0-9]{0,14}", str(x.get("match_id")))
            or not active or active < _SWITCH or wa.line_type_of(x) != "standard"
            or stat not in ("kills", "hs") or scope not in ("1", "12", "123")):
        return {"sport": "cs2", "version": VERSION, "tab": "calls", "available": False,
                "calls": [], "summary": None, "player": None, "rule": None,
                "reason": "No verified call history for this market."}
    idx = _member_index(srv, (stat, scope)) if bounded else p1_index(srv, reader, now)
    until = min(active.timestamp(), time.time() if now is None else now)
    verified, partial, generation = _player_calls(idx["by_id"], pid, stat, scope, book)
    calls = [call_dict(c) for c in verified
             if _norm(c.nick) == _norm(nick) and c.stat == stat and c.scope == scope
             and c.book == book and c.line_type == "standard" and _ts(c.start) < until
             and _hltv_key(c.match) != _hltv_key(x.get("match_id"))]
    potd = _potd_keys(reader or srv.picklog._read_db) if calls else set()
    out = []
    closing = _closing_by(nick, calls[:MAX_CALLS]) if calls else {}
    for c in calls[:MAX_CALLS]:
        quote = closing.get((_hltv_key(c["match"]), c["stat"], c["scope"], c["book"])) or {}
        c.update(match=_hltv_key(c["match"]), potd=c["pick_id"] in potd, closing=quote.get("closing"),
                 opened=quote.get("opened") if quote.get("opened") != quote.get("closing") else None)
        out.append(c)
    counted = [c for c in calls if c["counted"]]
    if generation:
        from archive_cs2_pairs import snapshot
        current = _current_index(time.time(), (stat, scope)) if bounded else idx
        if (not current or current["by_id"] is not idx["by_id"]
                or generation != snapshot(idx["by_id"], pid, stat)[1]):
            raise CallsPending("research changed while reading")
    settled = [c for c in counted if c["result"] != "push"]
    summary = None
    if not partial and len(settled) >= SUMMARY_MIN:
        n = len(settled)
        won = sum(1 for c in settled if c["grader_side_won"])
        summary = {"calls": n, "grader_side": won, "other_side": n - won, "pushes": len(counted) - n,
                   "avg_line": round(sum(c["line"] for c in settled) / n, 2),
                   "avg_result": round(sum(c["actual"] for c in settled) / n, 2)}
    return {"sport": "cs2", "version": VERSION, "tab": "calls", "as_of": idx.get("at"), "player": {"id": pid, "name": nick},
            **({"complete": False} if partial else {}),
            "market": {"stat": stat, "scope": scope}, "rule": idx.get("rule"), "calls": out, "total": len(calls), "trimmed": max(0, len(calls) - MAX_CALLS),
            "summary": summary, "summary_min": SUMMARY_MIN, "record": {"sport": "cs2", "path": "/record"},
            "basis": "Verified calls in this app and market. Pushes are separate."}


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
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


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
        doc["reason"] = "No stored exchange prices are tied to this match."
        return doc
    con = _ro(path or _ml_db())
    if con is None:
        return doc
    try:
        # review #7: newest first, usable rows only, then back in time order - a match listed for days loses its OLDEST quotes
        # past the cap, never the newest ("now") price; complete=false says the cap was reached
        rows = con.execute("SELECT platform, received_ts, team_name, prob, bid, ask, usable FROM ml_quotes WHERE match_id = ? "
                           "AND usable = 1 ORDER BY received_ts DESC LIMIT ?", (mid, QUOTES_MAX)).fetchall()[::-1]
        doc["complete"] = len(rows) < QUOTES_MAX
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
                    "baseline chance logged before the start. Not a Grader grade.")
    return doc
