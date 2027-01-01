"""Previous games for skaters returning before a team roster page catches up.

Keep supplemental proof out of the roster, forecast, player map and stake.
Use only spare sends on the existing NHL catalog turn. No network on read.
"""
from __future__ import annotations

from collections import defaultdict
import json
import os
import re
import time

from offer_contracts import new_sports_prices as wire
from . import identity, nhl_price_rosters as rosters
from .archive import save

BAD = rosters.BAD + (ArithmeticError, RecursionError)
FILENAME = ".recent-skater-v1.json"
ROLES = {"LW": "L", "RW": "R", "C": "C"}
MARKETS = {"shots_on_goal", "first_goal_scorer", "points", "goals", "assists", "plus_minus"}
FIELDS = {"shots_on_goal": "shots", "assists": "assists", "goals": "goals", "points": "points",
          "plus_minus": "plusMinus"}
LIMIT = 48000


def enabled():
    return os.getenv("SPORTS_NHL_RECENT_SKATER_1229", "1") == "1"


def _one(rows):
    return rows[0] if len(rows) == 1 else None


def _candidates(offers, events, at):
    """Require two distinct live sources for one exact regular player and scheduled fixture."""
    grouped = defaultdict(dict)
    ids, conflict = {}, set()
    for o in offers:
        if o.get("sport") != "nhl" or o.get("platform") not in ("prizepicks", "underdog"):
            continue
        team, name = o.get("team"), o.get("player")
        if not isinstance(team, str) or not team or not isinstance(name, str) or not name.strip():
            continue
        app = o["platform"]
        try:
            key = team, name
            if not isinstance(o.get("player_id"), str) or not o["player_id"]:
                continue
            actor = app, o["player_id"]
            # An ambiguous source cannot identify an absent player.
            if ids.setdefault(actor, key) != key:
                conflict.update((key, ids[actor]))
            if (o["variant"] != "standard" or o["scope"] != "full_game" or o["stat"] != "shots_on_goal"
                    or not 0 <= at-wire.ts(o["observed_at"]) < wire.LIFE or not at < wire.ts(o["start"])):
                continue
            fixture = tuple(o["teams"])
            if (len(fixture) != 2 or len(set(fixture)) != 2 or set(fixture) != {team, o["opponent"]}
                    or " @ ".join(fixture) != o["match"]):
                continue
            if app == "prizepicks":
                if not rosters._fixture(o) or o["role"] != "F":
                    continue
            elif (o["role"] not in ROLES or not re.fullmatch(r"nhl:underdog:[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", actor[1])
                  or not re.fullmatch(r"nhl:underdog:[1-9][0-9]{0,11}", o["event_id"])
                  or any(o[k+"_name"] != identity._BOOK_TEAMS["nhl"][o[k]][3] for k in ("team", "opponent"))):
                continue
            if app in grouped[key]:
                conflict.add(key)
            grouped[key][app] = o
        except BAD:
            continue
    for key, group in grouped.items():
        if key in conflict or len(group) != 2:
            continue
        pp, ud = group["prizepicks"], group["underdog"]
        if pp["teams"] != ud["teams"] or pp["start"] != ud["start"]:
            continue
        fixture = rosters._fixture(pp)
        event = _one([e for e in events if rosters._matches(e, fixture)])
        if not event or event["context"]["game_type"] != 2 or not 0 <= at-wire.ts(event["observed_at"]) < rosters._life():
            continue
        binding = [event["id"], pp["start"], pp["team"], pp["player"], ROLES[ud["role"]],
                   *[[o["event_id"], o["player_id"]] for o in (pp, ud)]]
        yield binding, event, group


def _people(players, name, pid=None):
    return any(identity.key(name) in identity.player_keys(p, espn=False) or p.get("id") == pid for p in players)


def _id(x, name, role, season, abbr):
    n = x.get("playerId")
    return (type(n) is int and 1000000 <= n < 10000000
            and x.get("firstName", {}).get("default", "") + " " + x.get("lastName", {}).get("default", "") == name
            and x.get("positionCode", x.get("position")) == role
            and x.get("headshot") == f"https://assets.nhle.com/mugs/nhl/{season}/{abbr}/{n}.png")


def _read(root):
    try:
        with (root / FILENAME).open("rb") as f:
            raw = f.read(LIMIT+1)
        if len(raw) <= LIMIT:
            data = json.loads(raw)
            check = data.pop("seal")
            if len(data["people"]) <= 24 and wire.digest(data) == check:
                return data["people"]
    except BAD:
        pass
    return []


