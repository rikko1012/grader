"""Additional, research-only PrizePicks lines on the NBA and NFL player cards.

The sports stream stores one copy of the event and athlete per market. The
web service puts one *actual* line on the board only when the app has no
ordinary quote for it. Other rungs are resolved at the instant a member opens
them. No grade, movement, payout or availability is inferred from a sibling.
"""
from collections import Counter
import hashlib
import json
import os
import time
import unicodedata

from history_point import ladders, offer_stats

APP = "prizepicks"
PREFIX = "i-v-"
MAX_CATALOG = 6_000_000
MAX_BOARD = 6_000_000


def _id(lg, row, kind):
    data = json.dumps([lg, APP, kind, row], separators=(",", ":"), allow_nan=False).encode()
    return PREFIX + hashlib.sha256(data).hexdigest()[:24]


def special(rid):
    return isinstance(rid, str) and rid.startswith(PREFIX)


def _limited_proof(lg, proof, raw):
    """Retain just the original signed components needed by a fantasy detail."""
    if raw[8] not in offer_stats.FANTASY or not proof.get("fantasy_parts"):
        return {}
    key = offer_stats.binding(lg, raw)
    if key not in proof["fantasy_parts"] or key not in proof.get("series", {}):
        return {}
    return {"at": proof["at"], "series": {key: proof["series"][key]},
            "fantasy_parts": {key: proof["fantasy_parts"][key]}}


def _terms(rec, count):
    rec["price_ladder_only"] = True
    rec["ladder_size"] = count
    rec["research_only"] = rec["view_only"] = True
    rec["slip_ok"] = False
    rec.pop("manual_track", None)
    sc = rec["scout"]
    sc["units"] = 0.0
    sc["stake_reason"] = "PrizePicks sets the return for the complete entry. This line has no standalone price."
    if not rec.get("point_estimate") and not rec["history"].get("l5"):
        sc["validation"].update(label="Listed line", detail="No matching game log for this market and period.")


def _kick_form(row, exposed, proof, event, now):
    """Use only observed first-half makes. Require the newest appearances
    to agree by date and opponent so a half with no kick cannot disappear
    from the middle of the form sample. Never use full-game values.
    """
    from history_point import VERSION, weighted
    import workspace_listings as w
    try:
        pid, games, point = exposed
        eid = event["id"].removeprefix("nfl:espn:")
        if (point or not pid or not games or row[7:11] != ["K", "field_goals", "FG Made", "first_half"]
                or event["id_kind"] != "canonical" or not event["id"].startswith("nfl:espn:")
                or not eid.isascii() or not eid.isdigit() or eid.startswith("0") or event["status"] != "scheduled"
                or len(event["teams"]) != 2 or {w._team("nfl", c) for c in event["teams"]} !=
                   {w._team("nfl", c) for c in row[5:7]}
                or w._ts(event["start_utc"]) != row[1] or not now < w._ts(event["lock_utc"]) <= row[1]):
            return
        calendar = list(row)
        calendar[10] = "full_game"
        player, dates, _ = proof["series"][offer_stats.binding("nfl", calendar)]
        if (pid != "nfl:player:espn:" + player or player.startswith("0") or not isinstance(dates, list)
                or not 3 <= len(dates) <= 20 or min(len(games), 5) != min(len(dates), 5)):
            return
        sample = games[:5]
        if (sample[0][0] >= w._iso(proof["at"])[:10] or
                any(not opp or date != d[0] or opp != w._team("nfl", d[1])
                    for (date, opp, _), d in zip(sample, dates))):
            return
        return dict(model=VERSION, projection=round(weighted([x[2] for x in sample]), 2),
                    n=len(sample), through=sample[0][0])
    except (KeyError, TypeError, ValueError, IndexError, OverflowError, AttributeError):
        return


