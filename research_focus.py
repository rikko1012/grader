"""On-demand, revision-bound opponent and series evidence for the member card.

One optional tab request, never on the board or the initial /line path. The
source readers live in the separate research package. A failed, old, or absent
package cannot change the grade, the price or the player's normal data.
"""
import importlib.util
import json
import math
import os
import re
import sqlite3
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

_ALLOW = {"cs2": {"similar", "matchup", "role"}, "lol": {"similar", "matchup", "role"}, "dota": {"role"}}
_BUDGET = 125 * 1024
_LOAD = threading.BoundedSemaphore(2)
_HITS = {}
_PROVENANCE = re.compile(r"^hltv-([1-9][0-9]{0,14})$")
_HLTV_START = datetime(2026, 12, 5, tzinfo=timezone.utc)  # archive_cs2.SOURCE_SWITCH, pre-cutover IDs can be BO3.gg
_BOARD_BOOKS = ("prizepicks", "underdog")


def enabled():
    return (os.getenv("SCOUT_RESEARCH_1220") != "0" and os.getenv("RESEARCH_TABS_1220") != "0"
            and os.getenv("SCOUT_RESEARCH_FOCUS") != "0" and importlib.util.find_spec("research_api") is not None)


def _num(x):
    return type(x) in (float, int) and -1e8 < x < 1e8 and math.isfinite(x)


def _utc(value):
    if not isinstance(value, str):
        return None
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _tag(rec, q):
    """Return only fields already visible on the offer. Ignore member-supplied player or team names."""
    o, p, m, ev = (rec[k] for k in ("offer", "player", "market", "event"))
    tag = dict(sport=rec["sport"], book=o.get("platform"), id=o.get("offer_id"), revision=o.get("revision"),
               event=ev.get("id"), player=p.get("key"), stat=m.get("stat"), period=m.get("period"), line=o.get("line"),
               team=p.get("team"), opponent=p.get("opponent"), start=ev.get("start_utc"), lock=ev.get("lock_utc") or ev.get("start_utc"))
    if not _num(tag["line"]) or any(not tag[k] for k in ("event", "player", "stat", "period", "revision", "start")):
        return None
    if any(str(tag[k]) != q.get(k) for k in ("sport", "book", "id", "revision")):
        return None
    return tag


def _picks(ids):
    """Bounded exact index lookups only. A missing local picks archive leaves just the results."""
    if not ids:
        return []
    keys = ["hltv-" + x for x in sorted({str(i) for i in ids if re.fullmatch(r"[1-9][0-9]{0,14}", str(i))},
                                       key=int, reverse=True)[:150]]
    if not keys:
        return []
    import picklog
    path = Path(picklog.DB).resolve()
    if not path.is_file():
        return []
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.08)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        deadline = time.monotonic() + .35
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1500)
        # A member opening a published grade sets test=0 but preserves recorded board provenance.
        # Inferred (on_board=2), private and owner test entries are not public evidence.
        sql = ("SELECT id,player_id,player,team,opponent,match_slug,match_start,logged_at,book,prop,scope,"
               "line,line_type,lambda,actual,status,test,on_board,result FROM picks INDEXED BY picks_match "
               "WHERE match_slug IN (" + ",".join("?" for _ in keys) + ") "
               "AND (test=2 OR (test=0 AND on_board=1)) AND book IN ('prizepicks','underdog') "
               "AND prop IN ('kills','hs') AND scope IN ('1','12','123') AND line_type='standard' "
               "AND status IN ('settled','push') AND length(CAST(result AS BLOB)) BETWEEN 2 AND 8192 LIMIT 5001")
        rows, size = [], 0
        for r in db.execute(sql, keys):
            size += len(r["result"])
            if len(rows) == 5000 or size > 4 * 1024 * 1024 or time.monotonic() >= deadline:
                return []   # Never report a clipped sample.
            rows.append(dict(r))
        return rows
    finally:
        db.close()


def _settled(p, event, scope, stat):
    """Require the saved HLTV identity and per-map evidence, as for past public calls."""
    from scope import scope_total
    try:
        evidence = json.loads(p.get("result"))
    except (TypeError, ValueError, RecursionError):
        return False
    if (not isinstance(evidence, dict) or evidence.get("source") != "hltv" or evidence.get("identity") != "hltv id"
            or str(evidence.get("hltv_match")) != event or evidence.get("rule_pending") or evidence.get("forfeited_maps")):
        return False
    pairs = evidence.get("per_map")
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= 5:
        return False
    maps = []
    for i, pair in enumerate(pairs, 1):
        if not isinstance(pair, list) or len(pair) != 2:
            return False
        k, hs = pair
        if type(k) is not int or not 0 <= k < 10**8 or (hs is not None and (type(hs) is not int or not 0 <= hs <= k)):
            return False
        maps.append({"number": i, "kills": k, "headshots": hs})
    value, positions = scope_total(maps, scope, stat)
    return value is not None and value == p["actual"] and evidence.get("maps_used") == positions