def collect(root, offers, events, client, spare, deadline, clock):
    """Only after the scheduled rosters AND alternate-price teams get their turns."""
    if not enabled() or spare < 2 or deadline is None or time.monotonic() + 52 >= deadline:
        return 0
    sent = 0
    retry = getattr(client, "retry_slot", False)
    try:
        now = clock().timestamp()
        retained = [p for p in _read(root) if 0 <= now-wire.ts(p["at"]) < rosters._life()]
        for binding, event, _ in _candidates(offers, events, now):
            if any(p["binding"] == binding and now-wire.ts(p["at"]) < 2700 for p in retained):
                continue
            eid, start, team, name, role = binding[:5]
            tid, abbr = identity._BOOK_TEAMS["nhl"][team][:2]
            season = event["context"]["season"]
            if not 0 < wire.ts(start)-now < 86400*2:
                continue
            team_docs = []
            for club in event["teams"]:
                doc, seen = rosters._recent(rosters._roster(root, club), "players", clock())
                if not seen or not rosters._valid(doc, club, now, rosters._life()):
                    break
                team_docs.append(doc)
            if len(team_docs) != 2 or any(_people(d["players"], name) for d in team_docs):
                continue
            if getattr(client, "remaining", 0) < 2 or time.monotonic() + 52 >= deadline:
                break
            if retry:
                client.retry_slot = False
            sent += 1
            stats = json.loads(client.get(f"https://api-web.nhle.com/v1/club-stats/{abbr}/{season}/2"))
            if (stats.get("teamId", int(tid)) != int(tid) or str(stats.get("season")) != str(season)
                    or not 1 <= len(stats["skaters"]) <= 96):
                break
            candidate = _one([x for x in stats["skaters"]
                              if identity.key(x["firstName"]["default"] + " " + x["lastName"]["default"])
                              == identity.key(name)])
            if (not candidate or not _id(candidate, name, role, season, abbr)
                    or not candidate["gamesPlayed"] > 0 or time.monotonic()+26 >= deadline):
                break
            number = candidate["playerId"]
            if (sum(x.get("playerId") == number for x in stats["skaters"]) != 1
                    or any(_people(d["players"], name, f"nhl:nhl:{number}") for d in team_docs)):
                break
            sent += 1
            source = json.loads(client.get(f"https://api-web.nhle.com/v1/player/{number}/landing"))
            if (not _id(source, name, role, season, abbr) or source["playerId"] != number
                    or source["currentTeamId"] != int(tid) or source["currentTeamAbbrev"] != abbr
                    or source["isActive"] is not True or time.monotonic() >= deadline):
                break
            latest = source["last5Games"][0]
            if (latest["teamAbbrev"] != abbr or latest["gameTypeId"] != 2
                    or not re.fullmatch(str(season // 10000) + r"02[0-9]{4}", str(latest["gameId"]))
                    or "nhl:nhl:" + str(latest["gameId"]) == eid
                    or not re.fullmatch(r"\d{1,2}:[0-5]\d", latest["toi"]) or latest["toi"] in ("00:00", "0:00")):
                break
            page = dict(at=clock().isoformat(), binding=binding, player_id=f"nhl:nhl:{number}",
                        last="nhl:nhl:" + str(latest["gameId"]),
                        box={field: latest[src] for field, src in FIELDS.items()})
            if (wire.ts(page["at"]) >= wire.ts(start)
                    or any(type(v) is not int for v in page["box"].values())):
                break
            rows = [p for p in retained if p["binding"] != binding] + [page]
            payload = {"people": rows[-24:]}
            payload["seal"] = wire.digest(payload)
            if len(json.dumps(payload).encode()) < LIMIT:
                save(root / FILENAME, payload)
            break
    except BAD as exc:
        response = getattr(exc, "response", None)
        if (getattr(response, "status_code", None) in (403, 429)
                or any(k.lower() == "retry-after" for k in getattr(response, "headers", {}))):
            raise
    finally:
        if retry:
            client.retry_slot = True
    return sent


def lookup(root, rows, events, players, at):
    """Rebind to the current two offers, roster and fixture. No catalog mutation."""
    if not enabled():
        return {}
    try:
        pages = _read(root)
        if not pages:
            return {}
        now = wire.ts(at)
        valid = [r for r in rows if "forecast" not in r and not r.get("source_lock")
                 and not r.get("inferred_roster") and r.get("quote", {}).get("fresh") is True
                 and not r["quote"].get("missing_reason") and r["quote"]["evaluated_at"] == at
                 and r["offer"]["observed_at"] == r["quote"]["observed_at"]
                 and wire.ts(r["quote"]["expires_at"]) > now and not r.get("price_ladder_only")]
        found = {}
        for binding, event, apps in _candidates((r["offer"] for r in valid), events, now):
            page = _one([p for p in pages if p["binding"] == binding])
            if not page or not 0 <= now-wire.ts(page["at"]) < rosters._life() - 300:
                continue
            eid, start, team, name, role = binding[:5]
            pid = page["player_id"]
            if (not re.fullmatch(r"nhl:nhl:[1-9][0-9]{6}", pid) or _people(players, name, pid)
                    or not all(any(p["team_id"] == t["id"] for p in players) for t in event["teams"])):
                continue
            tid = int(identity._BOOK_TEAMS["nhl"][team][0])
            # The page proves earlier games only. Check the fixture and all
            # aliases with an isolated copy. Never promote it to today's roster.
            previous = dict(sport="nhl", id=pid, team_id=tid, name=name, role=role, observed_at=page["at"])
            matched = {}
            for row in valid:
                o = row["offer"]
                anchor = apps.get(o["platform"])
                if not anchor or o["player_id"] != anchor["player_id"]:
                    continue
                if (o["scope"] != "full_game" or o["variant"] != "standard" or o["stat"] not in MARKETS
                        or not 0 <= now-wire.ts(o["observed_at"]) < wire.LIFE
                        or row.get("link") != {"event_id":eid} or "history" in row or "research_log" in row
                        or any(o.get(k) != anchor.get(k) for k in
                               ("team", "team_name", "player", "role", "opponent", "opponent_name",
                                "teams", "event_id", "start", "match"))):
                    continue
                check = identity.resolve(o, events, [*players, previous], now=at)
                if (check["resolved"] and check["event_id"] == eid and check["player_id"] == pid
                        and check["team_id"] == tid and check["role"] == role and check["source"] == "nhl"
                        and check["source_start"] == start):
                    matched[id(row)] = (check, page)
            if all(any(r["offer"] is a and id(r) in matched for r in valid) for a in apps.values()):
                found.update(matched)
        return found
    except BAD:
        return {}


def previous_games(boxes, check, page, at):
    """A real appearance on this same club must corroborate the official player profile."""
    try:
        if not boxes or check["checked_at"] != at or not 0 <= wire.ts(at)-wire.ts(page["at"]) < rosters._life() - 300:
            return False
        newest = boxes[0]
        if (newest["event_id"] != page["last"] or newest["team"] != check["team_id"]
                or newest["context"]["position"] != check["role"] or not newest["stats"]["minutes"] > 0
                or set(page["box"]) != set(FIELDS) or any(type(v) is not int or newest["stats"].get(k) != v
                                                           for k,v in page["box"].items())):
            return False
        return all(b["player_id"] == page["player_id"] == check["player_id"] and b["source"] == b["sport"] == "nhl"
                   and b.get("_revision") and b["event_id"] != check["event_id"] and b["scope"] == "full_game"
                   and b["context"]["completed"] is True and b["context"]["role"] == "skater"
                   and wire.ts(b["start"]) < wire.ts(at) and wire.ts(b["known_at"]) <= wire.ts(at) for b in boxes)
    except BAD:
        return False


def history(row, saved, prior, detail, at):
    from . import research, splits
    o = row["offer"]
    check, page = saved
    pid, eid = check["player_id"], check["event_id"]
    boxes = prior(pid)
    if not previous_games(boxes, check, page, at):
        return None
    if o["stat"] == "first_goal_scorer":
        games = splits.games("nhl", o, check, boxes, detail(pid), at)
    else:
        games = research.card(boxes, "nhl", pid, o["stat"], o["line"], before=at, known_by=at,
                              context_filter={"completed": True, "role": "skater"}, game_limit=20)["games"]
    past = [[g["event_id"], g["start"], g["opponent"], g["value"]] for g in games[:20]]
    if not past or any(g[0] == eid or int(g[3]) != g[3] for g in past):
        return None
    return dict(player_id=pid, event_id=eid, stat=o["stat"], scope=o["scope"], games=past, prior_only=True,
                **({"verified_splits": True} if o["stat"] == "first_goal_scorer" else {}))
