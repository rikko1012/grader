"""Personal moneyline research records. No wagers, no prop legs and no calls to providers.

Only a positive match to the current resident public cuts can be recorded. The Games
snapshot is a display cache, so recheck against its inputs again before writing.
Use the existing workspace transaction queue, never a second writer or settler.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
import re
import secrets
import sqlite3
from types import SimpleNamespace

import research_games as games
import team_odds


LIMIT = 100
_HITS = {"read": {}, "change": {}}
_SPORTS = {"cs2": {"Thunderpick"}, "nba": {"DraftKings"}, "nfl": {"DraftKings"},
           "soccer": {"DraftKings", "BetRivers"}, "tennis": {"DraftKings", "BetRivers"}}
_ESPN = ("nba", "nfl")
_FIELDS = {"sport", "event", "market_id", "start", "scope", "source", "kind", "prices", "teams", "side",
           "seen_at", "expires_at", "market_expires_at", "jurisdiction"}
_SCHEMA = """CREATE TABLE IF NOT EXISTS research_tickets (
    member TEXT NOT NULL, ticket_id TEXT NOT NULL, idem TEXT NOT NULL, selection TEXT NOT NULL,
    sport TEXT NOT NULL, tracked_at TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0,
    snapshot TEXT NOT NULL, outcome TEXT,
    PRIMARY KEY(member,ticket_id), UNIQUE(member,idem), UNIQUE(member,selection))"""
_PRIVATE = {"Cache-Control": "private, no-store"}


class Refused(Exception):
    def __init__(self, reason, status=409):
        super().__init__(reason)
        self.reason, self.status = reason, status


def _now():
    return datetime.now(timezone.utc)


def _json(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False, ensure_ascii=True)


def _actor(h, srv, q, member, scratch, writing):
    import workspace_api as api
    if not team_odds.on() or os.getenv("SCOUT_RESEARCH_1220") == "0" or os.getenv("SCOUT_RESEARCH_TICKETS") == "0":
        raise Refused("not_found", 404)
    if not member or scratch or api.smoke_ns.active():
        raise Refused("member_only", 403)
    if not srv.studio_rate_ok(member, None, bucket=_HITS["change" if writing else "read"],
                              limit=30 if writing else 45):
        raise Refused("rate_limit", 429)
    allowed = api.access(h, srv, q)
    return {s for s in _SPORTS if allowed.get(s)}


def _text(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit and value == value.strip()
            and value.isprintable())


def _validate(offer, allowed):
    if not isinstance(offer, dict) or set(offer) != _FIELDS:
        raise Refused("invalid_offer", 400)
    sport = offer["sport"]
    if not isinstance(sport, str) or sport not in _SPORTS or sport not in allowed:
        raise Refused("unavailable", 404)
    prices, teams, kind, side = (offer[k] for k in ("prices", "teams", "kind", "side"))
    if (not all(_text(offer[k], n) for k, n in (("event", 256), ("market_id", 512), ("scope", 96), ("source", 64)))
            or not isinstance(teams, list) or not games._pair(teams) or not all(_text(t, 120) for t in teams)
            or offer["source"] not in _SPORTS[sport] or kind != ("decimal" if sport == "cs2" else "american")
            or not isinstance(prices, list) or len(prices) != (3 if sport == "soccer" else 2)
            or not games._prices(kind, prices) or type(side) is not int or not 0 <= side < len(prices)
            or not isinstance(offer["jurisdiction"], str) or len(offer["jurisdiction"]) > 12
            or not all(_text(offer[k], 40) and games._date(offer[k]) for k in
                       ("start", "seen_at", "expires_at", "market_expires_at"))):
        raise Refused("invalid_offer", 400)
    return sport


def _keys(sport):
    keys = [("ws_team_odds", sport), ("moneylines",) if sport == "cs2" else ("winner_games", sport)]
    if sport in _ESPN:
        keys.append(("ws_game_books", sport))
    return keys


def _cuts(srv, sport, now):
    """Take all references under one short cache lock. Never invoke shared() or wait for a build."""
    refs = {}
    if not srv._RG.acquire(blocking=False):
        raise Refused("refreshing")
    try:
        for key in _keys(sport):
            row = srv._RESULTS.get(key)
            failed = srv._RESULTS.get(("!fail", key))
            if (not row or len(row) < 3 or row[1] != 200 or not isinstance(row[2], bytes)
                    or not games._number(row[0]) or not 0 <= now.timestamp() - row[0] < team_odds.TTL
                    or key in getattr(srv, "_INFLIGHT", ())
                    or (failed and len(failed) > 3 and now.timestamp() < failed[3])):
                raise Refused("refreshing")
            refs[key] = row
    finally:
        srv._RG.release()
    return refs


def _current(srv, offer, refs):
    """One last constant-size check inside the writer. A refresh or expiry while queued invalidates the quote."""
    now = _now()
    if now >= min(games._date(offer[k]) for k in ("start", "market_expires_at", "expires_at")):
        raise Refused("expired")
    observed = _cuts(srv, offer["sport"], now)
    if any(observed[k] is not row for k, row in refs.items()):
        raise Refused("changed")
    return team_odds._iso(now)


def _identity(raw, event, sport, now):
    """Use ESPN's own immutable event and ordered team ids for final-score proof."""
    observed = games._date(raw.get("observed_at"))
    if (raw.get("source") != "ESPN" or raw.get("league") != sport or not observed
            or not 0 <= (now - observed).total_seconds() < 1800):
        raise Refused("unverified")
    game = games._index(raw.get("events"), lambda g: g.get("id")).get(event["market_id"])
    ids = (game or {}).get("winner_team_ids")
    if (not game or game.get("league") != sport or games._inactive(game)
            or not re.fullmatch(r"espn:[1-9][0-9]{0,18}", event["market_id"])
            or not isinstance(ids, list) or len(ids) != 2 or ids[0] == ids[1]
            or not all(isinstance(x, str) and re.fullmatch(r"[1-9][0-9]{0,18}", x) for x in ids)
            or not games._date(game.get("seen_at")) or games._date(game["seen_at"]) > observed
            or not games._date(game.get("start_utc")) or team_odds._iso(games._date(game["start_utc"])) != event["start"]):
        raise Refused("unverified")
    label = (game.get("books") or {}).get("draftkings") or {}
    market = (label.get("markets") or {}).get("money-line") or {}
    if (games._inactive(label) or games._inactive(market) or label.get("label") != "DraftKings"
            or [market.get("awayOdds"), market.get("homeOdds")] != event["prices"]):
        raise Refused("unverified")
    return ids