def _verified(R, x, od, rows, now):
    """One pregame offer per opposing player-series. Reject colliding aliases, wrong teams and legacy IDs."""
    scope, stat = str(x.get("scope")), x.get("prop")
    if scope not in ("1", "12", "123") or stat not in ("kills", "hs"):
        return {}
    opp = x.get("opp_name") or x.get("opponent")
    by = defaultdict(list)
    for v in od.get("series", []):
        if v.get("player_id") and v.get("player"):
            by[str(v["id"]), R._norm(v["player"])].append(v)
    chosen = {}
    for p in rows:
        ref = _PROVENANCE.fullmatch(str(p.get("match_slug")))
        board = p.get("test") == 2 or (p.get("test") == 0 and p.get("on_board") == 1)
        if (not board or not ref or not re.fullmatch(r"[1-9][0-9]{0,14}", str(p.get("player_id")))
                or not p.get("player") or p.get("line_type") != "standard"
                or str(p.get("scope")) != scope or p.get("prop") != stat or p.get("book") not in _BOARD_BOOKS
                or p.get("status") not in ("settled", "push") or not _num(p.get("actual"))
                or not _num(p.get("line")) or p["line"] <= 0 or not _num(p.get("lambda")) or p["lambda"] < 0
                or (p["status"] == "push") != (p["actual"] == p["line"])):
            continue
        key = (ref[1], R._norm(p["player"]))
        cohort = by.get(key)
        if not cohort or len(cohort) != 1:
            continue
        v = cohort[0]
        logged, start = _utc(p.get("logged_at")), _utc(p.get("match_start"))
        if (not start or not logged or not _HLTV_START <= logged < start < now or not v.get("date")
                or (start - logged).total_seconds() < 1800
                or start.date().isoformat() != str(v["date"])[:10] or str(v["player_id"]) != str(p["player_id"])
                or not p.get("team") or not p.get("opponent") or not R._same_team(p.get("team"), v.get("team"))
                or not R._same_team(p.get("opponent"), opp) or R._same_team(p.get("team"), opp)):
            continue
        value = R.scope_value(v["maps"], stat, scope)
        if value is None or value != p["actual"] or not _settled(p, ref[1], scope, stat):
            continue
        order = (logged, str(p.get("id") or ""))
        if key not in chosen or order > chosen[key][0]:
            chosen[key] = (order, p)
    return {k: item[1] for k, item in chosen.items()}


def _peer_doc(api, srv, x):
    import research_cs2 as R
    opponent = x.get("opp_name") or x.get("opponent")
    data = R.opponent_rows(opponent) if opponent else {}
    if not data or not data.get("series"):
        return None
    try:
        rows = _picks({str(v["id"]) for v in data["series"]})
        verified = _verified(R, x, data, rows, datetime.now(timezone.utc))
    except (ValueError, OverflowError, TypeError, KeyError, sqlite3.Error, OSError):
        verified = {}
    price = api._cs2_tonight(srv, x)
    doc = R.similar(x, data, R.prices(), list(verified.values()), (price or {}).get("p_team"))
    for r in doc.get("rows") or []:
        p = verified.get((str(r.get("id")), R._norm(r.get("player") or "")))
        if p:
            r.update(book=p["book"], at=p["logged_at"])
    return doc


def _source(api, srv, sport, tab, x, rec, entry):
    if sport == "cs2":
        return _peer_doc(api, srv, x) if tab == "similar" else api._cs2_tab(srv, x, tab)
    if sport == "lol":
        return api._lol_tab(srv, x, tab)
    import research_dota as dt
    if tab == "role" and not dt.gate(rec, entry):
        return dt.role(rec, entry)
    return None


