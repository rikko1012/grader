"""Member Community Slips: explicit member-shared slips with likes and 1-tap tailing.

Privacy & safety invariants:
- Only slips explicitly posted by a signed-in member via POST /api/upgrade/community-slips appear here.
- Private tracked picks, receipts, emails, and member IDs are never exposed.
- Uses its own isolated SQLite tables inside workspace_store; never touches grading, forecasts, or receipts.
- Rate-limited, same-origin enforced on POST, and blocked in smoke_ns / scratch sessions.
"""
import json
import math
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing

import reviews
import smoke_ns

VERSION = "cslips-1"
LIMIT = 40
WINDOW_S = 72 * 3600
MAX_BODY = 16384
MAX_LEGS = 6
MIN_LEGS = 2
MAX_NOTE = 120
_PRIVATE = {"Cache-Control": "private, no-store"}
_HITS = {"share": {}, "like": {}, "delete": {}}
_ALLOWED_PLATFORMS = frozenset(("prizepicks", "underdog"))
_ALLOWED_SIDES = frozenset(("over", "under"))
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")

_DDL_SLIPS = """CREATE TABLE IF NOT EXISTS community_shared_slips(
    id TEXT PRIMARY KEY,
    member_id TEXT NOT NULL,
    author TEXT NOT NULL,
    platform TEXT NOT NULL,
    note TEXT NOT NULL,
    legs_json TEXT NOT NULL,
    leg_count INTEGER NOT NULL,
    created_at REAL NOT NULL
)"""
_DDL_LIKES = """CREATE TABLE IF NOT EXISTS community_slip_likes(
    slip_id TEXT NOT NULL,
    member_id TEXT NOT NULL,
    PRIMARY KEY(slip_id, member_id)
)"""
_DDL_IDX = "CREATE INDEX IF NOT EXISTS idx_community_slips_created ON community_shared_slips(created_at DESC)"


def enabled():
    return os.getenv("SCOUT_RESEARCH_1220") != "0" and os.getenv("SCOUT_COMMUNITY_SLIPS", "1") != "0"


def _clean_text(v, cap=80):
    if not isinstance(v, str):
        return ""
    s = _CTRL.sub(" ", v).strip()
    return s[:cap]


def _display_author(name):
    raw = _clean_text(name or "", 60)
    if not raw or "@" in raw:
        return "Member"
    parts = [p for p in raw.split() if p]
    if len(parts) >= 2:
        return f"{parts[0]} {parts[1][0].upper()}."
    return parts[0][:24]


def _clean_leg(raw):
    if not isinstance(raw, dict):
        return None
    sport = _clean_text(raw.get("sport"), 20).lower()
    player = _clean_text(raw.get("player"), 80)
    stat_label = _clean_text(raw.get("stat_label") or raw.get("stat"), 60)
    period_label = _clean_text(raw.get("period_label") or raw.get("period") or "Full game", 40)
    side = _clean_text(raw.get("side"), 10).lower()
    platform = _clean_text(raw.get("platform"), 20).lower()
    offer_id = _clean_text(raw.get("offer_id"), 120)
    team = _clean_text(raw.get("team"), 40)
    opponent = _clean_text(raw.get("opponent"), 40)
    grade = _clean_text(raw.get("grade"), 12)
    try:
        line = float(raw.get("line"))
    except (TypeError, ValueError):
        return None
    if not (sport and player and stat_label and side in _ALLOWED_SIDES and platform in _ALLOWED_PLATFORMS
            and offer_id and math.isfinite(line) and line >= 0):
        return None
    chance = None
    if raw.get("chance") is not None:
        try:
            c = float(raw.get("chance"))
            if math.isfinite(c) and 0.0 < c < 1.0:
                chance = round(c, 4)
        except (TypeError, ValueError):
            pass
    return {
        "sport": sport,
        "player": player,
        "team": team,
        "opponent": opponent,
        "stat_label": stat_label,
        "period_label": period_label,
        "side": side,
        "line": line,
        "platform": platform,
        "offer_id": offer_id,
        "grade": grade,
        "chance": chance,
    }


