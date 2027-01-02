"""Auto slip builder: the server copy of the board's slip builder (web/index.html, buildSlips) plus its two logs.

- slips_recommended.jsonl: every distinct slip the builder recommends ("Highest hit chance", 2-4 picks), logged
  once, the first time it appears. A fixed, deduplicated set - this is what scores the builder itself.
- slips_loaded.jsonl: slips members loaded. Retries are dropped by the client's load id; many members loading
  the same slip share one `key`, so it counts once when scoring.
Both live in DATA_DIR (the Railway volume), are appended under a lock and fsynced, so they survive restarts.
"""
import units_all
import json
import os
import threading
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

from bo3 import DATA_DIR
import platform_rules

BUILDER_VERSION = "slips-8"          # keep in step with BUILDER_V in web/index.html
GRADES = {"A+", "A", "A-", "B+", "B", "B-"}
RECOMMENDED = Path(DATA_DIR) / "slips_recommended.jsonl"
LOADED = Path(DATA_DIR) / "slips_loaded.jsonl"
_LOCK = threading.Lock()
_SEEN = {"rec": None, "load": None}


def _leg_ident(l):
    """A leg's identity for the key: its board id, or - for the page's member copies, whose legs carry no id (2026-10-21
    bug: l['id'] raised KeyError, /api/slip_log answered 400 and no member copy was ever logged) - the pick itself."""
    if l.get("id") is not None:
        return str(l["id"])
    return "/".join(str(l.get(k) if l.get(k) is not None else "") for k in ("nick", "prop", "scope", "book", "match_slug")).lower()


def slip_key(legs):
    """One slip = its picks (board id or pick identity, line, side), order ignored."""
    return "|".join(sorted(f"{_leg_ident(l)}:{l.get('line')}:{l.get('side')}" for l in legs))


def _legs(rows, now_iso):
    """Bettable picks: B- or better with units, not started; best 2 per match, top 14 matches."""
    by = {}
    for r in rows:
        if (not r.get("side") or r.get("p") is None or r.get("state") == "SCOUT" or r.get("grade") not in GRADES
                or r.get("hltv_retry")          # a saved grade kept during an outage is no current recommendation
                or r.get("unavailable")         # the feed does not offer this side
                or not units_all.staked(r) or (r.get("start") and r["start"] <= now_iso)    # ua-1: the model's stake
                # role-sensitive props need a confirmed role: HS only for confirmed non-AWPers, kills only for confirmed non-IGLs
                or (r.get("prop") == "hs" and r.get("awp") is not False) or (r.get("prop") == "kills" and r.get("igl") is not False)
                # rf-1205: a just-changed role - his headshot projection still rests on games in his old role
                or (r.get("prop") == "hs" and str(r.get("awp_src") or "").startswith("Role change"))):
            continue
        m = (r.get("matchup") or f"{r.get('team')}|{r.get('opponent')}") + "|" + (r.get("start") or "")
        by.setdefault(m, []).append(dict(r, _m=m, _nick=(r.get("nick") or r.get("player") or "").lower()))
    groups = [sorted(g, key=lambda x: -x["p"])[:2] for g in by.values()]
    return sorted(groups, key=lambda g: -g[0]["p"])[:16]


def build_all(rows):
    """The page's default view for each size, built independently: Mixed sides, up to 3 slips, no match
    in two slips of that size (too few matches = fewer slips). AWPers' headshot lines and IGLs' kill
    lines (and unknown roles) are left out."""
    return {n: build(rows, n, set()) for n in (2, 3, 4)}


