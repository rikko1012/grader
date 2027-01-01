"""A last, bounded pass over already loaded NHL box and scoring pairs."""
from time import process_time

from offer_contracts import new_sports_prices as wire, nhl_full, nhl_period
from . import identity, nhl_pp_facts, nhl_pp_keep, nhl_pp_relay, splits, store

SWITCH = "SPORTS_NHL_PP_PAIRS_0101"
LIMIT = 32
SECONDS = .060


def _page(history, path, primary, held, at, period):
    # Both independent transactions must already exist. No pin=True, SQL,
    # new snapshot, partial player or stale primary page on either source.
    if not primary or not primary[0] or primary[1] != at or not held or held.stamp != wire.digest(primary[0]):
        return
    view = history.nhl_fact_source(path, at)
    if not view or view[0] != primary[0] or not view[2]():
        return
    resident = history.resident_nhl(path, at)
    if not resident:
        return

    def get(pid):
        if pid not in resident or not view[2]():
            return
        if pid in primary[2]:
            packed = primary[2][pid]
            return store._unpack(packed) if 0 < len(packed) <= 40 else None
        return history.warm_nhl(path, pid, as_of=at, period=period)

    return get, view[2]


def _games(o, proof, boxes, facts, at, before, period):
    pid, eid, now = proof["player_id"], proof["event_id"], wire.ts(at)
    if not nhl_pp_relay._skater(boxes, pid, now, before):
        return
    base = {b["event_id"]: b for b in boxes}
    if len(base) != len(boxes) or eid in base:
        return
    seen = {eid}
    for f in facts:
        key, ctx = f["event_id"], f["context"]
        if (key in seen or f["source"] != "nhl" or f["sport"] != "nhl" or f["player_id"] != pid
                or not nhl_period.OFFICIAL.fullmatch(key) or f["scope"] != splits.SCOPE
                or ctx.get("completed") is not True or ctx.get("did_not_play") or ctx.get("participation") == "did_not_play"
                or not wire.ts(f["start"]) < before
                or not wire.ts(f["start"]) < wire.ts(f["observed_at"]) <= wire.ts(f["known_at"]) <= now):
            return
        seen.add(key)
    # The ordinary scorer binds the exact box revision, teams, date and
    # split packet. Missing, void or contradictory evidence never means zero.
    got = splits.games("nhl", o, proof, boxes, facts, at, pp_research=period)
    if not got:
        return
    games = [[g["event_id"], g["start"], g["opponent"], g["value"]] for g in got[:20]]
    log = dict(player_id=pid, event_id=eid, stat=o["stat"], scope=o["scope"], games=games, verified_splits=True)
    if period:
        evidence = nhl_period.target(o, proof, at)
        if not evidence:
            return
        log["nhl_1p"] = [nhl_period.seal(o, log, at, evidence), evidence]
        if nhl_period.checked(o, log, at):
            return log
    elif nhl_full.eligible(o, log, before, both=wire.mask(o) == 3):
        for key, _, _, value in games:
            s = base[key]["stats"]
            if (not all(splits.whole(s.get(k)) for k in ("goals", "assists", "pp_goals", "points"))
                    or s["goals"] + s["assists"] != s["points"] or not 0 <= s["pp_goals"] <= s["goals"]
                    or not s["pp_goals"] <= value <= s["pp_goals"] + s["assists"]):
                return
        return log


def batch(inputs, history, path, primary_boxes, primary_split, refs, rows, previous, seen, checked, stop, clock, receipt, cpu_end):
    """After ordinary columns and box-only additions, inside the same finish and CPU limits."""
    end = min(stop - .005, clock() + SECONDS)

    def late():
        return clock() >= end or process_time() >= cpu_end

    reader, pins, waited, tail, events, players, memo = inputs
    now, before = wire.ts(checked), wire.ts(seen)
    if (late() or len(rows) != len(refs) or reader.at != checked or reader.hits < 400
            or not 0 <= now - before < wire.LIFE or not reader.seen <= before < reader.seen + nhl_pp_keep.LIFE
            or not waited or not pins or len(pins) != 2 or not all(pin() for pin in pins)):
        return []
    box = _page(history, path, primary_boxes, reader.box, checked, False)
    detail = _page(history, path.parent / "splits" / "history.db", primary_split, reader.rink, checked, True)
    if not box or not detail or late():
        return []
    done = {id(row) for _, _, _, row, _ in previous}
    locked, ids, full, periods = set(), set(), [], []
    for i, (entry, row) in enumerate(zip(refs, rows)):
        if i % 32 == 0 and late():
            return []
        o = row["offer"]
        if row.get("source_lock") or (entry[2] and entry[2][2]):
            locked.add(o["event_id"])
        if o["offer_id"] in ids:
            return []
        ids.add(o["offer_id"])
        if (id(row) in done or id(row) in tail or entry[2] is not None or not entry[0]
                or row.get("_nhl_attempted") or "forecast" in row or row.get("link") or row.get("research_log")
                or o["player_id"] == "nhl:prizepicks:294902" or o["observed_at"] != seen):
            continue
        if row.get("price_ladder_only") is True and o["scope"] == "first_period" and o["stat"] == "goals":
            periods.append((entry, row, True))
        elif not row.get("price_ladder_only") and o["scope"] == "full_game" and o["stat"] == "power_play_points":
            full.append((entry, row, False))
        if len(full) + len(periods) > LIMIT:
            return []
    out = []
    for entry, row, period in full + periods:
        if late():
            break
        try:
            o = row["offer"]
            if (o["event_id"] in locked or not wire.valid(o) or now >= wire.ts(o["start"])
                    or o["sport"] != "nhl" or o["platform"] != wire.PP or o["variant"] not in ("goblin", "demon")
                    or entry[0] != wire.pack(o) or row["_ladder_key"] != wire.digest([entry[0], entry[1][1]])
                    or not wire.public(entry[1], o, now, min(before + wire.LIFE, wire.ts(o["start"])))):
                continue
            proof = identity.resolve(o, events, players, now=checked, memo=memo)
            if late() or not nhl_pp_relay._valid(o, proof, checked):
                continue
            boxes = box[0](proof["player_id"])
            if late() or not boxes or len(boxes) > 40:
                continue
            facts = detail[0](proof["player_id"])
            if late() or not facts or len(facts) > 40:
                continue
            log = _games(o, proof, boxes, facts, checked, before, period)
            if late() or not log:
                continue
            extra, cost = receipt("nhl", seen, entry[0], checked, log)
            if not late():
                out.append((entry, extra, cost, row, proof))
        except nhl_pp_facts.BAD:
            continue
    if (not box[1]() or not detail[1]() or not all(pin() for pin in pins)
            or clock() >= stop or process_time() >= cpu_end):
        return []
    for _, _, _, row, _ in out:
        waited.had.add(row["_ladder_key"][:16])
    return out
