"""Two current PrizePicks players and their verified NBA or NFL games.

The two independent game logs are never zipped. Only an identical prior
event with both participants can supply a sum at the current line. This is
descriptive card data, not a pick record, settlement or forecast input.
"""

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import unicodedata

from . import paired
from .offer_stats import binding

MAX_PAIRS = 160
MAX_BYTES = 300_000
RECENT = 5
MEETINGS = 10
LOOKBACK = 550 * 86400


def _id(value):
    return isinstance(value, str) and value.isascii() and value.isdigit() and 1 <= len(value) <= 20


def _name(value):
    # The canonical feed sometimes drops a diacritic. Keep initials,
    # suffixes, punctuation and the complete name on both sides of the join.
    if isinstance(value, str) and value.isascii():
        return value
    return "".join(c for c in unicodedata.normalize("NFD", value) if not unicodedata.combining(c))


def _digest(data):
    return hashlib.sha256(json.dumps(data, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


NFL = {
    "Pass Yards": "pass_yds", "Receiving Yards": "rec_yds", "Rush Yards": "rush_yds",
    "FG Made": "field_goals", "Kicking Points": "kicking_points",
    "Punts": "punts", "Punt Touchbacks": "punt_touchbacks",
    "Field Goal Yards": "fg_yards", "Longest FG Made Yds": "fg_long", "Shortest FG Made Yds": "fg_short",
}
NFL_TYPES = {
    ("pp_combo_" + hashlib.sha256((label + "|" + label).encode()).hexdigest()[:16], label): stat
    for name, stat in NFL.items() for label in (name + " (Combo)",)
}
KICKS = {"field_goals", "kicking_points", "fg_yards", "fg_long", "fg_short"}
YARDS = {"pass_yds", "rush_yds", "rec_yds"}


def parse(league, r, now):
    """History eligibility is independent of the registered full-game forms model."""
    if league == "nba":
        return paired.parse(league, r, now)
    if not (league == "nfl" and type(r) is list and len(r) == 15 and r[14] == 1
            and r[12] is True and r[13] is True and all(_id(r[i]) for i in (0, 2, 3))
            and all(isinstance(r[i], str) and 0 < len(r[i]) <= 160 for i in (4, 5, 6, 7, 8, 9))
            and paired.number(r[1]) and now + 5 < r[1] < now + 8 * 86400
            and paired.number(r[11]) and 0 < r[11] < 5000):
        return
    stat = NFL_TYPES.get((r[8], r[9]))
    if not stat or (r[10] != "full_game" and not (
            stat == "field_goals" and r[10] in ("first_half", "second_half", "q1"))):
        return
    if stat in KICKS and r[7] != "K" or stat.startswith("punt") and r[7] != "P":
        return
    names, clubs = r[4].split(" + "), r[5].split("/")
    if (len(names) != 2 or len(clubs) != 2 or len(set(clubs)) != 2
            or sorted(clubs) != sorted(r[6].split(" @ "))
            or any(not (c.isascii() and c.isalpha() and c.isupper() and 2 <= len(c) <= 5) for c in clubs)
            or any(not n or n != n.strip() or "+" in n or len(n) > 80 for n in names)
            or _name(names[0]).casefold() == _name(names[1]).casefold()):
        return
    return stat, tuple(zip(names, clubs))


def valid_value(league, stat, value):
    if type(value) is not int:
        return False
    if league == "nba":
        return 0 <= value <= 200
    if stat in YARDS:
        return abs(value) <= 1500
    if stat in ("fg_long", "fg_short"):
        return 10 <= value <= 85
    return 10 <= value <= 1500 if stat == "fg_yards" else 0 <= value <= 100


def key(row, league="nba"):
    # Stat logs are price-free. Re-evaluate a changed line on the card,
    # but bind every native identity, scope, typed stat and display label.
    return _digest([league, "prizepicks", row[:11]])[:32]


def requests(rows, series, now, league="nba", people=(), *, key_of=binding):
    """Resolve both slots through unique singles in this exact PP fixture."""
    if not paired.active():
        return {}
    pairs = {}
    singles = defaultdict(set)
    owners = defaultdict(set)
    ids = defaultdict(set)
    roles = defaultdict(set)
    refs = set()
    for r in rows:
        if not isinstance(r, list) or len(r) not in (15, 16):
            continue
        if r[14]:
            if parsed := parse(league, r, now):
                pairs[key(r, league)] = (r, *parsed)
                if len(pairs) > MAX_PAIRS:
                    return {}
            continue
        if not (r[10] == "full_game" and _id(r[2]) and _id(r[3]) and paired.number(r[1])
                and now < r[1] and (len(r) == 15 or paired.number(r[15]) and now < r[15] <= r[1])
                and (r[12] is True or r[13] is True)
                and all(isinstance(r[i], str) and r[i] for i in (4, 5, 6, 8, 9))):
            continue
        slot = r[1], r[2], _name(r[4]), r[5], r[6]
        singles[slot].add(r[3])
        owners[r[2], r[3]].add(slot)
        roles[slot].add(r[7])
        # Only the price-free key can be shared with this worker pass.
        # Always check current membership, conflicting slots and roles.
        item = series.get(key_of(league, r))
        if (isinstance(item, list) and len(item) == 3 and _id(item[0]) and item[1]
                and not (item[2] or {}).get("previous_clubs_only")):
            ids[slot].add(item[0])
    if league == "nfl" and isinstance(people, list) and len(people) <= 64:
        # Identity only. These references contain no native offer, price or sides.
        for start, game, aid, name, club, opp in people:
            if not (paired.number(start) and start > now and _id(game) and _id(aid)):
                continue
            slot = start, game, _name(name), club, opp
            singles[slot].add(aid)
            owners[game, aid].add(slot)
            roles[slot].add("P")
            refs.add(slot)
    matched = {}
    for k, (r, stat, slots) in pairs.items():
        persons = []
        for i, (name, team) in enumerate(slots):
            slot = r[1], r[2], _name(name), team, slots[1 - i][1]
            if league == "nfl":
                if stat in KICKS and roles[slot] != {"K"} or stat.startswith("punt") and roles[slot] != {"P"}:
                    break
                if stat == "pass_yds" and roles[slot] != {"QB"}:
                    break
            if len(singles[slot]) != 1 or (len(ids[slot]) != 1 and not (
                    not ids[slot] and slot in refs and stat.startswith("punt"))):
                break
            aid = next(iter(singles[slot]))
            if len(owners[r[2], aid]) != 1 or aid == r[3]:
                break
            persons.append((aid, next(iter(ids[slot]), None)))
        if len(persons) == 2 and (persons[0][1] is None or persons[0][1] != persons[1][1]):
            matched[k] = stat, slots, persons
    return matched


def pack(k, at, persons, games):
    return [_digest([k, at, persons, games]), games]


def _logs(log, at, event, team, normalize, league, stat):
    if not isinstance(log, list) or not 1 <= len(log) <= RECENT + MEETINGS:
        raise ValueError("log size")
    result = {}
    before = at
    for eid, start, known, club, other, value in log:
        if not (_id(eid) and eid not in result and league + ":espn:" + eid != event
                and paired.number(start) and at - LOOKBACK <= start < before
                and paired.number(known) and start < known <= at and normalize(club) == normalize(team)
                and isinstance(other, str) and other.isascii() and other.isalpha() and other.isupper()
                and 2 <= len(other) <= 5 and normalize(other) != normalize(team)
                and valid_value(league, stat, value)):
            raise ValueError("box")
        before = start
        result[eid] = start, known, normalize(other), value
    return result


def _date(t):
    return datetime.fromtimestamp(t, timezone.utc).date().isoformat()


def unpack(k, persons, proof, league):
    """Verify both native slots and the worker's exact ESPN observations."""
    payload = proof["pair_games"][k]
    if league == "nfl":
        stamp, games, resolved = payload
        if len(resolved) != 2 or resolved[0][1] == resolved[1][1]:
            return
        for (aid, espn), (native, pid) in zip(persons, resolved):
            if aid != native or not _id(pid) or espn not in (None, pid):
                return
        persons = resolved
    else:
        stamp, games = payload
    at = proof["at"]
    if len(games) == 2 and stamp == _digest([k, at, persons, games]):
        return persons, games


def card(row, request, proof, event, members, normalize, league="nba"):
    """Require the board to independently confirm both members of this matchup."""
    stat, slots, persons = request
    payload = unpack(key(row, league), persons, proof, league)
    if not payload or not event.startswith(league + ":espn:") or not _id(event.split(":")[-1]):
        return
    persons, games = payload
    at = proof["at"]
    players = []
    logs = []
    for (_, pid), (name, team), raw in zip(persons, slots, games):
        player = league + ":player:espn:" + pid
        checked = members.get((event, player))
        # NFL special teams generally have inventory-only records. Both PP
        # slots, same-club final boxes and the canonical fixture still apply.
        if (league == "nba" or checked) and checked != {(_name(name), normalize(team))}:
            return
        log = _logs(raw, at, event, team, normalize, league, stat)
        logs.append(log)
        recent = [dict(date=_date(t), opponent=opp, value=v) for t, _, opp, v in list(log.values())[:RECENT]]
        players.append(dict(id=player, name=name, team=normalize(team), games=recent))
    common = []
    for eid, (t, known, opp, a) in logs[0].items():
        if eid not in logs[1]:
            continue
        start, observed, rival, b = logs[1][eid]
        if (t, known, opp, rival) != (start, observed, players[1]["team"], players[0]["team"]):
            return
        # Quarter evidence and extremes are for each athlete only.
        if stat not in ("fg_long", "fg_short") and row[10] != "q1":
            common.append(dict(date=_date(t), parts=[a, b], value=a + b))
        if len(common) == MEETINGS:
            break
    line = row[11]
    source = "ESPN final box scores"
    if league == "nfl" and (stat in ("fg_yards", "fg_short") or row[10] != "full_game"):
        source = "ESPN final boxes and plays"
    return dict(platform="prizepicks", stat=stat, period=row[10], line=line, source=source,
                players=players, common=common, over=sum(g["value"] > line for g in common),
                under=sum(g["value"] < line for g in common), equal=sum(g["value"] == line for g in common))


def cards(rows, proof, index, events, now, normalize, timestamp, league="nba", entry=None):
    """A malformed or absent optional cache cannot hide ordinary listings."""
    try:
        if not (proof.get("v") == 1 and proof.get("league") == league
                and paired.number(proof["at"]) and 0 <= now - proof["at"] < 2400
                and isinstance(proof.get("pair_games"), dict) and 0 < len(proof["pair_games"]) <= MAX_PAIRS):
            return {}
        people = ()
        if league == "nfl":
            from . import ladders, offer_stats
            if (not entry or entry.get("book") != "prizepicks" or entry.get("league") != league
                    or entry.get("v") != 1 or entry.get("rows") != rows
                    or not paired.number(entry.get("at")) or not 0 <= now - entry["at"] < paired.TTL):
                return {}
            people = entry.get("nfl_punters", ())
            rows = rows + [r for r in ladders.additional(entry, now)
                           if not r[14] and offer_stats.accepts(league, r, "prizepicks")]
        wanted = requests(rows, proof["series"], now, league, people)
        members = defaultdict(set)
        canonical = defaultdict(set)
        for x in index.values():
            if x.get("e") and x.get("pid") and x.get("name") and x.get("team") and not x.get("started"):
                members[x["e"], x["pid"]].add((_name(x["name"]), normalize(x["team"])))
                if league == "nfl" and str(x["pid"]).startswith("nfl:player:espn:"):
                    canonical[x["e"], _name(x["name"]), normalize(x["team"])].add(x["pid"])
        result = {}
        for row in rows:
            if not (isinstance(row, list) and len(row) in (15, 16) and row[14] and parse(league, row, now)):
                continue
            k = key(row, league)
            if k not in wanted or k not in proof["pair_games"]:
                continue
            clubs = tuple(sorted(normalize(team) for _, team in wanted[k][1]))
            fixture = events.get((row[1], clubs))
            if not fixture or fixture.get("status") != "scheduled":
                continue
            lock = timestamp(fixture.get("lock_utc") or fixture["start_utc"])
            if league == "nfl" and (fixture.get("id_kind") != "canonical" or len(set(clubs)) < 2
                                    or timestamp(fixture["start_utc"]) != row[1] or lock != row[1]):
                continue
            if lock <= now:
                continue
            try:
                answer = card(row, wanted[k], proof, fixture["id"], members, normalize, league)
                if answer and league == "nfl" and any(
                        canonical.get((fixture["id"], _name(p["name"]), p["team"]), {p["id"]}) != {p["id"]}
                        for p in answer["players"]):
                    continue
                if answer:
                    until = min(lock, proof["at"] + 2400)
                    if league == "nfl":
                        until = min(until, entry["at"] + paired.TTL)
                    result[paired.signature(league, row)] = (until, answer)
            except (AttributeError, TypeError, KeyError, IndexError, ValueError, OverflowError, OSError):
                continue
        return result
    except (AttributeError, TypeError, KeyError, IndexError, ValueError, OverflowError, OSError):
        return {}
