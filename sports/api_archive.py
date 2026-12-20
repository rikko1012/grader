"""GET /api/sports/archive?league=&event=&player=&stat=&scope= (route line in sports/web.py ROUTES; arch-1, PLAN B5).

The stored line history of ONE NBA / NFL prop for the member line archive (esports archive_api.py / archive_sports.py build the
member answer from it): every platform's and every sportsbook's line + prices over time from the canonical store's offer
revisions (the same immutable revisions the board, settlement and line_moves read; a sportsbook's quote is written there by
books/bridge.py from the same read as books.db), and every saved Grader forecast of that player / stat / game with its time,
line, chances and model version. Read-only and bounded: hot rows only (the game has not been archived yet - a current prop),
at most OFFER_ROWS offer revisions and FC_ROWS forecasts, at most MAX_POINTS points per series. Single-flight cached per prop
(web.cached), so a crowd opening one card costs one read. Never a grade input.

-> {"league", "event_id", "player_id", "stat", "scope", "as_of",
    "series": [{"platform", "kind": "app"|"book"|"exchange", "variant", "points": [{"at", "line", "kind", "over", "under"}],
                "opened": {"at", "line"} | null, "moves"}],
    "forecasts": [{"at", "line", "side", "p_over", "p_under", "p_push", "model"}],     # oldest first, change points only
    "complete": bool}                                                                  # false = a read cap was reached
"""
from __future__ import annotations

import os
import re

from . import store, web

LEAGUES = ("nba", "nfl")
OFFER_ROWS = 6000
FC_ROWS = 4000
MAX_POINTS = 200
MAX_LINES = 12               # forecast lines kept (the main lines any series listed first, then the newest)
TTL = 60
APPS = ("prizepicks", "underdog", "sleeper", "dabble", "splash", "epick", "hotstreak", "parlayplay", "betr")
EXCHANGES = ("kalshi", "polymarket")
MAIN = ("standard", "main", "balanced")
_ID_RE = re.compile(r"^[A-Za-z0-9_.:|-]{1,160}$")


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def _kind(platform):
    p = str(platform or "").split(":")[-1]
    return "app" if p in APPS else "exchange" if p in EXCHANGES else "book"


def _side(s):
    out = {}
    for k in ("price", "multiplier", "bid", "ask"):
        v = _num(getattr(s, k, None))
        if v is not None:
            out[k] = round(v, 4)
    if out and getattr(s, "price_format", None) not in (None, "none"):
        out["format"] = s.price_format
    if not getattr(s, "offered", True):
        out = {"offered": False}
    return out


def _sides(o):
    got = {s.side: _side(s) for s in o.sides or () if getattr(s, "side", None) in ("over", "under")}
    return got.get("over") or None, got.get("under") or None


def downsample(pts, cap=MAX_POINTS):
    """At most cap points: first, last and every line change kept (newest changes win when they alone overflow)."""
    if len(pts) <= cap:
        return pts
    must = {0, len(pts) - 1} | {i for i in range(1, len(pts)) if pts[i].get("line") != pts[i - 1].get("line")}
    if len(must) >= cap:
        keep = sorted(must - {0})[-(cap - 1):]
        return [pts[0]] + [pts[i] for i in keep]
    rest = [i for i in range(len(pts)) if i not in must]
    room = cap - len(must)
    step = len(rest) / room
    return [pts[i] for i in sorted(must | {rest[int(k * step)] for k in range(room)})]


def series_of(revs):
    """revs: [(known_at, offer_id, OfferSnapshot)] oldest first (late revisions excluded) of ONE platform + variant group ->
    points: the line the platform lists at each change (several offer ids of one platform = one series: a sportsbook's moved
    line is a new offer, the old one is withdrawn), with the listed sides' prices. kind: open / move / price / pulled."""
    state, pts, cur = {}, [], None
    for i, (at, oid, o) in enumerate(revs):
        state[oid] = (at, o)
        if i + 1 < len(revs) and revs[i + 1][0] == at:
            continue                                    # one read's revisions land together (a new line + the old one's removal)
        live = [(a, x) for a, x in state.values() if x.availability == "open"]
        if not live:
            if cur is not None:
                pts.append({"at": at, "line": None, "kind": "pulled"})
                cur = None
            continue
        a, x = max(live, key=lambda t: t[0])
        ov, un = _sides(x)
        nxt = (x.line, ov, un)
        if cur == nxt:
            continue
        last = next((p["line"] for p in reversed(pts) if p["line"] is not None), None)
        if last is None or (cur is None and last == x.line):
            kind = "open"                               # first listing, or listed again at the line it was pulled at
        elif last != x.line:
            kind = "move"
        else:
            kind = "price"
        pts.append({"at": at, "line": x.line, "kind": kind, **({"over": ov} if ov else {}), **({"under": un} if un else {})})
        cur = nxt
    return pts


