"""Read-only, bounded research pass after the member snapshots have been saved.

Re-use local final boxes. One game read per relevant event, no writes to the
games database. Only replace a league's small, derived cache on completion.
A provider refresh never waits on this pass. No cached prices or picks here.
"""

from collections import defaultdict
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import zlib
import time

from history_point import estimate, nba_forms
from . import names, listed, listed_stats as scores, nba_observed, listed_roster, listed_defense, listed_nfl_context as nfl_context
from .games import store

# A feed alias is only used inside a specific league. Keep the provider's
# actual city (not the canonical abbreviation) on its displayed listing.
ALIASES = {
    "nfl": {"JAC": "JAX", "LA": "LAR", "WAS": "WSH"},
    "nba": {
        "WAS": "WSH",
        "SAS": "SA",
        "GSW": "GS",
        "NYK": "NY",
        "NOP": "NO",
        "UTA": "UTAH",
        "PHO": "PHX",
        "BRK": "BKN",
    },
}
CACHE_AGE = 2400
MAX_GAMES = 24
FANOUT = 7500
WIRE_LIMIT = 6_500_000


def team(lg, raw):
    # Bare LA is ambiguous for NBA. The actual club must be proved separately.
    return ALIASES[lg].get(raw, raw)


def binding(lg, r):
    return hashlib.sha256(
        json.dumps([lg, r[1], r[4], r[5], r[6], r[7], r[8], r[10]], separators=(",", ":")).encode()
    ).hexdigest()[:24]


class _DB:
    def __init__(self, con):
        self.con = con

    def one(self, sql, args):
        return self.con.execute(sql, args).fetchone()

    def all(self, sql, args):
        return [dict(r) for r in self.con.execute(sql, args)]


PARTICIPANT_LIMIT = 125_000


def _share():
    return os.environ.get("SPORTS_RESEARCH_SHARE_1213", "1").strip().lower() in ("1", "on", "true", "yes")


def _receivers_on():
    return os.environ.get("SPORTS_NFL_RECEIVER_HISTORY", "1").strip().lower() in ("1", "on", "true", "yes")


def _gap_guard():
    """Rollback: SPORTS_NFL_PERIOD_GAP_GUARD=0 restores the old period samples."""
    return os.environ.get("SPORTS_NFL_PERIOD_GAP_GUARD", "1").strip().lower() in ("1", "on", "true", "yes")


# Every NFL key the official box itself can carry. When one of these is absent
# the player had no such line that game, which is not a period-data miss.
NFL_BOX_STATS = frozenset(
    (*scores.NFL_FIELDS, *scores.NFL_SUMS, "defensive_assists", "completion_pct", "yards_per_carry")
)
NFL_USAGE = ("rush_att", "pass_att", "rec", "targets", "fg_att", "xp_att")


def _nfl_appearance(bx, stat, full):
    """True when this final gives the player a full-game value for the stat.

    A period value is then expected from the same game. Missing it is a
    dropped game (failed play-log reconciliation or an unusable log), never 0.
    """
    if scores.number(bx.get(stat)) or scores.number((full or {}).get(stat)):
        return True
    if stat in NFL_BOX_STATS:
        return False
    # Play-log-only stats (pp_fantasy): any recorded offensive or kicking usage.
    return any(scores.number(bx.get(k)) and bx[k] > 0 for k in NFL_USAGE)


def _gapped(marks):
    """Withhold a period sample that is missing the latest or 2 of the last 3 games."""
    return bool(marks) and (not marks[0] or marks.count(False) >= 2)


def _receiver_market(row):
    # Use the typed provider stat and scope in the binding, never a display
    # label or another market on the same athlete. These are single players.
    if row[14] or row[7] not in ("WR", "TE", "RB", "FB"):
        return False
    if row[8] in ("rec", "rec_yds", "rush_rec_td"):
        return row[10] in ("q1", "first_half", "full_game")
    return row[10] == "full_game" and row[8] in ("longest_reception", "first_td_scorer", "fumbles_lost")


def _verified_receiver(row, club, pid, rosters):
    """Disambiguate different clubs only after a unique *on-club* historical ID."""
    if not rosters or not _receivers_on() or not _receiver_market(row):
        return False
    name = listed_roster.exact_name(row[4])
    # listed_defense.read verifies the active offense, both clocks, and
    # duplicates including inactive players before returning these entries.
    matches = [r for r in rosters if r[3] == pid or (r[0] == club and listed_defense.same_name(name, r[1]))]
    return (len(matches) == 1 and matches[0][0] == club and listed_defense.same_name(name, matches[0][1])
            and matches[0][2:] == ("offense:" + row[7], pid))


