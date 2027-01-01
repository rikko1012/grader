"""Official NHL events and paired rosters for price-only PrizePicks fixtures.

No new scoreboard request on an ordinary turn. Never add these teams to
the forecast catalog. A current sealed quote and a new identity check are
still required for each game log, including the first period.
"""
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
import os
import re
import time

from offer_contracts import new_sports_prices as wire
from . import entities, identity
from .archive import save
from .discover import _cfb_stamp as stamp, _recent

FOLDER = "price-rosters"
LIMIT = 512 * 1024
BAD = (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, RuntimeError, OSError)


def enabled():
    return os.getenv("SPORTS_NHL_PP_ROSTERS_1229", "1") == "1" and wire.enabled(wire.PP)


def roomy():
    """Live 2027-01-01: each hockey date has its turn about once an hour, and a goals-only game could read its two rosters
    only in a turn that had sends left. Those rosters then ran out after one hour, before the date came round again: all
    of OTT @ WSH and CGY @ WPG stood without a game log. Now these games have four sends of their own, and a roster holds
    as long as an ordinary game's does (six hours), while one over an hour old is still read again at every turn.
    SPORTS_NHL_PP_ROSTER_ROOM_0101=0: as before."""
    return os.getenv("SPORTS_NHL_PP_ROSTER_ROOM_0101", "1") == "1"


def _life():
    return 21600 if roomy() else 3600


def _fixture(o):
    if (o["sport"] != "nhl" or o["platform"] != wire.PP or o["scope"] not in ("full_game", "first_period")
            or o["role"] not in ("F", "D") or not re.fullmatch("nhl:prizepicks:[1-9][0-9]{0,11}", o["player_id"])
            or not re.fullmatch("nhl:prizepicks:[1-9][0-9]{0,11}", o["event_id"])
            or o["match"] != " @ ".join(o["teams"]) or o["team"] == o["opponent"]
            or len(o["teams"]) != 2 or set(o["teams"]) != {o["team"], o["opponent"]}):
        return
    clubs = identity._BOOK_TEAMS["nhl"]
    a, b = (clubs.get(tag) for tag in (o["team"], o["opponent"]))
    if a and b and a[0] != b[0] and a[2] == o["team_name"] and b[3] == o["opponent_name"]:
        return o["event_id"], o["start"], tuple(o["teams"])


def seeds(board, now):
    """Require reciprocal full-game offers. A period or unsealed projection cannot open a date."""
    try:
        block, seen = board["research_prices"], board["built_at"]
        if (not enabled() or not 0 <= now - wire.ts(seen) < wire.LIFE
                or (board["sport"], board["platform"]) != ("nhl", wire.PP)
                or (block["sport"], block["platform"], block["seen"]) != ("nhl", wire.PP, seen)
                or type(board["inventory_v"]) is not int or board["inventory_v"] != 1
                or not isinstance(board["offers"], list) or type(board["inventory_rows"]) is not int
                or board["inventory_rows"] != len(board["offers"]) or type(board["received"]) is not int
                or not isinstance(block["other"], list) or len(block["other"]) > wire.MAX_GROUPS + wire.MAX_PERIOD_GROUPS):
            return []
        blocked = {o["event_id"] for o in board["offers"]}
        groups = [g for g in wire.groups("nhl", block["other"]) if g[0][wire.OFFER.index("scope")] == "full_game"]
        if board["received"] < board["inventory_rows"] + sum(len(g[1][1]) for g in groups):
            return []
        ids = Counter(g[0][wire.OFFER.index("offer_id")] for g in groups)
        ids.update(o["offer_id"] for o in board["offers"])
        pairs, sides = {}, defaultdict(set)
        for group in groups:
            event = group[0][wire.OFFER.index("event_id")]
            if event in blocked:
                continue
            decoded = wire.extra("nhl", seen, group, now)
            if not decoded or group[2] is not None:
                blocked.add(event)
                continue
            o = decoded[0]["offer"]
            if (not _fixture(o) or not o["offer_id"].isdecimal() or ids[o["offer_id"]] != 1
                    or _fixture(pairs.setdefault(event, o)) != _fixture(o)):
                blocked.add(event)
            elif o["stat"] in ("goals", "points", "assists"):
                sides[event].add(o["team"])
        return [o for eid, o in pairs.items() if eid not in blocked and len(sides[eid]) == 2]
    except BAD:
        return []


