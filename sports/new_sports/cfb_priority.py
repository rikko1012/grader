"""Prior FCS finals only in an otherwise idle GitHub CFB priority turn.

The runner does not receive serving rosters or provider offers. The reviewed
list identifies prospective games, never an athlete or a past result. Each
entry expires at kickoff. A live group-81 scoreboard and a team schedule
must both confirm the official IDs before a summary is eligible. Scoring
still requires the ordinary independently verified split collector.
"""
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo

from . import collect, history, identity, store
from .archive import save

LIST = Path(__file__).with_name("cfb_priority_games.json")
ORIGIN = "https://site.api.espn.com/apis/site/v2/sports/" + collect.ESPN["cfb"]
STATE = "cfb-priority-finals.json"
SIDES = ("home", "away")


def _runner(folder):
    if (os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("SPORTS_CFB_FCS_HISTORY_1228", "1") != "1"
            or os.getenv("SPORTS_DB_DSN") or os.getenv("CS2_DATA_DIR")
            or not os.getenv("SPORTS_DATA_DIR") or not os.getenv("RUNNER_TEMP")):
        return False
    root = Path(os.environ["SPORTS_DATA_DIR"]).resolve()
    return (root.is_relative_to(Path(os.environ["RUNNER_TEMP"]).resolve())
            and folder.resolve() == root / "new_sports" / "cfb"
            and not any((folder/name).exists() for name in ("offers.json","underdog-offers.json")))


def _read(path):
    with path.open("rb") as file:
        data = file.read(65537)
    if len(data) > 65536:
        raise ValueError("large CFB priority record")
    return json.loads(data)


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        raise ValueError("invalid CFB ID")
    return value


def _lanes(now):
    games = _read(LIST)
    if not isinstance(games, list) or len(games) > 4 or len({g["event"] for g in games}) != len(games):
        raise ValueError("ambiguous CFB priority fixture")
    for g in games:
        start = identity.instant(g["kickoff"])
        if not now < start <= now + timedelta(days=21):
            continue
        if (g["group"] != "81" or type(g["season"]) is not int or g["season"] not in (start.year, start.year - 1)
                or g["home"][0] == g["away"][0]):
            raise ValueError("invalid FCS season or teams")
        for period in (3, 2):
            for side in SIDES:
                team = g[side]
                yield f"{_id(g['event'])}-{_id(team[0])}-{period}", (g, team, period, start)


def _team(row):
    return _id(row["id"]), row["abbreviation"], row["displayName"]


def _clubs(game, final):
    teams = {}
    for side in game["competitors"]:
        team = _team(side["team"])
        if _id(side["id"]) != team[0] or side["homeAway"] in teams:
            raise ValueError("conflicting CFB club")
        score = None
        if final:
            score = side["score"]
            if isinstance(score, dict):
                score = score["value"]
            if isinstance(score, str) and score.isascii() and score.isdigit():
                score = int(score)
            if type(score) not in (int, float) or not 0 <= score <= 300 or int(score) != score:
                raise ValueError("invalid final score")
        teams[side["homeAway"]] = (*team, score)
    if set(teams) != set(SIDES) or any(len({t[i] for t in teams.values()}) != 2 for i in (0, 1)):
        raise ValueError("ambiguous CFB competition")
    return teams


def _scheduled(board, fixture, start):
    if board.get("groups") != ["81"] or not isinstance(board.get("events"), list):
        raise ValueError("unexpected FCS scoreboard")
    eid = fixture["event"]
    candidates = [e for e in board["events"] if e["id"] == eid or any(c["id"] == eid for c in e["competitions"])]
    if len(candidates) != 1 or len(candidates[0]["competitions"]) != 1:
        return False
    event = candidates[0]
    game = event["competitions"][0]
    for item in (event, game):
        status = item["status"]["type"]
        if (item["id"] != eid or identity.instant(item["date"]) != start or status["state"] != "pre"
                or status["completed"] is not False or status["name"] != "STATUS_SCHEDULED"):
            return False
    teams = _clubs(game, False)
    return (event["season"]["year"] == fixture["season"]
            and all(teams[k][:3] == tuple(fixture[k]) for k in SIDES))


def _final(game):
    status = game["status"]["type"]
    return status["state"] == "post" and status["completed"] is True and status["name"] == "STATUS_FINAL"


def _prior(page, fixture, team, period, now):
    owner = page["team"]
    season = fixture["season"]
    published = identity.instant(page["timestamp"])
    if (page["status"] != "success" or _team(owner) != tuple(team) or owner["groups"]["parent"]["id"] != "81"
            or page["requestedSeason"]["year"] != season or page["requestedSeason"]["type"] != period
            or published > now or not isinstance(page["events"], list) or not 0 < len(page["events"]) <= 32):
        raise ValueError("wrong FCS schedule")
    found, seen = [], set()
    for event in page["events"]:
        eid = _id(event["id"])
        if eid in seen or len(event["competitions"]) != 1:
            raise ValueError("ambiguous FCS schedule")
        seen.add(eid)
        game = event["competitions"][0]
        when = identity.instant(game["date"])
        if (eid != game["id"] or event["season"]["year"] != season or event["seasonType"]["type"] != period
                or when != identity.instant(event["date"])):
            raise ValueError("FCS schedule conflict")
        if not _final(game) or eid == fixture["event"] or not now - timedelta(days=365) <= when < published:
            continue
        teams = _clubs(game, True)
        if tuple(team) not in {row[:3] for row in teams.values()}:
            raise ValueError("wrong team in FCS final")
        signature = hashlib.sha256(json.dumps([eid, when.isoformat(), teams], sort_keys=True).encode()).hexdigest()
        found.append((when, eid, teams, signature))
    return sorted(found, reverse=True)


