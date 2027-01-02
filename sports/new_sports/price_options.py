"""Optional research quotes collected and delivered after the ordinary inventory."""
from collections import Counter, defaultdict
import json
import os
import time
from time import perf_counter

from history_point import ladders, ud_prices
from offer_contracts import new_sports_prices as wire, nhl_period
from .offers import CBB_PRICE_ONLY, _pregame_link, cbb_double_prices_on

ERRORS = (TypeError, AttributeError, ValueError, OSError, KeyError, IndexError, OverflowError)


def _encode(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def _size(obj):
    # Length only. ASCII escapes are one byte each and key order cannot
    # change the size. Do not re-sort or copy the whole member doc to bytes.
    return len(json.dumps(obj, separators=(",", ":"), ensure_ascii=True, allow_nan=False))


def _full_receipt(sport, at, compact, checked, log):
    """Charge the exact replacement of null without serializing the game log twice."""
    head = [sport, at, compact]
    stamp, total = wire.sized_digest([*head, checked, None, log])
    # [a,b,c,x] becomes ["stamp",x]. The omitted head brackets, stamp
    # quotes and the four bytes of the replaced null cancel exactly.
    return [stamp, checked, None, log], total - _size(head) + len(stamp)


def _group(o):
    return o["platform"], o["event_id"], o["player_id"], o["stat"], o["scope"]


def _contract(o, raw, included):
    """Require the same source resources and status on every PP quote."""
    r = raw[o["offer_id"]]
    a = r["attributes"]
    refs = {}
    for k in ("new_player", "game", "duration", "league", "stat_type"):
        ref = r["relationships"][k]["data"]
        if ref.get("type") != k or not ref.get("id"):
            return
        refs[k] = str(ref["id"])
    game = included["game", refs["game"]]
    duration = included["duration", refs["duration"]]["name"]
    if (not a.get("game_id") or a.get("game_id") != game.get("external_game_id")
            or wire.ts(game.get("start_time")) != wire.ts(o["start"]) or game.get("is_live")
            or not _pregame_link(o["sport"], a, game)
            or included["stat_type", refs["stat_type"]].get("name") != o["label"]
            or o["player_id"].rsplit(":", 1)[-1] != refs["new_player"]
            or o["event_id"].rsplit(":", 1)[-1] != refs["game"]):
        return
    if o["sport"] in ("cod", "valorant"):
        title = "COD" if o["sport"] == "cod" else "VAL"
        if (a.get("league_ppid") != title or (game.get("metadata") or {}).get("league_name") != title
                or a.get("description") != o["opponent"] + " " + duration):
            return
    return tuple(refs.values()), a.get("group_key")


def _publish(parsed, sport, app, at, main, other):
    if not (main or other):
        return
    block = dict(sport=sport, platform=app, seen=at, main=main, other=other)
    size = len(_encode(block))
    if size <= wire.MAX_WIRE and len(_encode(parsed)) + size + 512 < 16 * 1024 * 1024:
        parsed["research_prices"] = block


def prizepicks(parsed, extras, body, sport, at, *, period=False, comparisons=()):
    if not (extras or comparisons) or len(extras) > ladders.LIMIT or not wire.enabled(wire.PP):
        return
    try:
        by_id = Counter(str(o.get("id")) for o in body["data"])
        ids = Counter((o.get("type"), str(o.get("id"))) for o in body["included"])
        clashes = {key for key, n in ids.items() if n > 1}
        raw = {str(o.get("id")):o for o in body["data"]}
        included = {(o.get("type"), str(o.get("id"))):o.get("attributes") for o in body["included"]}
        primary, groups = {}, defaultdict(list)
        for o in parsed["offers"]:
            k = _group(o)
            primary[k] = None if k in primary else o
        for o in extras:
            if by_id[o["offer_id"]] == 1 and wire.valid(o):
                groups[_group(o)].append(o)
        if len(groups) > ladders.MAX_GROUPS or clashes:
            return
        main, other = {}, []
        limit = wire.MAX_PERIOD_GROUPS if period else wire.MAX_GROUPS
        withheld = appended = 0
        # Only add CBB comparisons behind the established ladders. A standard
        # market proves the same player and game, never a price or a grade.
        if sport == "cbb" and comparisons and not period:
            if len(extras) + len(comparisons) > ladders.LIMIT or len(groups) + len(comparisons) > ladders.MAX_GROUPS:
                withheld += len(comparisons)
            else:
                candidates = Counter(_group(o) for o in comparisons)
                people = {k[:3] for k in candidates}
                supported = set()
                for k, o in primary.items():
                    if k[:3] in people and o and by_id[o["offer_id"]] == 1 and wire.valid(o):
                        try:
                            if _contract(o, raw, included):
                                supported.add((*k[:3], o["start"]))
                        except ERRORS:
                            continue
                for o in comparisons:
                    k = _group(o)
                    if (candidates[k] == 1 and k not in groups and k not in primary
                            and (*k[:3], o["start"]) in supported and by_id[o["offer_id"]] == 1 and wire.valid(o)):
                        groups[k].append(o)
        for k, group in groups.items():
            anchor = primary.get(k)
            if k in primary and (not anchor or by_id[anchor["offer_id"]] != 1 or not wire.valid(anchor)):
                continue
            # Conflicting names, roles, opponents or start times disqualify the entire group.
            if any(wire.ident(o) != wire.ident(anchor or group[0]) for o in group):
                continue
            try:
                contract = _contract(anchor or group[0], raw, included)
                if not contract or any(_contract(o, raw, included) != contract for o in group):
                    continue
            except ERRORS:
                continue
            counts = Counter((o["variant"], o["line"]) for o in group)
            rows = [o for o in group if counts[o["variant"], o["line"]] == 1
                    and (not anchor or o["line"] != anchor["line"])]
            if not rows or len(rows) > wire.MAX_PRICES:
                continue
            prices = sorted([[o["variant"], o["line"], wire.mask(o)] for o in rows], key=lambda x:(x[1],x[0]))
            if anchor:
                main[wire.rid(anchor)] = [wire.seal(anchor, prices), prices]
            elif len(other) < limit:
                # Select one actually posted representative. Its other prices have no entry rights.
                o = min(rows, key=lambda r: (wire.mask(r) != 3, r["variant"] != "goblin",
                                            -r["line"] if r["variant"] == "goblin" else r["line"], r["offer_id"]))
                other.append([wire.pack(o), [wire.seal(o, prices), prices], None])
                if sport == "cbb" and o["stat"] in CBB_PRICE_ONLY:
                    appended += 1
            else:
                withheld += len(prices)
        _publish(parsed, sport, wire.PP, at, main, other)
        if appended and "research_prices" not in parsed:
            # The final encoded envelope can be tighter than the group cap.
            withheld += appended
            del other[-appended:]
            _publish(parsed, sport, wire.PP, at, main, other)
        if "research_prices" not in parsed:
            withheld += sum(len(prices[1]) for prices in main.values())
            withheld += sum(len(prices[1]) for _,prices,_ in other)
        if withheld:
            parsed["period_capacity" if period else "price_capacity"] = withheld
    except ERRORS:
        return


def underdog(parsed, body, sport, sport_id, at):
    if not wire.enabled(wire.UD):
        return
    try:
        if not any(r.get("line_type") == "alternate" for r in body["over_under_lines"]):
            return
        anchors = {o["offer_id"]:o for o in parsed["offers"] if wire.valid(o)}
        data = ud_prices.ladders(body, sport_id, anchors, at, wire.LIFE, balanced_anchors=True)
        main = {}
        for raw_id, options in data.items():
            o = anchors[raw_id]
            prices = [[r["line_type"], r["line"], int(r["over"]) + 2*int(r["under"]),
                       wire.ts(r["expires_at"]), r.get("over_multiplier"), r.get("under_multiplier")] for r in options]
            main[wire.rid(o)] = [wire.seal(o, prices), prices]
        _publish(parsed, sport, wire.UD, at, main, [])
    except ERRORS:
        return


# nhl-blink-1230: what the reader saw of the first-period offers since the worker's document they were proven in.
_WATCHED = {}


def _watch(sport, prior, block):
    """-> (offers seen changed or gone, time of the last feed read without a gap). A changed offer loses its proof at once and until
    the next pass, also when the old price comes back (A, B, A). A feed more than one quote life after the one before ends them all.
    Known only for the feeds this process has read. Called under current_quotes' lock for the sport."""
    old = ((prior or {}).get("research_prices") or {}).get(wire.PP) or {}
    if not old.get("seen"):
        return (), None
    state = _WATCHED.get(sport)
    if state is None or state[0] is not prior:
        state = _WATCHED[sport] = [prior, set(), wire.ts(old["seen"])]
    seen = wire.ts(block["seen"])
    if state[2] <= seen < state[2] + wire.LIFE:
        state[2] = seen
        oid = wire.OFFER.index("offer_id")
        current = {item[0][oid]: (item[0], item[1][1]) for item in wire.groups(sport, block["other"]) if wire.is_period(sport, item[0])}
        for compact, prices, proof in wire.groups(sport, old["other"]):
            if proof and proof[3] and wire.is_period(sport, compact) and current.get(compact[oid]) != (compact, prices[1]):
                state[1].add(compact[oid])
    return state[1], state[2]


def _past(sport, prior, at, now, life=wire.ANALYSIS_LIFE, periods_only=False, watched=((), None)):
    """Only an unchanged quote may carry a log through an exact renewal."""
    old = (prior or {}).get("research_prices", {}).get(wire.PP) or {}
    seen = old.get("seen")
    out = {}
    if not seen:
        return out
    start, renewed = wire.ts(seen), wire.ts(at)
    fallen, last = watched
    chained = last is not None and renewed == last and renewed >= start + wire.LIFE       # first periods: every feed between was read
    if not (start <= renewed and (renewed < start + wire.LIFE or chained) and renewed <= now < renewed + wire.LIFE):
        return out
    expired = now >= start + wire.LIFE
    if expired and (sport != "nhl" or old.get("sport") != sport or old.get("platform") != wire.PP):
        return out
    for item in wire.groups(sport, old.get("other", ())):
        compact, prices, analysis = item
        if not analysis:
            continue
        period = wire.is_period(sport, compact)
        if ((periods_only or chained) and not period) or (period and compact[wire.OFFER.index("offer_id")] in fallen):
            continue
        verify_at = now
        if expired:
            # A worker can finish its research after a replacement quote arrives.
            # Validate the old receipt during the overlap, never after its lock.
            # Only the new receipt can supply a price, at the actual serve time.
            try:
                checked = wire.ts(analysis[1])
                verify_at = checked if chained else max(renewed, checked)
                if (not checked <= now < checked + (life if period else wire.ANALYSIS_LIFE)
                        or verify_at >= start + wire.LIFE):
                    continue
                if analysis[2] and wire.ts(analysis[2]) <= now:
                    continue
            except ERRORS:
                continue
        result = wire.extra(sport, seen, item, verify_at, life)
        if result and result[0].get("research_log"):
            o = result[0]["offer"]
            out[o["offer_id"]] = compact, prices[1], analysis[1], result[0]["research_log"]
    return out


def _locks(doc):
    """An earlier verified lock applies even if titles, line IDs or prices change."""
    locks = {}
    def keep(eid, lock):
        if lock and (eid not in locks or wire.ts(lock) < wire.ts(locks[eid])):
            locks[eid] = lock
    for row in (doc or {}).get("rows", ()):
        if row["offer"]["platform"] == wire.PP:
            keep(row["offer"]["event_id"], row.get("source_lock"))
    block = (doc or {}).get("research_prices", {}).get(wire.PP, {})
    for compact, _, analysis in wire.groups((doc or {}).get("sport"), block.get("other", ())):
        if analysis and analysis[2]:
            if analysis[0] != wire.digest([doc["sport"], block["seen"], compact, *analysis[1:]]):
                raise ValueError("invalid earlier lock")
            keep(compact[0], analysis[2])
    return locks


def _nhl_peer_bytes(pending, doc, now):
    """Reserve the exact Pending.publish charge only for this worker's live UD receipts."""
    from offer_contracts import nhl_peer
    from .nhl_pending import Pending
    if (type(pending) is not Pending or pending.now != now or pending.position_links is None
            or os.getenv("SPORTS_NHL_PP_PENDING_ROOM_1229", "1") != "1"
            or not 1 <= len(pending.peers) == len(pending._peer_seals) <= nhl_peer.room()):
        return
    feed = doc["feeds"][wire.UD]
    if feed["state"] != "ok":
        return
    official, ids, native, events = set(), set(), set(), set()
    need = 0
    for row, packet in pending.peers:
        if (pending._peer_seals.get(id(row)) != packet[0] or "nhl_peer" in row
                or row["quote"]["observed_at"] != feed["at"] or packet[1][1] != feed["at"]
                or row["quote"]["expires_at"] != packet[1][2]):
            return
        proof = nhl_peer.read(dict(row, nhl_peer=packet), now.timestamp())
        if not proof or wire.ts(proof[2]) != now.timestamp() or proof[0] in official:
            return
        o = row["offer"]
        official.add(proof[0])
        ids.add(row["row_id"])
        native.add((o["event_id"], o["player_id"]))
        events.add(o["event_id"])
        need += _size({"nhl_peer": packet})
    missing = set(pending._peer_seals)
    if any(id(row) in missing for row, _ in pending.position_forms):
        return
    for row in pending.done:
        o = row["offer"]
        if row["row_id"] in ids or (o["event_id"], o["player_id"]) in native:
            return
    for row in doc["rows"]:
        o = row["offer"]
        if o["platform"] == wire.UD:
            if row.get("source_lock") and o["event_id"] in events:
                return
            if row["row_id"] in ids or (o["event_id"], o["player_id"]) in native:
                missing.remove(id(row))  # absent, replaced or repeated rows veto the reservation
    if not missing and len(ids) == len(native) == len(official):
        return need


def _nhl_size_room(available, pending, measured, current, doc=None, now=None):
    """Protect pending Underdog rows before using spare compact bytes."""
    if pending is None:
        if measured:
            return False
    else:
        try:
            # The NHL reader admits up to 16 first-period references. Charge every one.
            if not measured or len(pending.position_forms) > 16:
                return False
            # Pending.publish charges one list delimiter per complete row.
            # Reserve every row, even if a lock or row cap will exclude it.
            need = sum(_size({"nhl_position_form": v}) for _, v in pending.position_forms)
            if pending.done:
                if len(pending.done) > 64 or os.getenv("SPORTS_NHL_PP_PENDING_ROOM_1229", "1") != "1":
                    return False
                for row in pending.done:
                    if not isinstance(row, dict) or not row.get("research_log"):
                        return False
                    need += _size(row) + 1
            if pending.peers:
                peer_bytes = _nhl_peer_bytes(pending, doc, now)
                if peer_bytes is None:
                    return False
                need += peer_bytes
            if available < wire.MAX_WIRE + 16_384 + need:
                return False
        except ERRORS:
            return False
    # This branch opens only before any 1P attempt. The flag identifies
    # the optional receipts for a later reprice, never an authority to read.
    current["size_tail_1p"] = True
    return True


def _nhl_rebase(doc, previous, block, available, room):
    """A changed inventory may need the worker's spare bytes for primary logs."""
    # nhl_refresh.restore runs after pricing. Every restored history must
    # derive from the matching original row, or be a link-only addition.
    # Charge its whole row plus space for IDs, history_at and object framing.
    left = available - wire.MAX_WIRE - 16_384
    if left >= 0 and room >= wire.MAX_WIRE:
        waiting = [r["row_id"] for r in doc["rows"] if (r.get("quote") or {}).get("missing_reason") == "refresh_pending"]
        ids = set(waiting)
        # A quote refresh can have more pending IDs than the 64 worker
        # slots. Keep the same per-row proof, with bounded extra sizing.
        larger = 64 < len(waiting) <= 256 and os.getenv("SPORTS_NHL_PP_PENDING_ROOM_1229", "1") == "1"
        if len(ids) == len(waiting) and (len(ids) <= 64 or larger):
            stop = perf_counter() + .012 if larger else None
            left -= len(ids) * 1024
            for r in previous["rows"]:
                if r["row_id"] in ids:
                    left -= _size(r)
                    if left < 0 or (stop is not None and perf_counter() >= stop):
                        break
            else:
                if left >= 0 and (stop is None or perf_counter() < stop):
                    return previous
    # Preserve prices, full games, locks, and the original publication.
    scope = wire.OFFER.index("scope")
    other = []
    for item in wire.groups("nhl", block["other"]):
        terms, prices, receipt = item
        if (terms[scope] == "first_period" and isinstance(receipt, list)
                and len(receipt) == 4 and receipt[2] is None and receipt[3]):
            item = [terms, prices, None]
        other.append(item)
    return dict(previous, research_prices={**previous["research_prices"], wire.PP: dict(block, other=other)})


def _extras(doc, block, room, now, previous, directory, deadline, max_rows, locks_from, nhl_handoff=None, cfb_pages=None,
            nhl_finish=None, nhl_pages=None, nhl_size_room=None, cbb_pending=None, life=wire.ANALYSIS_LIFE, held=None,
            watched=((), None), nhl_period_room=False, nhl_goalie_room=None, nhl_spare_until=None, nhl_named=None):
    from . import member
    at, sport = block["seen"], doc["sport"]
    primary = {_group(r["offer"]) for r in doc["rows"]}
    taken = {r["row_id"] for r in doc["rows"]}
    listed = set()
    if sport == "cbb" and cbb_double_prices_on():
        for r in doc["rows"]:
            o = r["offer"]
            if o["platform"] == wire.PP and o.get("variant") == "standard" and o.get("observed_at") == at:
                listed.add((*_group(o)[:3], o["start"]))
    past = _past(sport, previous, at, now.timestamp(), life, watched=watched) if previous else {}
    if not previous and directory is None and life > wire.ANALYSIS_LIFE:
        # The worker's document has ended. Of all it said only the finished games of an unchanged first-period offer still hold.
        past = _past(sport, locks_from, at, now.timestamp(), life, True, watched)
    prior_locks, locks = _locks(locks_from), _locks(doc)
    out, refs, bare, renewals, comparisons = [], [], [], [], []
    period_count = 0
    remember = (sport == "nhl" and directory is not None and
                os.getenv("SPORTS_NHL_PP_FACTS_1227", "1") == "1")
    # wire.extra already built a fully checked, fresh quote. On the large
    # worker pass share only the block clock and fixed coverage decisions.
    # No price, identity, side or expiry check is skipped.
    reuse = (remember and previous is None and len(block["other"]) >= 400
             and member.QUOTE_MAX_AGE_S == wire.LIFE
             and set(member.OFFER_KEYS) == set(wire.OFFER) | {"sport", "platform", "observed_at", "sides"})
    if reuse:
        evaluated, age = member._iso(now), round((now - member._instant(at)).total_seconds(), 1)
        coverage = {}
    now_ts = now.timestamp()
    if sport == "cfb" and directory is not None and len(block["other"]) >= 400:
        from . import cfb_window
        remember = cfb_window.enabled() and os.getenv("SPORTS_CFB_PP_FACTS_1228", "1") == "1"

    def finish():
        # Charge established quotes and their history first. A comparison has
        # no game log or model input, even when an exact quote is renewed.
        nonlocal room
        if not comparisons:
            return out
        # A sibling lookup may have learned an earlier lock during this pass.
        # Never show a comparison across it, even if its proof did not fit.
        locked = {}
        for r in bare:
            if r.get("source_lock"):
                event = r["offer"]["event_id"]
                locked[event] = min(locked.get(event, float("inf")), wire.ts(r["source_lock"]))
        spare = room
        for item, size in comparisons:
            earlier = locked.get(item[0][0])
            if earlier is not None and (not item[2] or earlier < wire.ts(item[2][2])):
                continue
            if size > spare:
                break
            out.append(item)
            spare -= size
        room = spare
        return out

    def renew_periods():
        # Reserve all current prices and full-game histories first. An exact
        # renewal retains its original evidence time, never a new timestamp.
        nonlocal room
        for fresh, checked, log in renewals:
            if not fresh[0] or fresh[2]:
                continue
            stamp = wire.digest([sport, at, fresh[0], checked, None, log])
            extra = [stamp, checked, None, log]
            size = _size(extra) + 5
            late = now_ts - wire.ts(checked) >= wire.ANALYSIS_LIFE
            if late:
                size += len(fresh[0][wire.OFFER.index("offer_id")]) + 24
            if size <= room:
                if late:
                    held[fresh[0][wire.OFFER.index("offer_id")]] = extra
                else:
                    fresh[2] = extra
                room -= size

    for item in wire.groups(sport, block["other"]):
        compact, prices, _ = item
        result = wire.extra(sport, at, [compact, prices, None], now_ts)
        if not result:
            continue
        row = result[0]
        rid, o = row["row_id"], row["offer"]
        group = _group(o)
        if group in primary or rid in taken or len(taken) >= min(max_rows, member.MAX_ROWS):
            continue
        fresh = [compact, prices, None]
        prior = past.get(o["offer_id"])
        eid = o["event_id"]
        lock = min((m[eid] for m in (prior_locks, locks) if eid in m), default=None, key=wire.ts)
        if lock and wire.ts(lock) <= now_ts:
            continue
        checked, log = at, None
        comparison = sport == "cbb" and o["stat"] in CBB_PRICE_ONLY
        if comparison and (*group[:3], o["start"]) not in listed:
            continue
        if not comparison and prior and prior[0] == compact and prior[1] == prices[1]:
            age = now.timestamp() - wire.ts(prior[2])
            if 0 <= age < wire.ANALYSIS_LIFE or (sport != "nhl" and age == wire.ANALYSIS_LIFE):
                checked, log = prior[2:]
            elif (held is not None and wire.is_period(sport, compact) and 0 <= age < life
                    and now_ts < nhl_period.source_end(prior[3])):
                checked, log = prior[2:]
        period = sport == "nhl" and o["scope"] == "first_period"
        if period and log:
            if not lock and (directory is None or deadline <= time.monotonic()):
                renewals.append((fresh, checked, log))
            checked, log = at, None
        if log or lock:
            stamp = wire.digest([sport, at, compact, checked, lock, log])
            fresh[2] = [stamp, checked, lock, log]
        size = (_size(fresh) if reuse else len(_encode(fresh))) + 2
        if size > room:
            break
        primary.add(group)
        taken.add(rid)
        if comparison:
            comparisons.append((fresh, size))
            continue
        out.append(fresh)
        room -= size
        if directory is not None and (not period or nhl_period.eligible(o)):
            refs.append(fresh)
            if reuse:
                tmp = row
                tmp.pop("price_ladder_only", None)  # the history reader uses this marker for 1P only
                tmp["quote"].update(age_s=age, evaluated_at=evaluated)
                key = o["stat"], o["scope"]
                if key not in coverage:
                    coverage[key] = member.coverage(sport, *key)
                tmp["no_forecast"] = coverage[key]
            else:
                tmp = member._bare_row(sport, rid, o, now)
            if remember:
                # Local scratch only. The log is the only output per offer.
                tmp["_ladder_key"] = wire.digest([compact, prices[1]])
            if period:
                period_count += 1
                tmp["price_ladder_only"] = True
            if lock:
                tmp["source_lock"] = lock
            bare.append(tmp)
    counts = doc.get("counts") if sport == "nhl" and directory is not None else None
    college = doc.get("counts") if sport == "cfb" and directory is not None else None
    if college is not None:
        college["cfb_pp_candidates"] = len(bare)
    if counts is not None:
        counts["nhl_pp_candidates"] = len(bare)
        if period_count:
            counts.update(nhl_pp_1p_candidates=period_count, nhl_pp_1p_attempted=0, nhl_pp_1p_logs=0)
    if not bare or room < 400 or deadline <= time.monotonic():
        if college is not None and bare:
            college["cfb_pp_size_deferred" if room < 400 else "cfb_pp_time_deferred"] = len(bare)
        if counts is not None and bare:
            counts["nhl_pp_size_deferred" if room < 400 else "nhl_pp_time_deferred"] = len(bare)
            if period_count:
                counts["nhl_pp_1p_size_deferred" if room < 400 else "nhl_pp_1p_time_deferred"] = period_count
        renew_periods()
        if counts is not None and period_count:
            counts["nhl_pp_1p_logs"] = sum(bool(item[2] and item[2][3]) for item, _, _ in renewals)
        return finish()
    from . import member_research
    excluded = ("schedule_difference", "participants", "late_roster_at", "prior_only")
    try:
        metrics = {}
        spare_periods = {}
        sealed_pinned = {}
        sealed_goalies = []
        columns = []
        if sport == "nhl" and directory is not None and "_nhl_full_proofs" in block:
            metrics["_nhl_full_proofs"] = block["_nhl_full_proofs"]
        if sport == "nhl" and nhl_named is not None:
            metrics["_nhl_named"] = doc["rows"], nhl_named
        seal_until = deadline
        column_window = sport == "nhl" and os.getenv("SPORTS_NHL_PP_COLUMN_WINDOW_0101", "1") == "1"
        compact_period = column_window and os.getenv("SPORTS_NHL_PP_PERIOD_SEAL_1231", "1") == "1"
        if remember and period_count and previous is None:
            metrics["_nhl_pp_compact"] = spare_periods
        if (reuse and nhl_finish is not None and len(bare) >= 400
                and os.getenv("SPORTS_NHL_PP_FINISH_1229", "1") == "1"):
            # A busy pass can finish verifying periods on time, then spend
            # the last milliseconds sealing the priority quotes. Use only
            # the existing worker finish window for the bounded, in-memory
            # suffix. No new lookups, no extension to the reader's deadline.
            if period_count and os.getenv("SPORTS_NHL_PP_SEAL_1229", "1") == "1":
                seal_until = min(nhl_finish, deadline + .55)
            # Private to this one worker call. Only allowlisted counts leave it.
            roomy = room >= len(bare) * 2048
            # Prices can use part of the whole-slate allowance. Grouping the
            # same index checks costs no wire bytes or extra comparison time.
            # Keep the worker's primary guards and all finish clocks separate.
            if (nhl_spare_until is not None and (roomy or (
                    room >= 400 * 2048 and len(bare) * 2048 <= wire.MAX_WIRE
                    and os.getenv("SPORTS_NHL_PP_TIGHT_MARKS_1231", "1") == "1"))):
                metrics["_nhl_pp_worker_marks"] = True
            if roomy:
                metrics["_nhl_pp_finish_at"] = nhl_finish
                if (nhl_spare_until is not None and nhl_spare_until > deadline
                        and os.getenv("SPORTS_NHL_PP_SPARE_1231", "1") == "1"):
                    metrics["_nhl_pp_spare_until"] = nhl_spare_until
            elif (period_count and len(bare) * 2048 > wire.MAX_WIRE and room >= 400 * 2048
                  and os.getenv("SPORTS_NHL_PP_MIXED_1229", "1") == "1"):
                # A whole-slate allowance cannot fit even on an empty wire.
                # Reserve the same allowance for a bounded in-memory finish.
                # Both the log builder and the final envelope still charge bytes.
                metrics["_nhl_pp_finish_at"] = nhl_finish
                metrics["_nhl_pp_finish_mixed"] = True
                if nhl_size_room is not None:
                    metrics["_nhl_pp_size_room"] = nhl_size_room
                # The worker already reserved every pending primary, the
                # complete price wire and three seconds for publication.
                # Offer a short cold-read allowance, separate from the
                # mark batching and sealed finish of a warm board.
                if (nhl_spare_until is not None and nhl_spare_until > deadline
                        and locks_from is None and len(bare) - period_count >= 400
                        and os.getenv("SPORTS_NHL_PP_SPARE_1231", "1") == "1"
                        and os.getenv("SPORTS_NHL_PP_COLD_SPARE_1231", "1") == "1"):
                    metrics["_nhl_pp_cold_spare_until"] = min(nhl_spare_until, deadline + 1.5)
            # A medium slate can clear the full-game gate yet run out of
            # time inside fewer than 400 first-period rows. Never take
            # the worker's existing, longer ordinary spare turn from it.
            small = (0 < period_count < 400 and not metrics.get("_nhl_pp_spare_until")
                     and os.getenv("SPORTS_NHL_PP_SMALL_1231", "1") == "1")
            if (nhl_period_room and (period_count >= 400 or small) and len(bare) * 2048 <= wire.MAX_WIRE
                    and room >= 400 * 2048 and life == wire.PROOF_LIFE
                    and os.getenv("SPORTS_NHL_PP_MIXED_1229", "1") == "1"
                    and os.getenv("SPORTS_NHL_PP_MIDDLE_1230", "1") == "1"
                    and (not roomy or os.getenv("SPORTS_NHL_PP_ROOMY_1230", "1") == "1")):
                if small:
                    metrics["_nhl_pp_small_periods"] = period_count
                elif nhl_goalie_room and os.getenv("SPORTS_NHL_PP_GOALIES_1230", "1") == "1":
                    metrics["_nhl_pp_want_goalies"] = True

                def seal_periods():
                    # The reader has applied every lock. Freeze only the
                    # optional receipts, before its cache files are flushed.
                    # No byte or quote receives a reservation here.
                    checked = member._iso(now)
                    period_sealed = False
                    compact_full = os.getenv("SPORTS_NHL_PP_FULL_SEAL_1231", "1") == "1"
                    for entry, row in zip(refs, bare):
                        if (not (row.get("_nhl_period_finish") or row.get("_nhl_full_finish"))
                                or row.get("source_lock") or entry[2] is not None):
                            continue
                        log = row.get("research_log")
                        if not log or not row.get("_games_matched") or any(log.get(k) for k in excluded):
                            continue
                        if time.monotonic() >= seal_until:
                            if counts is not None and (row.get("_nhl_full_finish") or compact_period):
                                counts["nhl_pp_full_seal_before" if row.get("_nhl_full_finish")
                                       else "nhl_pp_1p_seal_before"] = 1
                            break
                        # Both scopes use the same [stamp, at, lock, log] envelope.
                        # Count the original serialized bytes once, retaining all
                        # split evidence and the same two deadline checks.
                        single_pass = compact_full if row.get("_nhl_full_finish") else compact_period
                        if single_pass:
                            extra, size = _full_receipt(sport, at, entry[0], checked, log)
                        else:
                            stamp = wire.digest([sport, at, entry[0], checked, None, log])
                            extra = [stamp, checked, None, log]
                            size = _size(extra) - _size(None)
                        if time.monotonic() >= seal_until:
                            if counts is not None and (row.get("_nhl_full_finish") or compact_period):
                                counts["nhl_pp_full_seal_during" if row.get("_nhl_full_finish")
                                       else "nhl_pp_1p_seal_during"] = 1
                            break
                        sealed_pinned[id(row)] = extra, size
                        period_sealed |= bool(row.get("_nhl_period_finish"))
                    tail = metrics.pop("_nhl_pp_goalie_tail", None)
                    if (tail and period_sealed and not spare_periods and time.monotonic() < seal_until
                            and nhl_goalie_room()):
                        from . import nhl_pp_goalies
                        sealed_goalies.extend(nhl_pp_goalies.seal(
                            doc["rows"], tail, at, checked, seal_until, time.monotonic, _size))

                # Leave the final 100 ms for sealing. When even the prices
                # fit, only the original reader can decline its own turn.
                if roomy:
                    metrics["_nhl_pp_roomy_periods"] = seal_until - .1, seal_periods
                else:
                    metrics["_nhl_pp_finish_periods"] = seal_until - .1
                    metrics["_nhl_pp_seal_periods"] = seal_periods
        if (reuse and len(bare) >= 400 and period_count and nhl_period_room and life == wire.PROOF_LIFE
                and room >= 400 * 2048 and (room < len(bare) * 2048 or os.getenv("SPORTS_NHL_PP_ROOMY_1230", "1") == "1")
                and all(os.getenv("SPORTS_NHL_PP_" + name, "1") == "1" for name in (
                    "FINISH_1229", "SEAL_1229", "MIXED_1229", "MIDDLE_1230", "EARLY_1230",
                    "PERIOD_FRAMES_1230", "COLUMNS_1230"))):
            # The optional batch cannot preempt a compact receipt, extend
            # an expired seal, or give a full active finish a second turn.
            def seal_columns(inputs, eligible=None):
                if not inputs or spare_periods or time.monotonic() >= seal_until:
                    return
                reader = inputs[0]
                from . import nhl_pp_columns
                column_end = nhl_finish or deadline
                if reader.read_until is not None and (reader.late_left is None or not sealed_pinned):
                    # A pause can consume the whole first-period finish
                    # before even one late lookup starts. Only the untouched
                    # periods may use the existing column clock in that case.
                    if (nhl_finish is None or eligible is not None or reader.late_left is None
                            or not reader.read_until < reader.late_stop <= time.monotonic()
                            or reader.first < nhl_pp_columns.SMALL_PENDING or reader.hits - reader.first < 400):
                        return
                    if reader.periods_only:
                        if (not reader.group_periods or reader.early_full or reader.late_left != 400
                                or os.getenv("SPORTS_NHL_PP_INTERRUPTED_COLUMNS_1231", "1") != "1"):
                            return
                    else:
                        # Large mixed slates can exhaust a *shorter* lookup
                        # clock before the existing seal cutoff. Only spend
                        # leftover turns on untouched first-period columns.
                        if (len(bare) * 2048 <= wire.MAX_WIRE or not 0 < reader.late_left <= 400
                                or os.getenv("SPORTS_NHL_PP_MIXED_COLUMNS_1231", "1") != "1"):
                            return
                        column_end = seal_until
                    eligible = {id(r) for r in bare if r.get("price_ladder_only") and r["offer"]["scope"] == "first_period"}
                try:
                    columns.extend(nhl_pp_columns.batch(inputs, refs, bare, at, member._iso(now),
                                                       column_end, time.monotonic, _size,
                                                       ordinary=nhl_finish is None, eligible=eligible,
                                                       seal_until=seal_until if column_window else None,
                                                       period_receipt=_full_receipt if compact_period else None))
                except nhl_pp_columns.BAD:
                    columns.clear()
                return {id(row) for _, _, _, row, _ in columns}
            metrics["_nhl_pp_columns"] = seal_columns
            if nhl_finish is None:
                metrics["_nhl_pp_short"] = True
            elif (isinstance(nhl_handoff, dict) and previous is None and locks_from is None
                  and os.getenv("SPORTS_NHL_PP_RELAY_0101", "1") == "1"):

                from time import process_time
                cpu_end = process_time() + 2.75
                primary_boxes = nhl_handoff.get(directory / "history.db")
                primary_split = nhl_handoff.get(directory / "splits" / "history.db")

                def finish_boxes(inputs, history):
                    # All ordinary offers and pinned periods have priority.
                    # No new read, no second lookup window, no record on expiry.
                    from . import nhl_pp_facts, nhl_pp_relay
                    try:
                        if (not spare_periods and 0 < metrics.get("history_time_deferred", 0) < 400
                                and not any(metrics.get(name) for name in (
                                    "history_size_deferred", "history_read_errors", "split_read_errors"))
                                and time.monotonic() < nhl_finish and process_time() < cpu_end
                                and nhl_goalie_room and nhl_goalie_room()):
                            stop = min(nhl_finish, time.monotonic() + nhl_pp_relay.SECONDS)
                            columns.extend(nhl_pp_relay.batch(
                                inputs, history, directory / "history.db", primary_boxes, refs, bare, columns,
                                at, member._iso(now), stop, time.monotonic, _full_receipt, cpu_end))
                            if (primary_split and time.monotonic() < stop and process_time() < cpu_end
                                    and os.getenv("SPORTS_NHL_PP_PAIRS_0101", "1") == "1"):
                                from . import nhl_pp_pairs
                                columns.extend(nhl_pp_pairs.batch(
                                    inputs, history, directory / "history.db", primary_boxes, primary_split,
                                    refs, bare, columns, at, member._iso(now), stop, time.monotonic,
                                    _full_receipt, cpu_end))
                    except nhl_pp_facts.BAD:
                        pass
                metrics["_nhl_pp_relay"] = finish_boxes
        options = {"nhl_prices": True, "metrics": metrics} if sport == "nhl" else {}
        if sport == "nhl" and nhl_handoff is not None:
            options["nhl_handoff"] = nhl_handoff
        if sport == "nhl" and nhl_pages:
            options["nhl_pages"] = nhl_pages
        if sport == "cfb":
            options = {"cfb_prices": True, "metrics": metrics}
            if cfb_pages:
                options["cfb_pages"] = cfb_pages
        reserve = 0
        if (sport == "cbb" and cbb_pending is not None and len(bare) >= 48
                and os.getenv("SPORTS_CBB_WINDOW_REUSE", "1") == "1"
                and os.getenv("SPORTS_CBB_PP_WINDOW_1229", "1") == "1"):
            from . import cbb_sources
            # Comparison prices are emitted last. Protect them as well as
            # the pending standard rows published after this entire pass.
            reserve = sum(size for _, size in comparisons)
            accelerate = room >= reserve + 8192 * len(bare) and cbb_sources.fits(*cbb_pending)
        else:
            accelerate = False
        if accelerate:
            hits = cbb_sources.attach_prices(directory, bare, member._iso(now), room, deadline-time.monotonic())
            # These count source reads in this worker pass only. A reprice
            # can remove a receipt later. Never count these as hits on a prop.
            if isinstance(doc.get("counts"), dict) and type(hits) is int:
                doc["counts"].update(cbb_pp_window_candidates=len(bare), cbb_pp_window_reads=hits)
        else:
            reserve = 0
            member_research.attach(directory, sport, bare, member._iso(now), room, deadline-time.monotonic(), **options)
        if college is not None:
            for name in ("history_time_deferred", "history_size_deferred", "cfb_elapsed_ms", "cfb_box_reads",
                         "cfb_detail_reads", "history_read_errors", "split_read_errors", "cfb_fact_hits",
                         "cfb_facts_kept", "cfb_fact_errors", "cfb_fact_reserve_ms", "cfb_cpu_ms"):
                if name in metrics:
                    key = "split_read_errors" if name == "split_read_errors" else name.split("_", 1)[1]
                    college["cfb_pp_" + key] = metrics[name]
        if counts is not None:
            for name in ("history_time_deferred", "history_size_deferred", "nhl_elapsed_ms", "nhl_cpu_ms", "nhl_box_reads",
                         "nhl_detail_reads", "history_read_errors", "nhl_reused_box", "nhl_reused_detail",
                         "nhl_bulk_players", "nhl_bulk_ms", "nhl_reordered", "nhl_rosters_later", "nhl_rosters_confirmed",
                         "nhl_1p_no_score_packet", "nhl_1p_warm", "nhl_fact_hits", "nhl_1p_fact_hits",
                         "nhl_facts_kept", "nhl_fact_errors", "nhl_unstamped_box", "nhl_unstamped_detail", "nhl_no_box_pin",
                         "nhl_facts_changed", "nhl_facts_waiting", "nhl_facts_carried", "nhl_finish_ms", "nhl_spare_rows",
                         "nhl_grouped_keys", "nhl_limited_keys", "nhl_unverified_lines", "nhl_unstored_lines"):
                if name in metrics:
                    counts["nhl_pp_" + name.split("_", 1)[1]] = metrics[name]
            if period_count:
                tried = counts["nhl_pp_1p_attempted"] = metrics.get("nhl_1p_attempted", 0)
                # Report only offers skipped at an actual cutoff. A failed
                # identity or an absent ledger is never a time deferral.
                for kind in ("time", "size"):
                    if tried < period_count and metrics.get("history_" + kind + "_deferred"):
                        counts["nhl_pp_1p_" + kind + "_deferred"] = period_count - tried
    except Exception:  # A broken optional history store must never block a fresh offer.
        if college is not None:
            college["cfb_pp_unavailable"] = len(bare)
        if counts is not None:
            counts["nhl_pp_unavailable"] = len(bare)
        # A failed read cannot establish that an earlier match is still valid.
        return finish()
    pending = zip(refs, bare)
    if sport == "nhl" and (spare_periods or any(r.get("_nhl_price_tail") or r.get("_nhl_pp_late") for r in bare)):
        # Spend the remaining bytes on optional games only after all existing entries.
        # Each envelope stays in its original position in out.
        def priority(pair):
            entry, row = pair
            if (row.get("_nhl_period_finish") or row.get("_nhl_full_finish")) and not row.get("source_lock"):
                return 5  # after every ordinary receipt, including compact periods
            if id(row) in spare_periods and not row.get("source_lock") and entry[2] is None:
                return 4
            if row.get("_nhl_pp_late"):
                return 3 if row["offer"]["scope"] == "first_period" else 2
            return int(bool(row.get("_nhl_price_tail")))
        pending = sorted(pending, key=priority)
    for entry, row in pending:
        log = row.get("research_log")
        lock = row.get("source_lock")
        if sport == "nhl" and lock and wire.ts(lock) <= now.timestamp():
            entry[0] = None
            continue
        if row.get("_nhl_period_finish") or row.get("_nhl_full_finish"):
            if not lock:
                receipt = sealed_pinned.get(id(row))
                if receipt and receipt[0][3] is log and entry[2] is None and receipt[1] <= room:
                    entry[2] = receipt[0]
                    room -= receipt[1]
                continue
            log = None  # an earlier sibling lock discovered after the turn wins
        spare = False
        if not log and not lock:
            # Only this worker's newly verified, otherwise bare 1P quotes.
            # Never replace a lock, an existing log or its evidence clock.
            if entry[2] is not None or id(row) not in spare_periods:
                continue
            if room < 200 or time.monotonic() >= seal_until:
                break  # all remaining entries are optional compact periods
            log = spare_periods[id(row)]
            spare = True
        if log and any(log.get(k) for k in excluded):
            log = None
        if not log and not lock:
            continue
        checked = member._iso(now)
        stamp = wire.digest([sport, at, entry[0], checked, lock, log])
        extra = [stamp, checked, lock, log]
        if sport == "nhl":
            # The original envelope (including any known earlier lock) has
            # already been charged. Replacing it costs only the difference.
            size = _size(extra) - _size(entry[2])
            if size > room and lock and log:
                extra = [wire.digest([sport, at, entry[0], checked, lock, None]), checked, lock, None]
                size = _size(extra) - _size(entry[2])
        else:
            size = len(_encode(extra)) + 5
        if spare:
            sealed_at = time.monotonic()
            if sealed_at >= seal_until:
                break
        if size + reserve <= room:
            entry[2] = extra
            room -= size
            if spare and sealed_at >= deadline and counts is not None:
                # Count worker joins only. A later quote can expire or change.
                key = "nhl_pp_1p_finish_logs"
                counts[key] = counts.get(key, 0) + 1
        elif lock:
            entry[0] = None  # never drop an earlier lock to fit an optional market
    if sealed_goalies:
        # No earlier turn, cache slot, clock or wire reservation. All
        # ordinary receipts, locks and the verified periods took priority.
        by_row = {id(row): (extra, size) for row, extra, size in sealed_goalies}
        for entry, row in zip(refs, bare):
            if id(row) not in by_row or not entry[0] or entry[2] is not None or row.get("source_lock"):
                continue
            extra, size = by_row[id(row)]
            if size <= room:
                entry[2] = extra
                room -= size
    final = finish()
    if columns:
        n = periods = 0
        affected = {r["offer"]["event_id"] for r in bare if r.get("source_lock")}
        for entry, extra, size, row, proof in columns:
            if (entry[0] and entry[2] is None and size <= room and row["offer"]["event_id"] not in affected
                    and not row.get("_nhl_attempted") and not row.get("research_log")):
                entry[2] = extra
                room -= size
                n += 1
                periods += extra[3]["scope"] == "first_period"
                if extra[3]["scope"] == "full_game" and "_nhl_full_proofs" in metrics:
                    metrics["_nhl_full_proofs"][row["offer"]["offer_id"]] = proof
        if counts is not None:
            counts["nhl_pp_column_logs"] = n
            counts["nhl_pp_1p_attempted"] = min(period_count, counts["nhl_pp_1p_attempted"] + periods)
            for name, recovered in (("nhl_pp_1p_time_deferred", periods), ("nhl_pp_time_deferred", n)):
                if name in counts:
                    counts[name] = max(0, counts[name] - recovered)
    # A fresh join is authoritative, including missing, revised and void data.
    if college is not None:
        college["cfb_pp_logs"] = sum(bool(e[0] and e[2] and e[2][3]) for e in refs)
    if counts is not None:
        counts["nhl_pp_logs"] = sum(bool(e[0] and e[2] and e[2][3]) for e in refs)
        if period_count:
            counts["nhl_pp_1p_logs"] = sum(bool(e[0] and e[2] and e[2][3]) for e, r in zip(refs, bare)
                                            if r.get("price_ladder_only"))
    return [r for r in final if r[0] is not None]


def _nhl_base(doc):
    # The worker is the only owner. No other extension runs between the
    # initial measurement and the pending publisher. Reject any replacement
    # of a base field or row, including a same-length reorder.
    fields = tuple((k, id(v)) for k, v in doc.items() if k not in ("research_prices", "pp_period_prices"))
    return fields, tuple((id(row), len(row)) for row in doc["rows"])


def attach(doc, sources, now, max_bytes, *, directory=None, seconds=0.0, previous=None, max_rows=7000, locks_from=None,
           nhl_handoff=None, cfb_pages=None, nhl_publish=None, nhl_pages=None, base_size=None, nhl_pending=None, cbb_pending=None,
           nhl_spare_until=None, nhl_named=None):
    """Spend only the remaining room, after primary quotes and their histories."""
    doc.pop("pp_period_prices", None)
    if not sources and not (previous or {}).get("research_prices"):
        return
    try:
        started = time.monotonic()
        turn = 3.0
        if (doc["sport"] == "nhl" and directory is not None and previous is None and nhl_spare_until is not None
                and os.getenv("SPORTS_NHL_PP_LONG_0101", "1") == "1"):
            # nhl-long-0101: live 2027-01-01 20:03Z the pass used .47 s of processor time in its 3 s (the rest was waiting for the
            # throttled processor) and left 217 of 1,401 quotes without their games, every time the same ones. Twice as long when
            # the worker has the room: nine seconds stay for its publication, four of the shared form window for the other sports.
            turn = max(turn, min(6.0, seconds - 9.0, nhl_spare_until - started - 4.0))
        deadline = started + max(0.0, min(seconds, turn))
        # Leave at least three seconds of the caller's remaining budget for
        # closing, serializing and publishing. The sealed finish clock is
        # independent of the worker's optional disk-wait allowance.
        nhl_finish = min(deadline + 1.25, started + seconds - 3.0) if seconds > 6 and doc["sport"] == "nhl" else None
        if nhl_spare_until is not None:
            nhl_spare_until = min(nhl_spare_until, started + seconds - 3.0, started + 8.0)
        available = max_bytes - (base_size or _size)(doc)
        # Only the worker owns this document. During this call the price pass
        # reads the base rows and changes only counts and the two new fields.
        # Consume the measurement in this scope, never on a later refresh.
        measure = (nhl_publish is not None and doc["sport"] == "nhl" and previous is None
                   and "research_prices" not in doc and isinstance(doc.get("counts"), dict))
        if measure:
            base = _nhl_base(doc)
            before = _size(doc["counts"])
            blocks = 0
        if (nhl_spare_until is not None and
                (available < wire.MAX_WIRE + 16_384 or
                 not _nhl_size_room(available, nhl_pending, measure, {}, doc, now))):
            nhl_spare_until = None  # keep every pending primary row ahead of optional PP reads
        room = min(wire.MAX_WIRE, available - 1024)
        result = {}
        for app in (wire.UD, wire.PP):
            old = (previous or {}).get("research_prices", {}).get(app)
            if app == wire.PP and doc["sport"] == "nhl" and old and old.get("size_tail_1p") is True:
                previous = _nhl_rebase(doc, previous, old, available, room)
                old = previous["research_prices"][app]
            block = sources.get(app, old)
            feed = doc["feeds"].get(app) or {}
            if (not block or not wire.enabled(app) or block["platform"] != app
                    or block["sport"] != doc["sport"] or feed.get("state") != "ok"
                    or wire.ts(block["seen"]) != wire.ts(feed["at"])
                    or not 0 <= now.timestamp() - wire.ts(block["seen"]) < wire.LIFE):
                continue
            if (app == wire.PP and doc["sport"] == "nhl" and app in sources and directory is not None
                    and block.get("other") == [] and os.getenv("SPORTS_NHL_PP_FACTS_1227", "1") == "1"):
                from . import nhl_pp_facts
                nhl_pp_facts.retire(directory)
            if (app == wire.PP and doc["sport"] == "cfb" and app in sources and directory is not None
                    and isinstance(block.get("other"), list) and len(block["other"]) < 400
                    and os.getenv("SPORTS_CFB_PP_FACTS_1228", "1") == "1"):
                from . import cfb_pp_facts
                cfb_pp_facts.retire(directory)
            if app == wire.PP and doc["sport"] in wire.PERIOD_SCOPE and wire.periods_on():
                report = wire.period_counts(block.get("period"))
                if report and available > 384:
                    doc["pp_period_prices"] = dict(report, seen=block["seen"], sent=0)
            if room < 300:
                continue
            main = {}
            for row in doc["rows"]:
                o = row["offer"]
                if o["platform"] != app:
                    continue
                data = block["main"].get(row["row_id"])
                if data and wire.public(data, o, now.timestamp(), wire.ts(o["start"])):
                    main[row["row_id"]] = data
            current = dict(sport=doc["sport"], platform=app, seen=block["seen"], main=main, other=[])
            if app == wire.PP and "pp_period_prices" in doc:
                current["period"] = wire.period_counts(doc["pp_period_prices"])
            issuer = locks_from or previous                  # the worker's own document; None = this is the worker
            issued = ((issuer or {}).get("research_prices") or {}).get(app)
            life, held, watched = wire.ANALYSIS_LIFE, {}, ((), None)
            if app == wire.PP and doc["sport"] == "nhl" and wire.proof_on():
                life = wire.proof_life(issued) if issuer else wire.PROOF_LIFE
                if life > wire.ANALYSIS_LIFE:
                    current["nhl_1p_life"] = life            # what the pass stamped, never more
                    if issuer and app in sources:
                        watched = _watch("nhl", issuer, block)
            spare = room - len(_encode(current)) - 100
            if spare < 0:
                continue
            if app == wire.PP and block.get("other") and spare > 500:
                if app not in sources:
                    current["other"] = list(wire.groups(doc["sport"],block["other"]))
                    if doc["sport"] == "cbb" and not cbb_double_prices_on():
                        pos = wire.OFFER.index("stat")
                        current["other"] = [item for item in current["other"] if item[0][pos] not in CBB_PRICE_ONLY]
                else:
                    current["other"] = _extras(doc, block, spare, now, previous, directory, deadline,
                                               max_rows, locks_from or previous, nhl_handoff, cfb_pages, nhl_finish, nhl_pages,
                                               **({"nhl_size_room": lambda: _nhl_size_room(available, nhl_pending, measure, current, doc, now)}
                                                  if doc["sport"] == "nhl" else {}),
                                               **({"life": life, "held": held, "watched": watched,
                                                   "nhl_period_room": available >= wire.MAX_WIRE + 1024 * 1024}
                                                  if life > wire.ANALYSIS_LIFE else {}),
                                               **({"nhl_goalie_room": lambda: _nhl_size_room(available, nhl_pending, measure, {}, doc, now),
                                                   "nhl_spare_until": nhl_spare_until, "nhl_named": nhl_named}
                                                  if doc["sport"] == "nhl" and directory is not None and previous is None else {}),
                                               **({"cbb_pending": (available, cbb_pending)}
                                                  if doc["sport"] == "cbb" and cbb_pending is not None
                                                  and seconds >= 6 and previous is None else {}))
                    if current.get("size_tail_1p") and not doc["counts"].get("nhl_pp_1p_logs"):
                        current.pop("size_tail_1p")
                    if held:
                        current["nhl_1p_held"] = held
            block_bytes = len(_encode(current))
            size = block_bytes + 32
            panel_cost = 0
            if app == wire.PP and doc["sport"] == "cfb" and block.get("cfb_fantasy_prices") and size < room:
                from . import cfb_price_panel
                panel_cost = cfb_price_panel.attach(block, current, doc, locks_from or previous, now.timestamp(), room-size)
                size += panel_cost
            if size <= room and (main or current["other"] or panel_cost):
                result[app] = current
                room -= size
                if measure:
                    # Actual compact key, colon, block and comma. The 32
                    # bytes above are a reservation, not part of the wire.
                    blocks += _size(app) + 2 + block_bytes
                if app == wire.PP and "pp_period_prices" in doc:
                    detail = doc["pp_period_prices"]
                    scope = wire.PERIOD_SCOPE[doc["sport"]]
                    detail["sent"] = sum(len(lines[1]) for compact,lines,_ in current["other"]
                                         if compact[wire.OFFER.index("scope")] == scope)
        if result:
            doc["research_prices"] = result
        if (doc["sport"] == "nhl" and "counts" in doc and available >= 1024
                and (directory is not None or previous or "nhl_pp_logs" in doc["counts"])):
            # The worker counts its own join. This response may carry a newer,
            # narrower ladder, or lose histories at a lock, expiry or byte cap.
            sent = first = 0
            scope_index = wire.OFFER.index("scope")
            for compact, _, proof in result.get(wire.PP, {}).get("other", ()):
                if isinstance(proof, list) and len(proof) == 4 and proof[3]:
                    sent += 1
                    first += compact[scope_index] == "first_period"
            late = len(result.get(wire.PP, {}).get("nhl_1p_held", ()))
            sent, first = sent + late, first + late
            doc["counts"].update(nhl_pp_sent_logs=sent, nhl_pp_1p_sent_logs=first)
        if measure:
            used = max_bytes - available - before
            if result:
                # New outer field, colon, braces and one fewer inner comma.
                used += _size("research_prices") + 3 + blocks
    except ERRORS:
        return
    if measure:
        # Never export a reusable byte count. The synchronous worker may
        # consume it once, before it writes a single optional log.
        def consume(board):
            nonlocal used
            size, used = used, None
            if (size is None or board is not doc or _nhl_base(doc) != base
                    or ("research_prices" in doc) != bool(result)
                    or (result and doc["research_prices"] is not result)):
                return None
            if "pp_period_prices" in doc:
                size += _size("pp_period_prices") + 2 + _size(doc["pp_period_prices"])
            return size + _size(doc["counts"])
        try:
            nhl_publish(consume)
        finally:
            used = None