def recheck(srv, offer, allowed):
    """Return a minimal verified copy. Extra caller fields, including amounts or grades, are refused."""
    sport = _validate(offer, allowed)
    now = _now()
    if (now >= min(games._date(offer[k]) for k in ("start", "expires_at", "market_expires_at"))
            or games._date(offer["seen_at"]) > now):
        raise Refused("expired")
    refs = _cuts(srv, sport, now)
    local = SimpleNamespace(_RESULTS=refs)
    try:
        doc = json.loads(refs[("ws_team_odds", sport)][2])
        if games._inactive(doc) or doc.get("pending") or doc.get("error"):
            raise Refused("unavailable")
        event = games.payload(local, sport, doc, now, only=offer["event"])["events"].get(offer["event"])
        if not event or not event.get("market_id"):
            raise Refused("unavailable")
        books = [b for b in event["books"] if not b.get("reference_only") and b["source"] == offer["source"]]
        if len(books) != 1:
            raise Refused("changed")
        book = books[0]
        prices = list(book["prices"]) + ([book["draw"]] if sport == "soccer" else [])
        verified = dict(sport=sport, event=offer["event"], side=offer["side"], prices=prices,
                        jurisdiction=book.get("jurisdiction", ""),
                        **{k: event[k] for k in ("market_id", "scope", "start", "market_expires_at")},
                        **{k: book[k] for k in ("teams", "kind", "source", "seen_at", "expires_at")})
        if verified != offer:
            raise Refused("changed")
        if sport in _ESPN:
            raw = games._read(local, ("ws_game_books", sport), sport, now)
            verified["team_ids"] = _identity(raw, verified, sport, now)
        if sport == "cs2" and not event["scope"].startswith("Series"):
            raise Refused("unverified")
        if sport in ("soccer", "tennis") and not book.get("jurisdiction"):
            raise Refused("unverified")
    except (ValueError, AttributeError, KeyError, TypeError, OverflowError, IndexError):
        raise Refused("unavailable") from None
    _current(srv, verified, refs)
    return verified, refs


