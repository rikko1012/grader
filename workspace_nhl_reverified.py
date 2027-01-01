"""Verify separate NHL display packets against a complete current Underdog inventory."""
import os
from collections import Counter

from offer_contracts import new_sports_prices as wire, nhl_reverified as proof

_BAD = (ValueError, TypeError, AttributeError, KeyError, OverflowError, OSError, IndexError)
_IDS = ("event_id", "player_id")
_ACTOR = ("player", "role", "team", "team_name", "opponent", "opponent_name", "observed_at")


def enabled():
    return (proof.enabled() and os.getenv("SCOUT_RESEARCH_1220", "1") == "1"
            and os.getenv("SCOUT_QUOTE_HISTORY", "1") == "1")


def _bind(table, key, value):
    if table.setdefault(key, value) != value:
        table[key] = None  # A later observation cannot resolve a contradiction.


def references(doc, checked, index, now, until, source_life, snapshot_life):
    """Only the worker packet can supply games. Other rows can veto, never supply a missing ID."""
    packets = doc.get(proof.FIELD)
    if (not isinstance(packets, dict) or not 0 < len(packets) <= proof.LIMIT
            or len(checked) != len(doc["rows"]) or not enabled()):
        return
    at = doc.get("analysis_at", doc["built_at"])
    tick, built = wire.ts(at), wire.ts(doc["built_at"])
    last = wire.ts(doc["source"]["last_success"])
    feed = doc["feeds"][wire.UD]
    seen = wire.ts(feed["at"])
    if (feed["state"] != "ok" or not 0 <= tick - last <= source_life - snapshot_life
            or not tick <= built <= now < tick + snapshot_life
            or not seen <= built <= now < seen + wire.LIFE):
        return

    # Bind raw identifiers before display filtering or deduplication. A second
    # packet for another market on this player must agree in both directions.
    actors, aliases, fixtures, slots, owners, bindings = {}, {}, {}, {}, {}, {}
    locked, blocked, duplicate, candidates = set(), set(), Counter(), []
    for raw, (row, why) in zip(doc["rows"], checked):
        o = raw.get("offer") or {}
        if o.get("platform") != wire.UD:
            continue
        event, player = pair = (o["event_id"], o["player_id"])
        mode = (pair, o["scope"], o["stat"])
        rid = raw["row_id"]
        duplicate[rid] += 1
        duplicate[o["offer_id"], wire.UD] += 1
        duplicate[mode] += 1
        actor = tuple(o.get(k) for k in _ACTOR)
        fixture = (o["start"], tuple(o["teams"]), o["match"])
        slot = (wire.ts(o["start"]), frozenset(o["teams"]))
        alias = (event, o["team"], o["player"].strip().casefold())
        _bind(actors, pair, actor)
        _bind(aliases, alias, player)
        _bind(fixtures, event, fixture)
        _bind(slots, slot, event)
        if "source_lock" in raw:
            locked.add(event)
        if why or "inferred_roster" in raw:
            blocked.add(pair)
        for field in ("link", "identity"):
            link = raw.get(field) or {}
            for k in _IDS:
                if k in link:
                    _bind(bindings, (k, o[k]), link[k])
                    _bind(owners, (k, link[k]), o[k])

        item = index.get((wire.UD, rid))
        if (rid not in packets or why or raw is not row or not item or item["row"] is not row
                or set(row) != {"row_id", "offer", "no_forecast", "quote"}
                or row["no_forecast"] != "no_forecast" or row["quote"].get("missing_reason") != "refresh_pending"
                or item["rec"]["history"].get("l10") or "history_until" in item["rec"]):
            continue
        try:
            if not built <= wire.ts(row["quote"]["evaluated_at"]) <= now:
                continue
            packet = proof.checked(row, packets[rid], at, feed["at"], now)
            if not packet:
                continue
            games, stop, stamp = packet
            stop = min(stop, until(row), tick + snapshot_life, last + source_life)
            if not now < stop:
                continue
            for k in _IDS:
                _bind(bindings, (k, o[k]), games[k])
                _bind(owners, (k, games[k]), o[k])
            candidates.append((item, pair, alias, mode, slot, (games, stop, stamp)))
        except _BAD:
            continue

    for item, pair, alias, mode, slot, result in candidates:
        o, games = item["offer"], result[0]
        if (pair in blocked or pair[0] in locked or not fixtures[pair[0]]
                or slots[slot] != pair[0] or not actors[pair] or aliases[alias] != pair[1]
                or duplicate[item["row"]["row_id"]] != 1 or duplicate[o["offer_id"], wire.UD] != 1
                or duplicate[mode] != 1
                or any(bindings[k, o[k]] != games[k] or owners[k, games[k]] != o[k] for k in _IDS)):
            continue
        yield item, result