def _db_path(srv):
    base = getattr(srv, "DATA_DIR", None) or getattr(srv, "data_dir", None) or os.environ.get("SCOUT_DATA_DIR") or "."
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "community_slips.db")


def _open(path):
    con = sqlite3.connect(path, timeout=5.0)
    con.execute("PRAGMA busy_timeout=5000")
    con.execute(_DDL_SLIPS)
    con.execute(_DDL_LIKES)
    con.execute(_DDL_IDX)
    return con


def _serialize_row(row, likes_map, liked_set, member):
    sid, mid, author, platform, note, legs_json, leg_count, created_at = row
    try:
        legs = json.loads(legs_json)
    except ValueError:
        legs = []
    return {
        "id": sid,
        "author": author,
        "platform": platform,
        "note": note,
        "legs": legs,
        "leg_count": leg_count,
        "created_at": created_at,
        "likes": likes_map.get(sid, 0),
        "liked": sid in liked_set,
        "mine": mid == member,
    }


def get_slips(h, srv, q, member, scratch, name):
    if not enabled():
        return h.send(404, {"error": "not found"})
    now = time.time()
    if scratch or smoke_ns.active() or h.load_test():
        return h.send(200, {"version": VERSION, "at": int(now * 1000), "slips": []}, headers=_PRIVATE)
    path = _db_path(srv)
    try:
        with closing(_open(path)) as con:
            cutoff = now - WINDOW_S
            rows = con.execute(
                "SELECT id, member_id, author, platform, note, legs_json, leg_count, created_at "
                "FROM community_shared_slips WHERE created_at >= ? ORDER BY created_at DESC LIMIT ?",
                (cutoff, LIMIT),
            ).fetchall()
            ids = [r[0] for r in rows]
            likes_map, liked_set = {}, set()
            if ids:
                ph = ",".join("?" * len(ids))
                for sid, cnt in con.execute(
                    f"SELECT slip_id, COUNT(*) FROM community_slip_likes WHERE slip_id IN ({ph}) GROUP BY slip_id",
                    ids,
                ).fetchall():
                    likes_map[sid] = cnt
                for (sid,) in con.execute(
                    f"SELECT slip_id FROM community_slip_likes WHERE member_id = ? AND slip_id IN ({ph})",
                    [member] + ids,
                ).fetchall():
                    liked_set.add(sid)
            slips = [_serialize_row(r, likes_map, liked_set, member) for r in rows]
    except sqlite3.Error:
        return h.send(503, {"error": "community_slips_unavailable"}, headers=_PRIVATE)
    return h.send(200, {"version": VERSION, "at": int(now * 1000), "slips": slips}, headers=_PRIVATE)


