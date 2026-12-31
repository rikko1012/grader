"""arch-1 for NBA / NFL board rows (archive_api.py routes here; contract cs2_scout_ops/logs/upgrade_1220/archive_api.md).

tab=line: the sports service's stored history of the prop (sports/api_archive.py: every app's and every sportsbook's line + prices
over time from the canonical store's offer revisions, and every saved forecast of the player / stat / game), turned into the same
member shape as CS2 (archive_cs2): apps / books with open times and points, the move list, the first platform to move
("first_to_move", sportsbooks included - only when every other platform has a stored reading at its old line after that
move: READ_GAP_S), and the Grader's chance at each
saved forecast of each listed line. The chance trail is shown only when it VERIFIES: the newest saved forecast at the row's own
line, under the model the row prints, must give exactly the chance the row prints (else a display layer stands between the two
and no trail is shown - never a number members were not shown). tab=calls / tab=odds: {"available": false, "reason"}.

One shared single flight per row (archive_api._serve over srv.shared) over one sports-service read per prop (cached there too);
a failed read is a 503 with Retry-After, never data. Never a grade input."""
import json
import threading
import time

import archive_cs2 as A

# review #4: no platform here has a bounded gap between reads (app lines come from the ingest job, 600 / 900 s on schedule but
# up to 55 min - and 117-152 min across deploys - when the scheduler is saturated; sportsbook reads run through the same
# scheduler), so a leader is named only when every other platform was READ at its old line after the move (a stored revision:
# a price or payout change at the old line). No time window alone ever orders two moves.
READ_GAP_S = {}
NO_CALLS = "The Grader's past NBA / NFL calls are not listed player by player."
# an "i-" id is a line only the app's newest list has (workspace_listings): it is on no full board, and its history is not looked up
NO_HISTORY = "Line history is not available for this line."
# at most this many history reads on the sports service at once (it has one CPU and SPORTS_DB_POOL = 4 store connections, which
# the slip checks need too): a crowd on many different cards waits here, SLOT_WAIT_S at most, then gets the 503 with its Retry.
# Three: one connection stays free for the slip checks, and two slow histories still leave a place for everybody else's.
READS = threading.BoundedSemaphore(3)
SLOT_WAIT_S = 6.0
NO_ODDS = "No series or exact-score price history is stored for NBA / NFL games; tonight's team odds are on the card."


def _row(srv, lg, q):
    import workspace_api as wa
    import workspace_sports as ws
    book, rid = q.get("book"), q.get("id")
    if not isinstance(book, str) or not isinstance(rid, str) or not wa._ID_RE.match(rid) or len(book) > 64:
        return None
    snap = ws.snapshot(srv, lg)
    return None if snap is None else snap["index"].get((book, rid))


def _newest_list_only(q):
    import workspace_api as wa
    book, rid = q.get("book"), q.get("id")
    return book in wa.BOOKS and isinstance(rid, str) and rid.startswith("i-") and bool(wa._ID_RE.match(rid))


def _label(platform, variant):
    import workspace_sports as ws
    return ws.book_label(platform) + ({"goblin": " Goblin", "demon": " Demon"}.get(variant) or "")


def _shown(rec, pt):
    """The chance this forecast point prints for its own side, the board's way (pb-2 push-exclusive basis when the row shows
    one), or None."""
    side = pt.get("side")
    if side not in ("over", "under"):
        return None
    p = pt["p_over"] if side == "over" else pt["p_under"]
    basis = ((rec.get("scout") or {}).get("shown") or {}).get("basis")
    pp = pt.get("p_push")
    if basis and pp is not None and 0 <= pp < 1:
        p = p / (1 - pp)
    return round(p, 3) if p is not None and 0 < p < 1 else None


def verify(rec, x, forecasts):
    """True when the newest saved forecast at the row's line under the row's model gives the chance the row prints."""
    sc = rec.get("scout") or {}
    if sc.get("hold") or sc.get("p_side") is None or sc.get("side") not in ("over", "under"):
        return False
    model, line = sc.get("model_version"), x.get("l")
    mine = [p for p in forecasts if p.get("line") == line and (model is None or p.get("model") == model)]
    if not mine:
        return False
    newest = mine[-1]
    side_p = newest["p_over"] if sc["side"] == "over" else newest["p_under"]
    shown = sc.get("shown") or {}
    want = shown.get("p_side") if shown.get("p_side") is not None else sc["p_side"]
    if shown.get("basis") and newest.get("p_push") is not None and newest["p_push"] < 1:
        side_p = side_p / (1 - newest["p_push"])
    return want is not None and abs(float(want) - side_p) < 5e-4


