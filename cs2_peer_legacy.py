"""Confirmed history from before the CS2 archive switched identifiers.

The compact local index contains only row references and checksums. A reference
cannot supply a quote. Look up the still-public original pick and first forecast
by primary key, then prove the result against the exact current HLTV series.
This is display evidence only, and is never called by grading or settlement.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time

from platform_rules import reschedule_decision

START = datetime(2026, 12, 5, tzinfo=timezone.utc)
PATH = Path(__file__).with_name("cs2_peer_refs.json")
FIELDS = ("id player_id player team opponent match_slug match_start logged_at book prop scope line "
          "line_type lambda actual status on_board result actual_maps market_id").split()
BAD = (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError, OverflowError)
LIMIT = 150


def utc(text):
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("unbound timestamp")
    return t.astimezone(timezone.utc)


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def exact(x, y):
    """JSON structural equality, including boolean versus count."""
    return json.dumps(x, sort_keys=True, allow_nan=False) == json.dumps(y, sort_keys=True, allow_nan=False)


def positive(x):
    return type(x) is int and 0 < x < 10**15


def stamp(p, ref):
    # A member view can convert a published test=2 to 0. Check visibility
    # independently on every request. Never include member or request data.
    payload = [ref, [p[k] for k in FIELDS]]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def timetable(p, e, mid, day, now):
    s = e["schedule"]
    logged, start = utc(p["logged_at"]), utc(p["match_start"])
    original, lo, hi = (utc(s[k]) for k in ("original", "start_lo", "start_hi"))
    if (lo != hi or s.get("relisted") != [] or
            any(not logged < t < min(START, now) or t.date().isoformat() != day or
                (t - logged).total_seconds() < 1800 for t in (start, original, lo))):
        return False
    src = s["source"]
    policy = reschedule_decision(p["book"], original, lo, hi, src)
    if (policy["action"] != s["decision"] or policy["verified"] is not s["rule_verified"]
            or s.get("original_from") != p["book"] + " listing at the first forecast"):
        return False
    if p["book"] == "prizepicks":
        if not (start == original == lo and policy["action"] == "unchanged" and policy["verified"] is False):
            return False
    elif policy["action"] != "grade" or policy["verified"] is not True:
        return False
    return (src == f"HLTV schedule time of match {mid}" or
            (src == "BO3.gg match start_date" and e.get("hltv_checked") is True and e.get("bo3_detail") is not None))


def settled(R, p, v, now):
    """Recheck all recorded map results. A two-map receipt can omit map 3."""
    if not (2 <= len(p["result"]) <= 8192 and 2 <= len(p["actual_maps"]) <= 1024):
        return False
    e = json.loads(p["result"], object_pairs_hook=unique)
    names = json.loads(p["actual_maps"])
    mid, stat, scope = v["id"], p["prop"], str(p["scope"])
    used = list(R.SCOPES[scope])
    common = {"source", "identity", "hltv_match", "per_map", "rounds", "won", "maps_used", "schedule"}
    dual = common | {"bo3_detail", "hltv_checked", "hltv_total"}
    if (set(e) not in (common, dual) or e["source"] != "hltv" or e["identity"] != "canonical match"
            or type(e["hltv_match"]) is not int or e["hltv_match"] != mid or not exact(e["maps_used"], used)
            or not isinstance(names, list) or len(names) != len(used)
            or not all(isinstance(n, str) and R.map_key(n) for n in names)
            or not timetable(p, e, mid, v["date"], now)):
        return False
    maps = v["maps"]
    if (not len(used) <= len(maps) <= 5 or not exact([m[0] for m in maps], list(range(1, len(maps)+1)))
            or not all(isinstance(m[1], str) and m[1].strip() for m in maps) or len({m[1] for m in maps}) != len(maps)
            or [R.map_key(n) for n in names] != [maps[i-1][1] for i in used]):
        return False
    for m in maps:
        if (not m[1] or not R._final_score(m[6], m[7]) or type(m[2]) is not int or type(m[5]) is not int
                or not 0 <= m[5] <= m[2] or R.verified_hs(m[2], m[5]) is None):
            return False
    expected = {"per_map": [[m[2], m[5]] for m in maps], "rounds": [m[6]+m[7] for m in maps],
                "won": [m[6] > m[7] for m in maps]}
    if not all(exact(e[k], val) for k, val in expected.items()):
        return False
    if set(e) == dual:
        d = e["bo3_detail"]
        n = len(d["per_map"])
        if (e["hltv_checked"] is not True or type(e["hltv_total"]) is not int or e["hltv_total"] != p["actual"]
                or d["source"] != "bo3" or set(d) != {"source", "per_map", "rounds", "won", "schedule"}
                or not exact(d["schedule"], e["schedule"]) or n not in (len(used), len(maps))
                or not all(exact(d[k], val[:n]) for k, val in expected.items())):
            return False
    return R.scope_value(maps, stat, scope) == p["actual"]


def confirms(R, p, v, opponent, market, now):
    """Called both when compiling the index and on every candidate on a card."""
    try:
        if (not positive(p["id"]) or not positive(p["player_id"]) or not positive(v["player_id"])
                or type(p["test"]) is not int or p["test"] not in (0, 2)
                or type(p["on_board"]) is not int or p["on_board"] != 1 or p["line_type"] != "standard"
                or p["book"] not in ("prizepicks", "underdog") or p["status"] not in ("settled", "push")
                or p["prop"] not in ("hs", "kills") or (p["prop"], str(p["scope"])) != market
                or not all(type(p[k]) in (float, int) and 0 <= p[k] < 10**8 for k in ("line", "actual", "lambda"))
                or p["line"] == 0 or (p["status"] == "push") != (p["actual"] == p["line"])
                or not isinstance(p["market_id"], str) or not p["market_id"].strip()
                or not re.fullmatch(r"[a-z0-9-]+-vs-[a-z0-9-]+", p["match_slug"]) or p["match_slug"].startswith("hltv-")):
            return False
        if not all(isinstance(s, str) and s.strip() for s in
                   (v["player"], v["team"], opponent, p["player"], p["team"], p["opponent"])):
            return False
        keys = (R._norm(v["player"]), R._norm(v["team"]), R._norm(opponent))
        if (not all(keys) or keys[1] == keys[2]
                or keys != tuple(R._norm(p[k]) for k in ("player", "team", "opponent"))):
            return False
        return settled(R, p, v, now)
    except BAD:
        return False

@lru_cache(maxsize=1)
def index():
    # A badly packaged index must never withhold modern offers.
    with PATH.open("rb") as src:
        raw = src.read(1_500_001)
    if len(raw) > 1_500_000:
        return {}
    result = {}
    for row in json.loads(raw):
        mid, pid, team, opp, prop, scope, pick, first, fingerprint = row
        if (not all(map(positive, (mid, pid, team, opp, pick, first))) or team == opp
                or prop not in ("hs", "kills") or scope not in ("1", "12", "123")
                or not re.fullmatch("[a-f0-9]{64}", fingerprint)):
            return {}
        key = mid, pid, team, opp, prop, scope
        if key in result:
            return {}
        result[key] = pick, first, fingerprint
    return result


def fetch(path, want, deadline, clock):
    # Never search the whole archive or scan JSON for a name. Each target
    # binds two primary keys. Existing history wins on any read problem.
    values = ",".join("(?,?)" for _ in want)
    query = (f"WITH target(pid, fid) AS (VALUES {values}) "
             "SELECT " + ",".join("p." + k for k in FIELDS) + ",p.test,f.id AS first_id "
             "FROM target CROSS JOIN picks p CROSS JOIN forecasts f "
             "WHERE p.id=target.pid AND f.id=target.fid AND f.pick_id=p.id AND f.kind='first' "
             "AND f.logged_at=p.logged_at AND f.match_start=p.match_start "
             "AND f.line=p.line AND f.lambda=p.lambda AND p.on_board=1 AND p.test IN (0,2) "
             "AND length(CAST(p.result AS BLOB)) BETWEEN 2 AND 8192 "
             "AND length(CAST(p.actual_maps AS BLOB)) BETWEEN 2 AND 1024")
    args = [x for key, (_, first, _, _) in sorted(want.items()) for x in (key, first)]
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.025)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.set_progress_handler(lambda: int(clock() >= deadline), 500)
        if clock() >= deadline:
            raise TimeoutError
        size = 0
        for row in db.execute(query, args):
            if clock() >= deadline:
                raise TimeoutError
            size += len(row["result"]) + len(row["actual_maps"])
            if size > 512 * 1024:
                raise ValueError("oversized evidence")
            yield dict(row)


def restore(R, x, data, now, deadline, clock=time.monotonic, *, recheck=False):
    """Return verified extras and whether a short read warrants the ordinary card retry."""
    try:
        if os.getenv("SCOUT_CS2_LEGACY_1231", "1") != "1":
            return {}, False
        market = x.get("prop"), str(x.get("scope"))
        opponent = x.get("opp_name") or x.get("opponent")
        opp = data.get("team_id")
        if not positive(opp) or not opponent or market[0] not in ("kills", "hs") or market[1] not in R.SCOPES:
            return {}, False
        games = [g for g in data["series"] if g.get("date") and g["date"] < "2026-12-05"]
        if not games:
            return {}, False
        counts = Counter((g["id"], R._norm(g["player"])) for g in games)
        roster = Counter((g["id"], g["player_id"]) for g in games)
        lookup, want = index(), {}
        for g in games:
            mid, pid, tid = g["id"], g["player_id"], g.get("team_id")
            key = mid, pid, tid, opp, *market
            if (not all(map(positive, (mid, pid, tid))) or key not in lookup or
                    counts[mid, R._norm(g["player"])] != 1 or roster[mid, pid] != 1):
                continue
            pick, first, digest = lookup[key]
            if pick in want:
                return {}, False
            want[pick] = key, first, digest, g
            if len(want) == LIMIT:
                break
        if not want:
            return {}, False
        import picklog
        path = Path(picklog.DB).resolve()
        if not path.is_file():
            return {}, recheck
        start = clock()
        if start >= deadline:
            return {}, True
        found = {}
        for p in fetch(path, want, min(deadline, start + (2.5 if recheck else .32)), clock):
            key, first, digest, g = want[p["id"]]
            if (p["first_id"] != first or stamp(p, [*key, p["id"], first]) != digest
                    or not confirms(R, p, g, opponent, market, now)):
                continue
            # Only the copy consumed by similar() gets the local canonical key.
            public = (str(g["id"]), R._norm(g["player"]))
            found[public] = dict(p, match_slug="hltv-" + public[0], player_id=g["player_id"])
        return found, False
    except (sqlite3.OperationalError, TimeoutError):
        return {}, True
    except (OSError, sqlite3.Error, ImportError, *BAD):
        return {}, recheck