def identities(db, lg, rows, at, *, rosters=(), participants=None, related=None, prior_only=None):
    requested = {}
    for r in rows:
        if r[14] or r[1] <= at or r[8].startswith(("pp_combo_", "ud_combo_")):
            continue
        requested.setdefault(names.key(r[4]), set()).add(team(lg, r[5]))
    if not requested:
        return {}, {}
    # Bound the matching universe to final games only. The same name against
    # multiple clubs may be a trade. More than one *id* is never auto-bound.
    earliest = listed.iso(at - 550 * 86400)
    latest = listed.iso(at)
    pairs = defaultdict(set)
    by_name = defaultdict(set)
    args = lg, earliest, latest
    sql = """SELECT g.event_id,p.player_key,p.player,p.athlete_id,p.team_id,g.home_id,g.away_id,
                g.home_abbr,g.away_abbr
           FROM sports_game_games g JOIN sports_game_players p USING(league,event_id)
           WHERE g.league=? AND g.start>=? AND g.start<? AND g.completed=1
             AND g.state='post' AND g.fetched_at<=? AND g.ended_at<=? AND g.season_type IN (2,3)
             AND p.played=1"""
    keys = {}
    for n, r in enumerate(db.execute(sql, (*args, latest, latest))):
        if participants is not None:
            # Include all played ids before name resolution so trades and
            # old spellings cannot drop games. Never use a partial map.
            if n < PARTICIPANT_LIMIT:
                participants.setdefault(r["event_id"], []).append(str(r["athlete_id"]))
            else:
                participants.clear()
                participants = None
        k = r["player_key"]
        if k not in requested:
            if k not in keys:
                keys[k] = names.key(r["player"])
            k = keys[k]
        if k not in requested:
            continue
        tid = r["team_id"]
        if tid not in (r["home_id"], r["away_id"]):
            continue
        club = r["home_abbr"] if tid == r["home_id"] else r["away_abbr"]
        pairs[k, club].add(str(r["athlete_id"]))
        by_name[k].add(str(r["athlete_id"]))
    wanted = defaultdict(set)
    proof = {}
    nba_boxes = lg == 'nba' and nba_observed.enabled()
    current = {(club, name): pid for club, name, pid in rosters} if nba_boxes else {}
    for r in rows:
        if r[14] or r[1] <= at:
            continue
        view = nfl_context.kind(r) if related is not None and lg == "nfl" else None
        if not view and r[8] in nba_observed.LABELS and not (nba_boxes and nba_observed.admissible(lg, r)):
            continue
        k = names.key(r[4])
        clubs = [team(lg, r[5])]
        if lg == "nba" and r[5] == "LA":
            clubs = ["LAC", "LAL"]
        ids = set().union(*(pairs[k, c] for c in clubs))
        # A new club may be on the verified roster before its first final.
        # Only a full name and the *same* unique historical ID can bridge that gap.
        if not ids and len(clubs) == 1 and len(by_name[k]) == 1 and current:
            roster_id = current.get((clubs[0], listed_roster.exact_name(r[4])))
            if roster_id in by_name[k]:
                ids = {roster_id}
        if not ids and lg=="nfl" and len(by_name[k])==1 and rosters:
            old_id=next(iter(by_name[k]))
            if listed_defense.confirms_move(r,clubs[0],old_id,rosters):
                ids={old_id}
                if prior_only is not None:
                    prior_only.add(binding(lg,r))
        if len(ids) != 1:
            continue
        pid = next(iter(ids))
        if len(by_name[k]) != 1:
            # Same name across teams. Never select between two on this
            # club or change the regular NBA or canonical grading paths.
            if lg != "nfl" or len(clubs) != 1:
                continue
            if not (
                (listed_defense.on() and listed_defense.verifies(r, clubs[0], pid, rosters))
                or _verified_receiver(r, clubs[0], pid, rosters)
            ):
                continue
        if not pid.isdigit():
            continue
        if view:
            related[binding(lg, r)] = (pid, view, r[2], r[3])
            if r[8] == nfl_context.FANTASY:
                # The two apps' projections never share a fantasy formula. Avoid
                # an extra play-by-play scan merely to read supporting boxes.
                wanted.setdefault(pid, set())
                continue
        proof[binding(lg, r)] = pid
        wanted[pid].add((r[10], r[8]))
    return wanted, proof


