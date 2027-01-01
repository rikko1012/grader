"""A short hockey pass may leave an entire fixture unvisited.

Group the untouched columns by validated skater frame. Resolve each current
provider identity, compare the binding and extract only exact values from
the two open, pinned sources. Never replay a previous quote, old roster,
forecast or receipt. One source check per batch, plus both pins and the
clock before returning. The ordinary pass has already applied its locks.
"""
from collections import defaultdict
import os

from offer_contracts import new_sports_prices as wire, nhl_period
from . import identity, nhl_pp_facts, nhl_pp_keep, nhl_pp_turns, splits

BAD = nhl_pp_facts.BAD
MAX_FRAMES = 400
MAX_COLUMNS = 1800
MIN_PENDING = 200
SMALL_PENDING = 128


def prefix(ordered, offset, reader, tail):
    """The first uncached skater keeps priority over every later column."""
    eligible = set()
    for i in range(offset, min(offset + MAX_COLUMNS, len(ordered))):
        row = ordered[i]
        if (row.get("source_lock") or row.get("_ladder_key") not in reader.ready
                or id(row) in tail or row.get("_nhl_attempted") or row.get("research_log")
                or "forecast" in row or row.get("link")):
            break
        eligible.add(id(row))
    return eligible if len(eligible) >= MIN_PENDING else None


def remaining(reader, waited, tail, events, players, memo):
    # Keep no reader, connection or callable past this history_batch.
    if (not isinstance(reader, nhl_pp_keep.Kept) or not reader.sound
            or not reader.fast or not reader.rink or not reader.box
            or not reader.pinned or len(reader.ready) < 400 or not waited
            or not 0 <= wire.ts(reader.at) - reader.seen < nhl_pp_keep.LIFE):
        return
    return reader, reader.pinned, waited, tail, events, players, memo


def _current(row, proof, frame, key, now):
    o = row["offer"]
    period = o["scope"] == "first_period"
    if (o["sport"] != "nhl" or o["platform"] != wire.PP or not wire.valid(o)
            or o["player_id"] == "nhl:prizepicks:294902" or o["role"] not in nhl_period.ROLES
            or not nhl_period.PROVIDER.fullmatch(o["event_id"])
            or not nhl_period.PROVIDER.fullmatch(o["player_id"])
            or proof.get("checked_at") != now or proof.get("source") != "nhl"
            or proof.get("resolved") is not True or proof.get("role") not in nhl_period.ROLES[o["role"]]
            or wire.ts(proof["source_start"]) != wire.ts(o["start"])
            or not wire.ts(o["observed_at"]) <= wire.ts(now) < wire.ts(o["start"])
            or bool(row.get("price_ladder_only")) != period):
        return
    evidence = nhl_period.target(o, proof, now) if period else None
    if period:
        if not evidence:
            return
    elif (o["scope"] != "full_game" or o["stat"] not in nhl_pp_facts.FULL
          or o["variant"] not in ("goblin", "demon")):
        return
    previous, player, _, _, games, offers = frame
    basis = ("event_id", "player_id", "role", "team_id", "opponent_id", "source_start")
    if (player != proof["player_id"] or previous != wire.digest([proof[k] for k in basis])
            or not nhl_period.OFFICIAL.fullmatch(player) or not nhl_period.OFFICIAL.fullmatch(proof["event_id"])
            or not all(nhl_period.NUMBER.fullmatch(str(proof[f])) for f in ("team_id", "opponent_id"))):
        return
    detail, values = offers[key]
    if (detail != (period or bool(splits.supported("nhl", o)))
            or str(proof["team_id"]) == str(proof["opponent_id"]) or any(g[0] == proof["event_id"] for g in games)
            or wire.ts(games[0][1]) >= wire.ts(now)):
        return
    # _block already checked strict sort order, uniqueness and column length.
    played = [[*g, v] for g, v in zip(games, values) if v is not None]
    # The official box store serializes even integer counts as floats.
    # Preserve those bytes, but reject booleans, fractions and non-finite counts.
    if not played or any(type(g[3]) not in ((int,) if detail else (int, float))
                         or not (-200 if o["stat"] == "plus_minus" else 0) <= g[3] <= 200
                         or int(g[3]) != g[3]
                         or not nhl_period.OFFICIAL.fullmatch(g[0]) or not nhl_period.NUMBER.fullmatch(str(g[2])) for g in played):
        return
    log = dict(player_id=player, event_id=proof["event_id"], stat=o["stat"], scope=o["scope"], games=played)
    if detail:
        log["verified_splits"] = True
    if period:
        log["nhl_1p"] = [nhl_period.seal(o, log, now, evidence), evidence]
        if not nhl_period.checked(o, log, now):
            return
    return log


