"""Pair two verified full-game means without manufacturing a joint distribution."""

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import time
import history_point
from history_point import paired, paired_games, ladders
from forecast_feedback import opportunity as op
from .. import listed, listed_research as lr, listed_stats as st
from . import period_roles as roles, slate_scope

REG = "2026-12-14T23:18:17Z"
DOC = Path(__file__).resolve().parents[2] / "gradecore" / "PAIRED_FORMS_1214.json"
DIGEST = "e54ead6bc95051e49505e3297842835ec10c7d5a52afaad39527ff72b1a32e7f"
MODEL = op.version(
    "paired-1",
    __file__,
    paired.__file__,
    paired_games.__file__,
    ladders.__file__,
    history_point.__file__,
    listed.__file__,
    lr.__file__,
    st.__file__,
    slate_scope.__file__,
    op.__file__,
    roles.__file__,
    Path(__file__).with_name("pair_store.py"),
    *([DOC] if DOC.is_file() else []),
)
ROLES = {
    "pass_int": {"QB"},
    "pass_yds": {"QB"},
    "field_goals": {"K", "PK"},
    "extra_points": {"K", "PK"},
    "kicking_points": {"K", "PK"},
    "punts": {"P"},
}


def enabled():
    return (
        paired.active()
        and DOC.is_file()
        and hashlib.sha256(DOC.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == DIGEST
    )


def _special_teams(raw, past, now):
    """Use current PP special-teams identities, never the alternate's price.

    A missing primary slot still needs a native PP reference, its sealed
    same-club box record and the usual membership and schedule checks.
    """
    if not past.get("pair_games"):
        return {}
    try:
        from history_point import offer_stats
        rows = raw["rows"] + [r for r in ladders.additional(raw, now)
                              if not r[14] and offer_stats.accepts("nfl", r, "prizepicks")]
        requests = paired_games.requests(rows, past["series"], now, "nfl", raw.get("nfl_punters", ()))
        out = {}
        for key, (stat, slots, persons) in requests.items():
            if stat not in ("punts", "field_goals", "kicking_points") or key not in past["pair_games"]:
                continue
            proof = paired_games.unpack(key, persons, past, "nfl")
            if proof and all(proof[1]):
                out[key] = proof[0]
        return out
    except (KeyError, AttributeError, IndexError, TypeError, ValueError, OverflowError):
        return {}


def collect(root, lg, now, counters):
    """Exact references from the current app. Never parse a name as a list of stats."""
    raw = roles.read(listed._path(root, lg, "prizepicks"), listed.MAX_BYTES)
    past = roles.read(root / f"listed-{lg}-stats.json", lr.WIRE_LIMIT)
    if not (
        roles.fresh(raw, lg, now, paired.TTL)
        and raw.get("book") == "prizepicks"
        and roles.fresh(past, lg, now, lr.CACHE_AGE)
        and isinstance(raw.get("rows"), list)
        and len(raw["rows"]) <= listed.LIMIT
        and isinstance(past.get("series"), dict)
    ):
        counters["unavailable"] += 1
        return []
    candidates = []
    wanted = set()
    for r in raw["rows"]:
        selection = paired.parse(lg, r, now)
        if selection:
            stat, positions = selection
            candidates.append((r, stat, positions))
            wanted.update((r[1], r[2], name, team) for name, team in positions)
    counters["offered"] = len(candidates)
    if not candidates:
        return []
    aids = defaultdict(set)
    owners = defaultdict(set)
    espn = defaultdict(set)
    role = defaultdict(set)
    for r in raw["rows"]:
        if not (
            isinstance(r, list)
            and len(r) in (15, 16)
            and not r[14]
            and r[10] == "full_game"
            and all(isinstance(r[i], str) and r[i] for i in (0, 2, 3, 4, 5, 6, 7, 8))
            and r[3].isdigit()
            and paired.number(r[1])
            and (len(r) == 15 or paired.number(r[15]) and now < r[15] <= r[1])
            and (r[12] is True or r[13] is True)
        ):
            continue
        k = r[1], r[2], r[4], r[5]
        owners[r[2], r[3]].add(k)
        if k not in wanted:
            continue
        aids[k].add((r[3], r[6]))
        role[k].add(r[7])
        seen = past["series"].get(lr.binding(lg, r))
        if (
            isinstance(seen, list)
            and len(seen) == 3
            and isinstance(seen[0], str)
            and seen[0].isdigit()
            and len(seen[0]) <= 18
            and seen[1]
            and not (seen[2] or {}).get("previous_clubs_only")
        ):
            espn[k].add(seen[0])
    extra = _special_teams(raw, past, now) if lg == "nfl" else {}
    out = []
    for r, stat, positions in candidates:
        people = []
        refs = extra.get(paired_games.key(r, lg)) if extra else None
        for slot, (name, team) in enumerate(positions):
            k = r[1], r[2], name, team
            if refs and not aids[k] and not espn[k]:
                aid, pid = refs[slot]
                if owners[r[2], aid] or aid == r[3] or len(pid) > 18:
                    break
                people.append(dict(name=name, team=team, club=lr.team(lg, team), pid=pid, app_id=aid))
                continue
            if len(aids[k]) != 1 or len(espn[k]) != 1:
                break
            aid, opponent = next(iter(aids[k]))
            if (
                opponent not in r[5].split("/")
                or opponent == team
                or len(owners[r[2], aid]) != 1
                or (stat in ROLES and not role[k] <= ROLES[stat])
            ):
                break
            people.append(
                dict(name=name, team=team, club=lr.team(lg, team), pid=next(iter(espn[k])), app_id=aid)
            )
        if len(people) != 2 or any(people[0][i] == people[1][i] for i in ("app_id", "club", "pid")):
            counters["ambiguous_player"] += 1
            continue
        out.append(
            dict(
                sport=lg,
                stat=stat,
                platform="prizepicks",
                period="full_game",
                start=op.iso(r[1]),
                native_lock=op.iso(r[15] if len(r) > 15 else r[1]),
                line=r[11],
                seen=op.iso(raw["at"]),
                history_at=op.iso(past["at"]),
                players=people,
                offer_id=r[0],
                book_event=r[2],
                book_pair=r[3],
                signature=paired.signature(lg, r),
                offered=["over", "under"],
            )
        )
    return out


def eligible(q, members, events):
    lg = q["sport"]
    clubs = frozenset(p["club"] for p in q["players"])
    hits = events.get((op.ts(q["start"]), clubs), ())
    if (
        len(clubs) != 2
        or len(hits) != 1
        or any(members.get(lg + ":player:espn:" + p["pid"]) != p["club"] for p in q["players"])
    ):
        return
    return dict(q, event=next(iter(hits)))


def identity(q, model=MODEL):
    return op.digest(
        [
            model,
            q["sport"],
            q["event"],
            q["platform"],
            sorted(p["pid"] for p in q["players"]),
            q["stat"],
            q["period"],
            q["offered"],
            float(q["line"]),
        ]
    )


def deadline(q):
    return min(
        op.ts(q["start"]),
        op.ts(q["native_lock"]),
        op.ts(q["seen"]) + paired.TTL,
        op.ts(q["history_at"]) + lr.CACHE_AGE,
    )


def box(lg, r, now):
    if not (
        r["played"] == 1
        and r["season_type"] in (2, 3)
        and r["state"] == "post"
        and r["completed"] == 1
        and r["box_source"] == "full"
        and op.ts(r["start"]) < op.ts(r["ended_at"]) <= op.ts(r["fetched_at"]) <= now
    ):
        return
    clubs = {r["home_id"]: lr.team(lg, r["home_abbr"]), r["away_id"]: lr.team(lg, r["away_abbr"])}
    if (
        len(clubs) != 2
        or len(set(clubs.values())) != 2
        or not all(clubs.values())
        or {r["team_id"], r["opp_id"]} != set(clubs)
    ):
        return
    data = json.loads(r["stats"])
    if (
        not isinstance(data, dict)
        or lg == "nba"
        and (not op.number(data.get("minutes")) or data["minutes"] <= 0)
    ):
        return
    return clubs[r["team_id"]], clubs[r["opp_id"]], st.box(lg, data)


SELECT = """SELECT g.event_id,g.start,g.ended_at,g.fetched_at,g.season_type,g.state,g.completed,g.box_source,
     g.home_id,g.away_id,g.home_abbr,g.away_abbr,p.team_id,p.opp_id,p.athlete_id,p.stats,p.played
     FROM sports_game_players p INDEXED BY sports_game_players_ath
     CROSS JOIN sports_game_games g ON g.league=p.league AND p.event_id=g.event_id
     WHERE p.league=? AND p.athlete_id IN ({}) """


def logs(db, lg, ids, now, end):
    ids = sorted(set(ids))
    grouped = defaultdict(list)
    if not ids or len(ids) > 400:
        return grouped
    fields = st.NBA_FIELDS if lg == "nba" else st.NFL_FIELDS
    sql = (
        SELECT.format(",".join("?" for _ in ids))
        + """ AND p.played=1 AND g.start>=? AND g.start<?
          AND g.completed=1 AND g.state='post' AND g.season_type IN (2,3) AND g.box_source='full'
          ORDER BY g.start DESC LIMIT 40001"""
    )
    wanted = {stat for (league, _, _), stat in paired.TYPES.items() if league == lg}
    observed = set()
    for i, r in enumerate(db.execute(sql, [lg, *ids, listed.iso(now - 550 * 86400), listed.iso(now)]), 1):
        if i > 40000 or time.monotonic() >= end:
            raise TimeoutError("history")
        try:
            who, eid = str(r["athlete_id"]), str(r["event_id"])
            if not eid.isdigit() or (who, eid) in observed:
                raise RuntimeError("history identity")
            observed.add((who, eid))
            verified = box(lg, r, now)
            if not verified:
                continue
            team, opp, stats = verified
            for k in wanted.intersection(stats):
                if k not in fields or not op.number(stats[k]):
                    continue
                rows = grouped[who, team, k]
                if len(rows) < 20:
                    rows.append([eid, r["start"], opp, stats[k], r["fetched_at"]])
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
    return grouped


def predict(q, inputs, at):
    if len(inputs) != 2:
        return
    parts = []
    for slot, rows in enumerate(inputs):
        if not 3 <= len(rows) <= 20:
            return
        previous = at
        against = []
        for eid, start, other, v, known in rows:
            if not (
                str(eid).isdigit()
                and eid != q["event"].split(":")[-1]
                and op.ts(start) < previous
                and op.ts(start) < op.ts(known) <= at
                and paired.number(v)
                and v == int(v)
                and abs(v) <= 2000
                and (v >= 0 or q["stat"] in ("rush_yds", "rec_yds", "pass_yds"))
            ):
                return
            previous = op.ts(start)
            if other == q["players"][1 - slot]["club"]:
                against.append(v)
        base = history_point.estimate(
            ((eid, ts, v) for eid, ts, opp, v, _ in rows), q["event"], before=op.iso(at)
        )
        if not base:
            return
        p = q["players"][slot]
        answer = dict(
            name=p["name"], team=p["team"], mean=base["projection"], n=base["n"], through=base["through"]
        )
        adjusted = (10 * base["projection"] + sum(against)) / (10 + len(against)) if len(against) >= 2 else None
        parts.append(dict(display=answer, meetings=len(against), adjusted=adjusted))
    h2h = round(sum(t["adjusted"] for t in parts), 6) if all(t["adjusted"] is not None for t in parts) else None
    summary = dict(
        stat=q["stat"],
        players=[x["display"] for x in parts],
        total=round(sum(t["display"]["mean"] for t in parts), 2),
        seen=op.ts(q["seen"]),
    )
    return dict(model=MODEL, display=summary, meetings=[t["meetings"] for t in parts], opponent=h2h)
