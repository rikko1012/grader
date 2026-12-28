"""One FCS scorer fixture in spare ESPN slots. No primary schedule or roster writes.

The 2026 ESPN Division I group list, team 147's postseason parent (81)
and group 81 competition 401934117 establish the two supported clubs. The
official competition, both IDs and both rosters are still required each turn.
"""
import json
import os
import time
from zoneinfo import ZoneInfo

from offer_contracts import new_sports_prices as wire, pp_final
from . import entities, identity
from .archive import save

CLUBS = {"MTST": ("147", "Bobcats", "Montana State Bobcats"),
         "SDST": ("2571", "Jackrabbits", "South Dakota State Jackrabbits")}
CLUB_IDS = {v[0] for v in CLUBS.values()}
LABELS = {identity.key(label) for tag, (_, _, full) in CLUBS.items() for label in (tag, full)}
FILE = ".cfb-fcs-scorers.json"
LIMIT = 32768
INTERVAL = 3 * 3600
MAX_AGE = 6 * 3600
BAD = (AttributeError, KeyError, TypeError, ValueError, OSError, OverflowError, IndexError, RecursionError)


def enabled():
    return (os.getenv("SPORTS_CFB_SPARE_FCS_1228", "1") == "1"
            and os.getenv("SPORTS_CFB_SCORER_ROSTERS_1228", "1") == "1" and wire.enabled(wire.PP))


def _supported(o):
    team, opp = o.get("team"), o.get("opponent")
    return (team in CLUBS and opp in CLUBS and team != opp and o["sport"] == "cfb" and pp_final.eligible(o)
            and o["variant"] in ("demon", "goblin") and o["team_name"] == CLUBS[team][1]
            and o["opponent_name"] == CLUBS[opp][2] and set(o["teams"]) == set(CLUBS)
            and o["match"] == " @ ".join(o["teams"]) and wire.mask(o) == 1)


def _offers(board, now):
    block = board["research_prices"]
    if ((board["sport"], board["platform"], block["sport"], block["platform"]) != ("cfb", wire.PP, "cfb", wire.PP)
            or board["inventory_v"] != 1 or board["inventory_rows"] != len(board["offers"])
            or block["seen"] != board["built_at"] or not isinstance(block["other"], list)
            or len(block["other"]) > wire.MAX_GROUPS + wire.MAX_PERIOD_GROUPS):
        return []
    offers = []
    received = len(board["offers"])
    for item in wire.groups("cfb", block["other"]):
        compact, prices, analysis = item
        if compact[wire.OFFER.index("scope")] == "full_game":
            received += len(prices[1])
        if compact[wire.OFFER.index("team")] not in CLUBS or compact[wire.OFFER.index("stat")] != pp_final.ANY:
            continue
        result = wire.extra("cfb", block["seen"], item, now)
        if (not result or analysis is not None or not _supported(result[0]["offer"])
                or any(line <= 0 or sides != 1 for _, line, sides in prices[1])):
            return []
        offers.append(result[0]["offer"])
    if (received > board["received"] or not 2 <= len(offers) <= 48
            or {o["team"] for o in offers} != set(CLUBS)
            or len({(o["event_id"], o["start"], o["match"]) for o in offers}) != 1
            or any(len({o[k] for o in offers}) != len(offers) for k in ("offer_id", "player_id"))):
        return []
    return offers


def _scheduled(raw, offers, board, at):
    from .discover import _cfb_scorer_events
    if raw.get("groups") != ["81"] or not isinstance(raw.get("events"), list) or len(raw["events"]) > 500:
        return
    slate, hints = entities.schedule(raw, "cfb", at), {}
    matched = _cfb_scorer_events(board, raw, slate, [], at, hints)
    o = offers[0]
    if len(matched) != 1 or hints.get(matched[0]["id"]) != o["event_id"]:
        return
    event = matched[0]
    source = [r for r in raw["events"] if "cfb:espn:" + str(r["id"]) == event["id"]]
    if len(source) != 1 or len(source[0]["competitions"]) != 1:
        return
    game = source[0]["competitions"][0]
    for check in (source[0], game):
        status = check["status"]["type"]
        if (str(check["id"]) != str(game["id"]) or wire.ts(check["date"]) != wire.ts(o["start"])
                or status["state"] != "pre" or status["completed"] is not False or status["name"] != "STATUS_SCHEDULED"):
            return
    if len(game["competitors"]) != 2:
        return
    for side, tag in zip(("away", "home"), o["teams"]):
        participant, = [t for t in game["competitors"] if t["homeAway"] == side]
        team = participant["team"]
        if (team["abbreviation"] != tag or str(participant["id"]) != str(team["id"])
                or (str(team["id"]), team["name"], team["displayName"]) != CLUBS[tag]):
            return
    return {k: v for k, v in event.items() if k != "context"}, source[0]["season"]


def _read(path):
    with path.open("rb") as f:
        data = f.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("large scorer packet")
    return json.loads(data)