def _entry(info, selected, now):
    """Build the card for the exact current revision of this choice."""
    import workspace_listings as w
    lg, at, expiry, ident, event, player, proved, ruled, small, _, choices = info
    if not at <= now < expiry:
        return
    picked = next((x for x in choices if x[0] == selected), None)
    if not picked:
        return
    rid, source, kind, cut, mask = picked
    raw = [source, *ident[:10], cut, True if mask & 1 else None, True if mask & 2 else None, *ident[10:]]
    if rid != _id(lg, raw, kind):
        return
    event_key = (raw[1], tuple(sorted((w._team(lg, raw[5]), w._team(lg, raw[6])))))
    item = w._record(lg, APP, at, raw, {event_key: event}, {}, now, variant=kind,
                     public_id=rid, verified=proved, newest=(small or {}).get("newest"))
    if not item:
        return
    _, rec, games = item
    if rec["event"]["id"] != event["id"] or rec["player"]["id"] != player["id"]:
        return
    rec["player"] = player
    if ruled:
        w._apply_ruled_out(rec, {(event["id"],player["id"]):ruled})
    _terms(rec, len(choices))
    rec["inventory_until"] = int(expiry)
    if small and small.get("nfl_period_form") and not ruled:
        from history_point import nfl_period_form
        nfl_period_form.bind(rec, small["nfl_period_form"], now, w._ts, w.FRESH)
    if small and small.get("kicks_until") and rec.get("point_estimate"):
        end = min(rec["inventory_until"], small["kicks_until"])
        if now < end:
            rec["history_until"] = rec["scout"]["alternate_until"] = end
        else:
            rec.pop("point_estimate", None)
    if (lg == "nba" and small and small.get("milestone_at") and len(choices) == 1 and kind == "demon"
            and raw[8:11] in (["pp_a8a21b1a15eddda6", "Double-Double", "full_game"],
                              ["pp_81edc39ed44cc71a", "Triple-Double", "full_game"])
            and cut == .5 and mask == 1 and 5 <= len(games) <= 20
            and all(type(x[2]) is int and x[2] in (0, 1) for x in games)
            and 0 <= now - small["milestone_at"] < 2400):
        import grade_every
        end = min(rec["inventory_until"], small["milestone_at"] + 2400)
        grade_every.bind_offered(rec, len(games), max(at, small["milestone_at"]), end)
    blobs = (w._dump(rec), w._dump(games), source)
    proof = None
    if small and small.get("fantasy_parts") and games:
        from history_point import fantasy
        proof = fantasy.capture(lg, APP, raw, small, rec, blobs, now, w._team)
    return blobs, proof


def _standard_owner(lg, at, r, x, native, event, proof):
    """A current standard quote can confirm the athlete, never a log or a grade.

    The caller already checked the exact source grouping and the primary
    index's market, line, period, sides, fixture time and feed health.
    """
    import workspace_listings as w

    def name(value):
        # Preserve all initials, suffixes, punctuation and token boundaries.
        return "".join(c for c in unicodedata.normalize("NFD", value) if not unicodedata.combining(c))

    if (os.getenv("SCOUT_PP_LADDER_OWNER", "1") != "1" or lg not in ("nba", "nfl")
            or r[14] != 0 or not all(v.isascii() and v.isdigit() and 1 <= len(v) <= 20 for v in (r[0], r[2], r[3]))
            or offer_stats.binding(lg, r) in (proof.get("series") or {})):
        return
    offer, player, fixture, market = native["offer"], native["player"], native["event"], native["market"]
    pid, eid = player["id"], event["id"]
    rid = w._base_id(APP, r[0])
    seen = w._ts(offer["seen_at"])
    if (not seen or not 0 <= at - seen < w.FRESH or x.get("started") is not False
            or x.get("rid") != rid or x.get("p") != APP or x.get("pid") != pid or x.get("e") != eid
            or x.get("variant", "standard") != "standard" or x.get("line_type", "standard") != "standard"
            or (x.get("r") and w.core.offer_id(x["r"], APP) != "pp:" + r[0])
            or native["sport"] != lg or offer["platform"] != APP or offer["offer_id"] != rid
            or offer["line"] != r[11] or market["line_type"] != "standard"
            or market["stat"] != r[8] or market["period"] != r[10]
            or any(offer[k]["offered"] is not True or r[i] is not True for k, i in (("over", 12), ("under", 13)))
            or not eid.startswith(lg + ":espn:") or not eid.removeprefix(lg + ":espn:").isdigit()
            or not pid.startswith(lg + ":player:espn:") or not pid.removeprefix(lg + ":player:espn:").isdigit()
            or fixture["id"] != eid or fixture["id_kind"] != "canonical" or event["id_kind"] != "canonical"
            or any(f["status"] != "scheduled" or w._ts(f["start_utc"]) != r[1] or w._ts(f["lock_utc"]) != r[1]
                   for f in (fixture, event))):
        return
    clubs = w._team(lg, r[5]), w._team(lg, r[6])
    if (not all(clubs) or clubs[0] == clubs[1] or clubs != (player["team"], player["opponent"])
            or any(sorted(w._team(lg, t) for t in f["teams"]) != sorted(clubs) for f in (fixture, event))
            or name(player["name"]) != name(r[4]) or player["key"] != w.core._norm(pid)):
        return
    return player