def batch(inputs, refs, rows, seen, checked, stop, clock, size, *, ordinary=False, eligible=None,
          seal_until=None, period_receipt=None):
    """Build optional envelopes only while both files remain pinned.

    The lookup seal admits the batch. Once admitted, each worker can
    spend only the remainder of its original finish and at most 600 ms,
    including discovery. Ordinary calls keep their shorter deadline.
    """
    started = clock()
    if not inputs or started >= stop or ordinary and not eligible:
        return []
    reader, pins, waited, tail, events, players, memo = inputs
    window = seal_until is not None
    if window and started >= seal_until:
        return []
    publish_by = stop
    stop = min(publish_by, (started if window else clock()) + .6)
    collect = min(stop - .015, publish_by - .075)
    if reader.at != checked or not all(pin() for pin in pins) or not reader.seen <= wire.ts(seen) < reader.seen + nhl_pp_keep.LIFE:
        return []
    grouped, touched, locked = defaultdict(list), set(), set()
    for i, (entry, row) in enumerate(zip(refs, rows)):
        if i % 64 == 0 and clock() >= stop:
            return []
        o = row["offer"]
        if row.get("source_lock") or (entry[2] and entry[2][2]):
            locked.add(o["event_id"])
        if eligible is not None and id(row) not in eligible:
            continue
        key = row["_ladder_key"]
        if (id(row) in tail or entry[2] is not None or row.get("_nhl_attempted") or "forecast" in row
                or row.get("research_log") or row.get("link") or o["observed_at"] != seen):
            continue
        if (fact := reader.ready.get(key)) is None:
            continue
        if key in touched:
            return []
        touched.add(key)
        grouped[fact[1]].append((entry, row, key))
    if len(touched) > MAX_COLUMNS:
        return []
    if len(touched) < MIN_PENDING:
        # A productive small first-period finish can still leave fewer
        # than 200 skater markets untouched. Use the existing column clock
        # only for those periods after an actual pinned finish. Never
        # reduce the ordinary prefix or admit a full-game or cold turn.
        if (ordinary or eligible is not None or not touched
                or not reader.periods_only or not reader.group_periods or reader.early_full
                or reader.first < SMALL_PENDING or reader.late_left is None or reader.late_left >= 400
                or any(not row.get("price_ladder_only") or window and row["offer"]["scope"] != "first_period"
                       for group in grouped.values() for _, row, _ in group)):
            return []
        periods = sum(bool(row.get("price_ladder_only")) for row in rows)
        if periods < 400:
            if len(touched) < SMALL_PENDING or os.getenv("SPORTS_NHL_PP_SMALL_COLUMNS_1231", "1") != "1":
                return []
        else:
            # Keep the established 75% path. Below that, require the entire
            # remainder to be untouched and pinned, with at least half of
            # the period slate already verified. No missing lookup retries.
            if (not window or reader.hits - reader.first < 400
                    or len(grouped) > reader.late_left
                    or os.getenv("SPORTS_NHL_PP_PERIOD_TAIL_1231", "1") != "1"
                    or (reader.first * 4 < periods * 3
                        and (reader.first * 2 < periods or reader.first + len(touched) != periods))):
                return []
    # Only confirmed skater frames are here. Match the ordinary ready
    # queue's near-start priority, then rotate the oldest turns first.
    starts = {}
    def later(o):
        if not window:
            return False  # Legacy oldest-first ordering on rollback.
        stamp = o["start"]
        if stamp not in starts:
            starts[stamp] = wire.ts(stamp) - waited.at > nhl_pp_turns.SOON
        return starts[stamp]

    def priority(i):
        return min((bool(ordinary and r.get("price_ladder_only")), later(r["offer"]),
                    waited.last.get(k[:16], waited.at))
                   for _, r, k in grouped[i])
    out = []
    frames = MAX_FRAMES
    if reader.late_left is not None and not reader.periods_only:
        # Do not restart the worker's 400-turn allowance on a mixed slate.
        # Multiple exact markets can share a single verified skater frame.
        frames = max(0, min(frames, reader.late_left))
    for index in sorted(grouped, key=priority)[:frames]:
        if clock() >= collect:
            break
        try:
            frame = nhl_pp_keep._block(reader.lines[index])
        except BAD:
            continue
        for entry, row, key in grouped[index]:
            if clock() >= collect:
                break
            try:
                o = row["offer"]
                if (o["event_id"] in locked or not entry[0] or entry[0] != wire.pack(o)
                        or key != wire.digest([entry[0], entry[1][1]])):
                    continue
                proof = identity.resolve(o, events, players, now=checked, memo=memo)
                if window and clock() >= collect:
                    break
                log = _current(row, proof, frame, key, checked)
                if window and clock() >= collect:
                    break
                if not log:
                    continue
                if ordinary and o["scope"] == "full_game":
                    # Still inside the original deadline. Apply the same
                    # current full-game estimate as the ordinary reader.
                    # A late column is history only, even for full games.
                    import history_point
                    point = history_point.estimate(((g[0], g[1], g[3]) for g in log["games"]),
                                                   proof["event_id"], before=checked)
                    if point:
                        log["point"] = point
                    if window and clock() >= collect:
                        break
                if period_receipt is not None and not reader.early_full and o["scope"] == "first_period":
                    extra, cost = period_receipt("nhl", seen, entry[0], checked, log)
                else:
                    extra = [wire.digest(["nhl", seen, entry[0], checked, None, log]), checked, None, log]
                    cost = size(extra) - size(None)
                if clock() < collect:
                    out.append((entry, extra, cost, row, proof))
            except BAD:
                continue
    # A scheduling pause can straddle the local CPU-saving cutoff. Entries
    # appended above were completed before collect. Seal that prefix only
    # while both files still match and the original worker budget is open.
    if not all(pin() for pin in pins) or clock() >= publish_by:
        return []
    for _, _, _, row, _ in out:
        waited.had.add(row["_ladder_key"][:16])
    return out
