"""Bounded receipts for final NFL runs whose play net is not a player's gain.

The optional collector runs at the end of games-backfill. Listed research
reads only immutable, already observed rows, after its ordinary memo lookup.
"""
from collections import defaultdict
from contextlib import closing
import hashlib
import json
import math
import os
import sqlite3
import time
from urllib.parse import urlsplit

from history_point.offer_stats import PP_NFL, UD_POINTS
from .. import listed, listed_stats as scores, net
from . import espn_game, store

KEY = "listed:nfl:rush-receipts:1"
MAX_GAMES = 32
MAX_PLAYS = 3
RETRY_S = 3600
RUN_SCAN = 2  # Re-evaluate earlier completed scans for bundled touchdown/PAT plays.
RECOVERIES = ("Fumble Recovery (Own)", "Fumble Recovery (Opponent)")
RUSH = ("rush_att", "rush_yds", "rush_td", "longest_rush")
ERRORS = (ValueError, TypeError, IndexError, AttributeError, KeyError, OverflowError)


def enabled():
    return os.getenv("SPORTS_NFL_RUSH_RECEIPTS_1226") == "1"


def _require(ok):
    if not ok:
        raise ValueError("inconsistent play evidence")


def _id(s):
    return isinstance(s, str) and s.isascii() and s.isdigit() and 1 <= len(s) <= 20