_QB = {"pass_att":"Pass Attempts", "pass_cmp":"Pass Comp", "pass_rush_yds":"Pass+Rush Yds",
       "pass_yds":"Pass Yards", "pass_td":"Pass TDs", "rush_yds":"Rush Yards"}


def _rechecked(lg, at, snap, primary, ids, events, proof, renewed):
    """Two unchanged standards from this same PP read can prove an NFL QB's identity.

    Only consider native rows already independently refreshed by the regular
    board. Never use their timestamps as the observation time of a new price.
    """
    import workspace_listings as w
    if (lg != "nfl" or not renewed or not w.seen_again_on()
            or os.getenv("SCOUT_PP_LADDER_RECHECK", "1") != "1"
            or (snap.get("feeds") or {}).get(APP, {}).get("state") != "ok"):
        return {}
    players, seen, rejected = {}, {}, set()
    for r in primary.values():
        if (not r or r[14] != 0 or r[7] != "QB" or r[10] != "full_game"
                or _QB.get(r[8]) != r[9] or ids[r[0]] != 1):
            continue
        key = APP, w._base_id(APP,r[0])
        if key not in renewed:
            continue
        binding = r[2], r[3]
        try:
            x = snap["index"][key]
            old = w._seen(x["rec"])
            if (not old or not old[2] or not w.FRESH <= at-old[2] < w.keep_s()
                    or not x.get("r") or not w._same(x,r,snap,APP)
                    or w._restamp(x["rec"],at) != (renewed[key], True)):
                continue
            current = json.loads(renewed[key])
            event = events[r[1], tuple(sorted(w._team(lg,t) for t in r[5:7]))]
            if (not event or current["player"]["role"] != "QB" or current["state"]["kind"] != "ok"
                    or current["player"]["name"] != r[4]):
                rejected.add(binding)
                continue
            owner = _standard_owner(lg, at, r, x, current, event, proof)
            mark = (owner["id"],event["id"],*r[4:7],r[1],old[2]) if owner else None
            if not mark or seen.setdefault(binding,mark) != mark:
                rejected.add(binding)
                continue
            players.setdefault(binding,{}).setdefault(r[8],[]).append((r[0],owner))
        except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError):
            rejected.add(binding)
    return {lines[0][0]:lines[0][1] for key,markets in players.items()
            if key not in rejected and len(markets) >= 2 and all(len(v)==1 for v in markets.values())
            for lines in markets.values()}


