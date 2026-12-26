"""A scheduled HLTV match can end in a default without a single scoreboard row.

Use the same fixture evidence as the collector. This path never infers nonparticipation
from a missing match or a missing statistic. It does not settle a played map.
"""
from datetime import datetime, timedelta, timezone
import json
import os
import re
from collections import defaultdict

import cs2_policy_hold
import platform_rules

VERSION = "preplay-1"
STATUS = {"state": "unread"}
WAIT = timedelta(hours=3)
MAX_MATCHES = 256
# All fixtures at the same kickoff are needed to detect a double listing. No
# join to player_stats is needed for a valid case; even one row vetoes the void.
SQL = """
SELECT f.matchid, f.starts, f.team1, f.team2, f.url, f.live_at, f.default_at, f.checked_at,
       f.confirmed,
       EXISTS(SELECT FROM match_overview WHERE matchid=f.matchid)
       OR EXISTS(SELECT FROM match_maps WHERE matchid=f.matchid)
       OR EXISTS(SELECT FROM player_stats WHERE matchid=f.matchid)
       OR EXISTS(SELECT FROM upcoming_matches WHERE matchid=f.matchid)
       OR EXISTS(SELECT FROM scrape_queue WHERE matchid=f.matchid)
FROM hs_fixtures AS f
WHERE f.starts IN (SELECT starts FROM hs_fixtures WHERE matchid=ANY(%s) AND default_at IS NOT NULL)
ORDER BY f.matchid LIMIT 1025
"""


def _moment(val):
    if isinstance(val, str):
        try:
            val = datetime.fromisoformat(val.replace("Z", "+00:00"))
        except (ValueError, OverflowError):
            return None
    if isinstance(val, datetime) and val.tzinfo is not None:
        return val.astimezone(timezone.utc)
    return None


def _pair(a, b):
    if not isinstance(a, str) or not isinstance(b, str):
        return None
    x, y = sorted((" ".join(a.casefold().split()), " ".join(b.casefold().split())))
    if x and y and x != y and not {x, y} & {"tba", "tbd", "unknown"}:
        return x, y
    return None


def _eligible(row, now):
    if (row.get("status") != "open" or row.get("test") not in (0, 2)
            or row.get("prop") not in ("kills", "hs")
            or str(row.get("scope") or "12") not in ("1", "12", "123")
            or row.get("actual") is not None or row.get("actual_maps") is not None
            or row.get("hit") is not None or row.get("settled_at")
            or cs2_policy_hold.pending(row) is not None):
        return None
    slug = re.fullmatch(r"hltv-([1-9]\d{0,8})", row.get("match_slug") or "")
    start = _moment(row.get("match_start"))
    pair = _pair(row.get("team"), row.get("opponent"))
    if not slug or not start or not pair or now - start < WAIT:
        return None
    book = platform_rules.platform_of(row.get("book"))
    if not book and (row.get("book") or row["test"] != 0):
        return None
    return int(slug[1]), start, pair


def _proof(row, now):
    mid, start, a, b, url, live, default, checked, evidence, blocked = row
    start, default, checked = map(_moment, (start, default, checked))
    if (type(mid) is not int or mid < 1 or not start or now - start < WAIT or not _pair(a, b)
            or live is not None or blocked is not False or not default or not checked
            or not default <= checked <= now or not isinstance(evidence, dict)
            or not isinstance(url, str)
            or not re.fullmatch(rf"https://www\.hltv\.org/matches/{mid}/[a-z0-9-]+", url, re.I)):
        return None
    ref = f"cs2-match-{mid}"
    maps = evidence.get("maps")
    announced = _moment(evidence.get("startsAt"))
    if (evidence.get("type") != "before_start" or type(evidence.get("rounds")) is not int
            or evidence["rounds"] != 0 or evidence.get("match") != ref
            or not announced or abs(announced - start) >= timedelta(hours=6)
            or not isinstance(maps, list) or not 1 <= len(maps) <= 5
            or maps != [f"{ref}-map-{i+1}" for i in range(len(maps))]):
        return None
    return {"source": "hltv", "identity": "hltv id", "hltv_match": mid, "walkover": VERSION,
            "rounds_played": 0, "default_at": default.isoformat(), "confirmed_at": checked.isoformat(),
            "reason": "Match forfeited before play. No rounds were played."}


def _read(mids):
    import hltv
    con = hltv._connect()
    try:
        with con.cursor() as cur:
            cur.execute(SQL, (sorted(mids),))
            return cur.fetchall()
    finally:
        con.close()


def decisions(rows, now, read=None):
    """Return evidence for the exact current rows. A name never replaces an ID."""
    buckets = defaultdict(list)
    for r in rows:
        row = dict(r)
        key = _eligible(row, now)
        if key:
            buckets[key].append(row)
    if not buckets:
        return []
    mids = {key[0] for key in buckets}
    if len(mids) > MAX_MATCHES:
        raise ValueError("too many fixtures")
    source = (read or _read)(mids)
    if len(source) > 1024:
        raise ValueError("too many matching fixtures")
    fixtures = defaultdict(list)
    for fixture in source:
        fixtures[_moment(fixture[1]), _pair(fixture[2], fixture[3])].append(fixture)
    result = []
    for (mid, start, pair), picks in buckets.items():
        candidates = fixtures.get((start, pair), [])
        if len(candidates) != 1 or candidates[0][0] != mid:
            continue
        proof = _proof(candidates[0], now)
        if not proof:
            continue
        for r in picks:
            book = platform_rules.platform_of(r.get("book"))
            decision = platform_rules.forfeit_decision(book, r.get("scope"), {1}, any_played=False)
            if decision["action"] != "void" or (book and not decision["verified"]):
                continue
            try:
                saved = json.loads(r.get("result") or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(saved, dict) or saved.get("rule_pending") is not None:
                continue
            result.append((r, {**saved, **proof, "rule": decision["rule"]}))
    return result


def apply(db, lock, rows, now):
    """One read per settlement pass, then a conditional transaction. No receipt is replaced."""
    global STATUS
    if os.environ.get("SCOUT_CS2_PREPLAY_DEFAULT", "1") == "0":
        STATUS = {"state": "off"}
        return set()
    stamp = now.isoformat(timespec="seconds")
    changed = set()
    try:
        updates = decisions(rows, now)
        if updates:
            with lock:
                con = db()
                try:
                    with con:
                        for r, proof in updates:
                            cur = con.execute(
                                """UPDATE picks SET status='void', result=?, settled_at=?
                                   WHERE id=? AND status='open' AND result IS ? AND actual IS NULL
                                   AND actual_maps IS NULL AND hit IS NULL AND settled_at IS NULL AND match_slug=? AND match_start=?
                                   AND team=? AND opponent=? AND book IS ? AND scope IS ? AND prop=? AND test=?""",
                                (json.dumps(proof, separators=(",", ":")), stamp, r["id"], r["result"],
                                 r["match_slug"], r["match_start"], r["team"], r["opponent"], r["book"],
                                 r["scope"], r["prop"], r["test"]))
                            if cur.rowcount == 1:
                                changed.add(r["id"])
                finally:
                    con.close()
        STATUS = {"state": "ok", "at": stamp, "verified": len(updates), "voided": len(changed)}
        return changed
    except Exception as exc:
        STATUS = {"state": "unread", "at": stamp, "cause": type(exc).__name__}
        return set()
