"""bl-1222: tracking one sportsbook line from the card's Lines block (owner 2026-12-22: "sportsbooks count as dfs books").

A tracked sportsbook pick is ONE pick at that book's own line and price, saved as a receipt in My picks with entry type "single". It is
never a leg of a PrizePicks or Underdog slip: those keep their own rules, and post_track still takes only those two books.

Settlement: a sportsbook price is never settled on its own (sports/worker.settles_here). The same player, stat, period and game listed
on PrizePicks or Underdog is, from the official box score, and the settler already scores a pick at ITS OWN line from that recorded
value (sports/settlement.at_line). So a line can be tracked only while such an offer is on the board (the anchor), only at a book whose
read house rules settle like it (gradecore.book_rules), and only on NBA and NFL, where that settler runs. Everything saved is what the server holds at the press; nothing is trusted from the page except
which line and side. The chance is Grader's printed chance at exactly that number, never one worked out here.

Off with SCOUT_BOOKS_ON_CARDS=0 (card_books.on)."""
import hashlib
import json
import time

SPORTS = ("nba", "nfl")
APPS = ("underdog", "prizepicks")
ENTRY = "single"
GONE = "This line changed. Refresh the board for the latest data."


def _records(srv, sport, lines):
    """[(line, snapshot row)] for the prop's lines that are board records."""
    import workspace_sports as ws
    snap = ws.snapshot(srv, sport) if sport in SPORTS else None
    out = []
    for x in lines if snap else ():
        parts = str(x.get("id") or "").split("|", 2)
        row = snap["index"].get((parts[1], parts[2])) if len(parts) == 3 else None
        if row is not None:
            out.append((x, row))
    return out


def _read(rows, x):
    """The board record whose printed chance the card shows at this line: the book's own, else a pick'em record at that number."""
    ok = [(y, r) for y, r in rows if y["line"] == x["line"] and r.get("po") is not None and r.get("pu") is not None
          and not r.get("wh") and not r.get("ga") and y.get("p_over") == x.get("p_over") and y.get("p_under") == x.get("p_under")
          and x.get("p_over") is not None]
    ok.sort(key=lambda v: (v[0]["book"] != x["book"], v[0]["book"] not in APPS))
    return ok[0][1] if ok else None


def _forecast(rows, r):
    """The saved forecast behind that chance. A sportsbook row is usually read at its own line from the forecast made for this prop's
    pick'em offer (sports/sheets 'lr'), so it names none itself: then it is that offer's, when model and projection are the same."""
    if r.get("fid"):
        return r["fid"]
    for y, a in rows:
        if y["book"] in APPS and a.get("fid") and a.get("model") == r.get("model") and None not in (a.get("mu"), r.get("mu")) \
                and abs(a["mu"] - r["mu"]) < 0.01:
            return a["fid"]
    return None


def _settles_alike(x, sport):
    """The book hands the stake back when the player sits out and counts overtime, as the pick'em apps do, and its push rule was read
    when the total can land on the line (gradecore.book_rules). A rule that is not known, or differs, is never tracked."""
    from gradecore import book_rules
    if not book_rules.for_pickem(x["book"], sport)[0] or (book_rules.rule(x["book"], sport) or {}).get("dnp") != "void":
        return False
    return not float(x["line"]).is_integer() or (book_rules.rule(x["book"], sport) or {}).get("push") == "refund"


def _anchor(rows, x, now):
    """The PrizePicks or Underdog offer whose settlement holds this stat's official value, the nearest line first."""
    import workspace_sports as ws
    ok = []
    for y, r in rows:
        start = ws._ts(r.get("start"))
        if y["book"] in APPS and r.get("g") and not r.get("started") and r.get("variant") != "one_sided" and start and start.timestamp() > now:
            ok.append((abs(y["line"] - x["line"]), y["book"], r))
    ok.sort(key=lambda v: v[:2])
    return ok[0][2] if ok else None


def _can(x, side, now, sport):
    return _settles_alike(x, sport) and x["kind"] == "sportsbook" and not x.get("reported") and x["price_kind"] == "decimal" and bool(x.get(side)) \
        and (x[side].get("price") is not None) and now < x["_end"]


def mark(srv, sport, lines, now):
    """The line objects of one card that can be tracked, by identity: {id(line)}. Reads memory only."""
    if sport not in SPORTS:
        return set()
    rows = _records(srv, sport, lines)
    out = set()
    for x in lines:
        if _can(x, "over", now, sport) or _can(x, "under", now, sport):
            r = _read(rows, x)
            if r and _forecast(rows, r) and _anchor(rows, x, now):
                out.add(id(x))
    return out