def _digest(v):
    return hashlib.sha256(json.dumps(v, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()).hexdigest()


def _url(event):
    return f"{espn_game.CORE}/football/leagues/nfl/events/{event}/competitions/{event}/plays"


def _public(link):
    ref = urlsplit(link["$ref"])
    _require(ref.netloc == "sports.core.api.espn.com" and ref.scheme in ("http", "https") and not ref.fragment
             and ref.query in ("", "lang=en&region=us"))
    return "https://" + ref.netloc + ref.path


def _bundled_pat(p, people, pid):
    """The provider attaches the made PAT to the rush play. It contributes no yards."""
    kicker = people["kicker"]
    return (p["type"] == "Rushing Touchdown" and p.get("scoring_type") == "touchdown"
            and p["scoring"] == 1 and not p["penalty"] and p.get("team_id") == p["offense_id"]
            and people["scorer"] == [pid] and len(kicker) == 1 and _id(kicker[0])
            and people["patScorer"] == kicker and kicker[0] != pid
            and not any(people[k] for k in ("penalized", "fumbler", "recoverer", "forcedBy")))


def _plays(plays, wanted):
    """Only unambiguous runners. Keep every eligible attempt in this final."""
    out, bad = defaultdict(list), set()
    for p in plays:
        kind = p["type"]
        if kind not in (*scores.RAN, *RECOVERIES):
            continue
        people = defaultdict(list)
        for a in json.loads(p["athletes"]):
            people[a["role"]].append(a["id"])
        runners = people["rusher"]
        if not any(pid in wanted for pid in runners):
            continue
        if (len(runners) != 1 or any(people[k] for k in
                ("passer", "receiver", "lateral", "returner", "punter", "passDefender"))
                or ((people["kicker"] or people["patScorer"]) and not _bundled_pat(p, people, runners[0]))):
            bad.update(runners)
            continue
        pid = runners[0]
        extra = kind in RECOVERIES or bool(p["penalty"])
        if kind in RECOVERIES:
            if (p["penalty"] or people["fumbler"] != [pid] or len(people["recoverer"]) != 1 or
                    (kind == RECOVERIES[1] and people["recoverer"] == [pid])):
                bad.add(pid)
        if (_id(pid) and _id(p["play_id"]) and (p["offense_id"], p["defense_id"]) == wanted[pid] and
                not (extra and (p["scoring"] or people["scorer"] or kind == "Rushing Touchdown"))):
            out[pid].append((p, extra))
        else:
            bad.add(pid)
    return {pid: v for pid, v in out.items() if pid not in bad and any(flag for _, flag in v)}


def _totals(plays, gains, box):
    _require(len(plays) == box["rush_att"])
    _require(set(gains) == {p["play_id"] for p, flag in plays if flag})
    rows = [(p["period"], gains[p["play_id"]] if flag else p["yards"], int(p["type"] == "Rushing Touchdown"))
            for p, flag in plays]
    _require(all(type(v) is int and -99 <= v <= 99 for _, v, _ in rows))
    _require(sum(y for _, y, _ in rows) == box["rush_yds"] and max(y for _, y, _ in rows) == box["longest_rush"]
             and sum(s for _, _, s in rows) == box["rush_td"])
    return rows


def _pointer(item, p, event, pid, season):
    """All evidence resolves to this exact play on the public ESPN host."""
    play = p["play_id"]
    root = _url(event) + "/" + play
    actor, = [a for a in item["participants"] if a["type"] == "rusher"]
    own, = [t for t in item["teamParticipants"] if t["type"] == "offense"]
    _require(_public(item) == root and item["id"] == play and str(own["id"]) == p["offense_id"]
             and item["period"]["number"] == p["period"] and item["type"]["text"] == p["type"]
             and item["text"] == p["text"] and item["statYardage"] == p["yards"]
             and item["isPenalty"] == bool(p["penalty"]) and not item["scoringPlay"]
             and espn_game._core_roles({"items": [item]}).get(play) == json.loads(p["athletes"]))
    endpoint = root + "/participants/" + pid + "/statistics/0"
    expected = f"{espn_game.CORE}/football/leagues/nfl/seasons/{season}/athletes/{pid}"
    _require(_public(actor["playStatistics"]) == endpoint and _public(actor["athlete"]) == expected)
    return endpoint, expected


def _gain(doc, endpoint, athlete, kind):
    split = doc["splits"]
    _require(_public(doc) == endpoint and _public(doc["play"]) == endpoint.split("/participants/")[0]
             and _public(doc["athlete"]) == athlete and split["id"] == "0" and split["name"] == "play")

    def stat(category, name):
        value, = [s["value"] for c in split["categories"] if c["name"] == category
                  for s in c["stats"] if s["name"] == name]
        _require(scores.number(value) and value == int(value))
        return int(value)

    yards = stat("rushing", "rushingYards")
    _require(-99 <= yards <= 99 and stat("rushing", "rushingAttempts") == 1
             and stat("rushing", "rushingTouchdowns") == 0 and stat("general", "fumbles") == int(kind in RECOVERIES)
             and stat("general", "fumblesLost") == int(kind == RECOVERIES[1]))
    return yards


def _state(db):
    raw = store.setting(db, KEY, "{}")
    _require(isinstance(raw, str) and len(raw) <= 100_000)
    state = json.loads(raw)
    _require(isinstance(state, dict) and isinstance(state.get("games", {}), dict)
             and len(state.get("games", {})) <= MAX_GAMES)
    return state


def _valid(eid, row, at):
    # A damaged entry must not take the other finals out of circulation.
    try:
        return (_id(eid) and isinstance(row, dict) and isinstance(row["values"], dict)
                and listed.timestamp(row["fetch"]) and scores.number(row.get("retry_at", 0))
                and set(row["seen"]) == set(row["values"])
                and all(type(t) is int and 0 < listed.timestamp(row["fetch"]) <= t <= at for t in row["seen"].values())
                and all(_id(pid) and 0 < len(gains) <= MAX_PLAYS and
                        all(_id(k) and type(y) is int and abs(y) <= 99 for k, y in gains.items())
                        for pid, gains in row["values"].items())
                and row["signature"] == _digest([eid, row["seen"], row["stamp"], row["values"]]))
    except ERRORS:
        return False


def available(db, at):
    if not enabled():
        return {}
    try:
        return {eid: row for eid, row in _state(db).get("games", {}).items()
                if _valid(eid, row, at) and row["values"]}
    except (sqlite3.Error, *ERRORS):
        return {}



def generation(path, at):
    """Invalidate only NFL output on a new receipt or correction to a covered game."""
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.05)) as con:
            row = con.execute("SELECT value FROM sports_game_settings WHERE key=?", (KEY,)).fetchone()
            if not row:
                return b"empty"
            _require(len(row[0]) <= 100_000)
            records = json.loads(row[0])["games"]
            _require(len(records) <= MAX_GAMES)
            stamps = {eid: r["signature"] for eid, r in records.items()
                      if _valid(eid, r, at) and r["values"]}
            if not stamps:
                return b"empty"
            args = ",".join("?" for _ in stamps)
            sql = ("SELECT event_id,fetched_at,ended_at,n_plays,completed,participants FROM sports_game_games "
                   "WHERE league='nfl' AND event_id IN (" + args + ") ORDER BY event_id")
            return _digest([stamps, list(con.execute(sql, tuple(stamps)))]).encode()
    except (sqlite3.Error, OSError, *ERRORS):
        return b"unavailable"


