"""Bounded precomputed game logs for current offers awaiting a model receipt."""

import json
import os
import sqlite3
import time
from functools import lru_cache
from itertools import chain, groupby
from time import process_time

from offer_contracts import nhl_period, pp_final
from price_contracts.nhl_clubs import _NHL_SHORT
from . import discover, identity, research, settle, store


def _history_tags(events):
    """Only the provider's own tag, never a book alias, city, mascot or fuzzy name."""
    owners, by_event = {}, {}
    for e in events:
        for team in e.get("teams", []):
            tag = team.get("history_tag")
            if not tag or team.get("id") is None:
                continue
            tid = str(team["id"])
            owners.setdefault(tag, set()).add(tid)
            by_event[(e["id"], tid)] = tag
    return {k: v for k, v in by_event.items() if len(owners[v]) == 1}


def _against(game, proof, tags):
    """Provider ids win. Old ESPN and VLR observations contained only team tags."""
    opp = proof.get("opponent_id")
    if opp is None or str(opp) == str(proof.get("team_id")):
        return False
    context = game.get("context") or {}
    contexts = context.get("map_contexts") or [context]
    if any(c.get("opponent_id") is not None for c in contexts):
        return all(str(c.get("opponent_id")) == str(opp) for c in contexts)
    if proof.get("source") in ("espn", "vlr"):
        tag = tags.get((proof["event_id"], str(opp)))
        return bool(tag and tag == game.get("opponent"))
    return str(game.get("opponent")) == str(opp)


def _vlr_research(o, events, players, as_of):
    """A unique roster may establish *player history* when book and VLR clocks differ.

    Never issue this as a forecast or settlement proof. Both sources must still be
    pregame. Full names on both sides, a complete 5v5, exact player, and one
    possible pairing are required even if just one book side has lines.
    """
    key = identity.key
    pair = {key(o.get("team_name")), key(o.get("opponent_name"))}
    if (o.get("sport") != "valorant" or o.get("platform") != "underdog" or "" in pair
            or len(pair) != 2 or len(o.get("teams", [])) != 2):
        return None
    at, start = identity.instant(as_of), identity.instant(o["start"])
    matching = []
    for event in events:
        if event.get("source") != "vlr" or event.get("sport") != "valorant":
            continue
        names = {key((t.get("aliases") or [""])[0]) for t in event.get("teams", [])}
        if names == pair and abs((identity.instant(event["start"])-start).total_seconds()) <= 86400:
            matching.append(event)
    if len(matching) != 1:
        return None
    e = matching[0]
    source = identity.instant(e["start"])
    if not (at < min(start, source) and 900 < abs((start-source).total_seconds()) <= 7200):
        return None
    current = [p for p in players if p.get("sport") == "valorant" and p.get("event_id") == e["id"]
               and 0 <= (at-identity.instant(p["observed_at"])).total_seconds() <= 21600]
    if (len(current) != 10 or len({p["id"] for p in current}) != 10
            or any(sum(p["team_id"] == t["id"] for p in current) != 5 for t in e["teams"])):
        return None
    result = identity.resolve(o, events, current, now=as_of, start_tolerance_s=7200)
    if not result["resolved"] or result["event_id"] != e["id"]:
        return None
    return {k: result[k] for k in ("event_id","player_id","team_id","opponent_id","source","source_start")}


def _nhl_earlier_start(o, events, as_of):
    """An official puck drop can close a price even after player resolution stops.

    Use exact opponent pairs within the resolver's time tolerance. This cannot
    authorize a quote, bind a player or supply any history or grade.
    """
    tags = {identity.key(o.get(k)) for k in ("team", "opponent")} - {""}
    if len(tags) != 2:
        return
    found = {}
    for e in events:
        if (not isinstance(e, dict) or e.get("sport") != "nhl" or e.get("source") != "nhl"
                or not nhl_period.OFFICIAL.fullmatch(str(e.get("id") or "")) or len(e.get("teams") or ()) != 2):
            continue
        try:
            if (not 0 <= (identity.instant(as_of) - identity.instant(e["observed_at"])).total_seconds() <= 21600
                    or abs((identity.instant(o["start"]) - identity.instant(e["start"])).total_seconds()) > 900):
                continue
            sides = []
            for club in e["teams"]:
                aliases = identity.team_keys(e, club)
                if str(club["id"]) == "1" and "njd" in aliases:
                    aliases.add("nj")
                sides.append(aliases & tags)
            if (all(len(s) == 1 for s in sides) and sides[0] != sides[1]
                    and str(e["teams"][0]["id"]) != str(e["teams"][1]["id"])):
                found[e["id"], e["start"]] = e["start"]
        except (ValueError, AttributeError, KeyError, TypeError):
            continue
    if len(found) == 1:
        start = next(iter(found.values()))
        if identity.instant(start) < identity.instant(o["start"]):
            return start


def _nhl_order(ordered):
    """Group current history reads only. Each offer must still resolve independently."""
    first = {}
    def position(item):
        index, row = item
        if "forecast" in row or (row.get("price_ladder_only") and row["offer"].get("scope") == "first_period"):
            return index
        hint = row.get("link") or {}
        player, event, start = hint.get("player_id"), hint.get("event_id"), row["offer"].get("start")
        if not (isinstance(player, str) and player.startswith("nhl:nhl:")
                and isinstance(event, str) and event.startswith("nhl:nhl:") and isinstance(start, str)):
            return index
        return first.setdefault((event, player, start), index)
    return [row for _, row in sorted(enumerate(ordered), key=position)]


def _nhl_read_group(row):
    """Use the existing group or, for unlinked rows, the provider's own skater."""
    hint, o = row.get("link") or {}, row["offer"]
    pid, eid = hint.get("player_id"), hint.get("event_id")
    if (isinstance(pid, str) and pid.startswith("nhl:nhl:")
            and isinstance(eid, str) and eid.startswith("nhl:nhl:")):
        return pid, eid, o.get("start")
    return None, o.get("platform"), o.get("player_id"), o.get("event_id"), o.get("start")


def _period_batch(ordered):
    return sum("forecast" not in r and r["offer"].get("scope") == "first_period"
               and r["offer"].get("platform") == "underdog" and r["offer"].get("stat") == "shots_on_goal"
               and not (r.get("link") or {}).get("player_id") for r in ordered) >= 24


def _scorer_batch(ordered):
    """Recognize a shared read workload, never approve a history join."""
    if not 400 <= len(ordered) < 1000:
        return False
    skaters, games = set(), set()
    for row in ordered:
        if "forecast" in row or row.get("price_ladder_only"):
            continue
        o = row["offer"]
        if (o.get("platform") != "underdog" or o.get("scope") != "full_game"
                or o.get("stat") != "first_goal_scorer" or o.get("variant") != "standard"):
            continue
        link = row.get("link") or {}
        player, event = link.get("player_id"), link.get("event_id")
        if (isinstance(player, str) and nhl_period.OFFICIAL.fullmatch(player)
                and isinstance(event, str) and nhl_period.OFFICIAL.fullmatch(event)):
            skaters.add(player)
            games.add(event)
            if len(skaters) >= 24 and len(games) >= 2:
                return True
    return False


def _nhl_prev_priority_on():
    """G2 (SPORTS_NHL_PREV_PRIORITY_0101, default on; '0' = exact today's order):
    serve previously shown NHL histories and primed position-sibling groups first
    within the same wall, CPU, and memory limits while keeping the rotating cold turn."""
    return os.getenv("SPORTS_NHL_PREV_PRIORITY_0101", "1").strip().lower() not in ("0", "false", "off", "no")


def _nhl_prev_shown(directory, board):
    """Scheduling hints only: row_ids that the last build already showed.
    Never reads or carries forward any game log, grade, clock, or probability."""
    shown = set(board.saved) if board and getattr(board, "saved", None) else set()
    try:
        import hashlib
        from . import nhl_refresh
        p = directory / nhl_refresh.NAME
        if p.exists():
            with p.open("rb") as f:
                check, raw = f.read(32), f.read(nhl_refresh.LIMIT)
            if len(raw) + 32 <= nhl_refresh.LIMIT and hashlib.sha256(raw).digest() == check:
                parsed = json.loads(raw)
                if isinstance(parsed, list) and len(parsed) == 2 and isinstance(parsed[1], dict):
                    shown.update(parsed[1].keys())
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        pass
    return frozenset(shown)


def _nhl_batch_is_primed(batch, boxes, details):
    from . import splits
    pid = _nhl_read_group(batch[0])[0]
    if not pid or pid not in boxes:
        return False
    if not any(r["offer"].get("scope") == "full_game" for r in batch):
        return False
    return pid in details or not any(splits.supported("nhl", r["offer"]) for r in batch)


def _nhl_has_sibling(batch, sibling_keys):
    if not sibling_keys:
        return False
    for r in batch:
        o = r["offer"]
        if (o.get("event_id"), o.get("player_id")) in sibling_keys:
            return True
    return False


def _nhl_batch_age(batch, prev_ages):
    if not prev_ages:
        return (0.0, 0.0)
    ages = [prev_ages[r["row_id"]] for r in batch if r.get("row_id") in prev_ages]
    return min(ages) if ages else (float("inf"), float("inf"))