def _matches(event, fixture, owners=None):
    _, start, tags = fixture
    season, kind = event["context"].get("season"), event["context"].get("game_type")
    if (event["sport"] != "nhl" or event["source"] != "nhl" or event["status"] != "scheduled"
            or type(season) is not int or season // 10000 + 1 != season % 10000 or kind not in (2, 3)
            or not re.fullmatch(rf"nhl:nhl:{season // 10000}0{kind}[0-9]{{4}}", event["id"])
            or wire.ts(event["start"]) != wire.ts(start) or len(event["teams"]) != 2):
        return False
    for team, tag in zip(event["teams"], tags):
        tid, abbr, name, full = identity._BOOK_TEAMS["nhl"][tag]
        if (str(team["id"]) != tid or team["aliases"][0] != abbr
                or identity.key(name) not in identity.team_keys(event, team)
                or owners and any(owners.get(identity.key(v), set()) - {tid} for v in (tag, abbr, name, full))):
            return False
    return True


def _slot(root, day):
    # One week of bounded files. The date and calendar version must still agree.
    return root / FOLDER / f"{date.fromisoformat(day.removesuffix('.json')).weekday()}.json"


def _read(root, day):
    try:
        with _slot(root, day).open("rb") as f:
            blob = f.read(LIMIT + 1)
        if len(blob) > LIMIT:
            return {}
        packet = json.loads(blob)
        seal = packet.pop("seal")
        if (packet["date"] == day and isinstance(packet["games"], list)
                and len(packet["games"]) <= 16 and wire.digest(packet) == seal):
            return packet
    except BAD:
        pass
    return {}


def _valid(doc, team, now, life=3600):
    players, at = doc["players"], doc["observed_at"]
    return (doc["team"] == team and 0 <= now - wire.ts(at) < life and 0 < len(players) <= 64
            and len({p["id"] for p in players}) == len(players)
            and all(p["team_id"] == team["id"] and p["sport"] == "nhl" and p["observed_at"] == at
                    and re.fullmatch("nhl:nhl:[1-9][0-9]{0,11}", p["id"]) and p["name"].strip()
                    and p["role"] in ("C", "L", "R", "D", "G") for p in players))


def _roster(root, team):
    return root / "rosters" / (str(team["id"]) + ".json")


def _version(root, team):
    return list(stamp(_roster(root, team)) or ())


def _active(root, game, now):
    event, life = game["event"], _life()
    return (0 <= now - wire.ts(event["observed_at"]) < life and now < wire.ts(event["start"])
            and len(game["teams"]) == 2 and all(_valid(d, t, now, life) and d["origin"] == _version(root, t)
                                                for d, t in zip(game["teams"], event["teams"])))


def _renewed(root, game, now):
    """The same game with the club's own newer roster, when another date has read that club since."""
    if not roomy():
        return game
    teams = []
    for doc, team in zip(game["teams"], game["event"]["teams"]):
        marker = _version(root, team)
        if marker and doc["origin"] != marker:
            newer = json.loads(_roster(root, team).read_bytes())
            if wire.ts(newer["observed_at"]) >= wire.ts(doc["observed_at"]) and _valid(newer, team, now, _life()):
                doc = dict(newer, origin=marker)
        teams.append(doc)
    return dict(game, teams=teams)


def _turns(marker, now):
    try:
        with marker.open("rb") as f:
            data = json.loads(f.read(8192))
        return {key: at for key, at in data.items() if re.fullmatch("[0-9a-f]{32}", key)
                and type(at) in (int, float) and 0 <= now - at < 7 * 86400}
    except BAD:
        return {}