def collect(lg, source, snap, events, proof, now, names, ruled, cards, moved, room, *, renewed=None, lead_index=None,
            lead_portrait=None):
    """Build after all regular slots. An oversized extension cannot evict any of them."""
    import workspace_listings as w
    if (not source or not ladders.enabled() or not source.get("ladders")
            or not 0 <= now - source["at"] < w.FRESH):
        return None
    at = source["at"]
    index = (snap or {}).get("index") or {}
    primary = {}
    ids = Counter()
    for r in source["rows"]:
        if isinstance(r, list) and ladders.current_clock(source, r, now):
            ids[r[0]] += 1
            k = ladders.identity(r)
            primary[k] = r if k not in primary else None
    out, linked, images = [], {}, {}
    blocked = Counter()
    cost = used = total = confirmed = reconfirmed = 0
    checked = None
    until = float("inf")
    collisions = None
    if (lg == "nfl"
            and isinstance(proof, dict) and proof.get("nfl_ladder_periods")
            and isinstance(source["ladders"], list) and len(source["ladders"]) <= ladders.MAX_GROUPS):
        from history_point import nfl_ladder_periods as periods
        if periods.enabled():
            collisions = periods.conflicts(source["rows"], source["ladders"])
    for ident, rows in ladders.unpack(source, now):
        try:
            if ident in primary and not primary[ident]:
                blocked["duplicate_primary"] += len(rows)
                continue
            standard = primary.get(ident)
            kind, first = ladders.representative(rows)
            base = standard or first
            history_proof = proof
            milestone_at = kicks_until = None
            if lg == "nba" and not standard and kind == "demon" and len(rows) == 1:
                from history_point import nba_forms
                if base[8] in nba_forms.MILESTONES:
                    item = nba_forms.lookup(proof, base, now, milestone=True)
                    history_proof = {"series": {offer_stats.binding(lg, base): item}}
                    if item:
                        milestone_at = proof["at"]
            if collisions is not None and not standard:
                if periods.accepts(base) and periods.unique(base, collisions):
                    token = offer_stats.binding(lg, base)
                    target = events.get((base[1], tuple(sorted(w._team(lg, t) for t in base[5:7]))))
                    entry = periods.lookup(base, proof, now, target, w._team)
                    if entry and token not in proof.get("series", {}):
                        history_proof = {"series": {token: entry}}
                        if target and base[8] == "field_goals":
                            kicks_until = proof["at"] + periods.AGE
            exposed = w._history(lg, base, history_proof, now, APP)
            newest = w._newest(lg, base, history_proof, now, APP, exposed) if isinstance(history_proof, dict) else None
            period_form = None
            if (lg == "nfl" and not standard and kind == "demon" and len(rows) == 1
                    and base[7] == "RB" and not exposed[0] and isinstance(proof, dict) and proof.get("nfl_period_forms")):
                from history_point import nfl_period_form
                target = events.get((base[1], tuple(sorted(w._team(lg, t) for t in base[5:7]))))
                period_form = nfl_period_form.checked(proof, base, target, now, w._team, w._ts)
                if period_form:
                    exposed = period_form[0], [], None
            item = w._record(lg, APP, at, base, events, proof, now, names, verified=exposed, newest=newest)
            if not item:
                blocked["closed"] += len(rows)
                continue
            ordinary_id, root, _ = item
            event, player = root["event"], root["player"]
            expires = min(at + w.FRESH, w._ts(event.get("lock_utc") or event["start_utc"]))
            if expires <= now:
                continue
            main = None
            by_standard = False
            rechecked = False
            if standard:
                original = APP, w._base_id(APP, standard[0])
                if (APP, ordinary_id) in cards:
                    main = ordinary_id
                elif original in index and w._same(index[original], standard, snap, APP):
                    native = json.loads(index[original]["rec"])
                    if (native["event"]["id"] == event["id"] and native["player"]["id"] == player["id"]
                            and native["market"]["line_type"] == "standard" and not index[original].get("started")):
                        main = original[1]
                    elif ids[standard[0]] == 1 and exposed == (None, [], None):
                        owner = _standard_owner(lg, at, standard, index[original], native, event, proof)
                        if not owner and renewed:
                            if checked is None:
                                checked = _rechecked(lg,at,snap,primary,ids,events,proof,renewed)
                            owner = checked.get(standard[0])
                            rechecked = bool(owner)
                        if owner:
                            player, exposed = owner, (owner["id"], [], None)
                            main, by_standard = original[1], True
                if not main:
                    blocked["unlinked_primary"] += len(rows)
                    continue
            choices = []
            for code, raw in rows:
                if (APP, w._base_id(APP, raw[0])) in index:
                    blocked["already_native"] += 1
                    continue
                rid = _id(lg, raw, code)
                mask = int(bool(raw[12])) + 2 * int(bool(raw[13]))
                choices.append([rid, raw[0], code, raw[11], mask])
            if not choices:
                continue
            choices.sort(key=lambda x: (x[3], x[2], x[0]))
            hit = None if base[14] else ruled.get((event["id"], player["id"]))
            public = [main, standard[11], bool(standard[12]), bool(standard[13])] if main else None
            small = {"milestone_at": milestone_at} if milestone_at is not None else _limited_proof(lg, proof, base)
            if period_form and not hit:
                small = {"nfl_period_form": period_form}
            if kicks_until and not hit:
                form = _kick_form(base, exposed, proof, event, now)
                if form:
                    exposed = exposed[0], exposed[1], form
                    small = {"kicks_until": kicks_until}
            if newest:
                small = dict(small or {}, newest=newest)
            data = [lg, at, expires, ident, event, player, exposed, hit, small, public, choices]
            blob = w._dump(data)
            # No copying arbitrary member docs per line. A group is one immutable
            # byte string shared by every id referring to this exact athlete.
            if not main:
                leading = next((choice for choice in choices if choice[1] == first[0]), choices[0])
                actual = _entry(data, leading[0], now)
                if not actual:
                    continue
                lead = actual[0][0]
                if used + len(lead) > min(room, MAX_BOARD):
                    blocked["board_room"] += len(choices)
                    continue
            if cost + len(blob) > MAX_CATALOG:
                blocked["catalog_room"] += len(choices)
                continue
            if main:
                linked[main] = blob
            else:
                out.append(lead)
                if lead_portrait is not None:
                    lead_portrait(base, root)
                if lead_index is not None:
                    # The actual lead passed _entry and the publication limits.
                    # Remember the immutable group by reference only. Neither
                    # other rungs nor standard grades enter this card index.
                    lead_index[APP, leading[0]] = blob
                used += len(lead)
                photos = (source.get("images") or {}).get(f"{lg}:{APP}:{base[3]}")
                if isinstance(photos, list):
                    images[player["id"]] = [u for u in photos[:2] if isinstance(u,str) and len(u)<=600
                                            and bool(base[14]) == ("/CMBO_group_" in u)]
            for choice in choices:
                linked[choice[0]] = blob
            total += len(choices)
            if by_standard:
                confirmed += len(choices)
            if rechecked:
                reconfirmed += len(choices)
            cost += len(blob)
            until = min(until, expires)
        except (KeyError, TypeError, ValueError, IndexError, OverflowError, AttributeError):
            blocked["shape"] += len(rows)
    stats = dict(lines=total, extra_markets=len(out), board_bytes=used, catalog_bytes=cost, ignored=dict(blocked))
    if confirmed:
        stats["standard_confirmed"] = confirmed
    if reconfirmed:
        stats["standard_rechecked"] = reconfirmed
    return linked, out, images, until, stats


