"""Display the same verified NHL games at a second book's line, within one publication.

A canonical link alone is a hint. Require the matching live Underdog roster
witness and an independently verified PrizePicks ladder on the same snapshot.
Never carry a price, point estimate, hit tally, model output or decision.
"""
import hashlib
import json
import os
import re

from offer_contracts import new_sports_prices as wire, nhl_peer, nhl_period

SWITCH = "SCOUT_NHL_LINKED_GAMES_1229"
_BAD = nhl_peer.BAD
# Market labels are deliberately two-sided. Full-game shots and a period
# market can have the same label on one side of the match.
_LABELS = {("full_game", "power_play_points"): ("Power Play Points", "Power Play Points"),
           ("full_game", "plus_minus"): ("Plus Minus", "Plus/Minus"),
           ("first_period", "shots_on_goal"): ("1st Period Shots on Goal", "Shots On Goal")}
_ROLE = {"C": "F", "LW": "F", "RW": "F", "D": "D"}
_ACTOR = ("player_id", "event_id", "player", "team", "opponent", "role", "start", "match", "observed_at")
_OFFICIAL = ("event_id", "player_id")
_WAITING = {("full_game", "goals"): ("Anytime Goalscorer", "Goals"),
            ("full_game", "assists"): ("Assists", "Assists"),
            ("full_game", "blocked_shots"): ("Blocked Shots", "Blocked Shots"),
            ("full_game", "points"): ("Points", "Points"),
            ("full_game", "shots_on_goal"): ("Shots on Goal", "Shots On Goal")}


def enabled():
    return os.getenv(SWITCH, "1") == "1" and wire.enabled(wire.PP)


def _ids(link):
    ids = tuple(link[k] for k in _OFFICIAL)
    if not all(nhl_period.OFFICIAL.fullmatch(x) for x in ids):
        raise ValueError("official IDs required")
    return ids


def _key(row):
    o = row["offer"]
    return _ids(row["link"]), o["scope"], o["stat"]


def _actor(o):
    return tuple(o[k] for k in _ACTOR), tuple(o["teams"])


def _anchor(row, at, now, until):
    o, j, proof = row["offer"], row["join"], row["identity"]
    if (o["scope"] != "full_game" or o["variant"] != "standard" or proof["source"] != "nhl"
            or any(k in row for k in ("inferred_roster", "source_lock", "price_ladder_only"))
            or not re.fullmatch(r"[a-f0-9]{64}", proof["proof_sha256"])
            or j["quote_fresh"] is not True or j["quote_observed_at"] != o["observed_at"]
            or j["offer_revision"] != o["revision"] or not wire.valid(o)):
        return
    checked = wire.ts(proof["checked_at"])
    stop = min(until(row), checked + 21600)
    if (checked <= at and wire.ts(j["source_checked_at"]) <= at and
            wire.ts(o["observed_at"]) <= wire.ts(j["evaluated_at"]) <= now < stop):
        return _ids(proof), stop


def _games(log, ids, mode, checked):
    """Require complete, ordered, past official games. Reject the entire set on a mismatch."""
    if (_ids(log) != ids or (log["scope"], log["stat"]) != mode
            or not isinstance(log["games"], list) or not 1 <= len(log["games"]) <= 20):
        return
    expected = {"event_id", "player_id", "games", "scope", "stat"}
    if mode[0] == "first_period" or mode[1] == "power_play_points":
        if log.get("verified_splits") is not True:
            return
        expected.add("verified_splits")
    if mode[0] == "first_period":
        expected.add("nhl_1p")
    else:
        expected.add("point")
    if set(log) - expected:
        return
    previous, seen = checked, {ids[0]}
    for event, date, opponent, value in log["games"]:
        when = wire.ts(date)
        if (event in seen or not nhl_period.OFFICIAL.fullmatch(event) or when >= previous
                or type(opponent) is not int or opponent <= 0 or not wire.number(value)
                or value != int(value) or not (-200 if mode[1] == "plus_minus" else 0) <= value <= 200):
            return
        previous = when
        seen.add(event)
    return {k:log[k] for k in ("event_id", "player_id", "games", "stat", "scope")}