def _stamp(game, plays):
    return _digest([game[k] for k in ("event_id", "start", "ended_at", "fetched_at")] + [plays])


def apply(receipt, game, plays, players, boxes, extra, parts, verified=None):
    """Fill missing split metrics only after independently reconciling all runs."""
    changed = {}
    try:
        if not scores.valid_plays(plays, game["n_plays"]) or _stamp(game, plays) != receipt["stamp"]:
            return changed
        actors = {pid: (players[pid]["team_id"], players[pid]["opp_id"])
                  for pid in receipt["values"] if pid in players and pid in boxes}
        for pid, carries in _plays(plays, actors).items():
            previous = extra.get(pid, {})
            full = previous.get("full_game", {}).get(PP_NFL)
            if not scores.number(full):
                continue
            try:
                rows = _totals(carries, receipt["values"][pid], boxes[pid])
            except ERRORS:
                continue
            candidate = {}
            for scope in ("q1", "first_half"):
                d = dict(previous.get(scope, {}))
                if PP_NFL in d or any(key in d for key in RUSH[:3]):
                    continue
                period = [r for r in rows if r[0] in scores.PERIODS[scope]]
                if not period:
                    continue
                d.update(rush_att=len(period), rush_yds=sum(r[1] for r in period), rush_td=sum(r[2] for r in period))
                scores.add_components("nfl", d)
                candidate[scope] = d
            tmp = {pid: candidate}
            scores.football_scores((verified or {}).get(pid, plays), {pid: boxes[pid]}, tmp, parts=parts)
            if candidate.get("full_game", {}).get(PP_NFL) != full:
                continue
            for scope in ("q1", "first_half"):
                d = candidate.get(scope, {})
                if PP_NFL in d:
                    changed[pid, scope] = d
    except ERRORS:
        return {}
    return changed


def _interception(plays, pid, roster, boxes):
    """Hidden interception only if the QB and opposing defender ledgers both agree."""
    def roles(play):
        out = defaultdict(list)
        for actor in json.loads(play["athletes"]):
            out[actor["role"]].append(actor["id"])
        return out

    box = boxes[pid]
    team = roster[pid]["team_id"]
    opp = roster[pid]["opp_id"]
    attempts, completions, terminal = [], [], []
    for p in plays:
        if p["type"] not in (*scores.THROWN, *RECOVERIES):
            continue
        r = roles(p)
        if pid not in r["passer"]:
            continue
        _require(r["passer"] == [pid] and p["offense_id"] == team and p["defense_id"] == opp
                 and not p["penalty"] and not r["penalized"])
        if p["type"] == RECOVERIES[0]:
            defender, = r["passDefender"]
            other, = r["recoverer"]
            _require(r["forcedBy"] == r["tackler"] == [pid] and r["fumbler"] == r["returner"] == [defender]
                     and not any(r[k] for k in ("scorer", "kicker", "punter", "rusher", "receiver", "lateral"))
                     and not p["scoring"] and not p.get("scoring_type") and len({pid, defender, other}) == 3
                     and roster[defender]["team_id"] == roster[other]["team_id"] == opp
                     and boxes[defender]["defensive_ints"] == box["pass_int"] == 1)
            terminal.append((p["play_id"], defender))
        elif p["type"] in (*scores.RECEIVED, "Pass Incompletion"):
            attempts.append(p)
            if p["type"] in scores.RECEIVED:
                completions.append(p)
        else:
            return
    if not terminal:
        return
    (play_id, defender), = terminal
    _require(attempts and len(attempts) + 1 == box["pass_att"] and len(completions) == box["pass_cmp"]
             and sum(p["yards"] for p in completions) == box["pass_yds"]
             and sum(p["type"] == "Passing Touchdown" for p in completions) == box["pass_td"])
    for p in plays:
        if p["play_id"] != play_id and p["type"] in (*RECOVERIES, "Pass Interception Return", "Interception Return Touchdown"):
            r = roles(p)
            _require(defender not in r["passDefender"] and defender not in r["returner"])
    # A private scoring view only. The actual terminal fumble was the
    # defender's. Do not substitute its net yards for any player or period.
    return [dict(p, type="Pass Interception Return") if p["play_id"] == play_id else p for p in plays]