def _final(srv, offer, now):
    sport = offer["sport"]
    if sport not in _ESPN or offer["scope"] != "Full game" or offer["source"] != "DraftKings":
        return None
    raw = games._read(srv, ("ws_game_books", sport), sport, now)
    observed = games._date(raw.get("observed_at"))
    if (raw.get("source") != "ESPN" or not observed or not 0 <= (now - observed).total_seconds() < 1800
            or not isinstance(raw.get("recent_finals"), list) or len(raw["recent_finals"]) > 128):
        return None
    rows = [r for r in raw["recent_finals"] if isinstance(r, dict) and r.get("id") == offer["market_id"]]
    if len(rows) != 1:
        return None
    row = rows[0]
    start, end, read = (games._date(row.get(k)) for k in ("start", "ended_at", "fetched_at"))
    scores = row.get("scores")
    if (not start or not end or not read or not now - timedelta(days=14) <= start < end <= read <= observed
            or start != games._date(offer["start"]) or offer["event"] != sport + ":" + row["id"]
            or not offer.get("team_ids") or row.get("team_ids") != offer["team_ids"]
            or not isinstance(scores, list) or len(scores) != 2 or scores[0] == scores[1]
            or not all(type(x) is int and 0 <= x < 1000 for x in scores)):
        return None
    return {"source": "ESPN", "scores": scores, "winner": int(scores[1] > scores[0]),
            "ended_at": team_odds._iso(end), "fetched_at": team_odds._iso(read)}


def _public(verified):
    return {k: v for k, v in verified.items() if k in _FIELDS}


def _view(row):
    return {"id": row["ticket_id"], "tracked_at": row["tracked_at"], "archived": bool(row["archived"]),
            "offer": _public(json.loads(row["snapshot"])),
            "result": json.loads(row["outcome"]) if row["outcome"] else None}


def _exists(con):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_tickets'").fetchone()


def history(store, member, allowed):
    with store.reader() as con:
        if not _exists(con):
            return []
        rows = con.execute("SELECT * FROM research_tickets WHERE member=? ORDER BY tracked_at DESC,ticket_id LIMIT ?",
                           (member, LIMIT)).fetchall()
    return [_view(row) for row in rows if row["sport"] in allowed]


def _saved(con, member, idem, offer):
    row = con.execute("SELECT * FROM research_tickets WHERE member=? AND idem=?", (member, idem)).fetchone()
    if not row:
        return None
    if _public(json.loads(row["snapshot"])) != offer:
        raise Refused("idem_conflict")
    return _view(row)


def track(store, srv, member, allowed, offer, idem):
    sport = _validate(offer, allowed)
    if not isinstance(idem, str) or not srv._IDEM_RE.fullmatch(idem):
        raise Refused("bad_id", 400)
    with store.reader() as con:
        saved = _saved(con, member, idem, offer) if _exists(con) else None
    if saved:
        return saved
    valid, refs = recheck(srv, offer, allowed)
    selection = _json([valid[k] for k in ("sport", "event", "market_id", "start", "scope", "teams", "source",
                                          "jurisdiction", "kind", "side")] + [float(valid["prices"][valid["side"]])])
    raw, tid = _json(valid), secrets.token_hex(12)

    def write(con):
        con.execute(_SCHEMA)
        existing = _saved(con, member, idem, offer)
        if existing:
            return existing
        if con.execute("SELECT 1 FROM research_tickets WHERE member=? AND selection=?", (member, selection)).fetchone():
            raise Refused("already_tracked")
        if con.execute("SELECT COUNT(*) FROM research_tickets WHERE member=?", (member,)).fetchone()[0] >= LIMIT:
            raise Refused("limit")
        stamp = _current(srv, valid, refs)
        con.execute("INSERT INTO research_tickets(member,ticket_id,idem,selection,sport,tracked_at,snapshot) "
                    "VALUES(?,?,?,?,?,?,?)", (member, tid, idem, selection, sport, stamp, raw))
        return {"id": tid, "offer": _public(valid), "tracked_at": stamp, "archived": False, "result": None}
    return store.submit(write)