def _revision(o):
    # Same parser receipt as sports.new_sports.nhl_position._revision.
    original = {k: v for k, v in o.items() if k not in ("observed_at", "opponent_name", "revision")}
    original["identity_status"] = "provider_only"
    return hashlib.sha256(json.dumps(original, sort_keys=True, allow_nan=False).encode()).hexdigest() == o["revision"]


def _waiting(checked, index, actors, anchors, offers, doc, tick):
    """A bare quote cannot supply any link. Require a separate current join on both raw IDs."""
    if os.getenv("SCOUT_QUOTE_HISTORY", "1") == "0":
        return {}
    try:
        # A price update may reconcile the very same inventory the full pass
        # used. In that case seen <= analysis <= built <= evaluated, while
        # a newer inventory can have analysis <= seen <= built <= evaluated.
        built = wire.ts(doc["built_at"])
        source = doc["source"]["last_success"]
        targets, ids, owners, veto, seen = [], {}, {}, set(), set()
        for r, why in checked:
            o = r["offer"]
            if o["platform"] != wire.UD:
                continue
            pid = o["event_id"], o["player_id"]
            mode = o["scope"], o["stat"]
            link = r.get("identity") or r.get("link") or {}
            # Like the full worker, reject conflicting raw ID bindings even
            # when the other row would not survive display filtering.
            for field in _OFFICIAL:
                if field in link and ids.setdefault((field, o[field]), link[field]) != link[field]:
                    ids[field, o[field]] = None
            if "event_id" in link and "player_id" in link:
                first = owners.setdefault((link["event_id"], link["player_id"]), pid)
                if first != pid:
                    veto.update((first, pid))
            if pid not in anchors:
                continue
            if (why or "source_lock" in r or "inferred_roster" in r or offers.get(o["offer_id"]) is not r
                    or (pid, mode) in seen or actors[pid][0] != _actor(o)):
                veto.add(pid)
            seen.add((pid, mode))
            if ((r.get("quote") or {}).get("missing_reason") == "refresh_pending" and mode in _WAITING
                    and set(r) == {"row_id", "offer", "no_forecast", "quote"} and r["no_forecast"] == "no_forecast"
                    and set(r["quote"]) == {"observed_at", "evaluated_at", "expires_at", "age_s", "fresh", "missing_reason"}):
                targets.append((pid, r))
        result = {}
        for pid, row in targets:
            if pid in veto:
                continue
            o, q = row["offer"], row["quote"]
            canonical = tuple(ids.get((field, o[field])) for field in _OFFICIAL)
            if (canonical != actors[pid][1] or not o.get("team_name") or not o.get("opponent_name")
                    or not wire.ts(o["observed_at"]) <= built <= wire.ts(q["evaluated_at"]) or not _revision(o)):
                continue
            for (joined, _), w in anchors[pid]:
                other, j = w["offer"], w["join"]
                if (joined != canonical or index.get((wire.UD, w["row_id"]), {}).get("row") is not w
                        or any(o[k] != other[k] for k in ("team_name", "opponent_name"))
                        or j["evaluated_at"] != q["evaluated_at"] or j["source_checked_at"] != source
                        or wire.ts(j["forecast_confirmed_at"]) > tick
                        or j["forecast_receipt_id"] != w["forecast"]["id"] or not _revision(other)):
                    break
            else:
                result[id(row)] = canonical
        return result
    except _BAD:
        return {}