def build(srv, lg, x, now=None):
    import workspace_sports as ws
    now = time.time() if now is None else now
    rec = json.loads(x["rec"])
    if not READS.acquire(timeout=SLOT_WAIT_S):
        return 503, {"error": "archive_unavailable"}
    try:
        doc, _ = ws.call(srv, "/api/sports/archive", {"league": lg, "event": x["e"], "player": x["pid"], "stat": x["st"],
                                                       "scope": x.get("scope") or "full_game"})
    except ws.Down:
        return 503, {"error": "archive_unavailable"}
    finally:
        READS.release()
    if not doc.get("series") and not doc.get("complete", True):          # the row cap was used up by lines that are not shown here
        return 200, {"sport": lg, "tab": "line", "available": False, "reason": NO_HISTORY}
    fcs = doc.get("forecasts") or []
    ok = verify(rec, x, fcs)
    model = (rec.get("scout") or {}).get("model_version")
    apps = []
    for s in doc.get("series") or []:
        lines = {p["line"] for p in s.get("points") or [] if p.get("line") is not None}
        chance = []
        if ok:
            for p in fcs:
                if p.get("line") in lines and (model is None or p.get("model") == model):
                    v = _shown(rec, p)
                    if v is not None:
                        chance.append({"at": p["at"], "line": p["line"], "side": p["side"], "p": v})
        apps.append({"platform": s["platform"], "kind": s.get("kind"), "line_type": s.get("variant") or "standard",
                     "label": _label(s["platform"], s.get("variant")), "opened": s.get("opened"), "full_series": True,
                     "points": s.get("points") or [], "moves": s.get("moves") or 0,
                     "current": next((p["line"] for p in reversed(s.get("points") or []) if p.get("line") is not None), None),
                     "selected": s["platform"] == rec["offer"]["platform"] and (s.get("variant") or "standard") == (rec["market"].get("line_type") or "standard"),
                     "chance": A.downsample(chance)})
    sc = rec.get("scout") or {}
    shown = sc.get("shown") or {}
    p_now = shown.get("p_side") if shown.get("p_side") is not None else sc.get("p_side")
    nowpt = None if sc.get("hold") or p_now is None else {"at": A._iso(now), "line": x.get("l"), "side": sc.get("side"),
                                                          "p": round(float(p_now), 3), "grade": sc.get("grade"),
                                                          "platform": rec["offer"]["platform"]}
    books = [a for a in apps if a["kind"] == "book"]
    return 200, {"sport": lg, "version": A.VERSION, "tab": "line", "as_of": A._iso(now),
                 "prop": {"book": rec["offer"]["platform"], "id": rec["offer"]["offer_id"], "player": rec["player"]["name"],
                          "player_id": rec["player"]["id"], "stat": rec["market"]["stat"], "stat_label": rec["market"]["stat_label"],
                          "period": rec["market"]["period"], "period_label": rec["market"]["period_label"], "line": x.get("l"),
                          "line_type": rec["market"].get("line_type"), "start": rec["event"]["start_utc"],
                          "lock": rec["event"]["lock_utc"], "event_id": rec["event"]["id"]},
                 "apps": [a for a in apps if a["kind"] != "book"], "books": {"available": bool(books), "series": books,
                                                                             **({} if books else {"reason": "No sportsbook line is stored for this prop."})},
                 "now": nowpt, "chance_available": bool(ok and any(a["chance"] for a in apps)),
                 "events": A.events(apps), "first_to_move": A.first_to_move(apps, READ_GAP_S, now),
                 "complete": bool(doc.get("complete")),
                 "limits": {"points_per_series": A.MAX_POINTS, "events": A.MAX_EVENTS},
                 "basis": {"chance": "The Grader's saved forecast at each regrade of each listed line, shown only when the newest one "
                                     "matches the chance this row prints.",
                           "lines": "Every stored revision of every app's and sportsbook's own line (alternate lines left out)."}}


def handle(h, srv, q, lg, tab, serve, ttl):
    x = _row(srv, lg, q)
    if x is None and not _newest_list_only(q):
        return h.send(404, {"error": "not found"})
    if x is None and tab == "line":
        return h.send(200, {"sport": lg, "tab": tab, "available": False, "reason": NO_HISTORY})
    if tab != "line":
        return h.send(200, {"sport": lg, "tab": tab, "available": False, "reason": NO_CALLS if tab == "calls" else NO_ODDS})
    return serve(h, srv, ("arch_sp_line", lg, q.get("book"), q.get("id"), x.get("rev"), x.get("read_rev")),
                 lambda: build(srv, lg, x), ttl["line"])