def board_keys(view, now):
    """Keys for the visible alternate leads the current card resolver owns."""
    if not view or not ladders.enabled() or not view["at"] <= now < view["stop"]:
        return {}
    groups = view.get("ladders") or {}
    return {key: True for key, group in (view.get("ladder_cards") or {}).items()
            if key[0] == APP and special(key[1]) and group and groups.get(key[1]) is group}


def _info(view, rid, now):
    if not view or not ladders.enabled() or not view["at"] <= now < view["stop"]:
        return
    raw = (view.get("ladders") or {}).get(rid)
    if raw:
        data = json.loads(raw)
        if data[1] <= now < data[2]:
            return data


def resolve(view, rid, now):
    """Give the ordinary card builder an isolated one-row view. No mutation."""
    data = _info(view, rid, now)
    result = _entry(data, rid, now) if data else None
    if result:
        details = {(APP,rid): result[1]} if result[1] else {}
        return dict(view, cards={(APP,rid): result[0]}, fantasy_details=details)


def attach(view, rid, got, now=None):
    if not got or got[0] != 200 or not view or rid not in (view.get("ladders") or {}):
        return got
    now = time.time() if now is None else now
    data = _info(view, rid, now)
    if not data:
        return None if special(rid) else got
    lg, at, expires, ident, event, player, _, _, _, main, choices = data
    import workspace_listings as w
    doc = json.loads(got[1])
    r = doc["record"]
    o = r["offer"]
    if (o["offer_id"] != rid or o["platform"] != APP or r["sport"] != lg or r["event"]["id"] != event["id"]
            or r["player"]["id"] != player["id"] or r["market"]["stat"] != ident[7]
            or r["market"]["period"] != ident[9] or (not special(rid) and (not main or main[:2] != [rid, o["line"]]))):
        return None if special(rid) else got
    seen, until = w._iso(at), w._iso(expires)
    doc["price_ladder"] = [dict(offer_id=i, platform=APP, line_type=kind, line=cut,
                                 over=bool(mask & 1), under=bool(mask & 2), seen_at=seen, expires_at=until)
                           for i, _, kind, cut, mask in choices]
    if main:
        doc["primary_offer_id"], doc["primary_line"], doc["primary_over"], doc["primary_under"] = main
    return 200, w._dump(doc)
