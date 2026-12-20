"""Bind an exploratory CS2 / LoL calculation to the exact, authorized chart.

The client may only name rows, never supply stats or probabilities. A change
anywhere in the reference sample invalidates *all* old IDs. No writing,
logging, staking or model training in this path.
"""
from datetime import date, datetime, timezone
import hashlib
import json
import math
import os
import re
from statistics import median

from player_research import bound, count, identity, num, ts


LIMIT = 150
SCOPES = {"map1": "1", "maps12": "12", "maps13": "123"}
_ID = re.compile(r"[0-9a-f]{14}\.[0-9]{1,3}")


def params(q):
    ids = q.get("ids")
    rev = q.get("rev")
    line = q.get("line")
    if (q.get("sport") not in ("cs2", "lol") or not isinstance(ids, str) or len(ids) > 20*LIMIT
            or not isinstance(rev, str) or not 0 < len(rev) <= 160
            or not isinstance(line, str) or not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,5})?", line)
            or float(line) > 1000):
        return None
    ids = ids.split(",")
    if not (0 < len(ids) <= LIMIT and all(_ID.fullmatch(i) for i in ids) and len(set(ids)) == len(ids)):
        return None
    return ids, float(line)


def _available(rec):
    off, sc, ev = rec["offer"], rec["scout"], rec["event"]
    cutoff = min((when for k in ("start_utc", "lock_utc") if (when := ts(ev.get(k)))), default=None)
    return (cutoff and cutoff > datetime.now(timezone.utc) and ev.get("status") in (None, "scheduled")
            and sc.get("side") in ("over", "under") and not sc.get("hold")
            and sc.get("grade") != "held" and num(sc.get("p_side")) and 0 <= sc["p_side"] <= 1
            and num(off.get("line")) and all((off.get(k) or {}).get("offered") is True for k in ("over", "under")))


def _convert(row, sport, market, scope):
    """The solver and chart see identical positions, including on maps 1-2 of a three-map series."""
    details = row.get("map_details") or []
    value = row.get("value")
    if not (count(value) and details and isinstance(details, list)):
        return None
    positions = [d.get("n") for d in details]
    if positions != list(range(1, len(details)+1)) or len(details) > len(scope):
        return None
    if len(details) != len(scope) and not (sport == "lol" and scope == "123" and len(details) == 2
                                            and row.get("best_of") == 3):
        return None
    stamp = date.fromisoformat(row["date"])
    if stamp > datetime.now(timezone.utc).date():
        return None
    stat = market.split(":")[0]
    if not (all(count(m.get(stat)) for m in details) and sum(m[stat] for m in details) == value):
        return None
    if sport == "lol":
        return {"values": {market: value}, "maps_counted": len(details)}
    maps = []
    for d in details:
        k, hs, rounds = d.get("kills"), d.get("hs"), d.get("rounds")
        if (not count(k) or not count(rounds) or not rounds or k > 5 * rounds
                or (stat == "hs" and (not count(hs) or hs > k or (not hs and k >= 12)))):
            return None
        # The three inputs used by research_cs2.form_ratio. Missing fields
        # (map minutes, ratings, assists...) must remain missing, never zero.
        maps.append((None, None, k, None, None, hs if stat == "hs" else None, None, None, None, rounds))
    return {"date": stamp.isoformat(), "maps": maps, "maps_counted": len(maps), "values": {market: value}}


def _binding(srv, rec):
    import workspace_api as api
    ident = identity(rec)
    if not _available(rec) or not all(ident.values()) or os.environ.get("RESEARCH_TABS_1220") == "0":
        return None
    if rec["sport"] == "cs2":
        import research_cs2
        raw = (api._SNAP.get("index") or {}).get((ident["book"], ident["id"]))
        if not raw or api._role_held(raw):
            return None
        current = api.record_of(raw)
        if identity(current) != ident or not _available(current):
            return None
        grade = (getattr(srv, "BOARD", None) or {}).get(raw.get("id")) or {}
        x = dict(raw, dist=grade.get("dist"), perf_on=grade.get("perf_on"))
        if not x["dist"] or not x["perf_on"]:
            return None
        if x.get("cal_v") or x.get("p_raw") is not None:
            import esports_cal
            layer = esports_cal._obj()
            if not (num(x.get("p_raw")) and 0 <= x["p_raw"] <= 1 and layer
                    and esports_cal._tag(layer) == x.get("cal_v")):
                return None
        if x.get("side") not in ("More", "Less"):
            return None
        solver = research_cs2.split_chance
        observed = x.get("graded_line")
    else:
        import research_lol
        import workspace_lol
        x = bound(workspace_lol._SNAP, ident)
        if not x or not all(num(x.get(k)) for k in ("po", "pu", "nb", "lam")):
            return None
        current = json.loads(x["rec"]) if isinstance(x["rec"], (bytes, str)) else x["rec"]
        if not _available(current):
            return None
        solver = research_lol.split_chance
        observed = x.get("fc_line")
    if (rec["offer"]["line"] != x.get("line") or (observed is not None and observed != x["line"])
            or any(current["scout"].get(k) != rec["scout"].get(k) for k in ("side", "read_rev", "p_side"))):
        return None
    return x, solver