def read(con, league, event_id, player_id, stat, scope):
    # newest first, then put back in time order: a busy prop over the cap loses its OLDEST revisions, never its newest moves
    rows = con.execute("SELECT source_key, platform, known_at, late, payload FROM records WHERE kind = 'offer' AND player_id = ? "
                       "AND stat = ? AND event_id = ? ORDER BY known_at DESC, rid DESC LIMIT ?",
                       (player_id, stat, event_id, OFFER_ROWS)).fetchall()[::-1]
    complete = len(rows) < OFFER_ROWS
    groups = {}
    for r in rows:
        if r["late"]:
            continue
        o = store._rec(r)
        if o is None or getattr(o, "scope", None) != scope or getattr(o, "league", league) != league:
            continue
        v = o.variant if o.variant in ("goblin", "demon") else "standard" if o.variant in MAIN else None
        if v is None:                                   # alternate lines / ladder rungs are not the platform's own line
            continue
        groups.setdefault((o.platform, v), []).append((r["known_at"], r["source_key"], o))
    series = []
    for (platform, variant), revs in sorted(groups.items()):
        pts = series_of(revs)
        if not pts:
            continue
        # the first stored sighting is the open time only when every revision was read
        opened = next(({"at": p["at"], "line": p["line"]} for p in pts if p["line"] is not None), None) if complete else None
        series.append({"platform": platform, "kind": _kind(platform), "variant": variant, "opened": opened,
                       "moves": sum(1 for p in pts if p["kind"] == "move"), "points": downsample(pts)})
    fc = con.execute("SELECT known_at, payload FROM records WHERE kind = 'forecast' AND player_id = ? AND stat = ? AND event_id = ? "
                     "AND late = 0 ORDER BY known_at DESC, rid DESC LIMIT ?", (player_id, stat, event_id, FC_ROWS)).fetchall()[::-1]
    complete = complete and len(fc) < FC_ROWS
    by_line = {}
    for r in fc:
        f = store._rec(r)
        if f is None or getattr(f, "scope", None) != scope:
            continue
        po, pu, pp = _num(f.p_over), _num(f.p_under), _num(f.p_push)
        if po is None or pu is None or not 0 <= po <= 1 or not 0 <= pu <= 1:
            continue
        pt = {"at": f.forecast_at, "line": f.line, "side": f.chosen_side, "p_over": round(po, 4), "p_under": round(pu, 4),
              "p_push": round(pp, 4) if pp is not None else None, "model": f.model_version}
        lst = by_line.setdefault(f.line, [])
        if lst and all(lst[-1][k] == pt[k] for k in ("side", "p_over", "p_under", "model")):
            continue
        lst.append(pt)
    main = []
    for s in series:
        for p in s["points"]:
            if p["line"] is not None and p["line"] not in main:
                main.append(p["line"])
    keep = [ln for ln in main if ln in by_line][:MAX_LINES]
    keep += sorted((ln for ln in by_line if ln not in keep), key=lambda ln: by_line[ln][-1]["at"], reverse=True)[:max(0, MAX_LINES - len(keep))]
    forecasts = []
    for ln in keep:
        forecasts += downsample(by_line[ln])
    forecasts.sort(key=lambda p: (str(p["at"]), p["line"]))
    return {"series": series, "forecasts": forecasts, "complete": complete}


def view(req):
    # review #12: the flags first (off = not found whatever the input), then validation. This service reads its OWN env:
    # rollback = SCOUT_ARCHIVE_1220=0 (or SCOUT_WB_MOVEMENT=0) here AND on the esports web service.
    if any(os.environ.get(f, "1").strip().lower() in ("0", "off", "false", "no") for f in ("SCOUT_ARCHIVE_1220", "SCOUT_WB_MOVEMENT")):
        return 404, {"error": "not_found"}
    q = req.query or {}
    lg, ev, pid, st = q.get("league"), q.get("event"), q.get("player"), q.get("stat")
    scope = q.get("scope") or "full_game"
    if lg not in LEAGUES or not all(isinstance(v, str) and _ID_RE.match(v) for v in (ev, pid, st, scope)):
        return 400, {"error": "bad_request"}

    def load():
        with web.store_ro() as con:
            return read(con, lg, ev, pid, st, scope)
    doc = web.cached(("arch_line", lg, ev, pid, st, scope), load, ttl=TTL)
    from datetime import datetime, timezone
    return 200, {"league": lg, "event_id": ev, "player_id": pid, "stat": st, "scope": scope,
                 "as_of": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"), **doc}