def _reference(row, peer, anchor, at, feeds, now, until, waiting=None):
    o, other, q = row["offer"], peer["offer"], row["quote"]
    mode = o["scope"], o["stat"]
    ids, stop = anchor
    if waiting is not None:
        if (waiting != ids or mode not in _WAITING or q.get("missing_reason") != "refresh_pending"
                or "period_until" in peer or "source_lock" in peer or peer["quote"].get("missing_reason")):
            return
    elif (set(row) != {"link", "no_forecast", "quote", "offer", "row_id"} or q.get("missing_reason")
          or row["no_forecast"] != ("line_not_graded" if mode[0] == "first_period" else "stat_not_graded")
          or _ids(row["link"]) != ids):
        return
    if (o["platform"] != wire.UD or o["variant"] != "standard" or o["role"] not in _ROLE
            or not nhl_peer.ID.fullmatch(o["player_id"]) or not re.fullmatch(r"nhl:underdog:[1-9][0-9]*", o["event_id"])
            or row["row_id"] != wire.rid(o) or not wire.valid(o) or o["observed_at"] != feeds[wire.UD]["at"]
            or q["fresh"] is not True or q["observed_at"] != o["observed_at"]
            or not wire.ts(o["observed_at"]) <= wire.ts(q["evaluated_at"]) <= now
            or _ids(peer["link"]) != ids
            or other["platform"] != wire.PP or other["role"] != _ROLE[o["role"]]
            or any(other[k] != o[k] for k in ("player", "team", "opponent", "start", "match", "teams", "scope", "stat"))
            or (o["label"], other["label"]) != (_WAITING if waiting else _LABELS)[mode]
            or not peer.get("price_ladder_only") or peer.get("source_lock")
            or other["observed_at"] != feeds[wire.PP]["at"] or peer["quote"]["fresh"] is not True
            or peer["quote"]["observed_at"] != other["observed_at"]
            or other["variant"] not in ("goblin", "demon") or not wire.valid(other)
            or not all(nhl_period.PROVIDER.fullmatch(other[k]) for k in _OFFICIAL)
            or peer["quote"]["evaluated_at"] != at or wire.ts(at) > wire.ts(q["evaluated_at"])):
        return
    log = peer["research_log"]
    stop = min(stop, until(row), until(peer), wire.ts(at) + wire.ANALYSIS_LIFE)
    if mode[0] == "first_period":
        if (not nhl_period.checked(other, log, at)
                or log["nhl_1p"][1][0] != {"C":"C", "LW":"L", "RW":"R", "D":"D"}[o["role"]]):
            return
        # A recent publication must not extend either original observation.
        stop = min(stop, peer["period_until"],
                   *(wire.ts(v) + 21600 for v in log["nhl_1p"][1][4:6]))
    if now < stop:
        data = _games(log, ids, mode, wire.ts(at))
        if data:
            return data, stop, wire.digest([row["row_id"], o["revision"], other["revision"], at, stop, data])


def _named(item, packet, checked, feeds, now, until):
    """A worker-only name receipt binds this exact offer, independent of any other book's line."""
    from offer_contracts import nhl_names
    o, row = item["offer"], item["row"]
    stamp, proof = packet
    at, seen, expiry, event, player, log = proof
    tick, offered = wire.ts(at), wire.ts(seen)
    earliest = min(wire.ts(event), wire.ts(player))
    ids = _ids(log)
    if (at != checked or not nhl_names.target(row) or stamp != nhl_names.seal(o, proof)
            or ids[1] != nhl_names.PAIRS[o["player_id"]][3] or row.get("link", {}).get("event_id", ids[0]) != ids[0]
            or o["observed_at"] != feeds[o["platform"]]["at"] or item["rec"]["history"].get("l10")
            or not offered <= tick <= now or max(wire.ts(event), wire.ts(player)) > tick
            or not offered <= wire.ts(o["observed_at"]) <= wire.ts(row["quote"]["evaluated_at"]) <= now
            or set(log) != {"player_id", "event_id", "stat", "scope", "games"}):
        return
    stop = min(until(row), tick + wire.ANALYSIS_LIFE, offered + wire.LIFE, wire.ts(expiry), earliest + 21600)
    if now < stop:
        data = _games(log, ids, (o["scope"], o["stat"]), tick)
        if data and (o["stat"] != "first_goal_scorer" or all(g[3] <= 1 for g in data["games"])):
            data["nhl_named_games"] = True
            return data, stop, stamp