def prepare(srv, rec, doc):
    """Best effort. Missing per-map evidence must never hide the original card."""
    sport, ident, rows = rec.get("sport"), doc.get("identity") or {}, doc.get("series") or []
    scope, stat = SCOPES.get(ident.get("period")), ident.get("stat")
    if (not scope or sport not in ("cs2", "lol") or not 0 < len(rows) <= LIMIT or not doc.get("comparable")
            or stat not in (("kills", "hs") if sport == "cs2" else ("kills", "assists", "deaths", "cs"))):
        return
    try:
        if not _binding(srv, rec):
            return
        market = stat + ":" + scope
        data = [_convert(g, sport, market, scope) for g in rows]
        if not all(data):
            return
        sample = (ident, rec["scout"].get("read_rev"), rows)
        prefix = hashlib.sha256(json.dumps(sample, sort_keys=True, separators=(",", ":"),
                                           allow_nan=False).encode()).hexdigest()[:14]
        doc["split_market"] = market
        for i, g in enumerate(rows):
            g.update(research_id=f"{prefix}.{i}", split_maps=len(g["map_details"]))
    except (ImportError, LookupError, TypeError, ValueError, AttributeError, OverflowError):
        return


def current(srv, rec, doc, ids):
    """Check even a cache hit against the latest offer and reference sample."""
    if not doc.get("split_market") or identity(rec) != doc.get("identity"):
        return False
    valid = {g.get("research_id") for g in doc["series"]}
    return set(ids).issubset(valid) and bool(_binding(srv, rec))


def estimate(srv, rec, doc, ids, line):
    """Return None for an expired selection. Never imply a new official recommendation."""
    market = doc.get("split_market")
    rows = doc.get("series") or []
    if not market or not rows or identity(rec) != doc["identity"]:
        return None
    lookup = {g["research_id"]: i for i, g in enumerate(rows)}
    if len(lookup) != len(rows) or not set(ids).issubset(lookup):
        return None
    bound_row = _binding(srv, rec)
    if not bound_row:
        return None
    x, solver = bound_row
    selected = sorted(lookup[i] for i in ids)
    values = [rows[i]["value"] for i in selected]
    maps = sum(rows[i]["split_maps"] for i in selected)
    result = dict(identity=doc["identity"], market=market, ids=ids, n=len(selected), maps=maps, line=line,
                  over=sum(v > line for v in values), under=sum(v < line for v in values), push=values.count(line),
                  avg=round(sum(values)/len(values), 3), median=median(values), thin=maps < 8)
    result["split_chance"] = {"available": False, "reason": "No matching saved distribution."}
    if maps < 8:
        result["split_chance"]["reason"] = "Select at least 8 maps for an estimate."
        return result
    data = [_convert(g, rec["sport"], market, market.split(":")[1]) for g in rows]
    if not all(data):
        return None
    # These IDs bind the exact chart set to both providers. They are local to this
    # request; a different snapshot cannot reuse one even if the player is unchanged.
    for row, converted in zip(rows, data):
        converted["id"] = row["research_id"]
    kept = [data[i] for i in selected]
    if rec["sport"] == "cs2":
        p = solver(x, data, kept, line, today=datetime.now(timezone.utc).date())
    else:
        p = solver(x, data, kept, line, market)
    if not p.get("available"):
        return result
    ref = p["official"]
    same = ref.get("at_this_line")
    sc = rec["scout"]
    if (rec["sport"] == "cs2" and x.get("cal_v") != p.get("calibration")):
        return result
    if (p.get("maps") != maps or not same or ref["line"] != rec["offer"]["line"]
            or ref["side"] != sc["side"] or abs(ref["p_side"] - sc["p_side"]) > .00051
            or p["side"] not in ("over", "under") or p["line"] != line
            or any(not num(p.get(k)) or not 0 <= p[k] <= 1 for k in ("p_side", "p_over", "p_under", "p_push"))
            or p["p_side"] != p["p_" + p["side"]]
            or not num(p["projection"]) or p["projection"] < 0):
        return result
    raw_mass = p["p_under"] + p["p_over"] + (p["p_push"] if rec["sport"] == "lol" else 0)
    if not math.isclose(raw_mass, 1., abs_tol=.0012):
        return result
    if len(rows) == len(selected) and (same["side"] != p["side"] or abs(same["p_side"] - p["p_side"]) > .00051):
        return result
    result["split_chance"] = p
    return result
