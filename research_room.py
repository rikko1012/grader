"""Verified owner posts, local only. No publication client, grading or changes to saved forecasts.

Only the explicit owner POST writes, through the workspace's existing writer.
The member view uses the published CS2 board, read-only SQLite and cached feeds.
"""
import hashlib
import json
import math
import os
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone

import posts
import smoke_ns
import sqlite_ro
import workspace_store


VERSION = "room-1"
LIMIT = 64
WINDOW = 48 * 3600
MIN_TAILS = 10
TTL = 5
_PRIVATE = {"Cache-Control": "private, no-store"}
_HITS = {"drafts": {}, "mark": {}, "verify": {}}
_EDITION = 0
_DDL = """CREATE TABLE IF NOT EXISTS research_room_posts(
    book TEXT NOT NULL, offer_id TEXT NOT NULL, forecast_id INTEGER NOT NULL,
    posted_at REAL NOT NULL, proof TEXT NOT NULL, saved TEXT NOT NULL,
    PRIMARY KEY(book,offer_id,forecast_id))"""


class Refused(Exception):
    def __init__(self, code, status=409):
        self.code, self.status = code, status


def enabled():
    return os.getenv("SCOUT_RESEARCH_1220") != "0" and os.getenv("SCOUT_WB_ONETIME") == "1"


def _now():
    return time.time()