def build(rows, n, used=None, count=3):
    """Up to 3 n-pick slips ranked by estimated all-hit chance; one pick per match and per player;
    no match in `used` (updated with the matches taken)."""
    used = set() if used is None else used
    now_iso = datetime.now(timezone.utc).isoformat()
    groups, out = _legs(rows, now_iso), []
    for gs in combinations(groups, n):
        def rec(i, cur):
            if i == n:
                if len({x["_nick"] for x in cur}) == n:
                    p = 1.0
                    for x in cur:
                        p *= x["p"]
                    out.append((p, list(cur)))
                return
            for x in gs[i]:
                rec(i + 1, cur + [x])
        rec(0, [])
    # the strongest set with no match in common: bounded search (most slips, then highest total chance),
    # the same as the page's buildSlips
    out.sort(key=lambda s: -s[0])
    best_per = {}                         # the strongest combination per set of matches
    for p, legs in out:
        ms = frozenset(x["_m"] for x in legs)
        if not ms & used and (ms not in best_per or p > best_per[ms][0]):
            best_per[ms] = (p, legs, ms)
    cand = sorted(best_per.values(), key=lambda c: -c[0])
    free = len(set().union(*[c[2] for c in cand])) if cand else 0
    best, state = [], {"sum": -1.0, "nodes": 0}

    def dfs(i, cur, taken, total):
        nonlocal best
        if len(cur) > len(best) or (len(cur) == len(best) and total > state["sum"]):
            best, state["sum"] = list(cur), total
        state["nodes"] += 1
        if len(cur) >= count or state["nodes"] > 40000:
            return
        room = min(count - len(cur), (free - len(taken)) // n)
        for j in range(i, len(cand)):
            p, legs, ms = cand[j]
            if len(cur) + room < len(best) or (len(cur) + room == len(best) and total + room * p <= state["sum"]):
                return
            if ms & taken:
                continue
            cur.append(cand[j])
            dfs(j + 1, cur, taken | ms, total + p)
            cur.pop()
    dfs(0, [], frozenset(), 0.0)
    rec = dfs = None                      # each calls itself: without this every combination stays until the collector comes
    for _, _, ms in best:
        used |= ms
    return [(p, legs) for p, legs, _ in sorted(best, key=lambda c: -c[0])]


def _append(path, rec):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _seen(kind, path, field):
    if _SEEN[kind] is None:
        s = set()
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        s.add(json.loads(line)[field])
                    except (ValueError, KeyError, TypeError):
                        pass
        except OSError:
            pass
        _SEEN[kind] = s
    return _SEEN[kind]


def _leg(r):
    return {k: r.get(k) for k in ("id", "nick", "player", "prop", "scope", "line", "side", "p", "grade",
                                  "matchup", "team", "opponent", "start", "match_slug")}


def entry_check(legs, platform=None, entry_type=None):
    """The platform's published entry rules for these legs (platform_rules.entry_check): {"eligible": True/False/None,
    "status": "eligible"|"refused"|"unverified", "refusals": [member-facing messages], "unverified": [admin notes]}.
    Logged with every slip (admin output); a member page blocks only on eligible False and never shows "unverified"."""
    return platform_rules.entry_check(legs, platform, entry_type)


def log_recommended(rows, grader_version):
    """Log every new recommended slip (first appearance only). Returns how many were new."""
    new = 0
    with _LOCK:
        seen = _seen("rec", RECOMMENDED, "key")
        for prop in ("kills", "hs"):       # the page builds from the board's filter: one prop, one map set
          for n, built in build_all([r for r in rows if r.get("prop") == prop and (r.get("scope") or "12") == "12"]).items():
            for rank, (p, legs) in enumerate(built, 1):
                ls = [_leg(x) for x in legs]
                key = slip_key(ls)
                if key in seen:
                    continue
                seen.add(key)
                _append(RECOMMENDED, {"key": key, "n": n, "rank": rank, "all": p, "builder": BUILDER_VERSION,
                                      "grader": grader_version, "first_seen": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                      "legs": ls, "entry_check": entry_check(legs)})   # the board rows carry the book
                new += 1
    return new


def log_loaded(d):
    """A member loaded a slip. Returns False for a retry (same load id)."""
    cid = str(d.get("cid") or "")[:64]
    if not cid:
        raise ValueError("no load id")
    legs = d["legs"]
    rec = {"cid": cid, "key": slip_key(legs), "logged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           **{k: d.get(k) for k in ("builder", "grader", "board_at", "mode", "n", "all", "pay", "pay_source")},
           "legs": [{k: l.get(k) for k in ("id", "nick", "prop", "scope", "line", "side", "p", "grade", "matchup", "start", "mult",
                                           "match_slug", "book", "line_type", "check", "orig_line", "check_note", "team")}
                    for l in legs]}
    rec["entry_check"] = entry_check(rec["legs"], d.get("book"))   # admin/log only (2026-10-23 platform rules)
    with _LOCK:
        seen = _seen("load", LOADED, "cid")
        if cid in seen:
            return False
        seen.add(cid)
        _append(LOADED, rec)
    return True


def read(path, last=5000):
    import collections
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = collections.deque(f, maxlen=last)   # streamed: memory = `last` lines, never the whole log
    except OSError:
        return []
    out = []
    for x in lines:                                     # bug sweep 2026-11-06 #29: skip a cut-short line (like _seen)
        if not x.strip():
            continue
        try:
            out.append(json.loads(x))
        except ValueError:
            continue
    return out