def collect(root, board, version, raw, slate, primary, at, calendar, client, spare, deadline, clock):
    """Use only unspent roster slots. Recheck both primary files and each roster before publication."""
    current_calendar = stamp(calendar)
    path = _slot(root, calendar.name)
    retry = getattr(client, "retry_slot", False)
    fetched = 0

    def current(event):
        now = clock().timestamp()
        return (version and version == stamp(root / "offers.json") and current_calendar == stamp(calendar)
                and 0 <= now - wire.ts(board["built_at"]) < wire.LIFE and now < wire.ts(event["start"])
                and time.monotonic() < deadline)

    try:
        if not current_calendar or not enabled() or time.monotonic() >= deadline:
            return 0, 0
        options = seeds(board, clock().timestamp())
        if not options:
            return 0, 0
        counts = Counter(str(e["id"]) for e in raw["games"])
        allowed = {"nhl:nhl:" + str(e["id"]) for e in raw["games"] if e.get("gameScheduleState") == "OK"
                   and e["gameDate"] + ".json" == calendar.name and counts[str(e["id"])] == 1}
        active = {t["id"] for e in primary for t in e["teams"]}
        uses = Counter(t["id"] for e in slate for t in e["teams"])
        owners = defaultdict(set)
        for event in slate:
            for team in event["teams"]:
                for alias in identity.team_keys(event, team):
                    owners[alias].add(str(team["id"]))
        prior = {game["event"]["id"]: game for game in _read(root, calendar.name).get("games", [])}
        pending, hints, ready, held = [], {}, [], {}
        for event in slate:
            eid = event["id"]
            if eid not in allowed or any(t["id"] in active or uses[t["id"]] != 1 for t in event["teams"]):
                continue
            matches = [o for o in options if _matches(event, _fixture(o), owners)]
            if len(matches) != 1 or not current(event):
                continue
            hints[eid] = matches[0]["event_id"]
            old, teams, missing = prior.get(eid), {}, []
            try:
                old = _renewed(root, old, clock().timestamp()) if old else old
            except BAD:
                pass
            if (old and old["book"] == hints[eid] and _matches(old["event"], _fixture(matches[0]))
                    and _active(root, old, clock().timestamp())):
                if all(_valid(d, t, clock().timestamp()) for d, t in zip(old["teams"], event["teams"])):
                    ready.append(dict(old, event=event))
                    continue
                held[eid] = dict(old, event=event)      # over an hour old: read again, and kept if that fails
            for team in event["teams"]:
                marker = _version(root, team)
                doc, seen = _recent(_roster(root, team), "players", clock())
                if seen and marker and _valid(doc, team, clock().timestamp()):
                    teams[team["id"]] = dict(doc, origin=marker)
                else:
                    missing.append((team, marker))
            token = wire.digest([eid, hints[eid], event["start"], [t["id"] for t in event["teams"]]])
            pending.append((event, missing, teams, token))

        marker = path.parent / "turns.json"
        path.parent.mkdir(exist_ok=True)
        turns = _turns(marker, wire.ts(at))
        # Failed sends spend a turn too. First visits go in deterministic fixture order.
        pending.sort(key=lambda x: (turns.get(x[3], 0), x[0]["start"], x[0]["id"]))
        if retry:
            client.retry_slot = False
        changed = False
        for event, missing, teams, token in pending:
            if len(missing) > spare or not current(event) or deadline - time.monotonic() < len(missing) * 26:
                continue
            try:
                for team, origin in missing:
                    if not current(event) or deadline - time.monotonic() < 26:
                        break
                    turns[token] = wire.ts(at)
                    changed = True
                    spare -= 1
                    tag = team["aliases"][0]
                    body = json.loads(client.get(f"https://api-web.nhle.com/v1/roster/{tag}/current"))
                    fetched += 1
                    seen = clock().isoformat()
                    # The URL selects the club. An explicit conflicting source team, season or
                    # player ID on a roster item must not be silently reassigned to that club.
                    prefix = f"https://assets.nhle.com/mugs/nhl/{event['context']['season']}/{tag}/"
                    people = [p for k in ("forwards", "defensemen", "goalies") for p in body.get(k, [])]
                    if (body.get("teamId", team["id"]) != team["id"] or not 0 < len(people) <= 64
                            or any(p.get("headshot") and p["headshot"] != f"{prefix}{p['id']}.png" for p in people)):
                        break
                    doc = dict(observed_at=seen, team=team, origin=origin,
                               players=entities.roster(body, "nhl", team["id"], seen))
                    if len(people) != len(doc["players"]) or not _valid(doc, team, clock().timestamp()):
                        break
                    teams[team["id"]] = doc
                else:
                    ready.append(dict(event=event, book=hints[event["id"]],
                                      teams=[teams[t["id"]] for t in event["teams"]]))
            except BAD as exc:
                if getattr(getattr(exc, "response", None), "status_code", None) in (403, 429):
                    raise
        if changed and time.monotonic() < deadline:
            save(marker, dict(sorted(turns.items(), key=lambda it: it[1])[-64:]))
        have = {g["event"]["id"] for g in ready}
        ready.extend(g for eid, g in held.items() if eid not in have)
        games = [g for g in ready if current(g["event"]) and _active(root, g, clock().timestamp())]
        packet = dict(calendar=list(current_calendar), games=games, date=calendar.name)
        packet["seal"] = wire.digest(packet)
        if games and len(json.dumps(packet)) <= LIMIT and current(games[0]["event"]):
            save(path, packet)
            return len(games), fetched
    except BAD as exc:
        if getattr(getattr(exc, "response", None), "status_code", None) in (403, 429):
            raise
    finally:
        if retry:
            client.retry_slot = retry
    return 0, fetched