def _nhl_prioritize_shown(rows, as_of, boxes, details, prev_shown, sibling_keys, prev_ages=None):
    """Post-prime scheduling of the non-forecast NHL history prefix.

    Serves rows the last build already showed (and primed position-sibling groups)
    before newly added extra rows, while keeping one rotating turn for unread rows.
    """
    if not rows or (not prev_shown and not sibling_keys):
        return rows
    groups = []
    for _, group in groupby(rows, _nhl_read_group):
        batch = list(group)
        if any("forecast" in r or r.get("price_ladder_only") for r in batch):
            return rows
        groups.append(batch)
    if len(groups) <= 1:
        return rows
    if not prev_shown:
        # First build with no prior snapshot: only promote already-primed sibling
        # groups (zero disk cost) so no cold read is displaced.
        top, rest = [], []
        for batch in groups:
            if _nhl_has_sibling(batch, sibling_keys) and _nhl_batch_is_primed(batch, boxes, details):
                top.append(batch)
            else:
                rest.append(batch)
        return [r for g in top + rest for r in g] if top else rows

    shown, extra = [], []
    for batch in groups:
        if any(r.get("row_id") in prev_shown for r in batch):
            shown.append(batch)
        else:
            extra.append(batch)
    if not shown:
        return rows

    primed_shown, cold_shown = [], []
    for batch in shown:
        if _nhl_batch_is_primed(batch, boxes, details):
            primed_shown.append(batch)
        else:
            cold_shown.append(batch)

    # Zero-seek primed sibling groups first (completes both full-game & 1P form),
    # then all remaining zero-seek primed previously-shown rows (never dropped on a late turn!).
    # Among carried/older records, oldest record is read first so nothing reaches its end unread.
    mixed_ages = bool(prev_ages and len(set(prev_ages.values())) > 1)
    if mixed_ages:
        primed_shown.sort(key=lambda b: (_nhl_batch_age(b, prev_ages), not _nhl_has_sibling(b, sibling_keys)))
        cold_shown.sort(key=lambda b: (_nhl_batch_age(b, prev_ages), not _nhl_has_sibling(b, sibling_keys)))
    else:
        primed_shown.sort(key=lambda b: not _nhl_has_sibling(b, sibling_keys))
        cold_shown.sort(key=lambda b: not _nhl_has_sibling(b, sibling_keys))

    # A page already in memory costs no seek. Rows that missed the last build but
    # are ready now go right after the shown ones: behind the slow reads, one bad
    # build would keep hiding exactly the rows it had dropped.
    primed_extra = [b for b in extra if _nhl_batch_is_primed(b, boxes, details)]
    extra = [b for b in extra if not _nhl_batch_is_primed(b, boxes, details)]
    ready = primed_shown + primed_extra
    if extra:
        # A slow read of a new row takes the place of a slow read members already
        # saw. So it gets its early turn every fourth minute, else the last one,
        # and never ahead of a ready page. The rotation still reaches every group.
        minute = int(identity.instant(as_of).timestamp()) // 60
        rot = extra.pop(minute // 4 % len(extra))
        if minute % 4:
            cold_shown.append(rot)
        elif ready:
            cold_shown.insert(0, rot)
        else:
            cold_shown.insert(min(4, len(cold_shown)), rot)
    ordered_groups = ready + cold_shown + extra
    return [r for g in ordered_groups for r in g]


def _nhl_primed_first(rows, as_of, boxes, details, period_hints=None, *, late=False, padded=None, recovered=None,
                      prev_shown=None, sibling_keys=None, prev_ages=None):
    """Schedule groups with every required page already on hand.

    The links are read hints only. Keep one early turn for a different cold
    group each minute so the same disk miss cannot block the rest forever.
    """
    from . import splits
    ready, cold = [], []
    for key, group in groupby(rows, _nhl_read_group):
        batch = list(group)
        if any("forecast" in r or r.get("price_ladder_only") for r in batch):
            return rows
        if (key[0] in boxes and any(r["offer"].get("scope") == "full_game" for r in batch)
                and (key[0] in details or not any(splits.supported("nhl", r["offer"]) for r in batch))):
            ready.append(batch)
        else:
            cold.append(batch)
    mixed_ages = bool(prev_ages and len(set(prev_ages.values())) > 1)
    if not cold:
        if ready and _nhl_prev_priority_on() and (prev_shown or sibling_keys):
            ready.sort(key=lambda b: (
                _nhl_batch_age(b, prev_ages) if mixed_ages else (0.0, 0.0),
                not _nhl_has_sibling(b, sibling_keys),
                not (bool(prev_shown) and any(r.get("row_id") in prev_shown for r in b)),
            ))
            return [r for group in ready for r in group]
        return rows
    if ready and _nhl_prev_priority_on() and (prev_shown or sibling_keys):
        ready.sort(key=lambda b: (
            _nhl_batch_age(b, prev_ages) if mixed_ages else (0.0, 0.0),
            not _nhl_has_sibling(b, sibling_keys),
            not (bool(prev_shown) and any(r.get("row_id") in prev_shown for r in b)),
        ))
    if not ready and not late:
        if not recovered:
            return rows
        # No previous reorder: preserve the original order of every disk read.
        padded = period_hints = None
    elif not late:
        at = int(identity.instant(as_of).timestamp()) // 60 % len(cold)
        ready.insert(4, cold.pop(at))
    if prev_shown and _nhl_prev_priority_on():
        # Within unprimed cold groups, serve previously shown rows (oldest record first) ahead of new extras.
        cold.sort(key=lambda batch: (
            not any(r.get("row_id") in prev_shown for r in batch),
            _nhl_batch_age(batch, prev_ages) if mixed_ages else (0.0, 0.0),
        ))
    if padded:
        # A short batch can repeat players already verified on both
        # pins. If it stalls, schedule only linked standard groups with
        # every required page still on hand. Keep the disk turn above.
        slate, path, split = padded

        def standard_ready(batch):
            pid = _nhl_read_group(batch[0])[0]
            if not pid or not any(r["offer"].get("platform") == "prizepicks"
                                  and r["offer"].get("variant") == "standard"
                                  and r["offer"].get("scope") == "full_game" for r in batch):
                return False
            return ((pid in boxes or slate.padded_hint(path, pid))
                    and (pid in details or not any(splits.supported("nhl", r["offer"]) for r in batch)
                         or slate.padded_hint(split, pid)))
        cold.sort(key=lambda batch: not standard_ready(batch))
    if period_hints:
        # The full-game groups and the rotating disk turn keep their
        # original places. A period-only ID can have both current pages
        # primed, even without a full-game forecast pointing to it.
        # This changes scheduling only. Never use a hint to form a link.
        def on_hand(batch):
            pid = period_hints.get(id(batch[0]))
            return len(batch) == 1 and pid is not None and pid in boxes and pid in details
        cold.sort(key=lambda batch: not on_hand(batch))
    if recovered:
        # Leave the existing disk turn in place. A stopped SELECT only
        # contributes schedule hints, never the result of an incomplete read.
        held_boxes, held_details = recovered

        def available(batch):
            pid = _nhl_read_group(batch[0])[0]
            return (pid in held_boxes
                    and any(r["offer"].get("scope") == "full_game" for r in batch)
                    and (pid in held_details
                         or not any(splits.supported("nhl", r["offer"]) for r in batch)))
        cold.sort(key=lambda batch: not available(batch))
    return [r for group in ready + cold for r in group]


def _pp_hint(o):
    # PrizePicks gives period markets a different ID. This tuple only
    # schedules a read. Every single row still requires identity.resolve.
    team, name, role = o.get("team"), o.get("player"), o.get("role")
    if not all(isinstance(v, str) and v for v in (team, name, role)):
        return None
    club = team.upper()
    return _NHL_SHORT.get(club, club), identity.key(name), "F" if role in ("LW", "RW", "C") else role


def _pp_tail(rows):
    """Keep the full-game sequence. Prefer periods whose raw pages are still hot."""
    from . import splits
    last, first_id, repeated, detail, later = {}, {}, {}, set(), {}
    for i, row in enumerate(rows):
        o = row["offer"]
        if o.get("platform") != "prizepicks" or "forecast" in row:
            return rows, ()
        key = _pp_hint(o)
        if key is None or not isinstance(o.get("player_id"), str):
            return rows, ()
        if row.get("price_ladder_only") and o.get("scope") == "first_period":
            later.setdefault(key, []).append(row)
        elif later or o.get("scope") != "full_game":
            return rows, ()
        else:
            if key in last:
                prev = rows[last[key]]["offer"]
                if prev.get("event_id") != o.get("event_id"):
                    repeated[key] = None
                elif prev.get("player_id") != o["player_id"]:
                    # Distinct full-game IDs on one fixture make this hint
                    # ambiguous. Keep the original order and ordinary cache.
                    return rows, ()
            first_id.setdefault(key, o["player_id"])
            last[key] = i
            if splits.supported("nhl", o):
                detail.add(key)
    if not last or not later:
        return rows, ()
    # Leave at least 16 nearby slots in each 96-page reader. Repeated
    # full games take precedence over any optional period work.
    warm = sorted(later, key=lambda k: (k not in detail, -len(later[k]), -last.get(k, -1)))
    keep = set(list(repeated)[:80])
    for k in warm:
        if len(keep) >= 80 or k not in detail:
            break
        keep.add(k)

    def rank(k):
        # Old split packets can still prove shots. Among equally warm
        # groups, visit skaters with a usable legacy market first.
        shots = any(r["offer"]["stat"] == "shots_on_goal" for r in later[k])
        return (k not in keep or k not in detail, k not in keep, not shots, -len(later[k]), -last.get(k, -1))

    full = rows[:max(last.values()) + 1]
    periods = [r for k in sorted(later, key=rank) for r in later[k]]
    return full + periods, {first_id[k] for k in keep}


def _pp_warm_turns(ordered, pairs, staged, deadline, turn=(), ready=(), late=(), reserve_until=None):
    """Try period details while the same skater's split is already open.

    Never ask for a page, move a regular request, or rely on a name to
    bind a result. Failed hints keep their original place in the queue.
    """
    from . import splits
    wanted = {}
    for row in reversed(ordered):
        if id(row) in late:
            continue
        o = row["offer"]
        if not row.get("price_ladder_only") or o.get("scope") != "first_period":
            break
        key = _pp_hint(o)
        if key and "forecast" not in row and o.get("platform") == "prizepicks":
            wanted.setdefault((key, o["start"]), []).append(row)
    # This is a fast path for already read records only. Limit both active
    # CPU and wall time spent before the optional tail's normal turn.
    left, cpu = .080, .040
    for offset, row in enumerate(ordered):
        if id(row) in staged:
            continue
        if turn and id(row) in turn:
            # After the ready full games, a single cold lookup can exhaust
            # a shortened pass. Try only saved periods within the existing
            # companion allowance. Misses retain their original queue slot.
            turn = ()
            if deadline - time.monotonic() < 2:
                extra = 64
                for other in ordered:
                    if (id(other) in late or not other.get("price_ladder_only") or other.get("_ladder_key") not in ready
                            or other["offer"]["scope"] != "first_period" or id(other) in staged):
                        continue
                    before = time.monotonic()
                    if before + .015 >= deadline or left <= 0 or cpu <= 0:
                        break
                    reserve = len(staged) >= 64
                    if reserve:
                        if not extra or reserve_until is None or before + .015 >= reserve_until:
                            break
                        # Use only a fraction of the same companion allowance.
                        # The next regular price still gets its own turn.
                        left, cpu = min(left, .025), min(cpu, .012)
                        extra -= 1
                    began = process_time()
                    yield offset, other, "reserve" if reserve else "saved"
                    left -= time.monotonic() - before
                    cpu -= process_time() - began
        yield offset, row, False
        o = row["offer"]
        if (not wanted or not pairs or not pairs[4] or left <= 0 or cpu <= 0 or len(staged) >= 64
                or o["scope"] != "full_game" or not splits.supported("nhl", o)):
            continue
        siblings = wanted.pop((_pp_hint(o), o["start"]), ())
        if not siblings:
            continue
        scores = any(isinstance(x["context"].get("first_period_score"), list) for _, x in pairs[4])
        for other in siblings:
            if id(other) in staged or not scores and other["offer"]["stat"] != "shots_on_goal":
                continue
            before = time.monotonic()
            if before + .015 >= deadline or left <= 0 or cpu <= 0 or len(staged) >= 64:
                break
            began = process_time()
            yield offset, other, True
            left -= time.monotonic() - before
            cpu -= process_time() - began


def _pp_order_hint(rows, players, *, aliases=None, alias_limit=None, pairs=None):
    """Suggest page locality only. Never use these names to attach evidence."""
    roster = {}
    for p in players:
        pid = p.get("id")
        if not isinstance(pid, str) or not pid.startswith("nhl:nhl:"):
            continue
        for alias in identity.player_keys(p, espn=False):
            if roster.setdefault(alias, pid) != pid:
                roster[alias] = None
    seen = {}
    for i, row in enumerate(rows):
        o = row["offer"]
        if o.get("platform") != "prizepicks" or (pairs is None and o.get("scope") != "full_game"):
            continue
        pid = roster.get(identity.key(o.get("player")))
        if pid:
            if pairs is not None and o.get("scope") in ("full_game", "first_period"):
                pairs[id(row)] = pid
            if o.get("scope") != "full_game":
                continue
            seen[pid] = None
            if aliases is not None and (alias_limit is None or i < alias_limit):
                aliases[id(row)] = pid
    return list(seen)


def _pp_mixed_resident(rows, hints, both, capacity):
    """Move whole skater groups with both pages open. Keep all other turns stable.

    Near starts interleave 1P and full-game rows. Different book IDs and
    different last-turn times can split a player's offers. These names
    give no right to a result. The ordinary reader still checks each
    player, event, market and source and applies the original byte limits.
    """
    groups = {}
    for row in rows:
        pid = hints.get(id(row))
        if pid in both:
            offer = row["offer"]
            groups.setdefault((pid, offer["start"]), []).append(row)
    first = []
    for group in groups.values():
        if len(group) <= capacity:
            first.extend(sorted(group, key=lambda r: r["offer"]["scope"] == "first_period"))
            capacity -= len(group)
    if not first:
        return rows
    promoted = {id(row) for row in first}
    return first + [row for row in rows if id(row) not in promoted]


def _pp_window(ordered, todo, late, room):
    """A bounded, contiguous prefix of the unread full games after saved lines.

    Large slates can exceed the whole-slate 2 KiB allowance even before
    one price has been charged. Keep the same allowance for each hint.
    Never reach over a saved period, rotated cold turn or late fixture.
    """
    start = len(ordered) - len(todo)
    stop = min(len(ordered) - len(late), start + room // 2048)
    if stop - start < 400:
        return
    for i in range(start, stop):
        r = ordered[i]
        if r is not todo[i - start] or "forecast" in r or r["offer"].get("platform") != "prizepicks":
            return
        if r["offer"].get("scope") != "full_game":
            stop = i
            break
    if stop - start >= 400:
        return start, stop


def _pp_window_end(ordered, aliases, start, stop, room):
    """Refit after the saved prefix. Never split a skater at either end or on ambiguous names."""
    stop = min(stop, start + room // 2048)
    if stop < len(ordered):
        next_id = ordered[stop]["offer"].get("player_id")
        while stop > start and ordered[stop - 1]["offer"].get("player_id") == next_id:
            stop -= 1
    # Different spellings on the same skater must not move just one market.
    for _, group in groupby(ordered[start:stop], key=lambda r: r["offer"].get("player_id")):
        if len({aliases.get(id(r)) for r in group}) > 1:
            return start
    return stop


def _pp_resident_first(ordered, aliases, boxes, details):
    """Avoid a cold seek blocking full games with both pages already on hand.

    Only reorder the local work queue. Keep every skater's markets together,
    the full game ahead of the optional period, and the original quote order
    on the wire. Hints confer no identity or access to a cached result.
    """
    from . import splits
    needs_split = set()
    for row in ordered:
        o = row["offer"]
        if "forecast" in row or o.get("platform") != "prizepicks":
            return ordered
        if o.get("scope") == "full_game" and splits.supported("nhl", o):
            needs_split.add(aliases.get(id(row)))
    ready = boxes - (needs_split - details)
    if not ready:
        return ordered
    return sorted(ordered, key=lambda r: aliases.get(id(r)) not in ready)


def _nhl_readers(read, slots, reserve, reserved=0):
    """Split the same source-page cache. Never store identities or offer results."""
    count = max(len(reserve), reserved)
    nearby = lru_cache(maxsize=slots - count)(read)
    if not count:
        return nearby, (nearby,)
    shared = lru_cache(maxsize=count)(read)
    return (lambda pid: (shared if pid in reserve else nearby)(pid)), (nearby, shared)


def _nhl_repeats(rows):
    # Multi-day books can link a skater to another game without providing
    # its event. Hold only that player's raw pages on this pinned read.
    # Never change the game order, use a hint as proof or promote a quote.
    early, repeats = set(), set()
    for row in rows:
        if "forecast" in row:
            break
        hint = row.get("link") or {}
        pid = hint.get("player_id")
        if isinstance(pid, str) and pid.startswith("nhl:nhl:"):
            if pid in early and not hint.get("event_id"):
                repeats.add(pid)
                if len(repeats) == 32:
                    break
            elif len(early) < 320:
                early.add(pid)
    return frozenset(repeats)


def attach(directory, sport, rows, as_of, room, seconds, *, metrics=None, cfb_calendar=None, map_logs=None, box_logs=None,
           form_deadline=None, pending_hockey=None, nhl_prices=False, cfb_prices=False, nhl_handoff=None, cfb_pages=None,
           pending_cbb=None, college_proofs=None, nhl_pages=None, game_teams=None):
    """Attach matchups for all rows and game logs for rows without forecasts. Never displace an offer or make a pick."""
    prepared = []
    queue = []
    board_pages = []
    cbb = None
    with store.history_batch(reuse_nhl=(sport == "nhl"), reuse_cfb=(sport == "cfb")) as history:
        if (sport == "cbb" and len(rows) >= 400 and getattr(college_proofs, "sources", None)
                and not rows[0].get("_ladder_key") and os.getenv("SPORTS_CBB_WINDOW_REUSE", "1") == "1"):
            from . import cbb_sources
            cbb = cbb_sources.Pages(directory, history, as_of)
        bind = getattr(history, "bind_nhl", None) if sport == "nhl" and nhl_handoff is not None else None
        if bind and nhl_prices:
            bind(nhl_handoff, as_of, True, metrics)
        elif bind and hasattr(history, "collect_nhl_splits"):
            history.collect_nhl_splits(directory / "splits" / "history.db", as_of)
        result = _attach(directory, sport, rows, as_of, room, seconds, history, metrics, cfb_calendar, map_logs, box_logs,
                         form_deadline, pending_hockey, nhl_prices, cfb_prices, prepared, cfb_pages, pending_cbb, board_pages,
                         bool(bind and not nhl_prices), college_proofs, nhl_pages, cbb, queue, game_teams)
        if nhl_prices and metrics and (seal_periods := metrics.pop("_nhl_pp_seal_periods", None)):
            seal_periods()  # before any window, turn or fact cache write
        if nhl_prices and metrics and (seal_columns := metrics.pop("_nhl_pp_columns", None)):
            inputs = metrics.pop("_nhl_pp_pins", None)
            seal_columns(inputs)
            finish_boxes = metrics.pop("_nhl_pp_relay", None)
            if inputs and finish_boxes and hasattr(history, "resident_nhl"):
                finish_boxes(inputs, history)
        if bind and not nhl_prices:
            bind(nhl_handoff, as_of, False)
            for reader in board_pages:
                reader.handoff(nhl_handoff)
    if cbb is not None:
        cbb.flush()
    for reader in board_pages:
        reader.finish(metrics)
    if queue:
        from . import nhl_pp_facts
        try:
            queue[0].save(rows)
        except nhl_pp_facts.BAD:
            pass
    if prepared:
        from . import nhl_pp_facts
        try:
            kept = prepared[0].save(rows)
            if metrics is not None:
                metrics[sport + "_facts_kept"] = kept
                if sport == "nhl" and prepared[0].first_reads:
                    metrics["nhl_facts_carried"] = prepared[0].carried
                    reader = prepared[0]
                    # Key counters refer to skater checks. Line counters refer to
                    # offers before the price envelope is size checked.
                    if reader.grouped_keys:
                        metrics["nhl_grouped_keys"] = reader.grouped_keys
                    if reader.limited_keys:
                        metrics["nhl_limited_keys"] = reader.limited_keys
                    if reader.unverified_lines:
                        metrics["nhl_unverified_lines"] = reader.unverified_lines
                    excluded = reader.verified_lines + reader.carried - kept
                    if excluded > 0:
                        metrics["nhl_unstored_lines"] = excluded
        except nhl_pp_facts.BAD:
            if metrics is not None:
                metrics[sport + "_fact_errors"] = 1
    if nhl_prices and sport == "nhl" and len(rows) >= 400:
        from . import nhl_pp_clock
        probe = nhl_pp_clock.current.get()
        if probe and "detach" in probe.marks:
            probe.mark("seal")
    return result


def _attach(directory, sport, rows, as_of, room, seconds, history, metrics=None, cfb_calendar=None, map_logs=None, box_logs=None,
            form_deadline=None, pending_hockey=None, nhl_prices=False, cfb_prices=False, prepared=None, cfb_pages=None,
            pending_cbb=None, board_pages=None, share_board=False, college_proofs=None, nhl_pages=None, cbb=None, queue=None,
            game_teams=None):
    from . import splits
    path = directory / "history.db"
    split_db = directory / "splits" / "history.db"
    split_ready = sport in splits.KEYS and split_db.is_file()
    if room <= 0 or seconds <= 0 or not path.exists():
        return 0
    if sport == "nhl" and not nhl_prices:
        early_proofs = getattr(pending_hockey, "game_proofs", None)
        if early_proofs is not None and early_proofs.mark_on() and early_proofs.build_mark is None:
            early_proofs.capture_mark(directory, as_of)
    probe = None
    if nhl_prices and sport == "nhl" and len(rows) >= 400:
        from . import nhl_pp_clock
        probe = nhl_pp_clock.current.get()
        if probe:
            probe.start()
    # Do not spend a longer cold-read allowance on optional H2H for
    # already-covered rows. Stay inside this sport's existing outer budget.
    started = time.monotonic()
    cpu_start = process_time()
    usual_end = started + min(seconds, 7.0)
    cold = sport == "nhl" and len(rows) >= 24 and any("forecast" not in r for r in rows)
    large_cfb = False
    if sport == "cfb" and len(rows) >= 400:
        from . import cfb_window
        large_cfb = cfb_window.enabled() and any("forecast" not in r for r in rows)
    end = started + min(seconds, 11.0) if cold or large_cfb else usual_end
    # Cold reads can spend most of the 11 seconds waiting on disk or
    # scheduling. Finish the SAME pass only, never loading an older log.
    # No extra CPU, prefetch, H2H, QB-form or caller budget. The worker
    # supplies a separate hard stop shared across both sports.
    wait_end = (min(form_deadline, started + min(seconds, 17.0))
                if form_deadline is not None and (cold or large_cfb) else end)
    # CBB may finish missing standard logs on this same reader only. Leave
    # 29 seconds of the shared worker window for CFB and NHL. Never enlarge
    # the ordinary cutoff used for forecasts, meetings or renewals.
    def cbb_ordinary(row):
        offer = row["offer"]
        return ("forecast" not in row and "research_log" not in row and not row.get("price_ladder_only")
                and "_ladder_key" not in row and not offer.get("pair") and offer.get("sport") == "cbb"
                and offer.get("variant") == "standard" and offer.get("platform") in ("prizepicks", "underdog")
                and (row.get("quote") or {}).get("missing_reason") != "refresh_pending"
                and offer.get("scope") == "full_game" and offer.get("stat") in research.MARKETS["cbb"])

    cbb_rows = sum(map(cbb_ordinary, rows)) if sport == "cbb" and len(rows) >= 400 else 0
    cbb_stop = None
    if cbb_rows >= 400 and form_deadline is not None:
        limit = min(form_deadline - 29.0, started + min(seconds, 10.0))
        if limit > end:
            cbb_stop = limit

    def cbb_live(tick):
        return tick < cbb_stop and process_time() - cpu_start < 7.0

    def cbb_expired():
        if cbb_live(time.monotonic()):
            return False
        if metrics is not None:
            metrics["history_time_deferred"] = metrics.get("history_time_deferred", 0) + 1
        return True

    scorer_tail, fcs, fcs_teams = set(), None, ()
    pages = {"cfb_pages": cfb_pages} if sport == "cfb" and cfb_pages else {}
    if sport == "nhl" and nhl_pages:
        pages["nhl_pages"] = nhl_pages
        if isinstance(nhl_pages, discover._NhlPin):
            pages.update(nhl_price_pass=bool(nhl_prices), nhl_stats=metrics)
    if sport == "cfb" and cfb_prices and os.getenv("SPORTS_CFB_SCORER_ROSTERS_1228", "1") == "1":
        events, players = discover.load(directory, as_of, scorer_tail, **pages)
        from . import cfb_spare
        if cfb_spare.waiting(directory, events):
            fcs_teams = cfb_spare.CLUBS
    else:
        events, players = discover.load(directory, as_of, **pages)
    if sport == "cfb" and cfb_calendar is not None:
        cfb_calendar.extend(events[:512])  # references only, for the optional post-pass
    nhl_tail = {}
    if sport == "nhl" and nhl_prices and rows and rows[0].get("_ladder_key") and time.monotonic() + .2 < end:
        from . import nhl_price_rosters
        nhl_tail = nhl_price_rosters.prices(directory, rows, events, as_of, min(end, time.monotonic() + .1),
                                           time.monotonic)
    if not nhl_tail and (not events or (not players and not (sport == "nhl" and nhl_prices))):
        # The FCS packet has its own group-81 event and both rosters.
        # A quiet group-80 date must not suppress that independent proof.
        if not fcs_teams or not split_ready or time.monotonic() >= end:
            return 0
        fcs = cfb_spare.prices(directory, rows, events, as_of)
        if not fcs:
            return 0
        rows = [r for r in rows if id(r) in fcs]
        large_cfb = False  # Never overwrite the regular slate's game cache.
    if sport == "cod":
        from . import cod_slots, cod_extra
        scores = cod_extra.read_scores(directory)
        from .cod_maps import supplement
        all_offers = [r["offer"] for r in rows]
        players = supplement(directory, events, players, all_offers, as_of)
        swaps = cod_slots.paired(all_offers, events, players, as_of)
        thirds = cod_slots.third_map(all_offers, events, players, as_of)
    # Keep event locks independently of optional history, forecast and map
    # data. A sparse log, exhausted space or a different market on the same
    # game must not allow play after an earlier verified start.
    locks = {}
    nhl_events = set()
    for row in rows:
        o = row["offer"]
        lock = row.get("source_lock")
        if (nhl_prices and sport == "nhl" and o.get("platform") == "prizepicks"
                and o.get("scope") == "first_period" and o["event_id"] not in nhl_events):
            nhl_events.add(o["event_id"])
            earlier = _nhl_earlier_start(o, events, as_of)
            if earlier:
                lock = min(lock or earlier, earlier, key=identity.instant)
        if sport == "cod":
            paired = swaps.get(cod_slots.person(o)) or thirds.get(cod_slots.person(o))
            if paired and identity.instant(paired["source_start"]) < identity.instant(o["start"]):
                lock = min(lock or paired["source_start"], paired["source_start"], key=identity.instant)
        if lock:
            k = (o["platform"], o["event_id"])
            locks[k] = min(locks.get(k, lock), lock, key=identity.instant)
    if not players and not fcs and not nhl_tail:
        # The calendar can close expired prices without proving any skater.
        for row in rows:
            o = row["offer"]
            earlier = locks.get((o["platform"], o["event_id"]))
            if earlier and identity.instant(earlier) < identity.instant(o["start"]):
                row["source_lock"] = earlier
        return 0
    titles = {e["id"]: (e.get("context") or {}).get("title_id") for e in events}
    # Alternate-only rows transport a log and an event lock. H2H and
    # line-specific card summaries never cross this wire.
    price_reader = research.nhl_price_reader() if nhl_prices and sport == "nhl" else None
    if sport == "cfb" and cfb_prices:
        price_reader = research.price_reader("cfb")
    tags = {} if price_reader else _history_tags(events)
    memo = {}
    split_pairs = []
    position_candidates = []
    unlinked_forwards = []
    peer_cursor = 0
    early_peers = (pending_hockey is not None and not nhl_prices
                   and os.getenv("SPORTS_NHL_PEER_EARLY_1231", "1") == "1")
    position_stop = end
    attached = 0
    # Keep only references to already-loaded boxes. Never read another store
    # or spend a byte of an existing log's allowance on optional QB form.
    qb, qb_history, qb_room = [], {}, 512
    skaters = None                                      # proj-1227, first goal and first-period shots: off = SPORTS_PROJ_NHLFIRST_1227 / _NHL1P_1227 = 0
    if sport == "nhl" and not nhl_prices:
        from . import nhl_projection
        skaters = nhl_projection.Board(as_of) if any(map(nhl_projection.enabled, nhl_projection.PARTS)) else None
    boards = []                                         # proj-1227: off = SPORTS_PROJ_CFBYARDS_1227 / _CFBTD_ / _CFBPERIODS_ = 0
    if sport == "cfb" and not cfb_prices:
        from . import cfb_plays, cfb_yards
        boards = [cfb_yards.Board(as_of)] if cfb_yards.enabled() else []
        if cfb_plays.enabled("td") or cfb_plays.enabled("span"):
            boards.append(cfb_plays.Board(as_of))

    # Do not memoize a transient miss as an empty history for every other
    # market on this skater. Only retry the same auxiliary WAL snapshot.
    retries = 0
    retry_seconds = 0.
    slate = None
    mixed = None
    failed_pids = set()

    def read_split(pid):
        nonlocal retries, retry_seconds
        if mixed and time.monotonic() >= mixed.read_until:
            return []  # The box lookup for this same skater may have crossed the cutoff.
        try:
            return slate.read(split_db, pid) if slate else history(split_db, sport, pid, 40, as_of=as_of)
        except (sqlite3.Error, ValueError, OSError) as exc:
            # A busy auxiliary store must not prevent regular markets loading.
            if metrics is not None:
                metrics["split_read_errors"] = metrics.get("split_read_errors", 0) + 1
            if sport == "nhl":
                code = (getattr(exc, "sqlite_errorcode", 0) or 0) & 255
                kind = {sqlite3.SQLITE_BUSY: "busy", sqlite3.SQLITE_LOCKED: "locked",
                        sqlite3.SQLITE_INTERRUPT: "interrupt", sqlite3.SQLITE_IOERR: "io",
                        sqlite3.SQLITE_CORRUPT: "corrupt"}.get(code)
                if kind is None:
                    kind = "decode" if isinstance(exc, ValueError) else "os" if isinstance(exc, OSError) else "other"
                if metrics is not None:
                    field = "nhl_split_error_" + kind
                    metrics[field] = metrics.get(field, 0) + 1
                retry = getattr(history, "retry_nhl", None)
                now = time.monotonic()
                retry_end = mixed.read_until if mixed else end
                if (retry and kind in ("busy", "locked", "interrupt", "decode")
                        and retries < 64 and retry_seconds < .2 and now < retry_end - .05):
                    retries += 1
                    if metrics is not None:
                        metrics["nhl_split_rechecks"] = retries
                    try:
                        got = retry(split_db, pid, as_of=as_of, deadline=now + min(.025, .2 - retry_seconds))
                        if got:
                            if metrics is not None:
                                metrics["nhl_split_recovered_reads"] = metrics.get("nhl_split_recovered_reads", 0) + 1
                            return got
                    except (sqlite3.Error, ValueError, OSError):
                        pass
                    finally:
                        retry_seconds += time.monotonic() - now
            failed_pids.add(pid)
            return []

    pending_turn = (sport == "nhl" and pending_hockey is not None and not nhl_prices
                    and os.getenv("SPORTS_NHL_PENDING_TURN_1227", "1") == "1")
    pending_end = end
    # A forecast at the end of a productive pass cannot spend the extra
    # history time. Keep track of time already earned for roster checks only.
    ids_end = end
    recalled = None

    def read_prior(pid):
        if mixed and time.monotonic() >= mixed.read_until:
            return []
        try:
            games = (cbb.read(pid) if cbb is not None else slate.read(path, pid) if slate else
                     history(path, sport, pid, 120 if sport in ("cod", "valorant") else 40, as_of=as_of))
        except (sqlite3.Error, ValueError, OSError):
            # Hold this player's markets for this pass. Keep reading other
            # athletes and reopen the snapshot normally on the next build.
            failed_pids.add(pid)
            if metrics is not None:
                metrics["history_read_errors"] = metrics.get("history_read_errors", 0) + 1
            return []
        if pending_hockey is not None and sport == "nhl":
            # A productive pass can finish a sibling read after the ordinary
            # deadline. Let the pending quote use that exact page, never
            # another query or a new turn. Reserve the full 80 ms ceiling
            # and a margin inside BOTH clocks. All original proof checks stay.
            if (pending_end > end and pid in pending_hockey.wait
                    and end <= time.monotonic() < pending_end - .1
                    and process_time() - cpu_start < 10.9):
                before = len(pending_hockey.done)
                pending_hockey.observe(pid, games, events, players, as_of, memo, pending_end)
                added = len(pending_hockey.done) - before
                if added and metrics is not None:
                    metrics["nhl_pending_turn"] = metrics.get("nhl_pending_turn", 0) + added
            else:
                pending_hockey.observe(pid, games, events, players, as_of, memo, end)
        return games

    @lru_cache(maxsize=8)
    def map_mix(eid):
        from .cod_maps import predict
        return predict(next(e for e in events if e["id"] == eid), players, prior_games, as_of)

    # Keep sibling markets adjacent so a busy slate cannot evict a player's
    # full game log only to read it again for the next market. No pricing order changes.
    def priority(row):
        o = row["offer"]
        # Period pricing is optional even within the separate PP batch.
        late = sport == "nhl" and bool(row.get("price_ladder_only")) and o.get("scope") == "first_period"
        # Only a newly discovered, alternate-only scorer fixture waits
        # behind established rows. Never rotate the existing queue.
        if (scorer_tail and o.get("platform") == "prizepicks" and o.get("stat") == "pp_anytime_td"
                and o.get("scope") == "full_game"):
            late = (o.get("event_id"), o.get("start")) in scorer_tail
        if fcs_teams and o.get("team") in fcs_teams and o.get("stat") == "pp_anytime_td":
            late = 2  # Separate spare-date work comes after every ordinary fixture.
        return late, "forecast" in row, str(o.get("event_id")), str(o.get("player_id"))
    ordered = sorted(rows, key=priority)
    if probe:
        probe.mark("setup")
    archived_games = None
    cfb_write_at = None
    if (large_cfb and cfb_prices and rows[0].get("_ladder_key") and hasattr(history, "cfb_fact_source")
            and os.getenv("SPORTS_CFB_PP_FACTS_1228", "1") == "1" and time.monotonic() < end):
        from . import cfb_pp_facts, nhl_pp_facts
        try:
            archived_games = cfb_pp_facts.Games(directory, history, as_of, end)
            if (archived_games.main and end - started >= 1.0
                    and len(archived_games.ready) * 10 < len(ordered) * 9):
                # A cold pass that runs all the way to the read deadline
                # can never save its verified prefix. Leave at most 3% of
                # this optional turn for closing both windows and writing.
                # Don't shorten a warm or nearly complete slate.
                # Games.save still enforces the original hard deadline.
                cfb_write_at = end - min(.075, (end - started) * .03)
        except nhl_pp_facts.BAD:
            if metrics is not None:
                metrics["cfb_fact_errors"] = 1
    if (sport == "nhl" and nhl_prices and rows and hasattr(history, "nhl_fact_source")
            and rows[0].get("_ladder_key") and os.getenv("SPORTS_NHL_PP_FACTS_1227", "1") == "1"):
        from . import nhl_pp_facts, nhl_pp_keep
        if nhl_pp_keep.enabled():
            # Bulk comparisons get at most half this pass. Unchecked skaters
            # can still take their ordinary turn under the original deadline.
            now = time.monotonic()
            archived_games = nhl_pp_keep.Kept(directory, history, as_of, now + max(0, end - now) / 2,
                                               ordinary_end=end,
                                               box_batch=bool(metrics and metrics.pop("_nhl_pp_worker_marks", False)),
                                               split_batch=bool(metrics and metrics.get("_nhl_pp_spare_until")))
        else:
            archived_games = nhl_pp_facts.Facts(directory, history, as_of)
    if probe:
        probe.mark("verify")
    large_nhl = cold and len(ordered) >= 400 and os.getenv("SPORTS_NHL_SHARED_PAGES_1226", "1") == "1"
    if large_nhl:
        # Keep both books' requests on the same immutable source pages.
        # No forecast moves ahead of a missing log or changes position.
        ordered = _nhl_order(ordered)
    reserve = _nhl_repeats(ordered) if large_nhl and split_ready else ()
    keep = ()
    aliases, hint_start, hint_stop, cold_pairs = None, 0, None, None
    if large_nhl and nhl_prices and split_ready and not reserve:
        ordered, keep = _pp_tail(ordered)
        reserve, assigned = set(), set()
    turn, waited, unread_full = set(), None, False
    if sport == "nhl" and archived_games and archived_games.first_reads and queue is not None:
        from . import nhl_pp_turns
        if nhl_pp_turns.enabled():
            waited = nhl_pp_turns.Turns(directory, as_of)
            queue.append(waited)
    if waited:
        # Every line that needs no read, then the ones that waited longest for theirs.
        unread_full = len(archived_games.ready) >= 400 and any(
            r["offer"]["scope"] != "first_period" and id(r) not in nhl_tail and r["_ladder_key"] not in archived_games.ready
            for r in ordered)
        checks = ()
        if (getattr(archived_games, "worker_due", False) and archived_games.due_end is not None
                and room >= nhl_pp_turns.BYTES * len(ordered)
                # Actual logs can exceed the estimate. Never let an older check
                # jump a new full game by default on a byte-limited board.
                and len(archived_games.spare) > 400 and os.getenv("SPORTS_NHL_PP_DUE_ORDER_1231") == "1"):
            checks = archived_games.spare.keys()
        ordered = waited.order(ordered, archived_games.ready, _pp_hint, checks)
    elif sport == "nhl" and archived_games and archived_games.ready:
        # Current full-game quotes always go first. Within each market,
        # finish verified in-memory games before the cold optional tail.
        # With the kept games, a cold full-game line no longer delays a first-period line that needs no read at all.
        waits = archived_games.first_reads
        if waits and len(archived_games.ready) >= 400:
            # Some unread full-game lines, others in each pass, still go before the first-period lines.
            unread = [r for r in ordered if r["offer"]["scope"] != "first_period" and id(r) not in nhl_tail
                      and r.get("_ladder_key") not in archived_games.ready]
            at = int(identity.instant(as_of).timestamp()) // 60 * 48 % max(1, len(unread))
            turn = {id(r) for r in (unread[at:] + unread[:at])[:48]}
        ordered.sort(key=lambda r: (waits and r.get("_ladder_key") not in archived_games.ready and id(r) not in turn,
                                    r["offer"]["scope"] == "first_period",
                                    r.get("_ladder_key") not in archived_games.ready))
    if nhl_tail:
        # An optional fixture gets only the time left by the established market queue.
        ordered.sort(key=lambda row: id(row) in nhl_tail)
    if (large_nhl and nhl_prices and hasattr(history, "plan_nhl") and end - time.monotonic() >= .5
            and os.getenv("SPORTS_NHL_PP_BATCH_1226", "1") == "1"):
        todo = ordered
        if archived_games and archived_games.ready:
            todo = [r for r in ordered if r.get("_ladder_key") not in archived_games.ready]
        if todo:
            if (metrics is not None and hasattr(history, "resident_nhl")
                    and os.getenv("SPORTS_NHL_PP_RESIDENT_1227", "1") == "1"):
                if todo is ordered and len(ordered) * 2048 <= room:
                    aliases = {}
                elif not turn and os.getenv("SPORTS_NHL_PP_WINDOW_1229", "1") == "1":
                    window = _pp_window(ordered, todo, nhl_tail, room)
                    if window:
                        hint_start, hint_stop = window
                        aliases = {}
                    elif (waited and not checks and split_ready and room >= 400 * 2048
                          and len(ordered) > room // 2048
                          and (len(archived_games.ready) + len(getattr(archived_games, "spare", ()))) * 2 < len(ordered)
                          and os.getenv("SPORTS_NHL_PP_COLD_PAIRS_1231", "1") == "1"):
                        # Only the mixed, currently unhandled prefix. The saved
                        # prefix and any off-calendar tail retain their turns.
                        begin, stop = len(ordered) - len(todo), len(ordered) - len(nhl_tail)
                        if (stop - begin >= 400
                                and all(row is todo[i] and "forecast" not in row
                                        and row["offer"].get("platform") == "prizepicks"
                                        for i, row in enumerate(ordered[begin:stop]))
                                and any(row["offer"]["scope"] == "first_period" for row in todo[:400])):
                            cold_pairs = {}
                            hint_start, hint_stop = begin, stop
            limit = hint_stop - hint_start if hint_stop is not None else None
            history.plan_nhl(path, _pp_order_hint(todo, players, aliases=aliases, alias_limit=limit, pairs=cold_pairs), as_of, end)
    if (large_nhl and nhl_prices and form_deadline is None and metrics is not None
            and archived_games and archived_games.first_reads and archived_games.ready):
        # After all read plans have their original deadlines. Only the
        # already verified PrizePicks rows can use this worker's spare time.
        end = archived_games.finish(ordered, end, metrics)
    mixed = archived_games if nhl_prices and getattr(archived_games, "late_left", None) is not None else None
    period_finish = (nhl_prices and not mixed and archived_games and archived_games.first_reads
                     and metrics is not None and metrics.get("_nhl_pp_finish_periods"))
    short_open = time.monotonic() if nhl_prices and metrics and metrics.get("_nhl_pp_short") else None
    ready_columns = None
    if probe:
        read_prior = probe.wrap("box", read_prior)
        read_split = probe.wrap("split", read_split)
        if archived_games:
            lookup = probe.wrap("lookup", archived_games.lookup)
    prior_games, box_reads = _nhl_readers(read_prior, 96 if split_ready else 24, reserve, len(keep))
    split_games, detail_reads = _nhl_readers(read_split, 96, reserve, len(keep))
    siblings = None
    if (sport == "nhl" and split_ready and not nhl_prices and room > 512
            and getattr(pending_hockey, "position_links", None) is not None):
        from . import nhl_position
        siblings = nhl_position.Siblings(ordered, pending_hockey, history, path, split_db, as_of, end)
    finish_end = wait_end
    hockey_rows = sum("forecast" not in r for r in ordered) if large_nhl and not nhl_prices else 0
    check_primed = (hockey_rows >= 24 and split_ready and room >= len(ordered) * 2048
                    and hasattr(history, "primed_nhl") and os.getenv("SPORTS_NHL_PRIMED_FIRST_1228", "1") == "1")
    progress_scale = 2
    middle_pages = scorer_pages = False
    if large_nhl and form_deadline is not None and not nhl_prices:
        # A mixed slate can still require hundreds of independent cold
        # reads. Only let it finish while making measurable progress. Keep
        # the half-complete rule for large slates and no extension for H2H.
        # Forecasts count toward slate size but never need these reads.
        # A 394-row history queue can finish on either side of 1,000 offers.
        middle_enabled = os.getenv("SPORTS_NHL_MIDDLE_1227", "1") == "1"
        middle = 200 <= hockey_rows < 400 and middle_enabled
        if middle and len(ordered) < 1000:
            progress_scale = 3
        # A day-ahead UD tab can add a full batch of period-only skaters
        # below 1,000 standard offers, on either side of 400 history rows.
        # Reuse the larger slate's pinned pages without changing either clock.
        # A 432-row board can have 248 joined forecasts and still need
        # 184 history turns. Only reuse the existing pinned page reader.
        # Keep the separate 200-row finish and progress gates unchanged.
        mid_pages = (160 <= hockey_rows < 200 and check_primed
                     and os.getenv("SPORTS_NHL_MID_PAGES_0101", "1") == "1"
                     and os.getenv("SPORTS_NHL_PERIOD_HINTS_1227", "1") == "1"
                     and os.getenv("SPORTS_NHL_UD_PRIMED_1230", "1") == "1")
        # Linked period skaters do not count toward _period_batch. An
        # overlapping scorer market still needs the same boxes and splits.
        # Share those pages inside the existing budgets and validate each use.
        can_share = (middle_enabled and (hockey_rows >= 200 or mid_pages) and len(ordered) < 1000 and split_ready
                     and os.getenv("SPORTS_NHL_MIDDLE_PAGES_1230", "1") == "1")
        period_pages = can_share and _period_batch(ordered)
        scorer_pages = (can_share and not period_pages and middle and check_primed
                        and os.getenv("SPORTS_NHL_UD_SCORER_PAGES_0101", "1") == "1"
                        and _scorer_batch(ordered))
        middle_pages = period_pages or scorer_pages
        if middle or (len(ordered) >= 1000 and hockey_rows >= 400):
            # Finish only a productive pass waiting on I/O. Keep the same
            # hard job, per-sport, CPU, memory and optional H2H budgets.
            finish_end = min(form_deadline, started + min(seconds, 23.0))
    if large_cfb and end - time.monotonic() >= 4:
        # Keep the original per-sport limit. Only missing histories get
        # extra time inside it. Optional meetings use the original cutoff.
        shared = cfb_window.prepare(ordered, events, players, as_of, memo, path, split_db if split_ready else None,
                                    started + (end - started) * .36, metrics)
        if shared and split_ready:
            prior_games = cfb_window.shared_reader(read_prior, shared)
        finish_end = cfb_window.wait_limit(started, seconds, form_deadline, len(ordered))
    if ((middle_pages or hockey_rows >= 400 and len(ordered) >= 1000) and form_deadline is not None and board_pages is not None
            and hasattr(history, "nhl_fact_source") and os.getenv("SPORTS_NHL_BOARD_PAGES_1229", "1") == "1"
            and time.monotonic() + .25 < end):
        # A verified resident page can save a duplicate prime. The history
        # read still requires a current identity, active pin and valid frame.
        from . import nhl_board_pages
        # Other sports can have used the shared extension before NHL starts.
        # The ordinary pass still has its own clock, including for cache hits.
        slate = nhl_board_pages.Slate(history, as_of, max(end, finish_end), share=share_board)
        board_pages.append(slate)
    period_hints = ({} if check_primed and os.getenv("SPORTS_NHL_UD_PRIMED_1230", "1") == "1" else None)
    if sport == "nhl" and len(ordered) >= 24 and hasattr(history, "prime_nhl"):
        # Link/identity is only a read hint. Every actual use still independently
        # verifies the current game, both teams and player below.
        primary, secondary, extra_ids = [], [], []
        for row in ordered:
            pid = (row.get("identity") or row.get("link") or {}).get("player_id")
            if isinstance(pid, str) and pid.startswith("nhl:"):
                (extra_ids if "forecast" in row else primary).append(pid)
                if split_ready and "forecast" not in row and splits.supported(sport, row["offer"]):
                    secondary.append(pid)
        # Underdog's period IDs can be absent from the full-game link
        # table. Resolve those skaters before the two bulk reads. These are
        # read hints only. The ordinary join below still verifies every row.
        # When the evening games lock the remaining board can contain
        # mostly day-ahead 1P lines with no full-game anchor. The disk
        # reader still batches 24+ verified skaters in the same snapshot.
        small_period = (not large_nhl and len(ordered) < 400 and not nhl_prices and split_ready
                        and os.getenv("SPORTS_NHL_SMALL_PERIOD_1228", "1") == "1"
                        and _period_batch(ordered))
        if ((large_nhl or small_period) and not nhl_prices and split_ready and usual_end - time.monotonic() >= 1
                and os.getenv("SPORTS_NHL_PERIOD_HINTS_1227", "1") == "1"):
            hinted = set()
            for row in ordered:
                link = row.get("link") or {}
                if "forecast" in row or row.get("identity") or link.get("player_id"):
                    continue
                o = row["offer"]
                if o.get("scope") != "first_period" or not splits.supported("nhl", o):
                    continue
                if len(hinted) >= 128 or time.monotonic() + 1 >= usual_end:
                    break
                try:
                    resolved = identity.resolve(o, events, players, now=as_of, memo=memo)
                    pid = resolved.get("player_id")
                    if small_period and (o.get("platform") != "underdog" or o.get("stat") != "shots_on_goal"
                                         or resolved.get("role") != {"C":"C","LW":"L","RW":"R","D":"D"}.get(o.get("role"))):
                        continue
                    if (resolved["resolved"] and isinstance(pid, str) and pid.startswith("nhl:nhl:")
                            and pid not in hinted and all(resolved.get(k) == v for k, v in link.items())):
                        hinted.add(pid)
                        primary.append(pid)
                        secondary.append(pid)
                        if (period_hints is not None and o.get("platform") == "underdog"
                                and o.get("stat") == "shots_on_goal" and o.get("variant") == "standard"
                                and not row.get("source_lock") and not row.get("research_log")
                                and resolved.get("source") == "nhl" and resolved.get("source_start") == o.get("start")
                                and resolved.get("role") in ("C", "L", "R", "D")
                                and resolved["role"] == {"C":"C", "LW":"L", "RW":"R", "D":"D"}.get(o.get("role"))):
                            period_hints[id(row)] = pid
                except (KeyError, TypeError, ValueError):
                    continue
            if hinted and metrics is not None:
                metrics["nhl_period_hints"] = len(hinted)
        # Never evict a missing player with a second load for a graded row.
        # On a sparse slate retain the normal single bulk seek.
        if (pending_hockey is not None and getattr(pending_hockey, "pp_enabled", False)
                and getattr(pending_hockey, "_pp_pids", None)):
            primary.extend(pending_hockey._pp_pids)
        primary = list(dict.fromkeys(primary))
        if len(primary) < 24:
            primary.extend(extra_ids)
        now = time.monotonic()
        if end - now >= 1:
            # Reserve time for matching, reading uncovered ids, building logs and H2H.
            try:
                boxes_due = min(usual_end, now + (usual_end - now) * .40)
                splits_due = now + (usual_end - now) * .75
                if scorer_pages and slate and secondary:
                    slate.prime_pair((path, primary, boxes_due), (split_db, secondary, splits_due))
                else:
                    prime = slate.prime if slate else lambda db, ids, until: history.prime_nhl(db, ids, as_of, until)
                    prime(path, primary, boxes_due)
                    if secondary:
                        prime(split_db, secondary, splits_due)
            except (sqlite3.Error, ValueError, OSError):
                pass
    if large_nhl and metrics is not None:
        metrics["nhl_prepare_ms"] = int(1000 * (time.monotonic() - started))
        # Report configured windows to the nearest millisecond. Subtracting
        # large monotonic timestamps can put an exact 23s just below 23000.
        metrics["nhl_wait_limit_ms"] = round(1000 * (max(end, wait_end) - started))
        if reserve:
            metrics["nhl_shared_slots"] = len(reserve)
        if finish_end > max(end, wait_end):
            metrics["nhl_finish_limit_ms"] = round(1000 * (finish_end - started))
    # A price-only pass used to repeat hundreds of box reads before its
    # first period. Stage exact companions, reserving bytes for full games.
    staged = {}
    # The ordinary estimate includes spaces and a link that do not cross
    # the compact PP wire. Never increase room here: it controls read turns.
    # Offer a bounded number of already checked, pinned periods to the
    # publisher for exact sizing *after* all the established entries.
    compact = metrics.pop("_nhl_pp_compact", None) if nhl_prices and sport == "nhl" and metrics else None
    pp_spare = metrics.pop("_nhl_pp_spare_until", None) if nhl_prices and large_nhl and metrics else None
    cold_spare = metrics.pop("_nhl_pp_cold_spare_until", None) if nhl_prices and large_nhl and metrics else None
    # The games with resident pages can fill half the slate before earlier
    # starts get a turn. Count unchecked keys too, and stop at 90% coverage.
    cold_turn = (cold_spare is not None and waited is not None and not mixed
                 and 10 * (len(archived_games.ready) + len(archived_games.spare)) < 9 * len(ordered))
    read_spare = cold_spare if cold_turn else pp_spare

    def spare_period(row, record, needed):
        if (compact is not None and len(compact) < 128 and needed <= 4096
                and row.get("_games_matched") and record["scope"] == "first_period"):
            compact[id(row)] = record

    board = None
    proofs = getattr(pending_hockey, "game_proofs", None)
    if (slate and check_primed and getattr(proofs, "board_source", None) and slate.left > 0
            and time.monotonic() + .25 < end and os.getenv("SPORTS_NHL_BOARD_FACTS_1229", "1") == "1"):
        try:
            from . import nhl_board_facts
            board = proofs.board = nhl_board_facts.Board(directory, as_of, proofs.board_source)
        except (ImportError, OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
            pass
    prev_shown = frozenset()
    sibling_keys = frozenset()
    prev_rotated = False
    prev_ages = None
    if sport == "nhl" and not nhl_prices and proofs is not None:
        from . import nhl_refresh
        carry_on = (proofs.carry_context[2] if proofs.carry_context is not None
                    else nhl_refresh.carry_enabled())
        if carry_on:
            prev_ages = nhl_refresh.saved_ages(directory)
    if sport == "nhl" and not nhl_prices and hockey_rows >= 24 and _nhl_prev_priority_on():
        prev_shown = _nhl_prev_shown(directory, board)
        if siblings:
            sibling_keys = frozenset(siblings.wanted) | frozenset(siblings.first)
        if prev_shown or sibling_keys:
            boxes_now = slate.primed(path) if slate else (history.primed_nhl(path, as_of) if hasattr(history, "primed_nhl") else frozenset())
            details_now = slate.primed(split_db) if slate else (history.primed_nhl(split_db, as_of) if hasattr(history, "primed_nhl") else frozenset())
            reordered = _nhl_prioritize_shown(ordered[:hockey_rows], as_of, boxes_now, details_now, prev_shown, sibling_keys, prev_ages=prev_ages)
            if metrics is not None:
                moved = sum(ordered[i] is not r for i, r in enumerate(reordered))
                if moved:
                    metrics["nhl_prev_prioritized"] = moved
            prev_rotated = bool(prev_shown and any(r.get("row_id") not in prev_shown for r in ordered[:hockey_rows]))
            ordered[:hockey_rows] = reordered
            del reordered
    elif sport == "nhl" and not nhl_prices and prev_ages and len(set(prev_ages.values())) > 1:
        # Smaller non-large slates: still read oldest carried records first so nothing expires unread.
        nf_count = sum("forecast" not in r and not r.get("price_ladder_only") for r in ordered)
        if nf_count >= 2 and all("forecast" not in r and not r.get("price_ladder_only") for r in ordered[:nf_count]):
            groups = [list(g) for _, g in groupby(ordered[:nf_count], _nhl_read_group)]
            groups.sort(key=lambda b: _nhl_batch_age(b, prev_ages))
            reordered = [r for g in groups for r in g]
            if metrics is not None:
                moved = sum(ordered[i] is not r for i, r in enumerate(reordered))
                if moved:
                    metrics["nhl_prev_prioritized"] = moved
            ordered[:nf_count] = reordered
            del reordered
    reserves = {}
    size_tail = None
    if (keep and nhl_prices and form_deadline is None and room >= 256_000
            and os.environ.get("SPORTS_NHL_PP_COMPANIONS_1226", "1") == "1"):
        if (turn or unread_full) and os.getenv("SPORTS_NHL_PP_READY_1228", "1") == "1":
            reserve_until = (getattr(archived_games, "read_until", None) if compact is not None
                             and os.getenv("SPORTS_NHL_PP_SEAL_1229", "1") == "1"
                             and os.getenv("SPORTS_NHL_PP_SAVED_TAIL_1229", "1") == "1" else None)
            turns = _pp_warm_turns(ordered, split_pairs, staged, end, turn, archived_games.ready, nhl_tail, reserve_until)
            if (mixed and reserve_until and metrics.get("_nhl_pp_size_room")
                    and os.getenv("SPORTS_NHL_PP_SIZE_TAIL_1229", "1") == "1"):
                size_tail = []
        else:
            turns = _pp_warm_turns(ordered, split_pairs, staged, end, late=nhl_tail)
    elif board:
        turns = board.turns(ordered, pending_hockey, siblings, slate, (path, split_db), end)
    elif sport == "cbb" and 48 <= len(ordered) <= 3000 and os.getenv("SPORTS_CBB_GROUP_HISTORY_1229", "1") == "1":
        from . import cbb_groups
        turns = cbb_groups.turns(ordered, box_logs)
    else:
        turns = ((i, r, False) for i, r in enumerate(ordered))
    # The once-only scheduling check can miss a stall after a fast
    # prefix. Give the remaining primed skaters a turn before another
    # slow seek. Keep the original order of every remaining disk group.
    # Never let reordering qualify a pass for an extra time allowance.
    # If earlier sports have used the shared window, primed groups cannot
    # earn another second. A slow middle chunk can still strand them between
    # the early (one third visited) and finish (half attached) checks. Most
    # first-period players already have links on a full first-scorer slate.
    # With time remaining in the shared window, only the normal half-attached
    # rule below may trigger a late reorder. A full set of linked players can
    # leave the period-only hint list empty even on a productive pass.
    base_only = max(wait_end, finish_end) <= end
    scorers_ready = (slate is not None and check_primed and hockey_rows >= 400 and len(ordered) >= 1000
                     and (base_only or os.getenv("SPORTS_NHL_UD_PRODUCTIVE_1231", "1") == "1")
                     and os.getenv("SPORTS_NHL_UD_BASE_1231", "1") == "1"
                     and sum("forecast" not in r and r["offer"].get("platform") == "underdog"
                             and r["offer"].get("stat") == "first_goal_scorer"
                             and r["offer"].get("scope") == "full_game" and bool((r.get("link") or {}).get("player_id"))
                             for r in ordered) >= 24)
    base_scorers = base_only and scorers_ready
    late_primed = (started + (end - started) * 2 / 3
                   if slate and (scorers_ready or period_hints and len(period_hints) >= 24)
                   and os.getenv("SPORTS_NHL_UD_LATE_1230", "1") == "1" else None)
    # A single slow seek can cross the ordinary cutoff before the late
    # check runs. A productive middle board with 400+ histories still
    # has its original wait window, but never a longer finish allowance.
    wait_primed = (late_primed and middle_pages and hockey_rows >= 400
                   and os.getenv("SPORTS_NHL_UD_WAIT_1231", "1") == "1")
    # A late seek can leave fewer than 24 period-only skaters. The normal
    # scheduling check skips that short tail, even with both pages already
    # primed for the very last skaters. Only reorder confirmed read hints,
    # during the same productive wait and inside the original deadline.
    short_period_wait = wait_primed and os.getenv("SPORTS_NHL_UD_SHORT_1231", "1") == "1"

    def forward_peers():
        # A candidate which missed the early reserve can still use the
        # ordinary final sweep. Never charge an attempted receipt twice.
        nonlocal peer_cursor
        if (time.monotonic() < position_stop - .1 and process_time() - cpu_start < 10.9 and room > 512):
            for target, resolved in unlinked_forwards[peer_cursor:]:
                pending_hockey.forward_peer(ordered, target, resolved, events, players, as_of, position_stop)
                peer_cursor += 1

    if probe:
        probe.mark("plan")
    time_deferred_offset = None
    time_deferred_reason = None
    for offset, row, warm in (turns if size_tail is None else chain(turns, size_tail)):
        # Finish a complete skater while both source windows are still open.
        # Unrelated cold reads may consume the rest of this worker pass.
        if (siblings and (siblings.anchor_due or siblings.separate) and offset and room > 512
                and _nhl_read_group(ordered[offset-1]) != _nhl_read_group(row)
                and time.monotonic() < pending_end - .1 and process_time() - cpu_start < 10.9):
            if siblings.anchor_due:
                siblings.finish_anchors(ordered, position_candidates, players, events, history, pending_end)
            if siblings.separate:
                siblings.finish(ordered, position_candidates + unlinked_forwards, players, events, pending_end)
        # Do not spend the shared allowance ahead of a pending warm lookup,
        # repricing, or a position form still waiting for its paired reader.
        if (early_peers and peer_cursor < len(unlinked_forwards)
                and pending_hockey.peer_turn(siblings, position_candidates)):
            forward_peers()
        cutoff = usual_end if "forecast" in row else end
        tick = time.monotonic()
        if (check_primed and warm != "board"
                and (tick < end - .025 or wait_primed and end <= tick < wait_end - .025
                     and offset * 3 >= hockey_rows and room >= (len(ordered) - offset) * 2048
                     and process_time() - cpu_start < 10.9)
                and (offset * 3 < hockey_rows and started + (end - started) / 3 <= tick
                     or late_primed and late_primed <= tick
                     and (attached * progress_scale >= hockey_rows or base_scorers and attached * 4 >= hockey_rows)
                     and (offset <= hockey_rows - 24
                          or short_period_wait and end <= tick and offset < hockey_rows - 1
                          and all(id(r) in period_hints for r in ordered[offset:hockey_rows])))
                and (not offset or _nhl_read_group(ordered[offset-1]) != _nhl_read_group(row))):
            # A slow bulk read or disk stall. Only the unvisited
            # history prefix can move. Keep all forecast and wire positions.
            check_primed = False
            boxes = slate.primed(path) if slate else history.primed_nhl(path, as_of)
            recovered = None
            if hasattr(history, "nhl_before_interrupt"):
                extra = history.nhl_before_interrupt(path, as_of), history.nhl_before_interrupt(split_db, as_of)
                if any(extra):
                    # A compressed board slot alone cannot guarantee a free
                    # read once its separate validation clock expires.
                    held = extra[0] | extra[1]
                    recovered = (held & (extra[0] | history.primed_nhl(path, as_of)),
                                 held & (extra[1] | history.primed_nhl(split_db, as_of)))
            if boxes or (recovered and recovered[0]):
                details = slate.primed(split_db) if slate else history.primed_nhl(split_db, as_of)
                if slate and recovered:
                    # The other half of a recovered pair can be complete
                    # without a board slot too. Only touch resident IDs.
                    slate.interrupted = {path: recovered[0], split_db: recovered[1]}
                padded = ((slate, path, split_db) if boxes and slate and os.getenv("SPORTS_NHL_STANDARD_PINS_1230", "1") == "1"
                          and any(p and p.padded for p in slate.files.values()) else None)
                tail = ordered[offset:hockey_rows]
                late = offset * 3 >= hockey_rows or prev_rotated
                if scorer_pages and slate and not late:
                    # Preserve the rotation the original bulk reads earned.
                    # A partial set of cached scorer pages must not introduce
                    # a new disk turn ahead of skaters at the deadline.
                    primed = history.primed_nhl(path, as_of)
                    if primed:
                        tail = _nhl_primed_first(tail, as_of, primed, history.primed_nhl(split_db, as_of),
                                                 period_hints, recovered=recovered,
                                                 prev_shown=prev_shown, sibling_keys=sibling_keys, prev_ages=prev_ages)
                    late = True
                tail = _nhl_primed_first(tail, as_of, boxes, details, period_hints if boxes else None,
                                         late=late, padded=padded, recovered=recovered,
                                         prev_shown=prev_shown, sibling_keys=sibling_keys, prev_ages=prev_ages)
                if metrics is not None:
                    metrics["nhl_primed_reordered"] = sum(ordered[i] is not r for i, r in enumerate(tail, offset))
                ordered[offset:hockey_rows] = tail
                row = ordered[offset]
                del tail
            tick = time.monotonic()
            if board and row.get("row_id") in board.used:
                continue
        if (cold_pairs and not warm and tick + .05 < cutoff and tick >= started + (end - started) / 3
                and 0 <= (offset - hint_start) * 3 < len(cold_pairs)):
            # Leave this skater and all reserved bytes alone. Look once
            # inside already pinned pages. No cold read to test availability.
            start = offset + 1
            pid = cold_pairs.get(id(row))
            while start < hint_stop and pid and cold_pairs.get(id(ordered[start])) == pid:
                start += 1
            boxes = history.resident_nhl(path, as_of)
            both = set(boxes).intersection(history.resident_nhl(split_db, as_of)) if boxes else ()
            if both and start < hint_stop:
                tail = _pp_mixed_resident(ordered[start:hint_stop], cold_pairs, both, (room - waited.held()) // 2048)
                metrics["nhl_reordered"] = sum(ordered[i] is not r for i, r in enumerate(tail, start))
                ordered[start:hint_stop] = tail
                del tail
            cold_pairs = None
            tick = time.monotonic()
        if (aliases and not warm and tick + .025 < cutoff and tick >= started + (end - started) / 3
                and 0 <= (offset - hint_start) * 3 < len(aliases)):
            # Less than a third of the full-game hints reached after a third
            # of the allowance. A slow split can do this even when the
            # box queries succeed. Leave the current skater's turn intact.
            start = offset + 1
            while (start < len(ordered) and ordered[start]["offer"].get("player_id")
                   == row["offer"].get("player_id")):
                start += 1
            boxes = history.resident_nhl(path, as_of)
            stop = len(ordered) - len(nhl_tail)
            if boxes and hint_stop is not None:
                stop = _pp_window_end(ordered, aliases, start, hint_stop, room)
            if boxes and start < stop:
                details = history.resident_nhl(split_db, as_of) if split_ready else ()
                tail = _pp_resident_first(ordered[start:stop], aliases, boxes, set(details))
                metrics["nhl_reordered"] = sum(ordered[i] is not r for i, r in enumerate(tail, start))
                ordered[start:stop] = tail
                del tail
            aliases = None
            tick = time.monotonic()
        # Only a productive large pass may finish under spare wall time.
        # No second pass or reuse of another snapshot. The CPU cap still applies.
        finishing = finish_end > tick >= wait_end and (
            attached * progress_scale >= hockey_rows if large_nhl else offset * 2 >= len(ordered))
        waiting = (tick >= cutoff and "forecast" not in row and attached > 0 and room >= 200
                   and (tick < wait_end or finishing) and process_time() - cpu_start < 11.0)
        # Require a quarter of the missing standard logs to have been attached.
        cbb_turn = cbb_stop is not None and attached * 4 >= cbb_rows and cbb_ordinary(row)
        cbb_late = cbb_turn and tick >= end and room >= 200 and cbb_live(tick)
        waiting = waiting or cbb_late
        if pending_turn:
            pending_end = (finish_end if finishing else wait_end) if waiting else end
            if waiting:
                ids_end = max(ids_end, pending_end)
        if waiting and metrics is not None:
            metrics["history_wait_rechecked"] = metrics.get("history_wait_rechecked", 0) + 1
            if finishing:
                field = "nhl_finish_checked" if large_nhl else "cfb_wait_rechecked"
                metrics[field] = metrics.get(field, 0) + 1
        save_prefix = (cfb_write_at is not None and cfb_write_at <= tick < end and offset * 10 < len(ordered) * 9
                       and attached > archived_games.hits and bool(archived_games.main[1]))
        # Only after an actual cutoff in the verified PP queue. A regular
        # turn already under way must keep its full read and byte priority.
        if (period_finish and end <= tick < period_finish and not warm and room >= 200
                and (row.get("price_ladder_only") or not archived_games.first) and id(row) not in nhl_tail):
            period_finish = None
            stop = archived_games.finish(ordered, end, metrics, periods_only=True)
            if stop > tick:
                mixed, cutoff, end = archived_games, stop, stop
                if metrics.pop("_nhl_pp_want_goalies", False):
                    # Only the unvisited suffix. Its ordinary cold turn has
                    # already expired. The pinned source closes after sealing.
                    metrics["_nhl_pp_goalie_tail"] = (history, path, ordered, offset, nhl_tail, events, players)
        # A large fresh PP slate can be cut short while most of its three
        # seconds were spent waiting on disk. Finish this same productive
        # turn within the worker's spare window. Never restart a sealed
        # queue, extend a pinned finish or count warm companions as progress.
        if (read_spare is not None and cutoff <= tick < read_spare and not mixed and not warm
                and not waiting and not (cold_turn and compact)
                and room >= 4096 * (1 + len(staged)) + (waited.held() if cold_turn else 0)
                and attached >= (16 if cold_turn else 40) and "forecast" not in row
                and not metrics.get("history_read_errors") and not metrics.get("split_read_errors")
                and not metrics.get("history_size_deferred") and process_time() - cpu_start < 2.75):
            waiting = True
            metrics["nhl_spare_rows"] = metrics.get("nhl_spare_rows", 0) + 1
            # A blocking mark still loses its turn. Only rows admitted by
            # this spare gate may resume normal reads after that deadline.
            if (getattr(archived_games, "worker_due", False)
                    and archived_games.due_end is not None and tick >= archived_games.due_end):
                archived_games.due_end = None
        if (short_open is not None and not warm and metrics.get("_nhl_pp_short")
                and not mixed and not staged and not reserves and not compact
                and 0 < end - tick <= (.35 if row.get("price_ladder_only") else .75)
                and len(ordered) - offset >= 200 and room >= 400
                and archived_games and waited and archived_games.hits >= 50
                and (tick - short_open) > .002 * archived_games.hits
                and not any(metrics.get(k) for k in ("history_read_errors", "split_read_errors", "history_size_deferred"))
                and getattr(archived_games, "sound", False)
                and archived_games.fast and len(archived_games.ready) >= 400
                and archived_games.rink and archived_games.box and archived_games.pinned
                and all(pin() for pin in archived_games.pinned)):
            # With no spare finish time, reserve part of the original
            # deadline only for a completely pinned prefix. Start a full
            # batch with 150ms left for scheduling jitter and pin checks.
            # A cold line always keeps its turn. A full game in this batch
            # uses the ordinary point calculation under the same clock.
            metrics.pop("_nhl_pp_short")
            from . import nhl_pp_columns
            batch = nhl_pp_columns.prefix(ordered, offset, archived_games, nhl_tail)
            if batch:
                seal = metrics.pop("_nhl_pp_columns")
                ready_columns = seal(nhl_pp_columns.remaining(archived_games, waited, nhl_tail, events, players, memo),
                                     batch)
            tick = time.monotonic()  # even a rejected prefix scan can consume the remaining time
        # Unproved rows retain their turn. Never reread an already proved
        # column. An earlier sibling lock still wins at publication.
        if ready_columns and not warm and id(row) in ready_columns and not row.get("source_lock"):
            metrics["history_time_deferred"] = metrics.get("history_time_deferred", 0) + 1
            continue
        if size_tail:
            if tick >= reserve_until or process_time() >= size_cpu:
                break
        elif (tick >= cutoff and not waiting) or room < 200 or save_prefix:
            if warm:
                continue
            if room >= 200 and not save_prefix:
                time_deferred_offset = offset
                time_deferred_reason = "cpu" if process_time() - cpu_start >= 11.0 else "wall"
            if metrics is not None:
                if save_prefix:
                    metrics["cfb_fact_reserve_ms"] = int(1000 * (end - tick))
                remaining = sum("forecast" not in r and id(r) not in staged
                                and (not board or r.get("row_id") not in board.used) for r in ordered[offset:])
                if remaining:
                    field = "history_size_deferred" if room < 200 else "history_time_deferred"
                    metrics[field] = metrics.get(field, 0) + remaining
                    if large_nhl and room >= 200:
                        reason = "cpu" if process_time() - cpu_start >= 11.0 else "wall"
                        metrics["nhl_" + reason + "_deferred"] = remaining
                    if large_cfb and room >= 200:
                        reason = "cpu" if process_time() - cpu_start >= 11.0 else "wall"
                        metrics["cfb_" + reason + "_deferred"] = remaining
                meetings_left = sum("forecast" in r for r in ordered[offset:])
                if meetings_left:
                    metrics["meetings_deferred"] = meetings_left
            # Only after an actual size stop, before any 1P attempt. Leave
            # prior logs and the original cutoff intact. These tentative
            # previews cannot touch SQL, change a lock or consume a late turn.
            if (size_tail is not None and room < 200 and tick + .04 < reserve_until
                    and not staged and not reserves and not compact and not archived_games.first
                    and not metrics.get("nhl_1p_attempted") and not metrics.get("history_time_deferred")
                    and not any(read.cache_info().misses for read in (*box_reads, *detail_reads))):
                size_cpu = process_time() + .012
                if not metrics["_nhl_pp_size_room"]() or not all(pin() for pin in archived_games.pinned):
                    break
                turns.close()
                reserve_until = tick + .025
                for i in range(offset, len(ordered)):
                    if i % 64 == 0 and (time.monotonic() >= reserve_until or process_time() >= size_cpu):
                        break
                    other = ordered[i]
                    if (other.get("price_ladder_only") and other.get("_ladder_key") in archived_games.ready
                            and other["offer"]["scope"] == "first_period" and id(other) not in nhl_tail):
                        size_tail.append((i, other, "reserve"))
                        if len(size_tail) == 64:
                            break
                if size_tail:
                    continue
            break
        if mixed and tick >= mixed.read_until and (warm is True or not mixed.late_ready(row, tick)
                                                   or mixed.periods_only and id(row) in nhl_tail):
            # Once the standard pass ends, skip even the identity work for
            # misses. Optional companions still have an ordinary turn later.
            if not warm:
                metrics["history_time_deferred"] = metrics.get("history_time_deferred", 0) + 1
            continue
        if nhl_prices and not warm and metrics and (short_open is not None or "_nhl_pp_columns" in metrics):
            row["_nhl_attempted"] = True
        if waited and not warm:
            waited.turn(row)
        if reserves and not warm:
            reserves.pop(id(row), None)  # Its ordinary turn is authoritative.
        o = row["offer"]
        if sport == "cfb" and o.get("pair"):
            from . import cfb_pairs
            try:
                room -= cfb_pairs.attach(row, events, players, as_of, memo, prior_games, room)
            except (KeyError, TypeError, ValueError, AttributeError, IndexError):
                pass
            continue
        extra = sport=="cod" and o.get("stat") in ("combo_kills","kd_ratio")
        period = sport == "nhl" and o.get("scope") == "first_period" and o.get("platform") == "prizepicks"
        if period and (not row.get("price_ladder_only") or "forecast" in row
                       or not nhl_period.eligible(o)):
            continue  # Never route these to a full-game or forecast reader.
        if period and not warm and nhl_prices and metrics is not None:
            metrics["nhl_1p_attempted"] = metrics.get("nhl_1p_attempted", 0) + 1
        detail = split_ready and (period or splits.supported(sport,o)) and "forecast" not in row
        final = o.get("stat") in pp_final.ALL
        if final and ("forecast" in row or not pp_final.eligible(o) or o["stat"] == pp_final.ANY and not detail):
            continue
        if (not detail and not extra and not final and not period and o.get("stat") not in research.MARKETS.get(sport, {})
                and o.get("stat") not in research.LOG_ONLY.get(sport, {})):
            continue
        try:
            maps = None if detail else (tuple(range(1,10)) if extra and o["scope"]=="series" else settle.positions(o["scope"]))
            if (maps is not None) != (sport in ("cod", "valorant")):
                continue
            proof = swaps.get(cod_slots.person(o)) if sport=="cod" else None
            if extra and o["stat"]=="combo_kills":
                proof = cod_extra.partners(o,all_offers,swaps,events,players,as_of,memo)
                if proof is None:
                    continue
            defender_history = False
            if nhl_prices and sport == "nhl" and o.get("player_id") == "nhl:prizepicks:294902":
                from . import nhl_pp_defender
                proof = nhl_pp_defender.defender(row, events, players, as_of)
                if not proof:
                    continue
                defender_history = o["stat"] != "goals"
            if id(row) in nhl_tail:
                proof = nhl_price_rosters.resolve(nhl_tail[id(row)], o, as_of)
                if not proof:
                    continue
            direct_identity = proof is None
            proof = proof or identity.resolve(o, events, players, now=as_of, memo=memo)
            if (sport == "nhl" and not nhl_prices and not proof["resolved"]
                    and proof.get("reason") == "unverified_player_event_team" and "forecast" not in row
                    and o.get("scope") == "full_game" and set(row.get("link") or {}) == {"event_id"}):
                from . import nhl_recalled
                if recalled is None:
                    recalled = nhl_recalled.lookup(directory, rows, events, players, as_of)
                if id(row) in recalled:
                    past = nhl_recalled.history(row, recalled[id(row)], prior_games, split_games, as_of)
                    if past:
                        cost = len(json.dumps(past, allow_nan=False).encode()) + 40
                        if cost <= room:
                            row["research_log"] = past
                            room -= cost
                            attached += 1
                            if metrics is not None:
                                metrics["nhl_recent_form"] = metrics.get("nhl_recent_form", 0) + 1
                    continue
            if (fcs_teams and o.get("team") in fcs_teams and o.get("stat") == "pp_anytime_td" and not proof["resolved"]
                    and proof.get("reason") == "unverified_player_event_team"):
                if fcs is None:
                    fcs = cfb_spare.prices(directory, rows, events, as_of)
                proof = fcs.get(id(row), proof)
            shift = sport == "cod" and bool((proof.get("proof") or {}).get("paired_slot")) and "forecast" not in row
            if (not proof["resolved"] and extra and o["stat"] == "kd_ratio" and o.get("scope")=="map3"
                    and "forecast" not in row and o.get("variant")=="standard"
                    and proof.get("reason") == "unverified_player_event_team"):
                third = thirds.get(cod_slots.person(o))
                if (third and isinstance(row.get("link"), dict)
                        and all(row["link"].get(k) == third[k] for k in ("player_id","event_id"))):
                    proof = third
                    shift = True
            if not proof["resolved"] and sport == "valorant" and "forecast" not in row and not row.get("link"):
                research_player = _vlr_research(o, events, players, as_of)
                if research_player:
                    proof = research_player
                    shift = True
            if (not shift and not proof["resolved"]) or any(proof.get(k) != v for k, v in row.get("link", {}).items()):
                continue
            pid, eid = proof["player_id"], proof["event_id"]
            if final and not pp_final.target(o, proof):
                continue
            if "forecast" in row and any((row.get("identity") or {}).get(k) != proof[k] for k in ("player_id","event_id")):
                continue
            if sport == "cod" and not titles.get(eid):
                continue
            if warm == "reserve" and (row.get("source_lock") or proof.get("source_start") != o["start"]):
                continue  # Optional previews may neither introduce nor modify a lock.
            if (shift or final or period) and identity.instant(proof["source_start"]) < identity.instant(o["start"]):
                k = (o["platform"], o["event_id"])
                stamp = proof["source_start"]
                locks[k] = min(locks.get(k, stamp), stamp, key=identity.instant)
            if period and not detail:
                continue
            if keep and not period and len(reserve) < len(keep) and pid not in assigned:
                # Route an official player once. A later spelling, role, team
                # or second provider ID cannot move a page to another cache.
                assigned.add(pid)
                if o.get("player_id") in keep:
                    reserve.add(pid)
            if detail:
                if period:
                    evidence = nhl_period.target(o, proof, as_of)
                    if not evidence:
                        continue
                if sport == "nhl" and (period or o["stat"] in ("pp_skater_fantasy", "power_play_points", "shots_on_goal")):
                    from offer_contracts import nhl_market
                    if o["stat"] == nhl_market.STAT and not nhl_market.eligible(o):
                        continue
                    if nhl_market.precise(o.get("platform"), o["stat"], o["scope"]):
                        roles = {"F": ("C", "L", "R"), "D": ("D",), "LW": ("L",), "RW": ("R",), "C": ("C",)}
                        if (proof.get("source") != "nhl" or proof.get("role") not in roles.get(o.get("role"), ())
                                or not proof.get("team_id") or not proof.get("opponent_id")
                                or proof["team_id"] == proof["opponent_id"]):
                            if (getattr(pending_hockey, "position_links", None) is not None and not nhl_prices
                                    and o.get("platform") == "underdog" and o["scope"] == "first_period"
                                    and o["stat"] == "shots_on_goal"):
                                from offer_contracts import nhl_peer
                                candidates = position_candidates if row.get("link") else unlinked_forwards
                                if waiting:
                                    position_stop = finish_end if finishing else wait_end
                                if len(candidates) < (16 if row.get("link") else nhl_peer.room()):
                                    candidates.append((row, proof))
                            continue
            current = ((lookup if probe else archived_games.lookup)(
                row, proof, detail, warm if warm == "reserve" else warm is True) if archived_games else None)
            if mixed and current == [] and not warm and not row.get("_nhl_pp_late"):
                # The deadline crossed inside this lookup, after the precheck.
                if (row.get("_nhl_attempted") and time.monotonic() >= mixed.late_stop
                        and "_game_binding" not in row):
                    row.pop("_nhl_attempted")  # no underlying lookup was made
                metrics["history_time_deferred"] = metrics.get("history_time_deferred", 0) + 1
                continue
            board_stop = None
            if warm == "board":
                # This prefix may only hit both pinned databases. A miss
                # gets its ordinary turn in the unchanged skater order.
                if room < (len(ordered) - len(board.used)) * 2048 + nhl_board_facts.PER_ROW:
                    continue
                hit = detail and board.lookup(row, proof, players, events, proofs, slate, (path, split_db))
                if not hit:
                    continue
                current, board_stop = hit
                warm = False
            if current is not None:
                card = {"games": current}
            elif warm in ("saved", "reserve"):
                continue  # Never spend an early disk read on an optional period.
            elif detail:
                if warm:
                    # Both IDs must have independently resolved against this
                    # game, with identical clocks. Never fall through to SQL.
                    if (not period or not split_pairs or split_pairs[0] !=
                            (sport, pid, eid, as_of, o["start"], proof["source_start"])):
                        continue
                if period and not warm and o.get("stat") in ("goals", "assists", "points"):
                    # Old shot-only packets cannot prove a score or zero.
                    # A packet is necessary, never sufficient. A full join
                    # and all the original checks still run for any score.
                    facts = split_games(pid)
                    if not any(isinstance((x.get("context") or {}).get("first_period_score"), list) for x in facts):
                        if metrics is not None and facts:
                            name = "nhl_1p_no_score_packet"
                            metrics[name] = metrics.get(name, 0) + 1
                        continue
                boxes, facts = split_pairs[1:3] if warm else (prior_games(pid), split_games(pid))
                card = {"games": splits.games(sport, o, proof, boxes, facts, as_of,
                                               _pairs=split_pairs, pp_research=period)}
                if (siblings and (siblings.wanted or siblings.first and o["stat"] == "first_goal_scorer")
                        and card["games"] and process_time() - cpu_start < 10.9):
                    siblings.observe(row, proof, split_pairs, pending_end)
                del boxes, facts
            elif final:
                from . import final_values
                card = {"games":final_values.games(o,proof,prior_games(pid),as_of)}
            elif extra:
                card = {"games":cod_extra.card(o,proof,prior_games,titles[eid],as_of,scores)}
            elif (price_reader and o["scope"] == "full_game"
                  and (sport == "nhl" or len(research.MARKETS["cfb"].get(o["stat"], ())) == 1)):
                card = {"games": price_reader(prior_games(pid), o, proof, as_of)}
            else:
                # Identity and SQL can each cross the finish cutoff.
                if cbb_turn and cbb_expired():
                    continue
                boxes = prior_games(pid)
                if cbb_turn:
                    if cbb_expired():
                        continue
                    cbb_late = time.monotonic() >= end
                card = research.card(boxes, sport, pid, o["stat"], o["line"], o["scope"],
                                     positions=maps, before=o["start"], known_by=as_of, game_limit=120,
                                     include_map_stats=bool(maps and map_logs is not None and len(map_logs) < 96 and not shift),
                                     include_box_stats=box_logs is not None and len(box_logs) < 96 and not shift and not cbb_late,
                                     context_filter={"title_id": titles[eid]} if sport == "cod" else None,
                                     **({"games_only": True} if cbb_late else {}))
                del boxes
                # Card selection can pause after SQL. Skip optional work
                # and recheck the finish deadline before publishing.
                if cbb_turn and not cbb_late and time.monotonic() >= end:
                    cbb_late = True
            if sport == "cod":
                mix = [m for m in map_mix(eid) if m["position"] in maps]
                if mix:
                    from .cod_maps import player_mix
                    if not extra:
                        mix = player_mix(mix, prior_games(pid), o["stat"], titles[eid], eid, as_of)
                    size = len(json.dumps(mix).encode()) + 30
                    if size <= room:
                        row["map_mix"] = mix
                        room -= size
            games = [[g["event_id"], g["start"], g.get("opponent"), g["value"]] for g in card["games"]]
            if not games or any(g[0] == eid for g in games):
                continue
            if game_teams is not None and not maps and not shift:
                # The games are already in hand: whom he played, and where, for this player's forecast cards too.
                named = game_teams.setdefault(pid, {})
                for g in card["games"][:20]:
                    if g.get("opponent"):
                        named.setdefault(g["event_id"], [str(g["opponent"]), (g.get("context") or {}).get("home")])
            logs = map_logs if maps else box_logs if o["scope"] == "full_game" else None
            if (not cbb_late and logs is not None and not extra and not detail and not final and not shift and row.get("row_id")
                    and o.get("revision") and len(logs) < 96):
                # Keep bounded references for the optional final pass. No new history reads.
                logs[row["row_id"]] = ([o["revision"], pid, eid, o["stat"], o["scope"]], card["games"][:20])
            if not cbb_late and not price_reader and proof.get("opponent_id") is not None:
                meetings = [g for g, raw in zip(games, card["games"]) if _against(raw, proof, tags)][:10]
                if meetings:
                    size = len(json.dumps(meetings).encode()) + 30
                    if size <= room:
                        row["meetings"] = meetings
                        room -= size
            if "forecast" in row:
                continue
            games = games[:20]
            record = {"player_id": pid, "event_id": eid, "stat": o["stat"], "scope": o["scope"], "games": games}
            import history_point
            # Additional pinned full-game values are history only. A late
            # pass cannot issue a projection or relax an earlier lock.
            full_finish = row.get("_nhl_full_finish")
            point = None if period or cbb_late or defender_history or full_finish else history_point.estimate(
                ((g[0],g[1],g[3]) for g in games), eid, before=as_of)
            if point:
                record["point"] = point
            if detail:
                record["verified_splits"] = True
            if period:
                record["nhl_1p"] = [nhl_period.seal(o, record, as_of, evidence), evidence]
                if not nhl_period.checked(o, record, as_of):
                    continue
            if ((row.get("_nhl_period_finish") or full_finish) and (not row.get("_games_matched")
                    or time.monotonic() >= mixed.late_stop or not all(pin() for pin in mixed.pinned))):
                continue
            skater = sport == "nhl" and detail and o["stat"] == "pp_skater_fantasy"
            if skater:
                parts = [g["parts"] for g in card["games"][:20]]
                record["skater"] = [nhl_market.seal(row, record, parts), parts]
            if final:
                parts = [] if o["stat"] == pp_final.ANY else [g["parts"] for g in card["games"][:20]]
                record["pp_final"] = [pp_final.seal(row, record, parts), parts]
            if extra and o["stat"]=="combo_kills":
                record["player_id"]=o["player_id"]
                record["participants"]=[pid, proof["partner"]]
            if shift:
                record["schedule_difference"] = proof["source_start"]
            if (sport == "cfb" and point and (row.get("quote") or {}).get("missing_reason") == "quote_differs"):
                from history_point.cfb_form import bind
                bind(row, record, as_of, proof)
            needed = len(json.dumps(record, ensure_ascii=True, allow_nan=False).encode()) + (140 if shift else 40)
            exact_nhl = sport == "nhl" and detail and (skater or o["scope"] == "first_period" or
                         (o["stat"] == "power_play_points" and o.get("platform") == "prizepicks"))
            if exact_nhl or final:
                link = {"event_id": eid, "player_id": pid}
                needed += len(json.dumps(link).encode()) + 12
            if warm == "reserve":
                if (needed <= 4096 and not row.get("source_lock") and time.monotonic() < reserve_until
                        and (not size_tail or process_time() < size_cpu)):
                    reserves[id(row)] = record
                continue
            if warm:
                if needed <= 4096 and time.monotonic() < end:
                    staged[id(row)] = (row, record, link, needed)
                continue
            if id(row) in nhl_tail or row.get("_nhl_pp_late"):
                if needed + sum(entry[3] for entry in staged.values()) > room:
                    if period:
                        spare_period(row, record, needed)
                    if row.get("_nhl_pp_late"):
                        metrics["history_size_deferred"] = metrics.get("history_size_deferred", 0) + 1
                    continue
                row["_nhl_price_tail"] = True  # local to price_options, never part of the log
            if needed <= (room - waited.held() if waited and period else room):
                if cbb_late and cbb_expired():
                    continue
                if cbb_late and metrics is not None:
                    metrics["cbb_wait_logs"] = metrics.get("cbb_wait_logs", 0) + 1
                row["research_log"] = record
                if nhl_prices and direct_identity and metrics and "_nhl_full_proofs" in metrics and o["scope"] == "full_game":
                    metrics["_nhl_full_proofs"][o["offer_id"]] = proof  # transient, only until this worker pass is sealed
                if exact_nhl or final:
                    row["link"] = link
                if college_proofs is not None and not cbb_late and not final and not cfb_prices:
                    college_proofs.observe(row, proof, as_of)
                if sport == "nhl" and not nhl_prices and getattr(pending_hockey, "game_proofs", None) is not None:
                    pending_hockey.game_proofs.observe(row, proof, as_of)
                    if board and detail:
                        if board_stop is not None:
                            board.used[row["row_id"]] = board_stop
                        elif current is None:
                            board.capture(row, proof, card["games"], players, events, proofs, slate, (path, split_db))
                room -= needed
                attached += 1
                if skaters is not None and point:
                    skaters.add(row, proof, prior_games, card["games"])
                if point and not shift:
                    for ours in boards:
                        ours.add(row, proof, prior_games)
                if (sport == "cfb" and point and o["scope"] == "full_game" and (not cfb_prices or o.get("variant") == "standard")
                        and o["stat"] in ("pass_yds", "pass_rush_yds") and len(qb) < 96):
                    if pid not in qb_history and qb_room > 0:
                        prior = prior_games(pid)  # still in the same player's memoized read
                        if len(prior) <= qb_room:
                            qb_history[pid] = prior
                            qb_room -= len(prior)
                    if pid in qb_history:
                        qb.append((row, proof, qb_history[pid]))
            elif period:
                spare_period(row, record, needed)
        except (KeyError, ValueError, TypeError):
            continue
    if probe:
        probe.mark("rows")
    if (time_deferred_offset is not None and sport == "nhl" and not nhl_prices
            and proofs is not None and room >= 200):
        from . import nhl_refresh
        carry_stats = {} if metrics is not None else None
        carried_n, room = nhl_refresh.carry_deferred(
            directory, ordered[time_deferred_offset:], as_of, room, events, players, memo,
            history, path, split_db, split_ready, proofs, locks, failed_pids,
            board=board, form_deadline=form_deadline,
            cpu_left=max(0.0, 11.0 - (process_time() - cpu_start)),
            cpu_clock=process_time, stats=carry_stats,
        )
        if metrics is not None and carry_stats:
            for k, v in carry_stats.items():
                metrics[k] = v
        if carried_n:
            attached += carried_n
            if metrics is not None:
                metrics["nhl_deferred_carried"] = carried_n
                for mkey in ("history_time_deferred",
                             "nhl_" + time_deferred_reason + "_deferred" if large_nhl else ""):
                    if mkey and mkey in metrics:
                        left = metrics[mkey] - carried_n
                        if left > 0:
                            metrics[mkey] = left
                        else:
                            metrics.pop(mkey, None)
    # Spend only what the full-game pass left. A companion can never
    # evict another log. Keep the existing price, lock and evidence clock.
    if staged:
        kept = 0
        for row, record, link, needed in staged.values():
            if needed <= room:
                row.update(research_log=record, link=link)
                attached += 1
                kept += 1
                room -= needed
            else:
                spare_period(row, record, needed)
        if metrics is not None:
            metrics["nhl_1p_attempted"] = metrics.get("nhl_1p_attempted", 0) + len(staged)
            metrics["nhl_1p_warm"] = kept
            if kept < len(staged):
                metrics["history_size_deferred"] = metrics.get("history_size_deferred", 0) + len(staged) - kept
    # A size stop may only use the separate in-memory preview above.
    # All other previews retain the original time-only cutoff requirement.
    deferred = "history_size_deferred" if size_tail else "history_time_deferred"
    if (reserves and not compact and metrics.get(deferred, 0) >= len(reserves)
            and (size_tail or not metrics.get("history_size_deferred")) and all(pin() for pin in archived_games.pinned)):
        compact.update(reserves)
        archived_games.hits += len(reserves)
        archived_games.first += len(reserves)
        metrics["nhl_1p_attempted"] = metrics.get("nhl_1p_attempted", 0) + len(reserves)
        metrics[deferred] -= len(reserves)
    warm_history = slate if middle_pages and slate and hasattr(history, "warm_nhl") else history
    if (sport == "nhl" and pending_hockey is not None and not nhl_prices and room >= 200
            and os.environ.get("SPORTS_NHL_PENDING_WARM_1226", "1") == "1"):
        pending_hockey.finish_warm(warm_history, path, events, players, as_of, memo, end, metrics)
    if (sport == "nhl" and pending_hockey is not None and not nhl_prices and proofs is not None
            and room >= 200 and (pending_hockey.wait or pending_hockey._later
                                 or getattr(pending_hockey, "_timed_out", None))):
        from . import nhl_refresh
        p_carried, room = nhl_refresh.carry_pending_unresolved(
            directory, pending_hockey, as_of, room, events, players, memo,
            history, path, proofs, locks, failed_pids,
            form_deadline=form_deadline,
            cpu_left=max(0.0, 11.0 - (process_time() - cpu_start)),
            cpu_clock=process_time,
        )
        if p_carried and metrics is not None:
            metrics["nhl_pending_carried"] = metrics.get("nhl_pending_carried", 0) + p_carried
            if "nhl_pending_box_unseen" in metrics:
                left = metrics["nhl_pending_box_unseen"] - p_carried
                if left > 0:
                    metrics["nhl_pending_box_unseen"] = left
                else:
                    metrics.pop("nhl_pending_box_unseen", None)
    if archived_games and prepared is not None:
        try:
            if (nhl_prices and metrics and "_nhl_pp_columns" in metrics
                    and metrics.get("history_time_deferred") and not metrics.get("history_size_deferred")
                    and not metrics.get("history_read_errors") and not metrics.get("split_read_errors")):
                from . import nhl_pp_columns
                metrics["_nhl_pp_pins"] = nhl_pp_columns.remaining(
                    archived_games, waited, nhl_tail, events, players, memo)
            # A cold worker can publish more logs than the quarter-second
            # index check certifies for reuse. Finish only these same checks
            # inside the existing PP allowance, never ahead of pending seals.
            if (nhl_prices and archived_games.first_reads and metrics and metrics.get("history_time_deferred")
                    and not any(metrics.get(k) for k in (
                        "history_size_deferred", "history_read_errors", "split_read_errors"))):
                archived_games.group_fresh = os.getenv("SPORTS_NHL_PP_FRESH_MARKS_1231", "1") == "1"
            if (pp_spare is not None and archived_games.first_reads and not mixed and not compact
                    and attached >= 40 and not any(metrics.get(k) for k in (
                        "_nhl_pp_pins", "_nhl_pp_seal_periods", "history_size_deferred",
                        "history_read_errors", "split_read_errors"))
                    and os.getenv("SPORTS_NHL_PP_DETACH_1231", "1") == "1"):
                archived_games.detach(spare=lambda: time.monotonic() < pp_spare and process_time() - cpu_start < 2.75)
            else:
                archived_games.detach()
            prepared.append(archived_games)
            if metrics is not None:
                metrics[sport + "_fact_hits"] = archived_games.hits
                if sport == "nhl":
                    metrics["nhl_1p_fact_hits"] = archived_games.first
                if sport == "nhl" and archived_games.first_reads:
                    metrics.update(nhl_facts_changed=archived_games.stale, nhl_facts_waiting=len(archived_games.spare))
                    if archived_games.due_stopped:
                        metrics["history_time_deferred"] = metrics.get("history_time_deferred", 0) + 1
                    for label, source in (("box", archived_games.box), ("detail", archived_games.rink)):
                        if source is not None and source.stamp is None:
                            metrics["nhl_unstamped_" + label] = 1
                    if archived_games.box is None:
                        metrics["nhl_no_box_pin"] = 1
        except nhl_pp_facts.BAD:
            if metrics is not None:
                metrics[sport + "_fact_errors"] = 1
    if probe:
        probe.mark("detach")
    if large_nhl and metrics is not None:
        if board:
            metrics["nhl_board_fact_hits"] = len(board.used)
            metrics["nhl_board_fact_candidates"] = len(board.out)
        metrics["nhl_elapsed_ms"] = int(1000 * (time.monotonic() - started))
        metrics["nhl_cpu_ms"] = int(1000 * (process_time() - cpu_start))
        metrics["nhl_box_reads"] = sum(read.cache_info().misses for read in box_reads)
        metrics["nhl_detail_reads"] = sum(read.cache_info().misses for read in detail_reads)
    if sport == "cfb" and cfb_prices and metrics is not None:
        metrics["cfb_elapsed_ms"] = int(1000 * (time.monotonic() - started))
        metrics["cfb_cpu_ms"] = int(1000 * (process_time() - cpu_start))
        metrics["cfb_box_reads"] = sum(read.cache_info().misses for read in box_reads)
        metrics["cfb_detail_reads"] = sum(read.cache_info().misses for read in detail_reads)
    if locks:
        for row in rows:
            o = row["offer"]
            lock = locks.get((o.get("platform"), o.get("event_id")))
            if lock and identity.instant(lock) < identity.instant(o["start"]):
                row["source_lock"] = lock
                info = row.get("join") or row.get("quote")
                if info and info.get("expires_at") and identity.instant(info["expires_at"]) > identity.instant(lock):
                    info["expires_at"] = lock
    if siblings and siblings.attempted:
        position_candidates = [item for item in position_candidates if id(item[0]) not in siblings.attempted]
    # G8b (SPORTS_NHL_RESTART_0101): when the read loop finished at form_deadline, give already-computed
    # in-memory position comparisons their own <=150 ms wall slice (bounded by the existing 80 ms
    # pending_hockey.remaining cap, zero SQLite disk I/O) instead of dropping them to 0.
    # Never extend forward_peers past position_stop.
    pos_finish_stop, pos_margin = position_stop, .1
    sib_finish_stop, sib_margin = pending_end, .1
    if (sport == "nhl" and not nhl_prices and pending_hockey is not None
            and pending_hockey.remaining > 0 and process_time() - cpu_start < 10.9 and room > 512
            and os.getenv("SPORTS_NHL_RESTART_0101", "1").strip().lower() not in ("0", "false", "off", "no")):
        if siblings and siblings.ready:
            seen_pos = {id(item[0]) for item in position_candidates} | siblings.attempted
            for saved in siblings.ready.values():
                if len(position_candidates) >= 16:
                    break
                if id(saved[0]) not in seen_pos:
                    position_candidates.append((saved[0], saved[1]))
                    seen_pos.add(id(saved[0]))
        own_pos = time.monotonic() + min(0.15, pending_hockey.remaining + 0.05)
        if own_pos > pos_finish_stop:
            pos_finish_stop, pos_margin = own_pos, .01
        if own_pos > sib_finish_stop:
            sib_finish_stop, sib_margin = own_pos, .01
    if (position_candidates and time.monotonic() < pos_finish_stop - pos_margin
            and process_time() - cpu_start < 10.9 and room > 512):
        from . import nhl_position
        nhl_position.stage(ordered, position_candidates, pending_hockey, players, events, warm_history,
                           path, split_db, as_of, pos_finish_stop, siblings)
    if peer_cursor < len(unlinked_forwards):
        forward_peers()
    if (siblings and siblings.separate and time.monotonic() < sib_finish_stop - sib_margin
            and process_time() - cpu_start < 10.9 and room > 512):
        siblings.finish(ordered, position_candidates + unlinked_forwards, players, events, sib_finish_stop)
    if skaters is not None:
        room = skaters.put(room, metrics, rows)
    for ours in boards:
        room = ours.put(room, metrics)
    if qb and room >= 420 and time.monotonic() < end:
        try:
            from history_point import cfb_usage
            cfb_usage.attach(qb, as_of, room, end)
        except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
            pass  # Keep the original control and all existing logs.
    if pending_cbb is not None and sport == "cbb" and room >= 512:
        # member.build needs a quarter second left to publish the rows.
        extra = {}
        if cbb_stop is not None and attached * 4 >= cbb_rows:
            extra = dict(finish_end=min(cbb_stop, started + seconds - .25), cpu_end=cpu_start + 7.0)
        pending_cbb.collect(events, players, as_of, memo, prior_games,
                            min(end, started + seconds - .25), metrics=metrics, rows=rows, **extra)
    if cbb is not None:
        limit = cbb_stop if cbb_stop is not None and attached * 4 >= cbb_rows else end
        cbb.finish(metrics, time.monotonic() + .125 < limit and process_time() - cpu_start < 6.875)
    if cbb_rows >= 400 and metrics is not None:
        metrics["cbb_elapsed_ms"] = int(1000 * (time.monotonic() - started))
        metrics["cbb_cpu_ms"] = int(1000 * (process_time() - cpu_start))
        metrics["cbb_box_reads"] = sum(read.cache_info().misses for read in box_reads)
        limit = cbb_stop if cbb_stop is not None and attached * 4 >= cbb_rows else end
        metrics["cbb_cutoff_ms"] = int(1000 * (limit - started))
        metrics["cbb_time_deferred"] = (metrics.get("history_time_deferred", 0)
                                        + metrics.get("cbb_pending_time_deferred", 0))
    if sport == "nhl" and nhl_prices and metrics and "_nhl_named" in metrics and room >= 512:
        # Preserve the ordinary reader's deadline even if another optional pass got more wall time.
        stop = min(usual_end, end, mixed.read_until if mixed else end)
        tick = time.monotonic()
        if tick + .15 < stop and process_time() - cpu_start < 2.85:
            from . import nhl_named_games
            primary, named = metrics["_nhl_named"]
            try:
                nhl_named_games.collect(primary, rows, named, events, players, as_of,
                                        prior_games, split_games, tick + .05)
            except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
                named.clear()
    if sport == "nhl" and not nhl_prices and getattr(pending_hockey, "has_stale", False):
        # Release held page references even when the normal reader used all of its time.
        spare = room > 512 and time.monotonic() < end and process_time() - cpu_start < 10.9
        pending_hockey.finish_stale(end if spare else 0.)
    if (sport == "nhl" and pending_hockey is not None and not nhl_prices and proofs is not None
            and room >= 200 and getattr(pending_hockey, "_stale_carry", None)):
        from . import nhl_refresh
        s_carried, room = nhl_refresh.carry_pending_unresolved(
            directory, pending_hockey, as_of, room, events, players, memo,
            history, path, proofs, locks, failed_pids,
            form_deadline=form_deadline,
            cpu_left=max(0.0, 11.0 - (process_time() - cpu_start)),
            cpu_clock=process_time,
            stale_only=True,
        )
        if s_carried and metrics is not None:
            metrics["nhl_pending_carried"] = metrics.get("nhl_pending_carried", 0) + s_carried
    # Identity comes last. No new page or independent extension to either clock.
    if sport == "nhl" and pending_hockey is not None and not nhl_prices:
        repricing = getattr(proofs, "repricing", None)
        # A full board has already spent its page checks. Its unused
        # verification time can cover IDs without displacing any game log.
        if repricing is not None and repricing.requests:
            started_ids = time.monotonic()
            allowance = min(board.left, slate.left) if board is not None else pending_hockey.remaining
            if allowance >= .01 and started_ids + .01 < ids_end and process_time() - cpu_start < 10.9:
                requested = len(repricing.requests)
                repricing.verify(directory, events, players, as_of, memo,
                                 min(ids_end, started_ids + min(.035, allowance)))
                cost = time.monotonic() - started_ids
                if board is not None:
                    board.left -= cost
                    slate.left -= cost
                else:
                    pending_hockey.remaining -= cost
                if metrics is not None:
                    metrics.update(nhl_price_id_checks=requested, nhl_price_id_verified=len(repricing.approved),
                                   nhl_price_id_ms=int(1000 * cost))
    return attached