def overlay(db, game, extra, roster, boxes, wanted, receipts):
    """Recompute only missing observations, outside the ordinary period memo."""
    if not enabled() or not extra:
        return extra, {}
    receipt = receipts.get(game["event_id"])
    passers = [pid for pid, box in boxes.items() if box.get("pass_int") == 1
               and PP_NFL not in extra.get(pid, {}).get("full_game", {})
               and any(stat in (PP_NFL, UD_POINTS) for _, stat in wanted.get(pid, ()))]
    if not (receipt or passers):
        return extra, {}
    plays = store.plays(db, "nfl", game["event_id"])
    if not scores.valid_plays(plays, game["n_plays"]):
        return extra, {}
    copy, verified, times = dict(extra), {}, {}
    for pid in passers:
        try:
            scoring = _interception(plays, pid, roster, boxes)
            if scoring:
                # Score only requested PP splits already reconciled on this game.
                # Recheck the memo against the same plays as the interception.
                # Missing rush counts still need apply() and its own receipt time.
                prior = extra.get(pid, {})
                scopes = [s for s in ("q1", "first_half") if (s, PP_NFL) in wanted[pid]
                          and prior.get(s) and PP_NFL not in prior[s]]
                result = {}
                if scopes:
                    try:
                        split = scores.football(scoring, {pid: boxes[pid]}).get(pid, {})
                        result[pid] = {s: split[s] for s in scopes if split.get(s) == prior[s]}
                    except ERRORS:
                        pass
                scores.football_scores(scoring, {pid: boxes[pid]}, result, parts=True)
                full = result.get(pid, {}).get("full_game", {})
                if PP_NFL in full and UD_POINTS in full and "_parts" in full:
                    merged = dict(copy.get(pid, {}).get("full_game", {}), **full)
                    copy[pid] = dict(copy.get(pid, {}), full_game=merged)
                    verified[pid] = scoring
                    for scope in scopes:
                        part = result[pid].get(scope, {})
                        if PP_NFL in part and "_parts" in part:
                            copy[pid][scope] = part
        except ERRORS:
            continue
    if receipt:
        added = apply(receipt, game, plays, roster, boxes, copy, True, verified)
        for (pid, scope), values in added.items():
            copy[pid] = {**copy[pid], scope: values}
            times[pid, scope] = receipt["seen"][pid]
    return copy, times

SQL = """SELECT event_id,start,ended_at,fetched_at,n_plays,season FROM sports_game_games
         WHERE league='nfl' AND completed=1 AND state='post' AND season_type IN (2,3)
         AND box_source='full' AND pbp_source='full' AND participants=1 AND n_plays BETWEEN 1 AND 1800
         AND start>=? AND start<ended_at AND ended_at<=fetched_at AND fetched_at<=?
         ORDER BY start DESC, event_id DESC LIMIT 32"""


def _missing(db, game, plays):
    roster, boxes = {}, {}
    for r in db.all("""SELECT athlete_id,team_id,opp_id,stats FROM sports_game_players
                         WHERE league='nfl' AND event_id=? AND played=1 LIMIT 200""", (game["event_id"],)):
        try:
            box = scores.box("nfl", json.loads(r["stats"]))
        except ERRORS:
            continue
        if all(scores.number(box.get(k)) for k in RUSH) and box["rush_att"] > 0:
            roster[r["athlete_id"]] = (r["team_id"], r["opp_id"])
            boxes[r["athlete_id"]] = box
    for pid, runs in _plays(plays, roster).items():
        flagged = [p for p, flag in runs if flag]
        if len(runs) != boxes[pid]["rush_att"] or not 1 <= len(flagged) <= MAX_PLAYS:
            continue
        if all(p["type"] == "Rush" for p in flagged) and sum(p["yards"] for p, _ in runs) == boxes[pid]["rush_yds"]:
            continue
        yield pid, flagged, runs, boxes[pid]


