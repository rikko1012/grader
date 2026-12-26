"""Two current PrizePicks players and their exact NBA box scores.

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
    return "".join(c for c in unicodedata.normalize("NFD", value) if not unicodedata.combining(c))


def _digest(data):
    return hashlib.sha256(json.dumps(data, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def key(row):
    # Stat logs are price-free. Re-evaluate a changed line on the card,
    # but bind every native identity, scope, typed stat and display label.
    return _digest(["nba", "prizepicks", row[:11]])[:32]


def requests(rows, series, now):
    """Resolve both slots through unique singles in this exact PP fixture."""
    if not paired.active():
        return {}
    pairs = {}
    singles = defaultdict(set)
    owners = defaultdict(set)
    ids = defaultdict(set)
    for r in rows:
        if not isinstance(r, list) or len(r) not in (15, 16):
            continue
        if r[14]:
            if parsed := paired.parse("nba", r, now):
                pairs[key(r)] = (r, *parsed)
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
        item = series.get(binding("nba", r))
        if (isinstance(item, list) and len(item) == 3 and _id(item[0]) and item[1]
                and not (item[2] or {}).get("previous_clubs_only")):
            ids[slot].add(item[0])
    matched = {}
    for k, (r, stat, slots) in pairs.items():
        persons = []
        for i, (name, team) in enumerate(slots):
            slot = r[1], r[2], _name(name), team, slots[1 - i][1]
            if len(singles[slot]) != 1 or len(ids[slot]) != 1:
                break
            aid = next(iter(singles[slot]))
            if len(owners[r[2], aid]) != 1 or aid == r[3]:
                break
            persons.append((aid, next(iter(ids[slot]))))
        if len(persons) == 2 and persons[0][1] != persons[1][1]:
            matched[k] = stat, slots, persons
    return matched


def pack(k, at, persons, games):
    return [_digest([k, at, persons, games]), games]


def _logs(log, at, event, team, normalize):
    if not isinstance(log, list) or not 1 <= len(log) <= RECENT + MEETINGS:
        raise ValueError("log size")
    result = {}
    before = at
    for eid, start, known, club, other, value in log:
        if not (_id(eid) and eid not in result and "nba:espn:" + eid != event
                and paired.number(start) and at - LOOKBACK <= start < before
                and paired.number(known) and start < known <= at and normalize(club) == normalize(team)
                and isinstance(other, str) and other.isascii() and other.isalpha() and other.isupper()
                and 2 <= len(other) <= 5 and normalize(other) != normalize(team)
                and type(value) is int and 0 <= value <= 200):
            raise ValueError("box")
        before = start
        result[eid] = start, known, normalize(other), value
    return result


def _date(t):
    return datetime.fromtimestamp(t, timezone.utc).date().isoformat()


def card(row, request, proof, event, members, normalize):
    """Require the board to independently confirm both members of this matchup."""
    k = key(row)
    stat, slots, persons = request
    stamp, games = proof["pair_games"][k]
    at = proof["at"]
    if not (len(games) == 2 and stamp == _digest([k, at, persons, games])
            and event.startswith("nba:espn:") and _id(event.split(":")[-1])):
        return
    players = []
    logs = []
    for (_, pid), (name, team), raw in zip(persons, slots, games):
        player = "nba:player:espn:" + pid
        if members.get((event, player)) != {(_name(name), normalize(team))}:
            return
        log = _logs(raw, at, event, team, normalize)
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
        common.append(dict(date=_date(t), parts=[a, b], value=a + b))
        if len(common) == MEETINGS:
            break
    line = row[11]
    return dict(platform="prizepicks", stat=stat, period="full_game", line=line, source="ESPN final box scores",
                players=players, common=common, over=sum(g["value"] > line for g in common),
                under=sum(g["value"] < line for g in common), equal=sum(g["value"] == line for g in common))


def cards(rows, proof, index, events, now, normalize, timestamp):
    """A malformed or absent optional cache cannot hide ordinary listings."""
    try:
        if not (proof.get("v") == 1 and proof.get("league") == "nba"
                and paired.number(proof["at"]) and 0 <= now - proof["at"] < 2400
                and isinstance(proof.get("pair_games"), dict) and 0 < len(proof["pair_games"]) <= MAX_PAIRS):
            return {}
        wanted = requests(rows, proof["series"], now)
        members = defaultdict(set)
        for x in index.values():
            if x.get("e") and x.get("pid") and x.get("name") and x.get("team") and not x.get("started"):
                members[x["e"], x["pid"]].add((_name(x["name"]), normalize(x["team"])))
        result = {}
        for row in rows:
            if not (isinstance(row, list) and len(row) in (15, 16) and row[14] and paired.parse("nba", row, now)):
                continue
            k = key(row)
            if k not in wanted or k not in proof["pair_games"]:
                continue
            clubs = tuple(sorted(normalize(team) for _, team in wanted[k][1]))
            fixture = events.get((row[1], clubs))
            if not fixture or fixture.get("status") != "scheduled":
                continue
            lock = timestamp(fixture.get("lock_utc") or fixture["start_utc"])
            if lock <= now:
                continue
            try:
                answer = card(row, wanted[k], proof, fixture["id"], members, normalize)
                if answer:
                    result[paired.signature("nba", row)] = (min(lock, proof["at"] + 2400), answer)
            except (AttributeError, TypeError, KeyError, IndexError, ValueError, OverflowError, OSError):
                continue
        return result
    except (AttributeError, TypeError, KeyError, IndexError, ValueError, OverflowError, OSError):
        return {}