def _json(data):
    return json.dumps(data, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _date(sec):
    return datetime.fromtimestamp(sec, timezone.utc)


def _iso(sec):
    return _date(sec).isoformat(timespec="milliseconds")


def _stamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.timestamp() if dt.tzinfo else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _text(value, cap=140):
    return isinstance(value, str) and 0 < len(value) <= cap and value.isprintable() and value.strip() == value


def _actor(h, srv, q, member, scratch, action):
    if not enabled():
        raise Refused("not_found", 404)
    if not member or scratch or smoke_ns.active() or h.load_test():
        raise Refused("members_only", 403)
    if action == "read":
        return
    session = h.member() or {}
    # Match the non-scratch owner bit on the member profile. An admin link
    # cannot turn a different signed-in member into the room owner.
    if not session.get("user") or not session.get("ok") or not h._sports_owner():
        raise Refused("owner_only", 403)
    if action == "mark":
        import reviews
        if not reviews.same_origin(h) or h.headers.get_content_type() != "application/json":
            raise Refused("same_origin_required", 403)
    if not srv.studio_rate_ok(member, None, bucket=_HITS[action], limit=20 if action == "mark" else 12):
        raise Refused("rate_limit", 429)


def _published():
    import workspace_api as api
    # _SNAP is updated in place. Retain its index, feeds and generation together.
    return dict(api._SNAP)


def _fresh(snap, book, now):
    import workspace_api as api
    feed = (snap.get("feeds") or {}).get(book) or {}
    at = snap.get("at")
    seen = _stamp(feed.get("at"))
    return (snap.get("body") is not None and _number(at) and 0 <= now - at < api.SNAP_MAX_AGE_S
            and feed.get("state") == "ok" and seen is not None and 0 <= now - seen < 900)


def _candidate(x, now):
    """A displayed, released and still staked standard offer. No held letter or role can leak."""
    import workspace_api as api
    from slip_builder import lock_time
    if not x or x.get("alt") or api.line_type_of(x) != "standard" or x.get("scope", "12") not in api.SCOPE:
        return None
    lock = lock_time(x)
    side = api._side(x)
    if (not lock or lock.timestamp() <= now or not x.get("match_slug") or not x.get("player_id")
            or not side or not api._offered(x, side) or not _number(x.get("line"))
            or not _number(x.get("p")) or not 0 < x["p"] < 1 or x.get("graded_line") != x["line"]
            or not x.get("graded_model") or x.get("state") == "SCOUT" or not posts.units_all.staked(x)):
        return None
    rec = api.record_of(x)
    sc = rec["scout"]
    if (rec["state"]["kind"] != "ok" or sc.get("hold") or sc.get("letter_held") or sc.get("chance_withheld")
            or sc.get("side") != side or sc.get("grade") not in posts.LETTERS
            or (sc.get("offer_fact") or {}).get("actionable") is False
            or not rec["offer"][side].get("offered") or not _text(rec["player"]["name"])
            or not _text(rec["offer"]["offer_id"]) or _stamp(x.get("start")) is None):
        return None
    return rec


def _feed(srv, x, feeds, now):
    """Use the same lock, price and availability checks as a slip. No nickname-only matches."""
    import workspace_api as api
    hit = {}
    problem = srv.slip_leg_check(api._feed_leg(x, api._side(x)), feeds, now=_date(now), hit=hit)
    if problem:
        return "started" if problem.get("code") == "locked" else "unavailable"
    if hit.get("book") != api._book(x) or not any(
            str(r.get("id")) == str(x["id"]) and r.get("line") == x["line"] for r in hit.get("rows", ())):
        return "unavailable"
    # slip_leg_check reports row ids and lines. Recheck the full offer as
    # well, since prices and modifiers can refresh before the graded board.
    book = api._book(x)
    cache = ("room-by-id", book)
    if cache not in feeds:
        by_id = {}
        for r in feeds[book][0].get("rows") or ():
            rid = str(r.get("id"))
            by_id[rid] = None if rid in by_id else r
        feeds[cache] = by_id
    raw = feeds[cache].get(str(x["id"]))
    if (not raw or raw.get("alt") or raw.get("prop") != x["prop"]
            or (raw.get("scope") or "12") != (x.get("scope") or "12")):
        return "unavailable"
    if api.offer_rev(dict(raw, book=raw.get("book") or book)) != api.offer_rev(x):
        return "changed"
    return "same"


def _identity(x):
    return (str(x.get("player_id")), x.get("match_slug"), x.get("prop"), x.get("scope") or "12",
            x.get("line"), x.get("side"))


def _verified(srv, x, draft, rec, now, marking):
    """The saved draft and the latest grade must still identify one offer and one release."""
    import workspace_api as api
    from slip_builder import lock_time
    lock = lock_time(x)
    o, p, market, sc = (rec[k] for k in ("offer", "player", "market", "scout"))
    dt = _stamp(draft.get("logged_at"))
    if (draft.get("verified") is not True or draft.get("platform") != o["platform"] or not dt or dt > now
            or draft.get("model_version") != x["graded_model"] or draft.get("grade") != sc.get("grade")
            or not _number(draft.get("chance")) or abs(draft["chance"] - sc["p_side"]) > api.DISPLAY_MAX_GAP
            or draft.get("player_id") != x["player_id"] or _identity(draft) != _identity(x)
            or not lock or lock.timestamp() <= now or (_stamp(draft.get("match_start")) or 0) <= now):
        return None
    fc = dict(state="ok", pick_status="open", logged_at=draft["logged_at"], pick=draft["side"],
              line=draft["line"], model_version=draft["model_version"], units=draft["stake_units_saved"],
              grade=draft["grade_model"], p_pick=draft["chance_model"])
    leg = {"read_rev": sc["read_rev"], "side": sc["side"], "shown_p": sc["p_side"]}
    if api.forecast_problem(srv, x, leg, fc, lock):
        return None
    if marking:
        fc = api._fc_read(srv, x)[1]
        if (fc.get("pick_id") != draft["pick_id"] or fc.get("id") != draft["forecast_id"]
                or api.forecast_problem(srv, x, leg, fc, lock)):
            return None
    card = {"sport": "cs2", "book": o["platform"], "id": o["offer_id"], "rev": o["revision"],
            "read_rev": sc["read_rev"], "event": rec["event"]["id"], "match": rec["event"]["label"],
            "player": p["name"], "pid": p["id"], "stat": market["stat"], "period": market["period"],
            "stat_label": market["stat_label"], "period_label": market["period_label"],
            "line": o["line"], "side": sc["side"], "grade": draft["grade"], "chance": draft["chance"],
            "start": x["start"], "lock": _iso(min(lock.timestamp(), _stamp(draft["match_start"]))),
            "forecast_at": draft["logged_at"]}
    if _number(draft.get("projection")):
        card["projection"] = draft["projection"]
    if _number(draft.get("stake_units_saved")) and draft["stake_units_saved"] == draft["stake_units_board"]:
        card["units"] = draft["stake_units_saved"]
    saved = {"card": card, "forecast": draft["forecast_id"], "pick": draft["pick_id"],
             "scope": draft["scope"], "match_slug": draft["match_slug"]}
    # Recomputed on confirmation. A client cannot submit edited draft fields.
    saved["proof"] = hashlib.blake2b(_json(saved).encode(), digest_size=16).hexdigest()
    return saved


def _drafts(srv, snap, now, target=None, omit=()):
    import workspace_api as api
    out, feeds = [], {}
    for book in api.BOOKS:
        if (target and target[0] != book) or not _fresh(snap, book, now):
            continue
        by_market = {}
        for (bk, rid), x in snap["index"].items():
            if bk != book or str(x.get("id")) != rid or api._book(x) != bk:
                continue
            rec = _candidate(x, now)
            if rec is None:
                continue
            identity = _identity(x)
            by_market[identity] = None if identity in by_market else (x, rec)
        selected = [item[0] for item in by_market.values() if item and
                    (not target or item[1]["offer"]["offer_id"] == target[1])]
        if not selected:
            continue
        # This is the same saved-forecast-only source as /admin/post_drafts.json.
        every = list(snap["index"].values())             # std-1: which line is the prop's standard one shows beside the others
        for d in posts.drafts(selected, book, srv.picklog.DB, now=_date(now), min_grade="B-", lines=every)["drafts"]:
            pair = by_market.get(_identity(d))
            if not pair:
                continue
            x, rec = pair
            if _feed(srv, x, feeds, now) != "same":
                continue
            verified = _verified(srv, x, d, rec, now, target is not None)
            if verified and verified["proof"] not in omit:
                out.append(verified)
            if len(out) >= LIMIT:
                break
        if len(out) >= LIMIT:
            break
    return out


def _write(store, saved, snapshot):
    """Atomic insert, idempotent for this forecast. Never edit a prior post."""
    import workspace_api as api
    global _EDITION
    row = saved["card"]
    def add(db):
        now = _now()
        if (not enabled() or api._research_cut(_published()) != api._research_cut(snapshot)
                or not _fresh(snapshot, row["book"], now) or _stamp(row["lock"]) <= now):
            raise Refused("changed")
        db.execute(_DDL)
        previous = db.execute("SELECT posted_at,proof FROM research_room_posts "
                              "WHERE book=? AND offer_id=? AND forecast_id=?",
                              (row["book"], row["id"], saved["forecast"])).fetchone()
        if previous:
            if previous[1] != saved["proof"]:
                raise Refused("changed")
            return previous[0]
        db.execute("DELETE FROM research_room_posts WHERE posted_at < ?", (now - WINDOW,))
        if db.execute("SELECT count(*) FROM research_room_posts").fetchone()[0] >= LIMIT:
            raise Refused("room_full")
        db.execute("INSERT INTO research_room_posts VALUES (?,?,?,?,?,?)",
                   (row["book"], row["id"], saved["forecast"], now, saved["proof"], _json(saved)))
        return now
    published = store.submit(add)
    _EDITION += 1
    return published


def _counts(db, saved, now):
    """Count matching tracked receipts only. A tracking observation is not an order or proof of intent."""
    lookup, users = {}, {}
    for post in saved:
        c = post["card"]
        key = (post["pick"], post["forecast"], c["book"], c["id"], c["line"], c["side"],
               c["rev"], c["event"], c["stat"], post["scope"])
        lookup[key] = post
        users[post["proof"]] = set()
    if not lookup:
        return
    params = sorted({k[0] for k in lookup})
    sql = """SELECT pick_id,forecast_id,platform,row_id,line,side,offer_rev,match_key,prop,scope,tracked_at,member
             FROM receipts WHERE sport='cs2' AND scratch=0 AND line_type='standard'
             AND pick_id IN (""" + ",".join("?" for _ in params) + ") LIMIT 20001"
    end = time.monotonic() + .2
    db.set_progress_handler(lambda: int(time.monotonic() >= end), 5000)
    try:
        for i, r in enumerate(db.execute(sql, params)):
            if i >= 20000:
                return  # a partial sample cannot prove an exact distinct-member count
            post = lookup.get(tuple(r[:10]))
            if not post or not isinstance(r[11], str) or not re.fullmatch(r"wm-[a-f0-9]{24}", r[11]):
                continue
            at = _stamp(r[10])
            if at and post["posted"] <= at <= now and at < _stamp(post["card"]["lock"]):
                users[post["proof"]].add(r[11])
    except sqlite3.Error:
        return
    finally:
        db.set_progress_handler(None, 0)
    for post in saved:
        n = len(users[post["proof"]])
        if n >= MIN_TAILS:
            post["card"]["tails"] = n if n <= 50 else ((n + 2) // 5) * 5
            if n > 50:
                post["card"]["tails_rounded"] = True


def _read(now, counts=False):
    import workspace_api as api
    path = api.data_dir() / "workspace.db"
    if not path.is_file():
        return []
    # A read cannot open a store, start a writer or create a schema.
    with closing(sqlite_ro.ro_connect(path, timeout=.2)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_room_posts'").fetchone():
            return []
        saved = []
        for at, data in db.execute("SELECT posted_at,saved FROM research_room_posts "
                                   "WHERE posted_at BETWEEN ? AND ? ORDER BY posted_at DESC LIMIT ?",
                                   (now - WINDOW, now, LIMIT)):
            item = json.loads(data)
            item["posted"] = at
            saved.append(item)
        if counts:
            _counts(db, saved, now)
        return saved


def _latest(srv, saved):
    """One bounded read of the latest saved forecast on each open pick."""
    ids = sorted({p["pick"] for p in saved})
    if not ids:
        return {}
    sql = """SELECT p.id AS pick_id,p.status AS pick_status,f.id,f.logged_at,f.line,f.pick,f.p_pick,
                    f.grade,f.units,f.model_version FROM picks p JOIN forecasts f
             ON f.id=(SELECT MAX(id) FROM forecasts WHERE pick_id=p.id)
             WHERE p.test IN (0,2) AND p.id IN (""" + ",".join("?" for _ in ids) + ")"
    with closing(srv.picklog._read_db()) as db:
        return {r["pick_id"]: dict(r, state="ok") for r in db.execute(sql, ids)}


def _current(srv, post, snap, latest, feeds, now):
    import workspace_api as api
    from slip_builder import lock_time
    c = post["card"].copy()
    c["posted_at"] = _iso(post["posted"])
    book = c["book"]
    x = snap.get("index", {}).get((book, c["id"]))
    if api.lc.contained("cs2", c["stat"]) or (x and api._role_held(x)):
        return None
    if _stamp(c["lock"]) <= now:
        return dict(c, state="started")
    if not _fresh(snap, book, now):
        return dict(c, state="stale")
    if (not x or str(x.get("id")) != c["id"] or api._book(x) != book or x.get("player_id") != c["pid"]
            or x.get("prop") != c["stat"] or api.event_id(x)[0] != c["event"]
            or x.get("match_slug") != post["match_slug"] or (x.get("scope") or "12") != post["scope"]
            or api.line_type_of(x) != "standard" or x.get("alt")):
        return dict(c, state="unavailable")
    lock = lock_time(x)
    if lock and lock.timestamp() <= now:
        return dict(c, state="started")
    if not _candidate(x, now):
        return dict(c, state="unavailable")
    status = _feed(srv, x, feeds, now)
    if status != "same":
        return dict(c, state=status)
    if x["line"] != c["line"]:
        return dict(c, state="moved", current_line=x["line"])
    fc = latest.get(post["pick"]) or {}
    leg = {"read_rev": c["read_rev"], "side": c["side"], "shown_p": c["chance"]}
    if (api.offer_rev(x) != c["rev"] or api._side(x) != c["side"] or fc.get("id") != post["forecast"]
            or api.forecast_problem(srv, x, leg, fc, lock)):
        return dict(c, state="changed")
    return dict(c, state="same", lock=_iso(min(_stamp(c["lock"]), lock.timestamp())))


def _visible_entries(srv):
    """Use the existing Studio signature, removal and lock checks with a read-only connection."""
    import slip_builder
    import ud_tails
    tails = ud_tails.all_tails()
    if not tails:
        return []
    live = srv._ud_live()
    eligible = []
    with closing(sqlite_ro.ro_connect(slip_builder.DB_PATH, timeout=.2)) as db:
        for sid, tail in list(tails.items())[:ud_tails.TAILS_MAX]:
            raw = db.execute("SELECT record FROM slips WHERE slip_id=?", (sid,)).fetchone()
            if not raw:
                continue
            record = json.loads(raw[0])
            batch = record.get("batch_id")
            if record.get("slip_id") != sid or not batch or sid in slip_builder._dead(db, batch):
                continue
            url = srv.tail_visible(record, tail, live)
            if url:
                legs = record.get("legs") or []
                eligible.append({"legs": legs, "n": len(legs), "book": "underdog", "tail_url": url})
    return eligible


def _tail_links(srv, cards):
    """Reuse only a still-visible owner entry whose *entire* verified slip is in the room."""
    import pplink
    if not srv.PP_OPEN_LINK:
        return
    current = {c["id"]: c for c in cards if c["book"] == "underdog" and c["state"] == "same"}
    if len(current) < 2:
        return
    try:
        slips = _visible_entries(srv)
    except (OSError, sqlite3.Error, KeyError, ValueError):
        return
    found = {}
    for slip in slips:
        legs = slip.get("legs") or ()
        if slip.get("book") != "underdog" or not 2 <= len(legs) <= 8 or slip.get("n") != len(legs):
            continue
        url = slip.get("tail_url")
        if not _text(url, 2048) or pplink.tail_share_id(url)[0] != url:
            continue
        matched = set()
        for leg in legs:
            c = current.get(str(leg.get("row_id")))
            if (not c or (leg.get("book") or "underdog") != "underdog" or leg.get("line") != c["line"]
                    or leg.get("side") != ("More" if c["side"] == "over" else "Less")
                    or leg.get("prop") != c["stat"] or _stamp(leg.get("start")) != _stamp(c["start"])
                    or (leg.get("scope") or "12") != {"maps12": "12", "maps13": "123", "map1": "1"}.get(c["period"])):
                break
            matched.add(c["id"])
        if len(matched) == len(legs):
            deadline = min(_stamp(current[k]["lock"]) for k in matched)
            for rid in matched:
                found.setdefault(rid, []).append({"url": url, "n": len(legs), "until": int(deadline * 1000)})
    for rid, links in found.items():
        if len(links) == 1:
            current[rid]["tail"] = links[0]


def build(srv, snap, now):
    import workspace_api as api
    posts_seen = _read(now, counts=True)
    latest = _latest(srv, posts_seen)
    feeds, rows = {}, []
    for saved in posts_seen:
        item = _current(srv, saved, snap, latest, feeds, now)
        if item:
            rows.append(item)
    _tail_links(srv, rows)
    until = now + 3 * TTL
    for item in rows:
        if item["state"] == "same":
            until = min(until, snap["at"] + api.SNAP_MAX_AGE_S, _stamp(item["lock"]),
                        _stamp(snap["feeds"][item["book"]]["at"]) + 900)
    # The hub clock is synchronized from the HTTP Date header (whole seconds).
    # Floor both bounds so a just-issued response cannot appear future-dated.
    return {"version": VERSION, "at": int(now) * 1000, "until": int(until) * 1000, "rows": rows}


def _failed(h, error):
    if isinstance(error, Refused):
        return h.send(error.status, {"error": error.code}, headers=_PRIVATE)
    return h.send(503, {"error": "room_unavailable"}, headers=_PRIVATE)


_ERRORS = (Refused, sqlite3.Error, workspace_store.Busy, OSError, ValueError, KeyError, TypeError, TimeoutError)


def get_room(h, srv, q, member, scratch, name):
    import workspace_api as api
    try:
        _actor(h, srv, q, member, scratch, "read")
        snap = _published()
        # Concurrent checks share an in-flight read. Once it finishes even a
        # second Add in the same second has to check the platform again.
        checking = q.get("verify") == "1"
        if checking and not srv.studio_rate_ok(member, None, bucket=_HITS["verify"], limit=30):
            raise Refused("rate_limit", 429)
        key = ("ws_onetime_room", api._research_cut(snap), _EDITION, checking, bool(srv.PP_OPEN_LINK),
               tuple(api.lc.contained("cs2", p) for p in ("kills", "hs")))
        def compute():
            doc = build(srv, snap, _now())
            return 200, _json(doc).encode()
        code, data = srv.shared(key, compute, ttl=0 if checking else TTL, stale=0)
        return h.send_shared(("ws_onetime_room", checking), code, data, keep=TTL, headers=_PRIVATE)
    except _ERRORS as e:
        return _failed(h, e)


def get_drafts(h, srv, q, member, scratch, name):
    try:
        _actor(h, srv, q, member, scratch, "drafts")
        now = _now()
        saved = {p["proof"] for p in _read(now)}
        rows = [dict(p["card"], proof=p["proof"]) for p in _drafts(srv, _published(), now, omit=saved)]
        return h.send(200, {"member": member, "rows": rows}, headers=_PRIVATE)
    except _ERRORS as e:
        return _failed(h, e)


def post_room(h, srv, q, member, scratch, name, n):
    import workspace_api as api
    try:
        if n > 2048:
            h.rfile.read(n)
            raise Refused("bad_request", 400)
        body = api._read_json(h, srv, n)
        _actor(h, srv, q, member, scratch, "mark")
        if (not body or set(body) != {"member", "action", "book", "id", "proof"}
                or body.get("action") != "mark" or body.get("book") not in api.BOOKS
                or not _text(body.get("id")) or not _text(body.get("proof"), 32)):
            raise Refused("bad_request", 400)
        if body["member"] != member:
            raise Refused("account_changed")
        snap = _published()
        eligible = _drafts(srv, snap, _now(), (body["book"], body["id"]))
        if len(eligible) != 1 or eligible[0]["proof"] != body["proof"]:
            raise Refused("changed")
        now = _now()
        if not _fresh(snap, body["book"], now) or _stamp(eligible[0]["card"]["lock"]) <= now:
            raise Refused("changed")
        at = _write(api.store(), eligible[0], snap)
        return h.send(200, {"member": member, "posted_at": _iso(at)}, headers=_PRIVATE)
    except _ERRORS as e:
        return _failed(h, e)