def collect(db, end):
    """One recent problem game per eligible pass, one list plus up to three stats."""
    now = int(time.time())
    end = min(end, time.monotonic() + 12)
    if not enabled() or time.monotonic() + 5 >= end or net.holds():
        return "skipped"
    state = _state(db)
    if state.get("blocked") or state.get("until", 0) > now:
        return "hold"
    records = state.setdefault("games", {})
    observed = listed.iso(now)
    games = db.all(SQL, (listed.iso(now - 28 * 86400), observed))

    # Only one game's receipts fit in a pass. Back-to-back disputed newer
    # games must not use every turn while older finals have never been read.
    def retry_order(game):
        eid = game["event_id"]
        prior = records.get(eid)
        if _valid(eid, prior, now) and prior["fetch"] == game["fetched_at"]:
            return prior.get("retry_at", 0)
        return 0

    for game in sorted(games, key=retry_order):
        if time.monotonic() + 5 >= end:
            return "budget"
        eid = game["event_id"]
        prior = records.get(eid, {})
        same = _valid(eid, prior, now) and prior["fetch"] == game["fetched_at"]
        if not _id(eid) or (same and (prior.get("retry_at", 0) > now or
                prior.get("scan") == RUN_SCAN and prior.get("done") is True
                and prior.get("tried") == sorted(prior["values"]))):
            continue
        try:
            plays = store.plays(db, "nfl", eid)
            if not scores.valid_plays(plays, game["n_plays"]):
                continue
            missing = list(_missing(db, game, plays))
            if not missing:
                continue
            stamp = _stamp(game, plays)
        except ERRORS:
            continue
        if not (same and prior.get("stamp") == stamp):
            prior = {}
        values, seen = dict(prior.get("values", {})), dict(prior.get("seen", {}))
        if all(pid in values for pid, *_ in missing):
            # An upgrade may recheck an unchanged final locally. Never spend a
            # provider request on a game whose missing plays are already covered.
            prior.update(scan=RUN_SCAN, done=True, tried=sorted(values))
            store.set_setting(db, KEY, json.dumps(state, separators=(",", ":")))
            continue
        left, failed = MAX_PLAYS, False
        if time.monotonic() + 5 >= end:
            return "budget"
        try:
            raw = net.get_json(_url(eid), params={"limit": 1000}, timeout=3, tries=1, max_bytes=8_000_000)
            _require(raw["pageCount"] == 1 and 0 < len(raw["items"]) <= 1000)
            for pid, flagged, carries, box in missing:
                if pid in values or len(flagged) > left:
                    continue
                gains = {}
                try:
                    for p in flagged:
                        item, = [x for x in raw["items"] if x["id"] == p["play_id"]]
                        url, actor = _pointer(item, p, eid, pid, game["season"])
                        if time.monotonic() + 3 >= end:
                            return "budget"
                        left -= 1
                        doc = net.get_json(url, params={"lang": "en", "region": "us"},
                                           timeout=2, tries=1, max_bytes=500_000)
                        gains[item["id"]] = _gain(doc, url, actor, p["type"])
                    _totals(carries, gains, box)
                    values[pid] = gains
                    seen[pid] = math.ceil(time.time())
                except ERRORS:
                    failed = True
        except net.HttpError as exc:
            if exc.status in (401, 403):
                state["blocked"] = True
            state["until"] = max(time.time() + 3600, exc.not_before or 0)
            store.set_setting(db, KEY, json.dumps(state))
            return "source_hold"
        except ERRORS:
            failed = True
        # Invalid pointers and mismatched totals are temporary, not final.
        # A retry processes only unresolved actors and retains the other clocks.
        records[eid] = dict(fetch=game["fetched_at"], stamp=stamp, seen=seen, values=values, scan=RUN_SCAN,
                            retry_at=math.ceil(time.time()) + RETRY_S if failed else 0,
                            done=all(pid in values for pid, *_ in missing), tried=sorted(values),
                            signature=_digest([eid, seen, stamp, values]))
        state["games"] = {g["event_id"]: records[g["event_id"]] for g in games if g["event_id"] in records}
        store.set_setting(db, KEY, json.dumps(state, separators=(",", ":")))
        return "verification_hold" if failed else len(values)
    return "none"