def references(doc, checked, index, now, until):
    """Input consists of already-accepted offers. Reject ambiguous bindings before deduplication."""
    names = doc.get("nhl_named_games")
    # member.build emits the original analysis directly. A quote refresh
    # always adds analysis_at, including an explicit null for prices alone.
    initial = "analysis_at" not in doc
    at = doc["built_at"] if initial else doc["analysis_at"]
    if at is None:
        return
    feeds = doc["feeds"]
    tick = wire.ts(at)
    if (not 0 <= now - tick < wire.ANALYSIS_LIFE or tick > wire.ts(doc["built_at"])
            or any(feeds[p]["state"] != "ok" or not 0 <= now - wire.ts(feeds[p]["at"]) < wire.LIFE
                   for p in (wire.PP, wire.UD))):
        return
    # Bound by the member publication limits. A duplicate or conflicting
    # provider player/fixture or quote ID cannot establish a witness.
    actors, blocked, offers, anchors = {}, set(), {}, {}
    named_actors = {}
    pending = False
    for r, why in checked:
        try:
            o = r["offer"]
            if o["platform"] != wire.UD:
                continue
            if not pending and not initial and (r.get("quote") or {}).get("missing_reason") == "refresh_pending":
                pending = True
            pid = o["event_id"], o["player_id"]
            if names and r["row_id"] in names:
                # Even an unlinked sibling can contradict this player's role on a reprice.
                signature = _actor(o), o.get("team_name"), o.get("opponent_name"), r.get("link")
                if named_actors.setdefault(pid, signature) != signature or why:
                    blocked.add(pid)
            if offers.setdefault(o["offer_id"], r) != r:
                offers[o["offer_id"]] = None
            if why or not ("link" in r or "identity" in r):
                continue
            signature = (_actor(o), _ids(r.get("identity") or r["link"]))
            if actors.setdefault(pid, signature) != signature:
                blocked.add(pid)
            if "forecast" in r:
                anchor = _anchor(r, tick, now, until)
                if anchor:
                    anchors.setdefault(pid, []).append((anchor, r))
        except _BAD:
            continue
    waiting = _waiting(checked, index, actors, anchors, offers, doc, tick) if pending and anchors else {}
    sources = {}
    for (app, _), item in index.items():
        r = item["row"]
        if app == wire.PP and r.get("price_ladder_only") and "research_log" in r and "link" in r:
            try:
                k = _key(r)
                sources[k] = None if k in sources else r
            except _BAD:
                continue
    # PP alternatives share a single signed group. Fail closed if two
    # source rows disagree even when one would be filtered out for display.
    raw_ids, raw_groups = {}, {}
    pos = wire.OFFER.index
    for raw in wire.groups("nhl", doc["research_prices"][wire.PP]["other"]):
        try:
            packed = raw[0]
            key = tuple(packed[pos(k)] for k in ("event_id","player_id","scope","stat"))
            for table, tag in ((raw_ids, packed[pos("offer_id")]), (raw_groups, key)):
                if table.setdefault(tag, raw) != raw:
                    table[tag] = None
        except _BAD:
            continue
    for (app, _), item in index.items():
        try:
            r, o = item["row"], item["offer"]
            if isinstance(names, dict) and len(names) <= 5 and r["row_id"] in names:
                if app == wire.PP:
                    group = tuple(o[k] for k in ("event_id", "player_id", "scope", "stat"))
                    raw = raw_ids.get(o["offer_id"])
                    if not r.get("price_ladder_only") or not raw or raw_groups.get(group) != raw:
                        continue
                elif offers.get(o["offer_id"]) is not r or (o["event_id"], o["player_id"]) in blocked:
                    continue
                ref = _named(item, names[r["row_id"]], at, feeds, now, until)
                if ref:
                    yield item, ref
                continue
            current = waiting.get(id(r))
            if (app != wire.UD or (current is None and ((o["scope"], o["stat"]) not in _LABELS or "link" not in r))
                    or item["rec"]["history"].get("l10") or offers.get(o["offer_id"]) is not r):
                continue
            pid = o["event_id"], o["player_id"]
            peer = sources.get((current, o["scope"], o["stat"]) if current else _key(r))
            if pid in blocked or not peer or pid not in anchors:
                continue
            other = peer["offer"]
            # On the original pass both UD evaluations and the sealed PP
            # log (checked in _reference) must use this exact build clock.
            if initial and (r["quote"]["evaluated_at"] != at or wire.ts(other["observed_at"]) > tick
                            or any(w["join"]["evaluated_at"] != at or wire.ts(w["join"]["forecast_confirmed_at"]) > tick
                                   for _, w in anchors[pid])):
                continue
            group = tuple(other[k] for k in ("event_id","player_id","scope","stat"))
            raw = raw_ids.get(other["offer_id"])
            if not raw or raw_groups.get(group) != raw:
                continue
            valid = [a for a, witness in anchors[pid]
                     if offers.get(witness["offer"]["offer_id"]) is witness
                     and index.get((wire.UD, witness["row_id"]), {}).get("row") is witness]
            if not valid:
                continue
            anchor = min(valid, key=lambda a:a[1])
            ref = _reference(r, peer, anchor, at, feeds, now, until, current)
            if ref:
                yield item, ref
        except _BAD:
            continue
