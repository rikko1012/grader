"""Finish small batches of new PP skater lines using already loaded games.

The ordinary full and period readers, comparisons and pinned columns keep
their turns. Only use exact current box pages under the worker's existing
finish clock. No archive lookup, forecast, old offer or changed identity.
"""
from time import process_time

from offer_contracts import new_sports_prices as wire, nhl_full, nhl_period
from . import identity, nhl_pp_facts, nhl_pp_keep, research, store

SWITCH = "SPORTS_NHL_PP_RELAY_0101"
STATS = frozenset(("goals", "points", "assists"))
LIMIT = 399
SECONDS = .125


def _valid(o, proof, checked):
    link = proof["proof"]
    evidence = [proof["role"], proof["team_id"], proof["opponent_id"], proof["source_start"],
                link["event_observed_at"], link["player_observed_at"]]
    return (proof.get("resolved") is True and proof.get("checked_at") == checked
            and proof.get("source") == proof.get("sport") == "nhl"
            and nhl_period.PROVIDER.fullmatch(o["event_id"]) and nhl_period.PROVIDER.fullmatch(o["player_id"])
            and link["provider_event_id"] == o["event_id"] and link["provider_player_id"] == o["player_id"]
            and not link.get("roster_basis") and not link.get("delayed_slot")
            and nhl_period._valid(o, proof["event_id"], proof["player_id"], evidence, wire.ts(checked)))


def _skater(rows, player, now, before):
    for row in rows:
        ctx = row["context"]
        if (row["sport"] != "nhl" or row["source"] != "nhl" or row["player_id"] != player
                or row["scope"] != "full_game" or not nhl_period.OFFICIAL.fullmatch(row["event_id"])
                or str(row["team"]) == str(row["opponent"])
                or not all(nhl_period.NUMBER.fullmatch(str(row[k])) for k in ("team", "opponent"))
                or ctx.get("role") != "skater" or ctx.get("position") == "G"
                or ctx.get("completed") is not True or ctx.get("did_not_play")
                or ctx.get("participation") == "did_not_play"
                or not wire.ts(row["start"]) < before
                or not wire.ts(row["start"]) < wire.ts(row["observed_at"]) <= wire.ts(row["known_at"]) <= now):
            return False
    return bool(rows)


def batch(inputs, history, path, primary, refs, rows, previous, seen, checked, stop, clock, receipt, cpu_end):
    """One call while both sources are still pinned. First two fields are fixed quote bytes."""
    start = clock()
    if start + .025 >= stop or len(rows) != len(refs):
        return []
    end = min(stop - .010, start + SECONDS)

    def late():
        return clock() >= end or process_time() >= cpu_end

    reader, pins, waited, tail, events, players, memo = inputs
    if reader.at != checked or reader.hits < 400 or not pins or not all(pin() for pin in pins):
        return []
    if not reader.seen <= wire.ts(seen) < reader.seen + nhl_pp_keep.LIFE:
        return []
    # bind_nhl consumes the primary map. Its packed page references (not a
    # copy) remain usable only through a matching, still-open wide window.
    if (not primary or not primary[0] or primary[1] != checked
            or not reader.box or reader.box.stamp != wire.digest(primary[0])):
        return []
    facts = history.nhl_fact_source(path, checked)
    if not facts or facts[0] != primary[0] or not facts[2]():
        return []
    resident = history.resident_nhl(path, checked)
    if not resident:
        return []
    done = {id(r) for _, _, _, r, _ in previous}
    locked, seen_ids, pending = set(), set(), []
    now, before = wire.ts(checked), wire.ts(seen)
    if not 0 <= now - before < wire.LIFE:
        return []
    for i, (entry, row) in enumerate(zip(refs, rows)):
        if i % 32 == 0 and late():
            return []
        o = row["offer"]
        if row.get("source_lock") or (entry[2] and entry[2][2]):
            locked.add(o["event_id"])
        if o["offer_id"] in seen_ids:
            return []
        seen_ids.add(o["offer_id"])
        if (id(row) in done or id(row) in tail or entry[2] is not None or not entry[0]
                or row.get("_nhl_attempted") or "forecast" in row or row.get("link")
                or row.get("research_log") or row.get("price_ladder_only") or o["scope"] != "full_game"
                or o["stat"] not in STATS or o["variant"] not in ("goblin", "demon")
                or o["player_id"] == "nhl:prizepicks:294902" or o["observed_at"] != seen):
            continue
        pending.append((entry, row))
        if len(pending) > LIMIT:
            return []
    produce = research.nhl_price_reader()
    out = []
    last_pid, boxes = None, None
    for entry, row in pending:
        if late():
            break
        try:
            o = row["offer"]
            if (o["event_id"] in locked or not wire.valid(o) or now >= wire.ts(o["start"])
                    or entry[0] != wire.pack(o) or row["_ladder_key"] != wire.digest([entry[0], entry[1][1]])
                    or not wire.public(entry[1], o, now, min(before + wire.LIFE, wire.ts(o["start"])))):
                continue
            proof = identity.resolve(o, events, players, now=checked, memo=memo)
            if late():
                break
            if not _valid(o, proof, checked):
                continue
            player = proof["player_id"]
            if player != last_pid:
                if player not in resident:
                    continue
                if player in primary[2] and not 0 < len(primary[2][player]) <= 40:
                    continue
                page = (store._unpack(primary[2][player]) if player in primary[2]
                        else history.warm_nhl(path, player, as_of=checked))
                if late():
                    break
                boxes = page if page and len(page) <= 40 and _skater(page, player, now, before) else None
                last_pid = player
            if not boxes or late():
                continue
            got = produce(boxes, o, proof, checked)
            if late():
                break
            games = [[g["event_id"], g["start"], g["opponent"], g["value"]] for g in got[:20]]
            log = dict(event_id=proof["event_id"], player_id=player, stat=o["stat"], scope=o["scope"], games=games)
            if (any(g["event_id"] == proof["event_id"] for g in got)
                    or not nhl_full.eligible(o, log, before, both=wire.mask(o) == 3)):
                continue
            if late():
                break
            extra, cost = receipt("nhl", seen, entry[0], checked, log)
            if not late():
                out.append((entry, extra, cost, row, proof))
        except nhl_pp_facts.BAD:
            continue
    if (not facts[2]() or not all(pin() for pin in pins) or not history.resident_nhl(path, checked)
            or clock() >= stop or process_time() >= cpu_end):
        return []
    for _, _, _, row, _ in out:
        waited.had.add(row["_ladder_key"][:16])
    return out