def receipt(srv, sport, prop, book, side, line, now):
    """The receipt fields for one sportsbook pick, or None when the line is not there to track any more."""
    import card_books
    import workspace_sports as ws
    idx = card_books.index(srv, sport)
    lines = [x for x in (idx or {}).get(prop) or () if now < x["_end"]]
    x = next((x for x in lines if x["book"] == book and x["line"] == line and _can(x, side, now, sport)), None)
    if x is None:
        return None
    rows = _records(srv, sport, lines)
    r, a = _read(rows, x), _anchor(rows, x, now)
    fid = _forecast(rows, r) if r else None
    if r is None or a is None or fid is None:
        return None
    oid = ws.offer_id(a["r"], a["p"])
    e = {"rules_version": None, "entry_type": ENTRY}
    p = ws.payload(r, {"side": side}, None, e)
    for k in ("units", "units_model", "stake_reason", "forecast_units"):
        p.pop(k, None)                           # Grader's stake is made for a pick'em entry, not for a price at a sportsbook
    p.update(platform_label=x["book_label"], feed_at=x["seen_at"], entry_type=ENTRY, book_price=x[side]["price"],
             settles_from={"platform": a["p"], "row_id": a["rid"]})
    rid = "b-" + hashlib.sha256(f"{sport}|{book}|{prop}|{line}".encode()).hexdigest()[:24]
    return {"sport": sport, "row_id": rid, "offer_rev": hashlib.sha256(f"{x['seen_at']}|{x[side]['price']}".encode()).hexdigest()[:12],
            "side": side, "line": x["line"], "line_type": "standard", "pick_id": None, "forecast_id": fid, "match_slug": a["e"],
            "match_id": a["e"], "match_key": a["e"], "nick": a["pkey"], "prop": a["st"], "scope": a["scope"], "start_utc": a["start"],
            "model_version": r["model"], "payload": p,
            # the book is the key's platform, so no reader can take the anchor's own line history for this book's
            "settle_key": f"{sport}|{book}|{a['p']}:{oid}|{side}|{x['line']}",
            "settle_ref": {"league": sport, "book": book, "platform": a["p"], "offer_id": oid, "side": side, "line": x["line"], "team": a["team"], "multiplier": None}}


def post(h, srv, d, member, scratch, st, sport, limited):
    """POST /api/upgrade/card-track {sport, prop, book, side, line, idem}. sport is None when the member may not see it."""
    import card_books
    import workspace_store as wstore
    ok = isinstance(d, dict) and all(isinstance(d.get(k), str) and 0 < len(d[k]) <= n for k, n in (("prop", 400), ("book", 32), ("idem", 64)))
    if not ok or d.get("side") not in ("over", "under") or isinstance(d.get("line"), bool) or not isinstance(d.get("line"), (int, float)) \
            or not srv._IDEM_RE.match(d["idem"]):
        return h.send(400, {"error": "bad track"})
    if not card_books.on() or sport not in SPORTS or d["book"] in APPS:
        return h.send(404, {"error": "not found"})
    if limited():
        return None
    slip_id = "sl-" + hashlib.sha256(f"{member}|{d['idem']}|{d['prop']}|{d['book']}|{d['side']}|{d['line']}".encode()).hexdigest()[:20]
    prev = st.slip_receipts(member, slip_id)
    if prev:                                     # the same press again: the same receipt
        return h.send(200, {"ok": True, "slip_id": slip_id, "receipts": prev})
    try:
        f = receipt(srv, sport, d["prop"], d["book"], d["side"], float(d["line"]), time.time())
    except Exception:                            # noqa: BLE001
        return h.send(503, {"error": "check_unavailable"})
    if f is None:
        return h.send(409, {"ok": False, "error": "refused", "text": GONE})
    at = wstore.iso()
    rid = "rc-" + hashlib.sha256(f"{member}|{d['book']}|{f['row_id']}|{f['side']}|{f['offer_rev']}".encode()).hexdigest()[:20]
    row = dict(f, receipt_id=rid, member=member, slip_id=slip_id, leg_no=0, tracked_at=at, platform=d["book"], scratch=scratch)
    out = st.track({"slip_id": slip_id, "member": member, "tracked_at": at, "platform": d["book"], "entry_type": ENTRY, "sports": [sport],
                    "rules_version": None, "checks": {"checked_at": at, "fails": []}, "scratch": scratch}, [row])
    if not out["ok"]:
        same = out["duplicate"][0]["same"]
        return h.send(409, {"ok": False, "error": "refused", "text": "You already tracked this pick." if same else "You already tracked this prop."})
    return h.send(200, {"ok": True, "slip_id": slip_id, "receipts": out["receipts"]})
