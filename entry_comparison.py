"""Read-only comparison of two complete, eligible CS2 entries at build time."""
from datetime import datetime
import math
import re

import slip_quality as sq
import units_all

_ENTRY = {"prizepicks": "power", "underdog": "standard"}
_LABEL = {"prizepicks": "PrizePicks", "underdog": "Underdog"}
_QUOTE_AGE = 300  # at most one normal Underdog refresh cycle
_GRADE_AGE = 900
_INVALID = (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError)


def _stamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError("missing timezone")
    return dt.timestamp()


def _evidence(r):
    o, m, s, ev, p = (r[k] for k in ("offer", "market", "scout", "event", "player"))
    side = s["side"]
    if (r["sport"] != "cs2" or r["state"]["kind"] != "ok" or r.get("research_only")
            or ev["status"] != "scheduled" or ev["id_kind"] != "canonical"
            or not re.fullmatch(r"hltv:[1-9][0-9]*", ev["id"])
            or type(p["id"]) is not int or p["id"] <= 0 or not p.get("opponent")
            or m["line_type"] != "standard" or m["stat"] not in ("kills", "hs")
            or m["period"] not in sq.SCOPE_MAPS or side not in ("over", "under")
            or not units_all.approved(s) or s["validation"]["kind"] != "live"
            or s["grade"] not in sq.CS2_GRADES or s["p_push"] != 0
            or o["over"]["offered"] is not True or o["under"]["offered"] is not True
            or o.get("promotional") or not sq._num(o[side]["payout"]) or o[side]["payout"] != 1
            or not sq._num(o["line"]) or o["line"] <= 0 or o["line"] % 1 != .5
            or not sq._num(s["projection"]) or not s.get("model_version")
            or not o.get("revision") or not s.get("read_rev")):
        return None
    return (p["id"], p["opponent"], _stamp(ev["start_utc"]), _stamp(o["seen_at"]), _stamp(s["forecast_at"]))


def attach(legs, recs):
    """Attach only missing comparison facts to newly created pool legs, never the source records."""
    if not legs:
        return
    index = {}
    for r in recs:
        try:
            o = r["offer"]
            key = (o["platform"], str(o["offer_id"]))
            index[key] = None if key in index else r
        except _INVALID:
            continue
    for leg in legs:
        leg.pop("_compare", None)
        try:
            r = index[leg["book"], leg["row_id"]]
            if r and leg["revision"] == r["offer"]["revision"] and leg["read_rev"] == r["scout"]["read_rev"]:
                facts = _evidence(r)
                if facts:
                    leg["_compare"] = facts
        except _INVALID:
            continue


def _fresh(leg, ts):
    _, _, start, seen, forecast = leg["_compare"]
    return (leg["sport"] == "cs2" and leg["model_staked"] is True and not leg.get("research")
            and leg["line_type"] == "standard" and leg["multiplier"] == 1 and leg["p_push"] == 0
            and leg["side"] in ("over", "under") and leg["pkey"] and leg["team"]
            and leg["grade"] in sq.CS2_GRADES and leg["line"] % 1 == .5
            and sq._num(leg["p"]) and 0 < leg["p"] < 1
            and min(start, _stamp(leg["start"])) >= ts + sq.LEAD_S
            and 0 <= ts - seen <= _QUOTE_AGE and 0 <= ts - forecast <= _GRADE_AGE)


def _same_market(a, b):
    return (a["_compare"][:3] == b["_compare"][:3] and _stamp(a["start"]) == _stamp(b["start"])
            and all(a[k] == b[k] for k in ("event", "pkey", "team", "stat", "period", "side",
                                          "model_version", "projection")))


def compare(slip, pool, now):
    """A private research note, never a replacement leg, recommendation, or executable quote."""
    try:
        book, chosen = slip["platform"], slip["legs"]
        if (len(chosen) != 2 or book not in _ENTRY or slip["entry_type"] != _ENTRY[book]
                or slip.get("same_match") or now.utcoffset() is None):
            return None
        ts = now.timestamp()
        if not all(_fresh(l, ts) for l in chosen) or sq.problems(chosen, book, _ENTRY[book]):
            return None
        if chosen[0]["_compare"][0] == chosen[1]["_compare"][0]:
            return None
        other = "underdog" if book == "prizepicks" else "prizepicks"
        alternatives, changes = [], []
        for leg in chosen:
            original = [l for l in pool if l.get("key") == leg["key"]]
            if len(original) != 1 or original[0] != leg:
                return None
            found = [l for l in pool if l.get("book") == other and l.get("_compare") and _same_market(leg, l)]
            if len(found) != 1 or not _fresh(found[0], ts):
                return None
            alt = found[0]
            diff = (alt["line"] - leg["line"]) * (1 if leg["side"] == "under" else -1)
            if diff < 0 or alt["p"] < leg["p"]:
                return None
            if diff > 0:
                changes.append(f"{leg['player']} {leg['side'].title()} {leg['line']:g} → {alt['line']:g}")
            alternatives.append(alt)
        if sq.problems(alternatives, other, _ENTRY[other]):
            return None
        here = sq.payout(book, _ENTRY[book], chosen)["multiple"]
        there = sq.payout(other, _ENTRY[other], alternatives)["multiple"]
        if (not all(math.isfinite(v) and v > 1 for v in (here, there))
                or slip["payout"]["multiple"] != here or there < here or (there == here and not changes)):
            return None
        detail = ", ".join(changes) if changes else "Same two lines"
        return {"note": f"At build time on {_LABEL[other]} · {detail}. Standard payout table "
                        f"{there:g}× vs {here:g}× here. Confirm both payouts in-app."}
    except _INVALID:
        return None