def collect(root, board, stamp, primary, dates, client, base, deadline, clock):
    """At most one existing scoreboard URL and two rosters, with no retry."""
    from .discover import _cfb_stamp
    path = root / FILE
    retry = getattr(client, "retry_slot", False)
    try:
        now = clock().timestamp()
        if not enabled():
            return
        if path.exists():
            try:
                if now - _read(path)["attempted"] < INTERVAL:
                    return
            except BAD:
                # A torn marker can delay one retry, never wedge the lane.
                if now - path.stat().st_mtime < INTERVAL:
                    return
        offers = _offers(board, now)
        if not offers:
            return
        o = offers[0]
        date = identity.instant(o["start"]).astimezone(ZoneInfo("America/New_York")).date()
        if (date in dates or any(r.get("event_id") == o["event_id"] or r.get("team") in CLUBS
                                or r.get("opponent") in CLUBS or 0 < wire.ts(r["start"]) - now <= 900
                                for r in primary)):
            return

        def current():
            t = clock().timestamp()
            return (stamp and _cfb_stamp(root/"offers.json") == stamp and t < wire.ts(o["start"])
                    and 0 <= t - wire.ts(board["built_at"]) < wire.LIFE and time.monotonic() < deadline)

        def get(url):
            if not current() or deadline - time.monotonic() < 26:
                raise TimeoutError
            return json.loads(client.get(url))

        if not current() or deadline - time.monotonic() < 78:
            return
        # A failed, empty or interrupted refresh never extends an old roster.
        save(path, {"attempted": now})
        if retry:
            client.retry_slot = False
        raw = get(f"{base}/scoreboard?dates={date:%Y%m%d}&limit=500&groups=81")
        target = _scheduled(raw, offers, board, clock().isoformat())
        if not target:
            return "unverified_game"
        event, season = target
        expires = min(now + MAX_AGE, wire.ts(o["start"]))
        players = []
        for tag, (tid, name, full) in CLUBS.items():
            body = get(f"{base}/teams/{tid}/roster?limit=500")
            owner, source, seen = body["team"], wire.ts(body["timestamp"]), clock()
            if (body["status"] != "success" or not 0 <= seen.timestamp() - source < 3600
                    or (owner["abbreviation"], owner["name"], owner["displayName"]) != (tag, name, full)
                    or any(body["season"][k] != season[k] for k in ("year", "type"))):
                return "unverified_roster"
            expires = min(expires, source + MAX_AGE)
            team = entities.roster(body, "cfb", tid, seen.isoformat())
            if not 0 < len(team) <= 500:
                return "unverified_roster"
            players.extend(team)
        people = {p["id"]:p for p in players if pp_final.source_id("cfb", p["id"])}
        if len(people) != len(players):
            return "unverified_roster"
        # Resolve against every player (including namesakes) before retaining
        # the minimum evidence for these specific offer revisions.
        found, memo, teams, schedule, as_of = {}, {}, set(), [event], clock().isoformat()
        for item in offers:
            proof = identity.resolve(item, schedule, players, now=as_of, start_tolerance_s=0, memo=memo)
            if (not pp_final.target(item, proof) or proof["team_id"] != CLUBS[item["team"]][0]
                    or proof["opponent_id"] != CLUBS[item["opponent"]][0]):
                continue
            p = people[proof["player_id"]]
            found[wire.digest(wire.pack(item))] = {k:v for k,v in p.items() if k != "context"}
            teams.add(item["team"])
        if (teams != set(CLUBS) or len({p["id"] for p in found.values()}) != len(found) or not current()):
            return "unverified_roster"
        packet = {"attempted": now, "expires": expires, "event": event, "players": found}
        packet["seal"] = wire.digest(packet)
        if len(json.dumps(packet)) > LIMIT:
            return "capacity"
        save(path, packet)
        return "verified"
    except (BAD + (RuntimeError,)) as exc:
        if getattr(getattr(exc, "response", None), "status_code", None) in (403, 429):
            raise
        return "unavailable"
    finally:
        if retry:
            client.retry_slot = True


def waiting(root, regular):
    """No packet may take precedence over a calendar team or a conflicting tag."""
    try:
        return (enabled() and (root / FILE).is_file()
                and not any(str(t["id"]) in CLUB_IDS or LABELS.intersection(identity.team_keys(e, t))
                            for e in regular for t in e["teams"]))
    except BAD:
        return False


def prices(root, rows, regular, as_of):
    """Read-only 32 KiB cap in the optional PP pass. No new main catalog members."""
    try:
        if not waiting(root, regular):
            return {}
        data = _read(root / FILE)
        if not data.get("seal") or data.pop("seal") != wire.digest(data):
            return {}
        now, event = wire.ts(as_of), data["event"]
        if (not 0 <= now - data["attempted"] < MAX_AGE or not data["attempted"] <= wire.ts(event["observed_at"]) <= now
                or min(data["expires"], wire.ts(event["start"])) <= now or any(e["id"] == event["id"] for e in regular)):
            return {}
        verified, teams = {}, set()
        for row in rows:
            o = row["offer"]
            if (o.get("team") not in CLUBS or not _supported(o) or "forecast" in row or "link" in row
                    or not pp_final.pregame(row) or not 0 <= now - wire.ts(o["observed_at"]) < wire.LIFE
                    or now >= wire.ts(row["quote"]["expires_at"]) or wire.ts(o["start"]) != wire.ts(event["start"])):
                continue
            p = data["players"].get(wire.digest(wire.pack(o)))
            if p and wire.ts(event["observed_at"]) <= wire.ts(p["observed_at"]) <= now:
                proof = identity.resolve(o, [event], [p], now=as_of, start_tolerance_s=0)
                if (pp_final.target(o, proof) and proof["team_id"] == CLUBS[o["team"]][0]
                        and proof["opponent_id"] == CLUBS[o["opponent"]][0]):
                    verified[id(row)] = proof
                    teams.add(o["team"])
        return verified if teams == set(CLUBS) else {}
    except BAD:
        return {}