def _photo_links(data, lg, sources, verified, published, deadline):
    """Preserve a verified identity when a specific period has no usable form.

    Private lookup for reusing a *current board* photo. No rows, history,
    or estimates depend on it. Bind to app, quote, fixture and player.
    """
    if not verified or os.environ.get("SCOUT_PERIOD_PORTRAITS", "1") == "0":
        return data
    try:
        links = {}
        for app, rows in sources.items():
            for i, r in enumerate(rows):
                if i % 64 == 0 and time.monotonic() >= deadline:
                    return data
                if r[14] or not r[7]:
                    continue
                key = binding(lg, r)
                pid = verified.get(key)
                if key in published or not pid or not pid.isascii() or not pid.isdigit() or len(pid) > 12:
                    continue
                raw = json.dumps([lg, app, *r[:9], r[10]], separators=(",", ":")).encode()
                token = hashlib.sha256(raw).hexdigest()[:24]
                if links.setdefault(token, pid) != pid or len(links) > 2048:
                    return data
        if links and data.endswith(b"}"):
            suffix = b',"photo_ids":' + json.dumps(links, separators=(",", ":")).encode() + b"}"
            if len(data) - 1 + len(suffix) <= WIRE_LIMIT:
                return data[:-1] + suffix
    except (AttributeError, ValueError, TypeError, IndexError, KeyError):
        pass
    return data


