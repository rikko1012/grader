"""Display identities for current, ungraded NHL reprices. No history or forecast transfer."""
from collections import Counter
import math
import os

from offer_contracts import new_sports_prices as wire, nhl_period, nhl_reverified

SWITCH = "SPORTS_NHL_REPRICE_IDS_0101"
FIELD = "nhl_repriced_ids"
_IDS = ("event_id", "player_id")
_ACTOR = ("player", "team", "opponent", "team_name", "opponent_name", "role", "observed_at")
_BAD = (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError, OSError, RecursionError)


def enabled():
    return os.getenv(SWITCH, "1") == "1" and os.getenv("SCOUT_QUOTE_HISTORY", "1") == "1"


def _verify(row, packet, at, seen, built, source_end, now):
    """A newer heartbeat or another line cannot transfer or extend a roster receipt."""
    if (not isinstance(packet, list) or len(packet) != 5 or packet[1] != at
            or set(row) - {"row_id", "offer", "quote", "no_forecast", "research_log"}
            or row["no_forecast"] != "no_forecast"):
        return
    seal, _, stop, eid, pid = packet
    rid, o, q = row["row_id"], row["offer"], row["quote"]
    if (not all(nhl_period.OFFICIAL.fullmatch(i) for i in (eid, pid)) or eid == pid
            or type(stop) not in (int, float) or not math.isfinite(stop)
            or not nhl_reverified._price(o) or rid != wire.rid(o)
            or set(q) != nhl_reverified._QUOTE or q["fresh"] is not True
            or q["missing_reason"] != "refresh_pending" or q["observed_at"] != o["observed_at"]
            or wire.ts(o["observed_at"]) != seen):
        return
    tick, evaluated, expiry = wire.ts(at), wire.ts(q["evaluated_at"]), wire.ts(q["expires_at"])
    if (not built <= evaluated <= now < expiry <= stop <= tick + 1200
            or (expiry == stop and stop != wire.ts(o["start"]))
            or expiry > min(seen + wire.LIFE, wire.ts(o["start"]), source_end)
            or not wire.number(q["age_s"]) or q["age_s"] < 0 or abs(evaluated - seen - q["age_s"]) > .051
            or seal != wire.digest(["nhl-reprice-1", rid, o, at, stop, eid, pid])):
        return
    if "research_log" in row:
        h = row["research_log"]
        if (set(h) != {"event_id", "player_id", "stat", "scope", "games", "history_at"}
                or (h["event_id"], h["player_id"]) != (eid, pid) or h["history_at"] != at
                or h["scope"] != o["scope"] or h["stat"] != o["stat"]
                or not isinstance(h["games"], list) or not 1 <= len(h["games"]) <= 20
                or evaluated - tick > wire.ANALYSIS_LIFE):
            return
    return {"event_id": eid, "player_id": pid}


def _bind(table, key, value):
    if table.setdefault(key, value) != value:
        table[key] = None


def _verified(doc, checked, index, now, source_life, snapshot_life):
    packets = doc[FIELD]
    if (not isinstance(packets, dict) or not 0 < len(packets) <= 192
            or doc["sport"] != "nhl" or len(checked) != len(doc["rows"])):
        return []
    at = doc.get("analysis_at", doc["built_at"])
    feed = doc["feeds"][wire.UD]
    tick, built = wire.ts(at), wire.ts(doc["built_at"])
    last, seen = wire.ts(doc["source"]["last_success"]), wire.ts(feed["at"])
    if (feed["state"] != "ok" or not at.endswith(("Z", "+00:00"))
            or not last <= tick <= built <= now < built + snapshot_life
            or not seen <= built <= now < seen + wire.LIFE):
        return []

    # Include rejected and duplicate rows. The complete provider inventory can
    # veto an identity, never supply the missing receipt for another offer.
    actors, aliases, fixtures, slots, bindings, owners = {}, {}, {}, {}, {}, {}
    duplicate, blocked, locked, candidates = Counter(), set(), set(), []
    for pos, (raw, (row, why)) in enumerate(zip(doc["rows"], checked)):
        o = raw["offer"]
        if o["platform"] != wire.UD:
            continue
        rid = raw["row_id"]
        event, player = pair = o["event_id"], o["player_id"]
        alias = event, o["team"], o["player"].strip().casefold()
        mode = pair, o["scope"], o["stat"]
        slot = wire.ts(o["start"]), frozenset(o["teams"])
        _bind(actors, pair, tuple(o.get(k) for k in _ACTOR))
        _bind(aliases, alias, player)
        _bind(fixtures, event, (o["start"], tuple(o["teams"]), o["match"]))
        _bind(slots, slot, event)
        duplicate[rid] += 1
        duplicate[(wire.UD, o["offer_id"])] += 1
        duplicate[mode] += 1
        if "source_lock" in raw:
            locked.add(event)
        if why or "inferred_roster" in raw:
            blocked.add(pair)

        item = index.get((wire.UD, rid))
        proofs = [raw.get("identity"), raw.get("link"), raw.get("research_log")]
        if item:
            proofs.append(item["row"].get("_nhl_reference"))
        if rid in packets:
            ids = None
            if (not why and row is raw and item and item["offer"] is o
                    and ("research_log" not in raw or item["rec"]["history"].get("l10"))):
                try:
                    ids = _verify(row, packets[rid], at, seen, built, last + source_life, now)
                except _BAD:
                    pass
            if ids:
                proofs.append(ids)
                candidates.append((pos, item, ids, pair, mode, alias, slot))
            else:
                blocked.add(pair)
        for proof in proofs:
            if not proof:
                continue
            for k in _IDS:
                if k in proof:
                    _bind(bindings, (k, o[k]), proof[k])
                    _bind(owners, (k, proof[k]), o[k])

    result = []
    for pos, item, ids, pair, mode, alias, slot in candidates:
        o = item["offer"]
        if (pair in blocked or pair[0] in locked or not fixtures[pair[0]] or slots[slot] != pair[0]
                or not actors[pair] or aliases[alias] != pair[1] or duplicate[mode] != 1
                or duplicate[item["row"]["row_id"]] != 1 or duplicate[(wire.UD, o["offer_id"])] != 1
                or any(bindings[k, o[k]] != ids[k] or owners[k, ids[k]] != o[k] for k in _IDS)):
            continue
        result.append((pos, item, ids))
    return result


def apply(doc, checked, index, props, now, source_life, snapshot_life):
    """Bind only the public identity. Raw quote, worker log and card lookup stay untouched."""
    if not enabled():
        return
    try:
        verified = _verified(doc, checked, index, now, source_life, snapshot_life)
    except _BAD:
        return
    for pos, item, ids in verified:
        row = checked[pos][0]
        rec, o = item["rec"], item["offer"]
        market = o["stat"], o["scope"]
        earlier = (o["event_id"], o["player_id"], *market)
        k = wire.UD, row["row_id"]
        if k not in props.get(earlier, ()):
            continue
        # Parity compares the canonical pair against the same independently
        # verified link. Never write it into the wire row or a forecast join.
        checked[pos] = (dict(row, link=ids), None)
        item["_reprice_ids"] = ids
        eid, pid = ids["event_id"], ids["player_id"]
        rec["event"].update(id=eid, id_kind="canonical")
        rec["player"].update(id=pid, key=pid)
        rec["key"] = "|".join((eid, pid, o["stat"], o["scope"], str(o["line"])))
        props[earlier].remove(k)
        if not props[earlier]:
            del props[earlier]
        props.setdefault((eid, pid, *market), []).append(k)