def _verified(body, season, period, prior, observed):
    when, eid, teams, _ = prior
    header = body["header"]
    if (header["id"] != eid or len(header["competitions"]) != 1 or header["season"]["year"] != season
            or header["season"]["type"] != period):
        raise ValueError("different FCS final")
    game, tables = header["competitions"][0], body["boxscore"]["players"]
    if (game["id"] != eid or identity.instant(game["date"]) != when or not _final(game) or _clubs(game, True) != teams
            or len(tables) != 2 or {_team(t["team"]) for t in tables} != {t[:3] for t in teams.values()}):
        raise ValueError("unconfirmed FCS box")
    owners = {}
    for table in tables:
        for group in table["statistics"]:
            for row in group["athletes"]:
                if not row.get("stats") or history.cfb_team_rush(group, row):
                    continue
                pid = _id(row["athlete"]["id"])
                person = table["team"]["id"], row["athlete"]["displayName"]
                if not person[1] or owners.setdefault(pid, person) != person or row.get("didNotPlay") is True:
                    raise ValueError("ambiguous FCS participation")
    rows = history.espn_box(body, "cfb", observed.isoformat())
    tags = {row[1] for row in teams.values()}
    if (not rows or {r["team"] for r in rows} != tags or len({r["player_id"] for r in rows}) != len(rows)
            or any(r["event_id"] != "cfb:espn:" + eid or identity.instant(r["start"]) != when
                   or {r["team"],r["opponent"]} != tags or not re.fullmatch(r"cfb:espn:[1-9][0-9]{0,19}",r["player_id"])
                   for r in rows)):
        raise ValueError("incomplete FCS player box")
    return rows


def idle(root, max_details, client, clock):
    folder, now = Path(root)/"cfb", clock()
    if not 2 <= max_details <= 4 or not _runner(folder):
        return
    lanes = dict(_lanes(now))
    if not lanes:
        return
    path = folder/STATE
    previous = _read(path) if path.exists() else {}
    state = {k:previous.get(k, {}) for k in lanes}
    due = [k for k in lanes if state[k].get("after", 0) <= now.timestamp()]
    if not due:
        return
    key = min(due, key=lambda k:state[k].get("attempt", 0))
    fixture, team, period, start = lanes[key]
    selected = state[key]
    selected["attempt"] = now.timestamp()
    save(path, state)  # A bad schedule cannot monopolize this otherwise idle turn.
    client = client or collect.Client(max_details+1)
    retry = getattr(client, "retry_slot", False)
    end = time.monotonic() + 90
    report = dict(sport="cfb", cycle_complete=True, team_id=team[0], priority_fixture=fixture["event"],
                  period=period, fetched=0, new_rows=0, errors=[])

    def permitted():
        return clock() < start and time.monotonic() + 26 <= end and _runner(folder)

    try:
        if retry:
            client.retry_slot = False
        if not permitted():
            return dict(report, reason="priority_paused")
        day = start.astimezone(ZoneInfo("America/New_York")).date()
        board = json.loads(client.get(f"{ORIGIN}/scoreboard?dates={day:%Y%m%d}&limit=500&groups=81"))
        if not _scheduled(board, fixture, start):
            for k in lanes:
                if lanes[k][0] == fixture:
                    state[k]["after"] = now.timestamp() + 6*3600
            save(path, state)
            return dict(report, reason="unconfirmed_priority_fixture")
        if not permitted():
            return dict(report, reason="priority_paused")
        url = f"{ORIGIN}/teams/{team[0]}/schedule?season={fixture['season']}&seasontype={period}"
        finals = _prior(json.loads(client.get(url)), fixture, team, period, clock())
        done = selected.get("done", {})
        selected["done"] = {eid:sig for _,eid,_,sig in finals if done.get(eid) == sig}
        pending = [x for x in finals if x[1] not in selected["done"]]
        failed = selected.get("attempts", {})
        selected["attempts"] = {x[1]:failed[x[1]] for x in pending if x[1] in failed}
        pending.sort(key=lambda x:failed.get(x[1], 0))
        for prior in pending[:max_details-1]:
            if not permitted():
                break
            _, eid, _, sig = prior
            # If a summary fails, let unvisited finals go before it next time.
            selected["attempts"][eid] = now.timestamp()
            save(path, state)
            body = json.loads(client.get(f"{ORIGIN}/summary?event={eid}"))
            observed = clock()
            if observed >= start or time.monotonic() >= end or not _runner(folder):
                break
            rows = _verified(body, fixture["season"], period, prior, observed)
            report["new_rows"] += store.append(folder/"history.db", rows)
            store.coverage(folder/"history.db", eid, observed.isoformat(), len(rows))
            selected["done"][eid] = sig
            selected["attempts"].pop(eid)
            report["fetched"] += 1
            save(path, state)
        # Completing one idle slice leaves the regular 30 minute cadence in
        # place. A later clean schedule checks for added or corrected finals.
        report["pending_finals"] = len(finals) - len(selected["done"])
        if not report["pending_finals"]:
            selected["after"] = now.timestamp() + 86400
            save(path, state)
        return report
    finally:
        if retry:
            client.retry_slot = True