def change(store, srv, member, allowed, action, tid):
    if not isinstance(tid, str) or not re.fullmatch(r"[0-9a-f]{24}", tid):
        raise Refused("invalid_ticket", 400)
    args = (member, tid)
    sql = "SELECT * FROM research_tickets WHERE member=? AND ticket_id=?"
    with store.reader() as con:
        row = con.execute(sql, args).fetchone() if _exists(con) else None
    if not row or row["sport"] not in allowed:
        raise Refused("missing", 404)
    if action == "result":
        proof = _final(srv, json.loads(row["snapshot"]), _now())
        if not proof:
            raise Refused("no_final")
    elif action not in ("archive", "restore", "remove"):
        raise Refused("invalid_action", 400)

    def write(con):
        current = con.execute(sql, args).fetchone()
        if not current or current["sport"] not in allowed:
            raise Refused("missing", 404)
        if action == "remove":
            if not current["archived"]:
                raise Refused("archive_first")
            con.execute("DELETE FROM research_tickets WHERE member=? AND ticket_id=? AND archived=1", args)
            return None
        if action == "result":
            if current["outcome"]:
                old = json.loads(current["outcome"])
                if games._date(old["fetched_at"]) >= games._date(proof["fetched_at"]):
                    return _view(current)
            con.execute("UPDATE research_tickets SET outcome=? WHERE member=? AND ticket_id=?",
                        (_json(proof), *args))
        else:
            con.execute("UPDATE research_tickets SET archived=? WHERE member=? AND ticket_id=?",
                        (int(action == "archive"), *args))
        return _view(con.execute(sql, args).fetchone())
    return store.submit(write)


def _response(h, fn):
    try:
        data = fn()
    except Refused as error:
        return h.send(error.status, {"error": error.reason}, headers=_PRIVATE)
    except sqlite3.Error:
        return h.send(503, {"error": "records_unavailable"}, headers=_PRIVATE)
    return h.send(200, data, headers=_PRIVATE)


def get_tickets(h, srv, q, member, scratch, name):
    import workspace_api as api

    def request():
        allowed = _actor(h, srv, q, member, scratch, False)
        return {"member": member, "tickets": history(api.store(), member, allowed), "limit": LIMIT}
    return _response(h, request)


def post_tickets(h, srv, q, member, scratch, name, n):
    import workspace_api as api

    def request():
        if n > 8192:
            h.rfile.read(n)
            raise Refused("bad_request", 400)
        body = api._read_json(h, srv, n)
        allowed = _actor(h, srv, q, member, scratch, True)
        if not body or body.get("member") != member:
            raise Refused("account_changed")
        action = body.get("action")
        if action in ("check", "track"):
            if set(body) != ({"action", "member", "offer"} | ({"idem"} if action == "track" else set())):
                raise Refused("bad_request", 400)
            if action == "check":
                verified, _ = recheck(srv, body["offer"], allowed)
                return {"member": member, "offer": _public(verified), "checked_at": team_odds._iso(_now())}
            ticket = track(api.store(), srv, member, allowed, body["offer"], body["idem"])
        elif action in ("archive", "restore", "remove", "result") and set(body) == {"member", "action", "id"}:
            ticket = change(api.store(), srv, member, allowed, action, body["id"])
        else:
            raise Refused("bad_request", 400)
        return {"member": member, "ticket": ticket}
    return _response(h, request)