def compute(db, lg, rows, at, deadline, *, rosters=(), periods=None, supporting=None, nba_cache=None,
            photo_ids=None):
    participants = {} if _share() else None
    generation = db.execute('PRAGMA data_version').fetchone()[0] if participants is not None else None
    related = {} if lg == "nfl" and supporting is not None and nfl_context.on() else None
    prior_only=set()
    wanted, proof = identities(db, lg, rows, at, rosters=rosters, participants=participants,
                               related=related,prior_only=prior_only)
    profiles = defaultdict(set)
    lines = defaultdict(list)
    for pid, view, _, _ in (related or {}).values():
        profiles[pid].add(view)
    if len(proof) > FANOUT:
        raise OverflowError("too many research bindings")
    if not wanted:
        return {}
    if photo_ids is not None:
        photo_ids.update((key, val) for key, val in proof.items() if key not in prior_only)
    if nba_cache is not None:
        nba_cache.bind(proof)
    boxes_needed = {
        pid for pid, pairs in wanted.items() if any(stat in nba_observed.LABELS for _, stat in pairs)
    } if lg == "nba" else set()
    sql = """SELECT p.athlete_id,p.player,p.team_id,p.opp_id,p.starter,p.stats
           FROM sports_game_players p WHERE p.league=? AND p.event_id=? AND p.played=1"""
    samples = defaultdict(list)
    detail = defaultdict(list)
    # NFL period samples: per (pid, scope, stat), whether each of the player's
    # 3 most recent qualifying finals produced a period value (newest first).
    guard = lg == "nfl" and _gap_guard()
    gaps = defaultdict(list)
    newest = listed.iso(at)
    oldest = listed.iso(at - 550 * 86400)
    game_sql = """SELECT event_id,start,home_id,away_id,home_abbr,away_abbr,n_plays,pbp_source,participants,
                       ended_at,fetched_at
                FROM sports_game_games WHERE league=? AND start>=? AND start<? AND completed=1 AND
                     season_type IN (2,3) AND state='post' AND box_source='full'
                     AND ended_at<=? AND fetched_at<=? ORDER BY start DESC LIMIT 2600"""
    games = list(db.execute(game_sql, (lg, oldest, newest, newest, newest)))
    if participants and generation != db.execute('PRAGMA data_version').fetchone()[0]:
        # A correction landed between the two reads. The shortcut has
        # no right to decide who played on the revised games.
        participants.clear()
    coverage = defaultdict(int)
    # Don't keep the WAL pinned while decoding play logs.
    for g in games:
        if time.monotonic() >= deadline:
            raise TimeoutError("research budget")
        start = listed.timestamp(g["start"])
        if (
            not start
            or not start <= (listed.timestamp(g["ended_at"]) or 0) <= at
            or not start <= (listed.timestamp(g["fetched_at"]) or 0) <= at
        ):
            continue
        eid = g["event_id"]
        # Avoid a second roster read once every requested player from
        # that final game has 24 eligible appearances. Still fetch the
        # entire roster on an NFL hit for defensive-zero reconciliation.
        if participants and eid in participants and not any(
            pid in wanted and coverage.get(pid, 0) < MAX_GAMES for pid in participants[eid]
        ):
            continue
        labels = {g["home_id"]: g["home_abbr"], g["away_id"]: g["away_abbr"]}
        roster = {str(r["athlete_id"]): r for r in db.execute(sql, (lg, eid))}
        players = {}
        for r in roster.values():
            pid = str(r["athlete_id"])
            if (
                pid not in wanted
                or coverage[pid] >= MAX_GAMES
                or r["team_id"] not in labels
                or r["opp_id"] not in labels
                or r["team_id"] == r["opp_id"]
            ):
                continue
            players[pid] = r
        if not players:
            continue
        boxes, context_facts = {}, {}
        for pid, r in (roster if lg == "nfl" else players).items():
            try:
                facts = json.loads(r["stats"] or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(facts, dict):
                continue
            if lg == "nba" and not (scores.number(facts.get("minutes")) and facts["minutes"] > 0):
                continue
            if pid in profiles:
                context_facts[pid] = facts
            boxes[pid] = scores.box(lg, facts)
            if pid in boxes_needed:
                boxes[pid].update(nba_observed.observed(facts))
        if lg == "nfl":
            clubs = {}
            if len(boxes) == len(roster):
                for tid, oid, raw in db.execute(
                    "SELECT team_id,opp_id,stats FROM sports_game_teams WHERE league=? AND event_id=?",
                    (lg, eid),
                ):
                    try:
                        team_stats = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if isinstance(team_stats, dict):
                        clubs[tid] = {"opp": oid, "stats": team_stats}
            if len(clubs) == 2 and set(clubs) == set(labels):
                scores.reconcile(boxes, roster, clubs)
            else:
                # A sparse defense log can omit true zeros. Do not give a
                # player an inflated average from only the positive games.
                for box in boxes.values():
                    box.pop("defensive_ints", None)
                    box.pop("fumbles_lost", None)
            for pid in context_facts:
                if pid not in players:
                    continue
                opponent = labels[players[pid]["opp_id"]]
                if opponent:
                    for view in profiles[pid]:
                        log = lines[pid, view]
                        if len(log) < 10:
                            game = nfl_context.row(view, boxes[pid], context_facts[pid], g["start"][:10], opponent)
                            if game:
                                log.append(game)
                if not wanted[pid]:
                    coverage[pid] += 1
            # Context-only players never enter the actual splits or their cache keys.
            boxes = {k: v for k, v in boxes.items() if k in players and wanted[k]}
        need_pbp = any(
            any(scope != "full_game" or stat not in bx for scope, stat in wanted[pid])
            for pid, bx in boxes.items()
        )
        extra = {}
        if (
            need_pbp
            and g["pbp_source"] == "full"
            and g["participants"] == 1
            and 0 < (g["n_plays"] or 0) <= 1800
        ):
            try:
                reader = _DB(db)
                starters = {pid for pid, r in players.items() if r["starter"] == 1} if lg == "nba" else set()
                cache_key, found = None, None
                if periods is not None:
                    cache_key, reader, found = periods.get(reader, eid, g["n_plays"], boxes, starters)
                if found is not None:
                    extra = found
                else:
                    plays = store.plays(reader, lg, eid)
                    if scores.valid_plays(plays, g["n_plays"]):
                        if lg == "nba":
                            extra = scores.basketball(plays, boxes, starters)
                        else:
                            extra = scores.football(plays, boxes)
                            scores.pp_scores(plays, boxes, extra)
                        if cache_key is not None:
                            periods.put(cache_key, extra)
            except (ValueError, TypeError, AttributeError, IndexError, KeyError, zlib.error):
                # Keep this game's verified full boxes and the rest of the
                # slate. A corrupt play record cannot invent a split.
                extra = {}
        for pid, bx in boxes.items():
            coverage[pid] += 1
            opponent = labels[players[pid]["opp_id"]]
            if not opponent:
                continue
            if nba_cache is not None:
                nba_cache.observe(pid, eid, g["start"], opponent, bx)
            for scope, stat in wanted[pid]:
                group = pid, scope, stat
                if len(samples[group]) >= 20:
                    continue
                value = bx.get(stat) if scope == "full_game" else None
                if value is None:
                    value = extra.get(pid, {}).get(scope, {}).get(stat)
                if (
                    guard
                    and scope != "full_game"
                    and len(gaps[group]) < 3
                    and _nfl_appearance(bx, stat, extra.get(pid, {}).get("full_game"))
                ):
                    gaps[group].append(scores.number(value))
                if not scores.number(value):
                    continue
                samples[group].append((eid, g["start"], value))
                detail[group].append([g["start"][:10], opponent, value])
    results = {}
    for r in rows:
        if r[14]:
            continue
        key = binding(lg, r)
        pid = proof.get(key)
        if not pid or key in results:
            continue
        group = pid, r[10], r[8]
        if not samples.get(group):
            continue
        if guard and r[10] != "full_game" and _gapped(gaps.get(group)):
            # Busy games fail reconciliation more often than empty ones, so
            # the remaining sample is biased low. Show the line without Form.
            continue
        point = estimate(samples[group], "upcoming:" + str(r[2]), before=listed.iso(min(at, r[1])))
        if point and key in prior_only:
            point=dict(point,previous_clubs_only=True)
        results[key] = [pid, detail[group], point]
    for key, (pid, view, gid, aid) in (related or {}).items():
        if key not in results and lines[pid, view]:
            supporting[key] = [pid, view, gid, aid, lines[pid, view]]
    return results


def _prepare(root, lg, at, stats, final, photo_rows=None):
    from . import pp_slate, research_keys

    inputs = []
    source_times = []
    nba_cache = None
    for book in listed.APPS:
        try:
            f = listed._path(root, lg, book)
            if f.stat().st_size > listed.MAX_BYTES:
                continue
            capture = json.loads(f.read_bytes())
            if (
                capture["league"] == lg
                and capture["book"] == book
                and capture["v"] == 1
                and 0 <= at - capture["at"] <= pp_slate.MAX_AGE
            ):
                stats["inputs"][book] = len(capture["rows"])
                inputs.extend(capture["rows"])
                if photo_rows is not None:
                    photo_rows[book] = capture["rows"]
                source_times.extend([capture["at"]] * len(capture["rows"]))
                if lg == "nba" and book == "prizepicks" and nba_forms.enabled():
                    nba_cache = nba_forms.Pregame(capture["rows"], binding)
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if not inputs:
        return None
    inputs, active = research_keys.extend(
        root, lg, inputs, source_times, at, CACHE_AGE, FANOUT, binding
    )
    stats.update(requests=len(active), research_rows=len(inputs))
    nba_boxes = lg == "nba" and nba_observed.enabled()
    rosters = listed_roster.read(root.parent / "cache.db", at, publish_ttl=CACHE_AGE) if nba_boxes else ()
    prefix = b""
    if nba_boxes:
        prefix = (b"nba-extra-1213|" if nba_observed.extra_enabled() else b"nba-box-1213|")
    if nba_cache is not None:
        prefix += nba_cache.token()
    if lg == "nfl":
        defense=listed_defense.on() and any(listed_defense.market(r) for r in inputs)
        moves=listed_defense.moves_enabled() and any(listed_defense.transition(r) for r in inputs)
        receivers = _receivers_on() and any(_receiver_market(r) for r in inputs)
        if defense or moves or receivers:
            # One shared cache read. Never fetch extra roster pages from the publisher.
            rosters = listed_defense.read(
                root.parent / "cache.db", at, publish_ttl=CACHE_AGE, include_offense=moves or receivers
            )
            prefix = (b"nfl-defense-1213|" if defense else b"") + (b"nfl-team-change-1214|" if moves else b"")
            if receivers:
                prefix += b"nfl-receiver-history-1215|"
    if prefix:
        stats["roster_clubs"] = len({entry[0] for entry in rosters})
        stats["roster_ids"] = len(rosters)
    if lg == "nfl" and _gap_guard():
        # Flipping the rollback flag must not reuse the other mode's series.
        prefix += b"nfl-period-gaps-1220|"
    if lg == "nfl" and nfl_context.on():
        # These logs also depend on the app's game and athlete ids.
        prefix += b"nfl-role-box-1|" + json.dumps(sorted(
            (binding(lg, r), str(r[2]), str(r[3])) for r in inputs if nfl_context.kind(r)
        )).encode()
    token = hashlib.sha256(
        (prefix + json.dumps(rosters).encode() if prefix else b"")
        + "".join(sorted({binding(lg, r) for r in inputs if not r[14]})).encode()
    ).hexdigest()
    if final.exists():
        try:
            with final.open("rb") as file:
                head = json.loads(file.read(210).split(b',"series":', 1)[0] + b"}")
            current = head["league"] == lg and token == head["token"] and 0 <= at - head["at"] < 600
        except (KeyError, ValueError, TypeError):
            current = False
        if current:
            return "current"
    return inputs, active, token, rosters, nba_cache


def run(root, at=None, seconds=11):
    from . import research_periods

    if not listed.enabled():
        return {}
    root = Path(root)
    path = root.parent / "games.db"
    if not path.is_file():
        return {}
    at = int(time.time() if at is None else at)
    end = time.monotonic() + seconds
    report, metrics = {}, {}
    pending = {}
    for lg in listed.LEAGUES:
        begin = time.monotonic()
        stats = metrics[lg] = {"inputs": {}}
        final = root / ("listed-" + lg + "-stats.json")
        try:
            photo_rows = {}
            plan = _prepare(root, lg, at, stats, final, photo_rows)
            if plan == "current":
                report[lg] = "current"
            elif plan:
                pending[lg] = plan, photo_rows
        except Exception as exc:
            report[lg] = type(exc).__name__
        stats.update(state=report.get(lg), seconds=round(time.monotonic() - begin, 3))

    # Reserve NFL's share if both need work. Otherwise the sole pending
    # league gets the unused time within the original combined budget.
    for lg in list(pending):
        (inputs, active, token, rosters, nba_cache), photo_rows = pending.pop(lg)
        final = root / ("listed-" + lg + "-stats.json")
        tmp = final.with_suffix(".part")
        periods = None
        stats = metrics[lg]
        begin = time.monotonic()
        deadline = end
        if pending or not _share():
            deadline = min(end, begin + seconds * (0.39 if lg == "nba" else 0.79))
        stats["budget"] = round(max(0.0, deadline - begin), 3)
        try:
            if begin >= deadline:
                raise TimeoutError("research budget")
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA query_only=ON")
                db.execute("PRAGMA cache_size=-2048")
                db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 5000)
                with research_periods.Summaries(root, lg) as periods:
                    context, photo_ids = {}, {}
                    out = compute(db, lg, inputs, at, deadline, rosters=rosters, periods=periods,
                                  supporting=context, nba_cache=nba_cache, photo_ids=photo_ids)
            regular = dict(v=1, league=lg, at=at, token=token, series=out)
            context = {k: v for k, v in context.items() if k in active}
            data = json.dumps(dict(regular, supporting=context) if context else regular,
                              separators=(",", ":"), allow_nan=False).encode()
            if context and len(data) > WIRE_LIMIT:
                data = json.dumps(regular, separators=(",", ":"), allow_nan=False).encode()
                context = {}
            if context:
                stats["box_context"] = len(context)
            if len(data) > WIRE_LIMIT and out.keys() - active:
                # Never drop a current binding to fit the optional work.
                out = {k: v for k, v in out.items() if k in active}
                # Do not let an identical union mask an active set change.
                data = json.dumps(
                    dict(v=1, league=lg, at=at, token="", series=out), separators=(",", ":"), allow_nan=False
                ).encode()
            if len(data) > WIRE_LIMIT:
                raise ValueError("oversize research cache")
            if nba_cache is not None:
                data = nba_cache.append(data, out, at, WIRE_LIMIT, deadline)
            data = _photo_links(data, lg, photo_rows, photo_ids, out, deadline)
            tmp.write_bytes(data)
            os.replace(tmp, final)
            stats.update(ready=len(out.keys() & active), file_bytes=len(data), age=0)
            report[lg] = len(out)
        except Exception as exc:
            report[lg] = type(exc).__name__
        finally:
            stats.update(state=report.get(lg), seconds=round(stats["seconds"] + time.monotonic() - begin, 3))
            if periods is not None:
                stats.update(events_reused=periods.hits, events_added=periods.added, memo_bytes=periods.size)
            tmp.unlink(missing_ok=True)
    # Private counters for the operator. No player, game, price or list data.
    note = root / "period-research.json"
    tmp = note.with_suffix(".part")
    try:
        tmp.write_text(json.dumps(dict(at=at, leagues=metrics)), encoding="utf-8")
        os.replace(tmp, note)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return report