def _public(doc, sport, tab, tag):
    """Do not surface internal series/player IDs or errors in a browser payload."""
    if not isinstance(doc, dict) or doc.get("sport") != sport or doc.get("available") is False:
        return None
    if tab == "similar":
        fields = ("date", "player", "team", "value", "role", "awper", "spot", "win_p", "line", "projection", "book", "at")
        samples = [{k: r[k] for k in fields if k in r} | ({"result": r["result"]} if r.get("result") in ("W", "L") else {})
                   for r in doc.get("rows", [])
                   if r.get("player") and _num(r.get("value")) and r.get("date")]
        if not samples:
            return None
        doc = {"rows": samples[:300], "trimmed": len(samples) >= 300, "days": doc.get("window_days")}
    elif tab == "matchup":
        money, matches = doc.get("moneyline"), doc.get("record_at_odds") or {}
        if not money or not _num(money.get("p_team")) or not 0 < money["p_team"] < 1:
            return None
        if sport == "cs2":
            teams = money.get("teams")
            sides = {tag["team"], tag["opponent"]}
            if (not isinstance(teams, list) or len(teams) != 2 or len(sides) != 2 or not all(sides)
                    or set(teams) != sides or not money.get("source")):
                return None
            seen, expires = _utc(money.get("seen_at")), _utc(money.get("expires_at"))
            if not seen or not expires or not seen <= datetime.now(timezone.utc) < expires:
                return None
        history = [{k: row.get(k) for k in ("win_p", "date", "opp", "result", "score")}
                   for row in (matches.get("series") or ())[:20]]
        doc = dict(bo=doc.get("bo"), price={k: money.get(k) for k in ("source", "seen_at", "expires_at", "p_team")},
                   score=doc.get("derived_scores"), recent=history, n=matches.get("n"), won=matches.get("won"),
                   band=matches.get("band"))
    else:
        fields = ("role", "role_change", "champions", "heroes", "games", "kd", "kda", "gpm", "maps",
                  "kill_participation", "kill_share", "cs_per_min", "spot", "of", "stand_in", "wins_losses")
        doc = {k: doc[k] for k in fields if k in doc}
    return {"tab": tab, "anchor": tag, "data": doc}


def _anchor_source(h, srv, q, api, wa):
    sport = q["sport"]
    if sport == "cs2":
        x = api._cs2_row(srv, q)
        if x and str(x.get("scope")) in ("1", "12", "123") and x.get("prop") in ("kills", "hs"):
            return x, wa.record_of(x), None
    elif sport == "lol":
        x = api._lol_row(h, srv, q)
        if x and x.get("rec") and x.get("pid") and x.get("scope") in ("Map 1", "Maps 1-2", "Maps 1-3"):
            return x, x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"]), None
    elif sport == "dota":
        data = api._dota_row(h, srv, q)
        if data:
            return None, data[0], data[1]
    return None


def get_focus(h, srv, q, member, scratch, name):
    import workspace_api as wa
    import research_api as api

    sport, tab = q.get("sport"), q.get("tab")
    if (not api.on() or sport not in _ALLOW or tab not in _ALLOW[sport] or wa._sport_q(h, srv, q) != sport
            or not all(isinstance(q.get(k), str) and 0 < len(q[k]) <= 200 for k in ("id", "book", "revision"))):
        return h.send(404, {"error": "not found"})
    if not srv.studio_rate_ok(member, None, bucket=_HITS, limit=60):
        return h.send(429, {"error": "card_limit"}, headers={"Retry-After": "5"})
    try:
        source = _anchor_source(h, srv, q, api, wa)
        if not source:
            return h.send(404, {"error": "not found"})
        x, rec, entry = source
        tag = _tag(rec, q)
        if not tag:
            return h.send(409, {"error": "offer_changed"})

        def compute():
            if not _LOAD.acquire(blocking=False):
                return 503, b'{"error":"busy"}'
            try:
                doc = _public(_source(api, srv, sport, tab, x, rec, entry), sport, tab, tag)
                if not doc:
                    return 200, b'{"available":false}'
                body = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
                while len(body) > _BUDGET and tab == "similar" and len(doc["data"]["rows"]) > 10:
                    doc["data"]["rows"] = doc["data"]["rows"][:-10]
                    doc["data"]["trimmed"] = True
                    body = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
                if len(body) > _BUDGET:
                    return 503, b'{"error":"over_budget"}'
                return 200, body
            finally:
                _LOAD.release()

        key = ("ws_research_focus", tab, tuple(tag.values()), rec.get("scout", {}).get("read_rev"))
        status, body = srv.shared(key, compute, ttl=40 if tab == "similar" else 20, wait=3)
        if status == 200 and tab == "matchup":
            now = datetime.now(timezone.utc)
            expires = _utc(json.loads(body).get("data", {}).get("price", {}).get("expires_at"))
            lock = _utc(tag["lock"])
            if not lock or lock <= now or sport == "cs2" and (not expires or expires <= now):
                body = b'{"available":false}'
    except Exception:  # optional readers may be unavailable while the two services are deploying
        return h.send(503, {"error": "research_unavailable"}, headers={"Retry-After": "5"})
    return h.send(status, body, headers={"Cache-Control": "private, no-store"})