def post_slips(h, srv, q, member, scratch, name, n):
    if not enabled():
        h.rfile.read(n)
        return h.send(404, {"error": "not found"})
    if n <= 0 or n > MAX_BODY:
        h.rfile.read(max(0, min(n, MAX_BODY + 1)))
        return h.send(400, {"error": "bad_body"}, headers=_PRIVATE)
    raw = h.rfile.read(n)
    if scratch or smoke_ns.active() or h.load_test():
        return h.send(403, {"error": "members_only"}, headers=_PRIVATE)
    if not reviews.same_origin(h) or h.headers.get_content_type() != "application/json":
        return h.send(403, {"error": "same_origin_required"}, headers=_PRIVATE)
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return h.send(400, {"error": "bad_json"}, headers=_PRIVATE)
    if not isinstance(doc, dict):
        return h.send(400, {"error": "bad_json"}, headers=_PRIVATE)

    action = str(doc.get("action") or "").strip().lower()
    if action not in _HITS:
        return h.send(400, {"error": "bad_action"}, headers=_PRIVATE)
    limit = 10 if action == "share" else 40
    if not srv.studio_rate_ok(member, None, bucket=_HITS[action], limit=limit):
        return h.send(429, {"error": "rate_limit"}, headers=_PRIVATE)

    now = time.time()
    path = _db_path(srv)
    try:
        with closing(_open(path)) as con:
            if action == "share":
                raw_legs = doc.get("legs")
                if not isinstance(raw_legs, list) or not (MIN_LEGS <= len(raw_legs) <= MAX_LEGS):
                    return h.send(400, {"error": "need_2_to_6_legs"}, headers=_PRIVATE)
                legs = []
                seen_keys = set()
                for item in raw_legs:
                    cl = _clean_leg(item)
                    if cl is None:
                        return h.send(400, {"error": "invalid_leg"}, headers=_PRIVATE)
                    k = (cl["sport"], cl["platform"], cl["offer_id"])
                    if k in seen_keys:
                        continue
                    seen_keys.add(k)
                    legs.append(cl)
                if len(legs) < MIN_LEGS:
                    return h.send(400, {"error": "need_2_to_6_legs"}, headers=_PRIVATE)
                platform = _clean_text(doc.get("platform") or legs[0]["platform"], 20).lower()
                if platform not in _ALLOWED_PLATFORMS:
                    platform = legs[0]["platform"]
                note = _clean_text(doc.get("note") or "", MAX_NOTE)
                author = _display_author(name)
                sid = uuid.uuid4().hex[:16]
                legs_json = json.dumps(legs, separators=(",", ":"))
                con.execute("DELETE FROM community_shared_slips WHERE created_at < ?", (now - WINDOW_S,))
                con.execute(
                    "INSERT INTO community_shared_slips (id, member_id, author, platform, note, legs_json, leg_count, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (sid, member, author, platform, note, legs_json, len(legs), now),
                )
                con.commit()
                slip = {
                    "id": sid, "author": author, "platform": platform, "note": note,
                    "legs": legs, "leg_count": len(legs), "created_at": now,
                    "likes": 0, "liked": False, "mine": True,
                }
                return h.send(200, {"ok": True, "slip": slip}, headers=_PRIVATE)

            if action == "like":
                sid = _clean_text(doc.get("id"), 32)
                if not sid:
                    return h.send(400, {"error": "bad_id"}, headers=_PRIVATE)
                exists = con.execute("SELECT 1 FROM community_shared_slips WHERE id = ?", (sid,)).fetchone()
                if not exists:
                    return h.send(404, {"error": "not_found"}, headers=_PRIVATE)
                already = con.execute(
                    "SELECT 1 FROM community_slip_likes WHERE slip_id = ? AND member_id = ?",
                    (sid, member),
                ).fetchone()
                if already:
                    con.execute("DELETE FROM community_slip_likes WHERE slip_id = ? AND member_id = ?", (sid, member))
                    liked = False
                else:
                    con.execute("INSERT INTO community_slip_likes (slip_id, member_id) VALUES (?, ?)", (sid, member))
                    liked = True
                cnt = con.execute("SELECT COUNT(*) FROM community_slip_likes WHERE slip_id = ?", (sid,)).fetchone()[0]
                con.commit()
                return h.send(200, {"ok": True, "id": sid, "likes": cnt, "liked": liked}, headers=_PRIVATE)

            if action == "delete":
                sid = _clean_text(doc.get("id"), 32)
                if not sid:
                    return h.send(400, {"error": "bad_id"}, headers=_PRIVATE)
                row = con.execute("SELECT member_id FROM community_shared_slips WHERE id = ?", (sid,)).fetchone()
                if not row:
                    return h.send(404, {"error": "not_found"}, headers=_PRIVATE)
                is_owner = hasattr(h, "_sports_owner") and h._sports_owner()
                if row[0] != member and not is_owner:
                    return h.send(403, {"error": "forbidden"}, headers=_PRIVATE)
                con.execute("DELETE FROM community_slip_likes WHERE slip_id = ?", (sid,))
                con.execute("DELETE FROM community_shared_slips WHERE id = ?", (sid,))
                con.commit()
                return h.send(200, {"ok": True, "id": sid}, headers=_PRIVATE)
    except sqlite3.Error:
        return h.send(503, {"error": "community_slips_unavailable"}, headers=_PRIVATE)