def prices(root, rows, regular, at, end, tick):
    """Only the member worker's current, validated price rows can consume a matching packet."""
    try:
        folder = root / FOLDER
        if not enabled() or not folder.is_dir() or tick() >= end:
            return {}
        now = wire.ts(at)
        groups, dates = defaultdict(list), {}
        for row in rows:
            o = row["offer"]
            if ("forecast" in row or row.get("identity") or row.get("link") or not row.get("_ladder_key")
                    or o["platform"] != wire.PP or not 0 <= now - wire.ts(o["observed_at"]) < wire.LIFE):
                continue
            groups[o["event_id"]].append(row)
            if o["start"] not in dates:
                # The date only locates a file. Both source IDs and the exact UTC start are mandatory below.
                starts = identity.instant(o["start"])
                dates[o["start"]] = str((starts - timedelta(hours=5)).date()) + ".json"
        tail = {}
        for day in sorted(set(dates.values()))[:3]:
            if tick() >= end:
                break
            packet = _read(root, day)
            if not packet or not packet["calendar"] or packet["calendar"] != list(stamp(root / "calendar" / day) or ()):
                continue
            games = packet["games"]
            counts = Counter(g["book"] for g in games)
            for game in games:
                book, event = game["book"], game["event"]
                listed = groups.get(book)
                if not listed or counts[book] != 1:
                    continue
                try:
                    game = _renewed(root, game, now)
                except BAD:
                    continue
                if not _active(root, game, now):
                    continue
                first = listed[0]["offer"]
                fixture = _fixture(first)
                if (not fixture or not _matches(event, fixture)
                        or any(r["offer"]["observed_at"] != first["observed_at"]
                               or _fixture(r["offer"]) != fixture for r in listed)
                        or len({r["offer"]["team"] for r in listed if r["offer"]["scope"] == "full_game"}) != 2):
                    continue
                ids = {str(t["id"]) for t in event["teams"]}
                if any(e["id"] == event["id"] or (abs(wire.ts(e["start"]) - wire.ts(event["start"])) <= 900
                       and any(str(t["id"]) in ids for t in e["teams"])) for e in regular):
                    continue
                players = [p for d in game["teams"] for p in d["players"]]
                if len({p["id"] for p in players}) != len(players):
                    continue
                context = [event], players, {}
                tail.update(dict.fromkeys(map(id, listed), context))
        return tail if tick() < end else {}
    except BAD:
        return {}


def resolve(context, o, at):
    events, players, memo = context
    proof = identity.resolve(o, events, players, now=at, memo=memo, start_tolerance_s=0)
    roles = ("C", "L", "R") if o["role"] == "F" else ("D",)
    if (proof.get("resolved") and proof.get("source") == "nhl" and proof.get("role") in roles
            and proof["event_id"] == events[0]["id"] and proof["checked_at"] == at
            and str(proof["team_id"]) == identity._BOOK_TEAMS["nhl"][o["team"]][0]
            and str(proof["opponent_id"]) == identity._BOOK_TEAMS["nhl"][o["opponent"]][0]):
        return proof
