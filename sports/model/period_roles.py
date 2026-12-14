"""Pregame quarter and half comparison. No import into recommendation paths.

A prior official workload is paired with its own short-period result. Whole
game yards and points are never stand-ins for missing quarter or half data.
"""

from __future__ import annotations

from datetime import date
import hashlib
import json
import math
import os
from pathlib import Path
import time

import history_point
from forecast_feedback import opportunity as op
from .. import listed, listed_defense, listed_research as research, listed_stats as stats, pp_slate
from . import slate_scope

REGISTERED = "2026-12-14T22:30:07Z"
PROTOCOL = "a544ce0880162b76792e5fc6860d735da4688de40bd947911d0793f6927569a8"
PATH = Path(__file__).resolve().parents[2] / "gradecore" / "PERIOD_ROLES_1214.json"
SCOPE = ("q1", "first_half")
NBA = ("points", "rebounds", "assists", "threes", "pra")
DRIVER = {
    "rush_yds": "rush_att",
    "rec": "targets",
    "rec_yds": "targets",
    "pass_yds": "pass_att",
    "pass_td": "pass_att",
}
STATS = {"nba": NBA, "nfl": tuple(DRIVER)}
MAX_DAYS = 550
LOOKBACK = 20
MODEL = op.version(
    "period-opportunity-1",
    __file__,
    slate_scope.__file__,
    research.__file__,
    listed_defense.__file__,
    pp_slate.__file__,
    stats.__file__,
    history_point.__file__,
    listed.__file__,
    Path(__file__).with_name("period_outcomes.py"),
    Path(__file__).with_name("period_book.py"),
    op.__file__,
    *([PATH] if PATH.is_file() else []),
)


