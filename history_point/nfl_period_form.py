"""Optional, price-free NFL form for verified periods missing a normal series.

The board receives the point only after making its ordinary decision. There
is no probability, price, grade, single-player fallback or settlement here.
"""
import hashlib
import json
import os
from datetime import datetime, timezone

from . import VERSION, fantasy, nfl_ladder_periods as wire, offer_stats, weighted

FIELD = "nfl_period_forms"
LIMIT = 48
INVALID = (KeyError, ValueError, TypeError, IndexError, AttributeError, OSError, ArithmeticError)


def enabled():
    return os.getenv("SPORTS_NFL_PERIOD_FORM_1228", "1") == "1"


def eligible(r):
    if not (isinstance(r, list) and len(r) == 15 and type(r[14]) is int and r[14] == 0 and r[12] is True
            and all(wire._id(r[i]) for i in (0, 2, 3)) and r[5] != r[6]):
        return False
    return ((r[7:10] == ["QB", "pp_fantasy", "Fantasy Score"] and r[10] in ("first_half", "q1")
             and r[13] is True)
            or (r[7:11] == ["RB", "rush_rec_td", "Anytime TDs", "first_half"] and r[13] is None))


def key(r):
    return wire._stamp([FIELD, "prizepicks", *r[:11], *r[12:]])


def checked(proof, r, event, now, team, timestamp):
    """Bind the supplemental ledger to this scheduled match and current club."""
    try:
        if (not enabled() or not eligible(r) or proof["league"] != "nfl" or proof["v"] != 1
                or offer_stats.binding("nfl", r) in proof["series"]
                or not isinstance(proof[FIELD], dict) or len(proof[FIELD]) > LIMIT
                or type(proof["at"]) is not int or not 0 <= now - proof["at"] < wire.AGE):
            return
        at, k = proof["at"], key(r)
        digest, pid, games = proof[FIELD][k]
        eid = event["id"].removeprefix("nfl:espn:")
        own, other = (team("nfl", t) for t in r[5:7])
        if (not wire._id(pid) or pid.startswith("0") or not wire._id(eid) or eid.startswith("0")
                or event["id"] != "nfl:espn:" + eid or event["status"] != "scheduled"
                or event["id_kind"] != "canonical" or timestamp(event["start_utc"]) != r[1]
                or not now < timestamp(event["lock_utc"]) <= r[1]
                or len(event["teams"]) != 2 or own == other
                or {team("nfl", c) for c in event["teams"]} != {own, other}
                or not isinstance(games, list) or not 3 <= len(games) <= wire.GAMES
                or digest != wire._stamp([k, at, pid, games])):
            return
        # Independent check. The normal pass must have resolved this same
        # athlete at this fixture on an observed market outside the packet.
        sibling = list(r)
        qb = r[7] == "QB"
        if qb:
            sibling[8] = "pass_yds"
        else:
            sibling[10] = "full_game"
        player, calendar, base = proof["series"][offer_stats.binding("nfl", sibling)]
        if pid != player or (base or {}).get("previous_clubs_only") or not 3 <= len(calendar) <= 20:
            return
        by_date = {(d, team("nfl", opp)): val for d, opp, val in calendar}
        if len(by_date) != len(calendar) or len({d for d, _, _ in calendar}) != len(calendar):
            return
        previous, seen, details, parts = at, {eid}, [], []
        for game, start, known, club, opp, value, counts in games:
            if (not wire._id(game) or game in seen or type(start) is not int or type(known) is not int
                    or not at - 550 * 86400 <= start < previous or not start < known <= at
                    or club != own or opp == own or not isinstance(opp, str) or not opp.isascii()
                    or not opp.isupper() or not opp.isalpha() or not 2 <= len(opp) <= 4):
                return
            day = datetime.fromtimestamp(start, timezone.utc).date().isoformat()
            ref = by_date[day, opp]
            if type(ref) not in (int, float) or ref != int(ref):
                return
            if qb:
                if not isinstance(counts, list) or counts[0] != ref:
                    return
                parts.append([game, start, known, *counts])
            elif counts is not None or type(value) is not int or not 0 <= value <= ref <= 12:
                return
            seen.add(game)
            previous = start
            details.append([day, opp, value])
        if qb and not fantasy._valid(details, parts, fantasy.PP_OFFENSE, at, eid):
            return
        if (details[0][:2] != [calendar[0][0], team("nfl", calendar[0][1])]
                or len({d for d, _, _ in details}) != len(details)):
            return
        return "nfl:player:espn:" + pid, dict(model=VERSION, n=len(details), through=details[0][0],
                    projection=round(weighted([g[2] for g in details]), 2)), at
    except INVALID:
        return


def _signature(rec, point, at, end):
    data = [rec[k] for k in ("sport", "key", "event", "market", "player", "offer", "state", "inventory_until")]
    return hashlib.sha256(json.dumps([data, point, at, end], sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def bind(rec, checked, now, timestamp, fresh):
    """Attach a display receipt to the exact offer without touching its model."""
    try:
        pid, point, at = checked
        event = rec["event"]
        seen = timestamp(rec["offer"]["seen_at"])
        end = min(rec["inventory_until"], seen + fresh, at + wire.AGE,
                  timestamp(event["lock_utc"]), timestamp(event["start_utc"]))
        if (rec["player"]["id"] == pid and 0 < max(at, seen) <= now < end
                and rec["research_only"] and rec["view_only"] and rec["slip_ok"] is False
                and rec["inventory_only"] and rec["offer"]["platform"] == "prizepicks"
                and rec["offer"]["revision_kind"] == "exact" and not rec.get("point_estimate")
                and rec["market"]["line_type"] == ("standard" if rec["player"]["role"] == "QB" else "demon")):
            rec["nfl_period_form"] = [point, now, end, _signature(rec, point, now, end)]
    except INVALID:
        return


def display(rec, receipt, now):
    try:
        point, at, end, signature = receipt
        sc = rec["scout"]
        held = (sc["hold"]["code"] == "std_line" and rec.get("price_ladder_only")
                or sc["hold"]["code"] == "no_side" and sc.get("no_stake") == "missing_history")
        if (enabled() and held and at <= now < end and rec["state"]["kind"] == "ok"
                and not any(rec.get(k) for k in ("stale", "price_pending", "forecast_pending", "slip_ok"))
                and rec["research_only"] and rec["view_only"] and not sc.get("source_hold")
                and sc["units"] == sc["units_model"] == 0 and not sc.get("chance_withheld")
                and all(sc.get(k) is None for k in ("projection", "grade", "side", "p_side", "p_over", "p_under"))
                and _signature(rec, point, at, end) == signature):
            return dict(rec, nfl_period_form=receipt, point_estimate=point, history_until=end,
                        scout=dict(sc, alternate_until=end))
    except INVALID:
        pass
    return rec