def enabled(sport):
    return (
        sport in STATS
        and os.getenv("SPORTS_PERIOD_ROLES", "1") != "0"
        and os.getenv("SPORTS_PERIOD_ROLES_" + sport.upper(), "1") != "0"
        and PATH.is_file()
        and hashlib.sha256(PATH.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == PROTOCOL
    )


def read(path, limit):
    try:
        with path.open("rb") as f:
            raw = f.read(limit + 1)
        data = json.loads(raw) if len(raw) <= limit else {}
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def fresh(d, sport, at, ttl):
    return d.get("v") == 1 and d.get("league") == sport and op.number(d.get("at")) and 0 <= at - d["at"] < ttl


def sides(r):
    result = {}
    for name, x in zip(("over", "under"), r[12:14]):
        if x is True:
            result[name] = None
        elif op.number(x) and 0 < x <= 100:
            result[name] = x
        elif x is not None and x is not False:
            return {}
    return result


def eligible(r, sport, at):
    if not (
        isinstance(r, list)
        and len(r) in (15, 16)
        and r[14] == 0
        and r[8] in STATS[sport]
        and r[10] in SCOPE
        and op.number(r[1])
        and at + 5 < r[1] < at + 8 * 86400
        and (len(r) == 15 or op.number(r[15]) and r[15] > at + 5)
        and all(
            isinstance(r[i], str)
            and 0 < len(r[i]) <= 160
            and r[i].strip().lower() not in ("", "unknown", "none", "?")
            for i in (0, 2, 3, 4, 5, 6)
        )
        and isinstance(r[7], str)
        and op.number(r[11])
        and abs(r[11]) < 10000
        and sides(r)
    ):
        return False
    return research.team(sport, r[5]) != research.team(sport, r[6])


def verified_history(h, at, sport="nba"):
    if not isinstance(h, list) or len(h) != 3:
        return False
    pid, rows, control = h
    if not (
        str(pid).isdigit()
        and 0 < len(str(pid)) <= 18
        and isinstance(rows, list)
        and 3 <= len(rows) <= LOOKBACK
        and isinstance(control, dict)
        and control.get("n") == len(rows)
        and control.get("model") == history_point.VERSION
        and op.number(control.get("projection"))
    ):
        return False
    previous = None
    seen = set()
    same_day = False
    for item in rows:
        if not (
            isinstance(item, list)
            and len(item) == 3
            and isinstance(item[0], str)
            and isinstance(item[1], str)
            and item[1]
            and op.number(item[2])
            and abs(item[2]) < 10000
        ):
            return False
        try:
            day = date.fromisoformat(item[0])
        except ValueError:
            return False
        club = research.team(sport, item[1])
        if (
            day.isoformat() != item[0]
            # Late west-coast games and early next-day games can share a UTC date.
            or (previous is not None and day > previous)
            or (day == previous and (sport != "nba" or same_day))
            or (day, club) in seen
            or item[0] > op.iso(at)[:10]
        ):
            return False
        same_day = day == previous
        seen.add((day, club))
        previous = day
    return (
        control.get("through") == rows[0][0]
        and round(history_point.weighted([v[2] for v in rows]), 2) == control["projection"]
    )


def requests(root, sport, at, counters):
    data = read(root / f"listed-{sport}-stats.json", research.WIRE_LIMIT)
    if not fresh(data, sport, at, research.CACHE_AGE) or not isinstance(data.get("series"), dict):
        counters["missing_history_pass"] += 1
        return []
    docs = []
    memo = {}
    for book in listed.APPS:
        d = read(listed._path(root, sport, book), listed.MAX_BYTES)
        if (
            not fresh(d, sport, at, pp_slate.MAX_AGE)
            or d.get("book") != book
            or not isinstance(d.get("rows"), list)
            or len(d["rows"]) > listed.LIMIT
        ):
            counters["missing_" + book] += 1
            continue
        for row in d["rows"]:
            if not eligible(row, sport, at):
                continue
            counters["supported_offers"] += 1
            k = research.binding(sport, row)
            h = data["series"].get(k)
            if k not in memo:
                memo[k] = verified_history(h, at, sport)
            if not memo[k]:
                counters["no_control"] += 1
                continue
            docs.append((book, row, h, d["at"], data["at"]))
    return docs


def resolve(sport, item, clubs, events):
    app, r, (pid, history, control), seen, known = item
    player = str(pid)
    team, opp = (research.team(sport, n) for n in r[5:7])
    if control.get("previous_clubs_only"):
        return
    if not team or not opp or team == opp or clubs.get(f"{sport}:player:espn:{player}") != team:
        return
    matches = events.get((r[1], frozenset((team, opp))), ())
    if len(matches) != 1:
        return
    q = dict(
        sport=sport,
        platform=app,
        player=player,
        event=next(iter(matches)),
        start=op.iso(r[1]),
        native_lock=op.iso(min(r[1], r[15]) if len(r) > 15 else r[1]),
        team=team,
        opponent=opp,
        stat=r[8],
        period=r[10],
        line=r[11],
        offered=sides(r),
        control=control,
        seen=op.iso(seen),
        history_at=op.iso(known),
        history_digest=op.digest(history),
        history=history,
        offer_id=r[0],
        book_event=r[2],
        book_player=r[3],
        revision=op.digest(r),
    )
    return q, history


def _workload(sport, rec):
    data = json.loads(rec["stats"] or "{}")
    if not isinstance(data, dict):
        return
    if sport == "nba":
        if rec["starter"] not in (0, 1) or not op.number(data.get("minutes")) or data["minutes"] <= 0:
            return
        return {"starter": rec["starter"]}
    bx = stats.box(sport, data)
    return {
        k: bx[k]
        for k in set(DRIVER.values())
        if op.number(bx.get(k)) and 0 <= bx[k] <= 150 and bx[k] == int(bx[k])
    }


def load_work(con, sport, players, at, deadline, *, wanted=None):
    """Exact IDs. Ambiguity, an unverified finish or a post-pass correction exclude that sample."""
    players = sorted(set(players))
    since = listed.iso(at - MAX_DAYS * 86400)
    if wanted:
        since = max(since, min(day for pid, day in wanted))
    found = {}
    for offset in range(0, len(players), 250):
        batch = players[offset : offset + 250]
        query = f"""SELECT p.athlete_id,p.team_id,p.opp_id,p.starter,p.stats,g.event_id,g.home_id,g.away_id,
                    g.home_abbr,g.away_abbr,g.start,g.ended_at,g.fetched_at
             FROM sports_game_players p INDEXED BY sports_game_players_ath
             CROSS JOIN sports_game_games g ON g.league=p.league AND p.event_id=g.event_id
             WHERE p.league=? AND p.athlete_id IN ({",".join("?" for _ in batch)}) AND p.played=1
               AND g.season_type IN (2,3) AND g.state='post' AND g.completed=1 AND g.box_source='full'
               AND g.start>=? AND g.start<? AND g.participants=1 AND g.pbp_source='full'
               AND g.n_plays>0 AND g.n_plays<=1800 LIMIT 40001"""
        for n, r in enumerate(con.execute(query, (sport, *batch, since, listed.iso(at))), 1):
            if n > 40000 or time.monotonic() >= deadline:
                raise TimeoutError("coverage")
            try:
                if wanted is not None and (str(r["athlete_id"]), r["start"][:10]) not in wanted:
                    continue
                teams = {r["home_id"]: r["home_abbr"], r["away_id"]: r["away_abbr"]}
                if len(teams) != 2 or set(teams) != {r["team_id"], r["opp_id"]}:
                    continue
                club = research.team(sport, teams[r["team_id"]])
                opp = research.team(sport, teams[r["opp_id"]])
                if not club or not opp or club == opp:
                    continue
                key = (str(r["athlete_id"]), r["start"][:10], opp)
                if key in found:
                    found[key] = None
                    continue
                found[key] = None
                if not op.ts(r["start"]) < op.ts(r["ended_at"]) <= op.ts(r["fetched_at"]) <= at:
                    continue
                loads = _workload(sport, r)
                if loads:
                    found[key] = (r["event_id"], club, r["fetched_at"], loads, r["start"])
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
    return found


def sample(q, history, workloads):
    """Use only same-club verified appearances from this offer's exact control."""
    sport = q["sport"]
    driver = "starter" if sport == "nba" else DRIVER[q["stat"]]
    ready = []
    for day, raw_opp, actual in history:
        opp = research.team(sport, raw_opp)
        m = workloads.get((q["player"], day, opp))
        if not m:
            continue
        event, club, stamp, volumes, start = m
        if (
            not str(event).isdigit()
            or q["event"].rsplit(":", 1)[1] == str(event)
            or club != q["team"]
            or driver not in volumes
            or not op.ts(start) < op.ts(stamp) <= op.ts(q["history_at"])
            or start[:10] != day
        ):
            continue
        volume = volumes[driver]
        if not op.number(volume) or volume < 0 or volume != int(volume):
            continue
        if sport == "nba" and (actual < 0 or volume not in (0, 1)):
            continue
        if sport == "nfl" and (
            (volume == 0 and actual != 0) or (q["stat"] in ("rec", "pass_td") and not 0 <= actual <= volume)
        ):
            continue
        if ready and op.ts(ready[-1][1]) <= op.ts(start):
            return []
        ready.append((event, start, opp, stamp, actual, volume))
    if len(ready) < 3 or len(set(r[0] for r in ready)) != len(ready):
        return []
    return ready


def project(q, history, workloads):
    evidence = sample(q, history, workloads)
    if not evidence:
        return
    n = len(evidence)
    weights = [2 ** (-j / 4) for j in range(n)]
    y = [item[4] for item in evidence]
    exposure = [item[5] for item in evidence]
    mean = sum(y) / n
    expected = sum(a * b for a, b in zip(weights, exposure)) / sum(weights)
    if q["sport"] == "nba":
        starts = sum(exposure)
        starting = (sum(a for a, b in zip(y, exposure) if b) + 3 * mean) / (starts + 3)
        bench = (sum(a for a, b in zip(y, exposure) if not b) + 3 * mean) / (n - starts + 3)
        base = expected * starting + (1 - expected) * bench
        inputs = dict(
            driver="starter",
            starts=starts,
            starter_rate=round(starting, 6),
            bench_rate=round(bench, 6),
            starter_probability=round(expected, 6),
        )
    else:
        # Three ordinary games' worth of touches at the earlier rate.
        if sum(exposure) <= 0 or expected <= 0:
            return
        pace = sum(exposure) / n
        rate = (sum(w * v for w, v in zip(weights, y)) + 3 * mean) / (
            sum(w * v for w, v in zip(weights, exposure)) + 3 * pace
        )
        base = expected * rate
        inputs = dict(
            driver=DRIVER[q["stat"]], mean=round(pace, 6), expected=round(expected, 6), rate=round(rate, 6)
        )
    if not math.isfinite(base):
        return
    meetings = [v for _, _, opp, _, v, _ in evidence if opp == q["opponent"]]
    h2h = (10 * base + sum(meetings)) / (10 + len(meetings)) if len(meetings) >= 2 else None
    return dict(
        model=MODEL,
        opportunity=round(base, 6),
        h2h=round(h2h, 6) if h2h is not None else None,
        n=n,
        meetings=len(meetings),
        driver=inputs,
        appearances=evidence,
    )


def reproduce(q, f):
    """Rebuild the exact displayed control and both private estimates from the sealed inputs."""
    sport = q["sport"]
    series = q["history"]
    if not (
        f["model"] == MODEL
        and q["period"] in SCOPE
        and q["stat"] in STATS[sport]
        and not q["control"].get("previous_clubs_only")
        and op.digest(series) == q["history_digest"]
        and verified_history([q["player"], series, q["control"]], op.ts(q["history_at"]), sport)
    ):
        return False
    driver = "starter" if sport == "nba" else DRIVER[q["stat"]]
    workloads = {}
    for event, start, opp, stamp, actual, volume in f["appearances"]:
        name = q["player"], start[:10], opp
        if name in workloads:
            return False
        workloads[name] = event, q["team"], stamp, {driver: volume}, start
    rebuilt = project(q, series, workloads)
    return rebuilt is not None and op.digest(rebuilt) == op.digest(f)


def identity(q, version=MODEL):
    # First eligible quote per side set and line. A changed multiplier is
    # provenance for the price study, never an extra independent forecast.
    return op.digest(
        [
            version,
            q["sport"],
            q["event"],
            q["player"],
            q["stat"],
            q["period"],
            q["platform"],
            float(q["line"]),
            sorted(q["offered"]),
        ]
    )


def heads(sport, docs, clubs, events, counters):
    # Two different source athletes behind a single logical offer, multiple
    # start times or concurrent prices for the same side set are not resolved.
    seen = {}
    for item in docs:
        hit = resolve(sport, item, clubs, events)
        if not hit:
            counters["unresolved_identity"] += 1
            continue
        q, detail = hit
        k = identity(q)
        if k in seen:
            if seen[k] and seen[k][0] != q:
                counters["offer_collision"] += 1
                seen[k] = None
            else:
                counters["repeat_row"] += 1
        else:
            seen[k] = (q, detail)
    return {k: v for k, v in seen.items() if v}
