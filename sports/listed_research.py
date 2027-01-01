"""Read-only, bounded research pass after the member snapshots have been saved.

Re-use local final boxes. One game read per relevant event, no writes to the
games database. Only replace a league's small, derived cache on completion.
A provider refresh never waits on this pass. No cached prices or picks here.
"""

from collections import defaultdict
from contextlib import closing
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import zlib
import time

from history_point import estimate, fantasy, nba_forms, nfl_catch, nfl_period_form, offer_stats, period_forecast
from history_point.offer_stats import binding
from . import names, listed, listed_newest, listed_stats as scores, nba_observed, listed_roster, listed_defense, listed_nfl_context as nfl_context
from . import paired_games
from .games import rush_receipts, store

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
    if stat == offer_stats.FIRST_RUSH:
        return bx.get("rush_att", 0) > 0
    if stat in (offer_stats.PASS_20, offer_stats.PASS_30):
        return bx.get("pass_att", 0) > 0
    # Play-log-only fantasy scores require offensive or kicking usage.
    return any(scores.number(bx.get(k)) and bx[k] > 0 for k in NFL_USAGE)


def _gapped(marks):
    """Withhold a period sample that is missing the latest or 2 of the last 3 games."""
    return bool(marks) and (not marks[0] or marks.count(False) >= 2)


def _receiver_market(row):
    # Use the typed provider stat and scope in the binding, never a display
    # label or another market on the same athlete. These are single players.
    if row[14] or row[7] not in ("WR", "TE", "RB", "FB"):
        return False
    if row[8] in offer_stats.EXACT:
        return offer_stats.accepts("nfl", row)
    if row[8] == "first_reception_yds":
        return row[10] == "full_game" and row[9] == "Yards on 1st Rec"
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
    matches = [r for r in rosters if r[3] == pid or (r[0] == club and r[1] == name)]
    return matches == [(club, name, "offense:" + row[7], pid)]


def _pass_bindings():
    """Only these source fields can affect a history binding. Keep no price, side or result."""
    @lru_cache(maxsize=FANOUT, typed=True)
    def cached(lg, *fields):
        return binding(lg, (None, *fields))

    def lookup(lg, row):
        try:
            return cached(lg, *row[1:11])
        except TypeError:
            return binding(lg, row)  # malformed, unhashable input follows the uncached path
    return lookup


def identities(db, lg, rows, at, *, rosters=(), participants=None, related=None, prior_only=None,
               row_keys=None, key_of=binding):
    # Normalize each exact spelling once for this pass only. A club
    # and the complete set of candidate IDs are still required below.
    requested, keys = {}, {}
    for r in rows:
        if r[14] or r[1] <= at or r[8].startswith(("pp_combo_", "ud_combo_")):
            continue
        if r[4] not in keys:
            keys[r[4]] = names.key(r[4])
        requested.setdefault(keys[r[4]], set()).add(team(lg, r[5]))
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
    # This read spans every played appearance, across seasons. Unpack the
    # row once. Indexed name lookup alone would lose earlier spellings.
    for n, (eid, k, player, pid, tid, home, away, ha, aa) in enumerate(db.execute(sql, (*args, latest, latest))):
        pid = str(pid)
        if participants is not None:
            # Include all played ids before name resolution so trades and
            # old spellings cannot drop games. Never use a partial map.
            if n < PARTICIPANT_LIMIT:
                participants.setdefault(eid, []).append(pid)
            else:
                participants.clear()
                participants = None
        if k not in requested:
            # One retired provider key can be shared by multiple players.
            # Never let the spelling on the first record rename everyone.
            if player not in keys:
                keys[player] = names.key(player)
            k = keys[player]
        if k not in requested:
            continue
        if tid not in (home, away):
            continue
        club = ha if tid == home else aa
        pairs[k, club].add(pid)
        by_name[k].add(pid)
    wanted = defaultdict(set)
    proof = {}
    nba_boxes = lg == 'nba' and nba_observed.enabled()
    current = {(club, name): pid for club, name, pid in rosters} if nba_boxes else {}
    for i, r in enumerate(rows):
        if r[14] or r[1] <= at or not offer_stats.accepts(lg, r):
            continue
        view = nfl_context.kind(r) if related is not None and lg == "nfl" else None
        nfl_fantasy = lg == "nfl" and r[8] == nfl_context.FANTASY
        if not nfl_fantasy and r[8] in nba_observed.LABELS and not (nba_boxes and nba_observed.admissible(lg, r)):
            continue
        k = keys.get(r[4]) or names.key(r[4])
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
                    prior_only.add(key_of(lg, r))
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
        key = key_of(lg, r)
        if row_keys is not None:
            row_keys[i] = key
        if view:
            related[key] = (pid, view, r[2], r[3])
        proof[key] = pid
        wanted[pid].add((r[10], r[8]))
    return wanted, proof


def _photo_links(data, lg, sources, verified, published, deadline, key_of=binding):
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
                key = key_of(lg, r)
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


# Non-target NFL players still have to balance the five complete team
# totals in listed_stats.reconcile. No other statistics from their boxes
# are used. A malformed box still prevents team reconciliation.
_NFL_TOTALS = tuple((k, scores.NFL_FIELDS[k]) for k in (
    "rush_att", "rec", "pass_att", "defensive_ints", "fumbles_lost"
))


def _nfl_raw(raw, full):
    facts = json.loads(raw or "{}")
    if not isinstance(facts, dict):
        return None, None
    row = (scores.box("nfl", facts) if full else
           {k: facts[f] for k, f in _NFL_TOTALS if f in facts and scores.number(facts[f])})
    return facts, row


def _day_of(days, g):
    """The two clubs and the tip-off of a game beside the UTC day every series here is bound to: {UTC day: {"away@home 03:00"}}. The
    card prints the day at the arena from it (game_day.py). The series, their hashes and their day checks keep UTC."""
    away, home = g["away_abbr"], g["home_abbr"]
    if away and home:
        days[g["start"][:10]].add(f'{away}@{home} {g["start"][11:16]}')


def compute(db, lg, rows, at, deadline, *, rosters=(), periods=None, supporting=None, nba_cache=None,
            photo_ids=None, fantasy_parts=None, pair_kicks=None, key_of=binding, ladder_log=None, sums=None,
            period_review=None, catch_review=None, days=None, log=None):
    # Exact raw boxes recur across games. Cache only their small, unreconciled
    # stat conversions within this read. Team checks get a fresh copy every time.
    small_box = lru_cache(maxsize=192)(_nfl_raw) if lg == "nfl" else None
    participants = {} if _share() else None
    generation = db.execute('PRAGMA data_version').fetchone()[0] if participants is not None else None
    related = {} if lg == "nfl" and supporting is not None and nfl_context.on() else None
    prior_only=set()
    # The input sequence is immutable for this one pass. Reuse an exact
    # binding by its input position, never by display name or another price.
    row_keys = [None] * len(rows)
    wanted, proof = identities(db, lg, rows, at, rosters=rosters, participants=participants,
                               related=related, prior_only=prior_only, row_keys=row_keys, key_of=key_of)
    profiles = defaultdict(set)
    fantasy_roles = defaultdict(set)
    if lg == "nfl":
        for i, r in enumerate(rows):
            if r[8] == offer_stats.PP_NFL and (pid := proof.get(row_keys[i] or key_of(lg, r))):
                fantasy_roles[pid].add(r[7] == "K")
    lines = defaultdict(list)
    for pid, view, _, _ in (related or {}).values():
        profiles[pid].add(view)
    if len(proof) > FANOUT:
        raise OverflowError("too many research bindings")
    if not wanted:
        return {}
    if photo_ids is not None:
        photo_ids.update((key, val) for key, val in proof.items() if key not in prior_only)
    if ladder_log is not None:
        ladder_log.bind(proof, prior_only)
    if period_review is not None:
        period_review.bind(proof, prior_only)
    if catch_review is not None:
        catch_review.bind(proof, prior_only)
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
    remaining = set(wanted)
    receipts = rush_receipts.available(_DB(db), at) if lg == "nfl" and fantasy_parts is not None else {}
    # Don't keep the WAL pinned while decoding play logs.
    for g in games:
        if not remaining:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError("research budget")
        eid = g["event_id"]
        # Most old games can be skipped without parsing any timestamps or
        # touching a play log. A missing/incomplete participant index never
        # rules out a game. The roster below remains authoritative.
        if participants and eid in participants and remaining.isdisjoint(participants[eid]):
            continue
        start = listed.timestamp(g["start"])
        ended, fetched = listed.timestamp(g["ended_at"]), listed.timestamp(g["fetched_at"])
        if (
            not start
            or not start <= (ended or 0) <= at
            or not start <= (fetched or 0) <= at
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
        if days is not None:
            _day_of(days, g)
        boxes, context_facts = {}, {}
        for pid, r in (roster if lg == "nfl" else players).items():
            try:
                raw = r["stats"]
                if small_box is not None:
                    read = small_box if isinstance(raw, str) and len(raw) <= 512 else _nfl_raw
                    facts, row = read(raw, pid in players)
                    if row is not None:
                        boxes[pid] = row.copy()
                        if pid in profiles:
                            context_facts[pid] = facts
                    continue
                facts = json.loads(raw or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(facts, dict):
                continue
            if lg == "nba" and not (scores.number(facts.get("minutes")) and facts["minutes"] > 0):
                continue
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
                        played = lines[pid, view]
                        if len(played) < 10:
                            game = nfl_context.row(view, boxes[pid], context_facts[pid], g["start"][:10], opponent)
                            if game:
                                played.append(game)
            boxes = {k: v for k, v in boxes.items() if k in players}
        need_pbp = any(
            any(scope != "full_game" or stat not in bx for scope, stat in wanted[pid])
            for pid, bx in boxes.items()
        )
        extra = {}
        reader = None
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
                            extra = scores.basketball(plays, boxes, starters, fantasy_parts is not None)
                        else:
                            extra = scores.football(plays, boxes, with_fantasy=True, parts=fantasy_parts is not None)
                        if cache_key is not None:
                            periods.put(cache_key, extra)
            except (ValueError, TypeError, AttributeError, IndexError, KeyError, zlib.error):
                # Keep this game's verified full boxes and the rest of the
                # slate. A corrupt play record cannot invent a split.
                extra = {}
        if ladder_log is not None:
            try:
                ladder_log.observe(g, players, boxes, labels, extra, reader, start, ended, fetched)
            except (TypeError, ValueError, IndexError, AttributeError, KeyError, OverflowError):
                ladder_log.bound.clear()
        # Supplemental proof never changes the ordinary inputs or memo.
        added = {}
        if lg == "nfl" and fantasy_parts is not None:
            try:
                extra, added = rush_receipts.overlay(_DB(db), g, extra, roster, boxes, wanted, receipts)
            except (TypeError, ValueError, IndexError, AttributeError, KeyError, zlib.error, OverflowError):
                pass
        if period_review is not None and period_review.bound:
            try:
                period_review.observe(g, roster, boxes, labels, extra, added, reader, start, ended, fetched)
            except nfl_period_form.INVALID:
                period_review.bound.clear()
        if catch_review is not None and catch_review.bound:
            try:
                catch_review.observe(g, roster, boxes, labels, extra, reader, start, ended, fetched, clubs)
            except nfl_catch.INVALID:
                catch_review.bound.clear()
                catch_review.pending.clear()
        for pid, bx in boxes.items():
            coverage[pid] += 1
            if coverage[pid] == MAX_GAMES:
                remaining.discard(pid)
            opponent = labels[players[pid]["opp_id"]]
            if not opponent:
                continue
            if pair_kicks is not None and (ledger := extra.get(pid, {}).get("full_game", {}).get("_fg")):
                pair_kicks[pid, eid] = ledger
                if quarter := paired_games.quarter_evidence(g, players[pid], extra[pid]):
                    pair_kicks[pid, eid, "q1"] = quarter
            if nba_cache is not None:
                nba_cache.observe(pid, eid, g["start"], opponent, bx)
            for scope, stat in wanted[pid]:
                group = pid, scope, stat
                if len(samples[group]) >= 20:
                    continue
                value = bx.get(stat) if scope == "full_game" else None
                if value is None:
                    value = extra.get(pid, {}).get(scope, {}).get(stat)
                if stat == offer_stats.PP_NFL and fantasy_roles[pid] != {"field_goals" in bx}:
                    # One identity cannot switch between an offensive and
                    # a kicking formula within the same history.
                    continue
                if (
                    guard
                    and (scope != "full_game" or stat in offer_stats.EXACT)
                    and len(gaps[group]) < 3
                    and _nfl_appearance(bx, stat, extra.get(pid, {}).get("full_game"))
                ):
                    gaps[group].append(scores.number(value))
                if not scores.number(value):
                    continue
                samples[group].append((eid, g["start"], value))
                if sums is not None and scope in period_forecast.PERIODS and stat in period_forecast.STATS.get(lg, ()):
                    # the same finished games' full, half and quarter results (period_forecast.py)
                    own = extra.get(pid, {})
                    trio = [bx.get(stat), *(own.get(s, {}).get(stat) for s in ("first_half", "q1"))]
                    if all(map(scores.number, trio)):
                        sums[group] = [a + b for a, b in zip(sums.get(group, (0, 0, 0)), trio)]
                detail[group].append([g["start"][:10], opponent, value])
                if (fantasy_parts is not None and stat in offer_stats.FANTASY and start < ended <= fetched
                        and (group in fantasy_parts or len(fantasy_parts) < fantasy.MAX_ROWS)):
                    # Use the same player and same game as the just-appended
                    # score. No replay or extra query for this optional proof.
                    if lg == "nba" and scope == "full_game":
                        raw = [bx.get(k) for k, _, _ in fantasy.NBA]
                    else:
                        raw = extra.get(pid, {}).get(scope, {}).get("_parts")
                    if not isinstance(raw, list) or not all(scores.number(x) and x == int(x) for x in raw):
                        continue
                    if lg == "nfl" and stat == offer_stats.UD_POINTS:
                        raw = raw[:-1]            # No special teams on ordinary Underdog picks.
                    seen = added.get((pid, scope), fetched)
                    fantasy_parts.setdefault(group, []).append([eid, start, seen, *map(int, raw)])
    results = {}
    for i, r in enumerate(rows):
        if r[14]:
            continue
        key = row_keys[i] or key_of(lg, r)
        pid = proof.get(key)
        if not pid or key in results:
            continue
        group = pid, r[10], r[8]
        if not samples.get(group):
            continue
        if guard and _gapped(gaps.get(group)):
            # Busy games fail reconciliation more often than empty ones, so
            # the remaining sample is biased low. Show the line without Form.
            continue
        point = estimate(samples[group], "upcoming:" + str(r[2]), before=listed.iso(min(at, r[1])))
        if key in prior_only and r[7] == "K" and not point:
            # Prior-club form needs a visible transfer warning on the card.
            continue
        if point and key in prior_only:
            point=dict(point,previous_clubs_only=True)
        results[key] = [pid, detail[group], point]
        if log is not None and r[10] == "full_game" and key not in prior_only and listed_newest.covers(lg, r[8]):
            log[key] = pid, r[8], r[2], r[1], [(*x, d[1]) for x, d in zip(samples[group], detail[group])]
        if sums is not None and group in sums:
            sums[key] = sums[group]
    for key, (pid, view, gid, aid) in (related or {}).items():
        if key not in results and lines[pid, view]:
            supporting[key] = [pid, view, gid, aid, lines[pid, view]]
    return results


def _recent_nfl_file(final, at):
    """Bounded header read only. Never copy, merge or refresh the old data."""
    try:
        if not 0 < final.stat().st_size <= WIRE_LIMIT:
            return False
        with final.open("rb") as f:
            header, marker, start = f.read(210).partition(b',"series":{')
            if not marker or not start.startswith(b'"') or f.seek(-2, os.SEEK_END) < 0 or f.read(2) not in (b'}}', b']}'):
                return False
        doc = json.loads(header + b"}")
        return (doc.get("v") == 1 and doc.get("league") == "nfl" and type(doc["at"]) is int
                and 0 <= at - doc["at"] < CACHE_AGE // 2 and isinstance(doc.get("token"), str)
                and len(doc["token"]) == 64 and all(c in "0123456789abcdef" for c in doc["token"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def _prepare(root, lg, at, stats, final, photo_rows=None, punters=None, key_of=binding):
    from . import pp_slate, research_keys
    from history_point import ladders

    inputs = []
    source_times = []
    nba_cache = None
    other, other_at = [], None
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
                rows = [r for r in capture["rows"] if offer_stats.accepts(lg, r, book)]
                inputs.extend(rows)
                if photo_rows is not None:
                    photo_rows[book] = rows
                source_times.extend([capture["at"]] * len(rows))
                if lg == "nfl" and book == "prizepicks" and punters is not None:
                    refs = capture.get("nfl_punters")
                    if isinstance(refs, list) and len(refs) <= 64:
                        punters.extend(refs)
                if book == "prizepicks" and capture.get("ladders"):
                    other_at = capture["at"]
                    other = [r for r in ladders.additional(capture, at)
                             if not r[14] and offer_stats.accepts(lg, r, book)]
                if lg == "nba" and book == "prizepicks" and nba_forms.enabled():
                    nba_cache = nba_forms.Pregame(capture["rows"] + other, key_of)
            elif (lg in ("nba", "nfl") and book == "prizepicks" and capture["league"] == lg
                  and capture["book"] == book and capture["v"] == 1):
                stats["pair_source"] = "expired" if at > capture["at"] else "future"
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if other:
        # A game log is a fact about a player, stat and period. A second price
        # requires a fresh tally, not another game lookup. Originals come first.
        known = {key_of(lg, r) for r in inputs if not r[14]}
        count = len(known)
        for r in other:
            key = key_of(lg, r)
            if len(known) >= FANOUT:
                break
            if key not in known:
                known.add(key)
                inputs.append(r)
                source_times.append(other_at)
        stats["ladder_requests"] = len(known) - count
        if photo_rows is not None:
            stats["ladder_photo_rows"] = len(other)
            photo_rows.setdefault("prizepicks", []).extend(other)
    if not inputs:
        return None
    inputs, active = research_keys.extend(
        root, lg, inputs, source_times, at, CACHE_AGE, FANOUT, key_of
    )
    stats.update(requests=len(active), research_rows=len(inputs))
    nba_boxes = lg == "nba" and nba_observed.enabled()
    rosters = listed_roster.read(root.parent / "cache.db", at, publish_ttl=CACHE_AGE) if nba_boxes else ()
    prefix = b""
    if nba_boxes:
        prefix = (b"nba-extra-1213|" if nba_observed.extra_enabled() else b"nba-box-1213|")
    if nba_cache is not None:
        prefix += nba_cache.token()
    if lg == "nba" and photo_rows:
        prefix += paired_games.token(photo_rows.get("prizepicks", ()), at)
    if lg == "nfl":
        defense=listed_defense.on() and any(listed_defense.market(r) for r in inputs)
        moves=listed_defense.moves_enabled() and any(listed_defense.transition(r) for r in inputs)
        receivers = _receivers_on() and any(_receiver_market(r) for r in inputs)
        if defense or moves or receivers:
            # One shared cache read. Never fetch extra roster pages from the publisher.
            rosters = listed_defense.read(
                root.parent / "cache.db", at, publish_ttl=CACHE_AGE, include_offense=moves or receivers,
                diagnostics=stats if os.getenv("SPORTS_NFL_ROSTER_WAIT", "1") == "1" else None,
            )
            prefix = (b"nfl-defense-1213|" if defense else b"") + (b"nfl-team-change-1214|" if moves else b"")
            if receivers:
                prefix += b"nfl-receiver-history-1226|"
    if prefix:
        stats["roster_clubs"] = len({entry[0] for entry in rosters})
        stats["roster_ids"] = len(rosters)
    # A timed-out read cannot prove every club withdrew. Keep the last
    # complete file on its original clock for at most two refresh intervals.
    # Current books remain independent and each row must match its binding.
    if (lg == "nfl" and not rosters and stats.get("roster_read") in ("deadline", "busy")
            and _recent_nfl_file(final, at)):
        return "roster_deferred"
    if lg == "nfl" and photo_rows:
        prefix += paired_games.token(photo_rows.get("prizepicks", ()), at, lg, punters or ())
    if lg == "nfl" and rush_receipts.enabled():
        prefix += b"nfl-rush-receipts-1226|" + rush_receipts.generation(root.parent / "games.db", at)
    if lg == "nfl" and _gap_guard():
        # Flipping the rollback flag must not reuse the other mode's series.
        prefix += b"nfl-period-gaps-1220|"
        if nfl_period_form.enabled():
            prefix += b"nfl-period-form-1228|"
        if nfl_catch.enabled():
            prefix += b"nfl-catch-1229|"
    if lg == "nfl" and nfl_context.on():
        # These logs also depend on the app's game and athlete ids.
        prefix += b"nfl-role-box-1|" + json.dumps(sorted(
            (key_of(lg, r), str(r[2]), str(r[3])) for r in inputs if nfl_context.kind(r)
        )).encode()
    if lg == "nfl" and any(r[8] in (offer_stats.FIRST_RUSH, offer_stats.PASS_20, offer_stats.PASS_30) for r in inputs):
        prefix += b"nfl-recovery-check-1226|"
    if any(r[8] in offer_stats.FANTASY for r in inputs):
        prefix += fantasy.FORMAT.encode()
    token = hashlib.sha256(
        b"stat-history-1226-2|" + (prefix + json.dumps(rosters).encode() if prefix else b"")
        + "".join(sorted({key_of(lg, r) for r in inputs if not r[14]})).encode()
    ).hexdigest()
    if final.exists():
        try:
            if not 0 < final.stat().st_size <= WIRE_LIMIT:
                return inputs, active, token, rosters, nba_cache
            with final.open("rb") as file:
                head = json.loads(file.read(210).split(b',"series":', 1)[0] + b"}")
                complete = file.seek(-1, os.SEEK_END) >= 0 and file.read(1) == b"}"
            current = complete and head["league"] == lg and token == head["token"] and 0 <= at - head["at"] < 600
        except (OSError, KeyError, ValueError, TypeError):
            current = False
        if current:
            return "current"
    return inputs, active, token, rosters, nba_cache


def _recent(root, at):
    """Read only bounded scheduling hints. Never reuse prices, results or clocks from the note."""
    if not _share() or os.environ.get("SPORTS_HISTORY_CATCHUP", "1").strip().lower() in ("0", "off", "no", "false"):
        return {}
    try:
        path = root / "period-research.json"
        if path.stat().st_size > 16384:
            return {}
        prev = json.loads(path.read_bytes())
        if not 0 <= at - prev["at"] < CACHE_AGE:
            return {}
        # Carry an unspent turn only if neither league reached its database
        # pass. Keep the original deferral time through repeated short runs.
        idle = all(isinstance(r := prev["leagues"].get(lg), dict)
                   and r.get("state") == "TimeoutError" and type(r.get("budget")) in (int, float)
                   and r["budget"] == 0 and "catchup" not in r and "events_reused" not in r
                   for lg in listed.LEAGUES)
        out = {}
        for lg in listed.LEAGUES:
            doc = prev["leagues"].get(lg)
            if not isinstance(doc, dict) or doc.get("state") not in ("TimeoutError", "OperationalError"):
                continue
            count = doc.get("misses", 1)
            if type(count) is int and 0 < count <= 1000:
                deferred = doc.get("deferred_catchup_at") if idle else None
                if not (type(deferred) is int and 0 < deferred <= prev["at"] and at - deferred < CACHE_AGE):
                    deferred = None
                out[lg] = count, doc.get("catchup") is True, deferred
        return out
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
        return {}


def _first(pending, recent):
    """After a double miss or a repeated miss, allow one league the whole
    *existing* budget. Rotate priority if a full attempt also ran out of time.
    The other league can immediately use whatever remains in that pass.
    """
    if len(pending) != 2:
        return None
    waiting = [lg for lg in pending if lg in recent]
    if not waiting or (len(waiting) == 1 and recent[waiting[0]][0] < 2):
        return None
    deferred = [lg for lg in waiting if recent[lg][2] is not None]
    if len(deferred) == 1:
        return deferred[0]
    return max(waiting, key=lambda lg: (not recent[lg][1], recent[lg][0]))


LONG_S, LONG_AFTER_S = 34.0, 900


def _long_on():
    """SPORTS_RESEARCH_LONG_0101=0: every pass keeps the ordinary seconds, and a league that needs more never publishes."""
    return os.environ.get("SPORTS_RESEARCH_LONG_0101", "1").strip().lower() in ("1", "on", "true", "yes")


def _noted(root):
    """{league: the last pass's own counters}, for scheduling only."""
    try:
        path = root / "period-research.json"
        if path.stat().st_size > 16384:
            return {}
        doc = json.loads(path.read_bytes())["leagues"]
        return {lg: doc[lg] for lg in listed.LEAGUES if isinstance(doc.get(lg), dict)}
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return {}


def _where(exc):
    """The last steps before an unexpected error as "file:line". Never its text: that can hold a name or a line."""
    steps, tb = [], exc.__traceback__
    while tb is not None:
        steps.append(f"{Path(tb.tb_frame.f_code.co_filename).name}:{tb.tb_lineno}")
        tb = tb.tb_next
    return steps[-4:]


def _file_age(final, lg, at):
    """Seconds since the league's last complete publication, or None."""
    try:
        with final.open("rb") as file:
            head = json.loads(file.read(210).split(b',"series":', 1)[0] + b"}")
        age = at - head["at"]
        return age if head["league"] == lg and age >= 0 else None
    except (OSError, ValueError, TypeError, KeyError):
        return None


def run(root, at=None, seconds=11, spare=None):
    """`spare`: the seconds the caller can give in all. A slate too large for the ordinary pass gets them at most once per LONG_AFTER_S;
    between two of those it rests instead of spending every pass on a read that cannot finish."""
    from . import research_periods

    if not listed.enabled():
        return {}
    root = Path(root)
    path = root.parent / "games.db"
    if not path.is_file():
        return {}
    at = int(time.time() if at is None else at)
    end = time.monotonic() + seconds
    recent = _recent(root, at)
    noted = _noted(root) if _long_on() and spare is not None and spare > seconds else {}
    behind = []
    report, metrics = {}, {}
    pending = {}
    punters = []
    # One bounded cache for both leagues, scoped to this run. The key
    # includes the league and typed source fields, never a price or result.
    key_of = _pass_bindings()
    for lg in listed.LEAGUES:
        begin = time.monotonic()
        stats = metrics[lg] = {"inputs": {}}
        final = root / ("listed-" + lg + "-stats.json")
        try:
            photo_rows = {}
            plan = _prepare(root, lg, at, stats, final, photo_rows, punters, key_of)
            if plan in ("current", "roster_deferred"):
                report[lg] = plan
                if (noted.get(lg) or {}).get("slow") is True:
                    stats["slow"] = True
            elif plan:
                before = noted.get(lg) or {}
                misses = before.get("misses")
                age = _file_age(final, lg, at)
                if before.get("slow") is True and age is not None and age < LONG_AFTER_S:
                    report[lg], stats["slow"], stats["age"] = "resting", True, age
                else:
                    pending[lg] = plan, photo_rows
                    if before.get("slow") is True or type(misses) is int and misses >= 2 and (age is None or age >= LONG_AFTER_S):
                        behind.append((age is None, age or 0, lg))
        except Exception as exc:
            report[lg] = type(exc).__name__
        stats.update(state=report.get(lg), seconds=round(time.monotonic() - begin, 3))

    # Reserve NFL's share if both need work. Otherwise the sole pending
    # league gets the unused time within the original combined budget.
    priority = _first(pending, recent)
    longer = max(behind)[2] if behind else None
    if longer:
        priority = longer
        end = max(end, min(end - seconds + spare, time.monotonic() + LONG_S))
    for lg in sorted(pending, key=lambda name: name != priority):
        (inputs, active, token, rosters, nba_cache), photo_rows = pending.pop(lg)
        final = root / ("listed-" + lg + "-stats.json")
        tmp = final.with_suffix(".part")
        periods = None
        stats = metrics[lg]
        begin = time.monotonic()
        deadline = end
        if priority == lg:
            # The selected league runs first. If preparation alone consumed
            # the window, no work was attempted. Never infer this from a
            # rounded budget: a sub-millisecond attempt still rotates.
            if begin >= deadline:
                stats["deferred_catchup_at"] = (recent.get(lg) or (0, False, None))[2] or at
            else:
                stats["catchup"] = True
        elif pending or not _share():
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
                    context, photo_ids, parts = {}, {}, {}
                    sums = {} if period_forecast.on(lg) else None
                    days = defaultdict(set)
                    log = {} if listed_newest.on() else None      # truth-1231: the board's own finished games
                    kicks = {} if lg == "nfl" else None
                    ladder_log = None
                    review = None
                    catches = None
                    if not pending and lg == "nfl":
                        from . import nfl_ladder_periods
                        ladder_log = nfl_ladder_periods.candidates(lg, photo_rows.get("prizepicks", ()), stats)
                        if nfl_period_form.enabled() and _gap_guard():
                            from .nfl_period_form import Review
                            review = Review(photo_rows.get("prizepicks", ()))
                        if nfl_catch.enabled() and _gap_guard():
                            from .nfl_catch import Review as CatchReview
                            try:
                                catches = CatchReview(photo_rows)
                            except nfl_catch.INVALID:
                                stats["catch_invalid"] = True
                    out = compute(db, lg, inputs, at, deadline, rosters=rosters, periods=periods,
                                  supporting=context, nba_cache=nba_cache, photo_ids=photo_ids, fantasy_parts=parts,
                                  pair_kicks=kicks, key_of=key_of, days=days, log=log,
                                  **({"ladder_log": ladder_log} if ladder_log else {}),
                                  **({"period_review": review} if review and review.rows else {}),
                                  **({"catch_review": catches} if catches and catches.rows else {}),
                                  **({"sums": sums} if sums is not None else {}))
                # Retain an already-computed NFL breakdown before optional
                # photos and paired games consume the last fraction of a tick.
                # Never spend more than the existing deadline or wire budget.
                early = lg == "nfl" and parts and os.getenv("SPORTS_NFL_FANTASY_PROOF", "1") == "1"
                details = None
                if early:
                    if time.monotonic() < deadline:
                        details = fantasy.extension(lg, photo_rows, out, parts, at, deadline, fantasy.MAX_BYTES)
                    if time.monotonic() >= deadline:
                        # The complete base series still publishes. A partial
                        # presentation must not claim a ten-minute cache hit.
                        stats["fantasy_deadline"] = 1
                        token = ""
                paired = paired_games.extension(db, photo_rows.get("prizepicks"), out, at, deadline, team,
                                                lg, kicks, punters if lg == "nfl" else (),
                                                stats, key_of)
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
            if len(data) > WIRE_LIMIT and stats.get("ladder_requests"):
                # A large special-line slate cannot cost an ordinary market its history.
                # photo_rows contains the accepted primary requests for each app.
                ordinary = {key_of(lg, r) for book, rows in photo_rows.items()
                            for r in (rows[:-stats["ladder_photo_rows"]] if book == "prizepicks" else rows)
                            if not r[14]}
                out = {k: v for k, v in out.items() if k in ordinary}
                data = json.dumps(dict(v=1, league=lg, at=at, token="", series=out),
                                  separators=(",", ":"), allow_nan=False).encode()
                stats["ladder_overflow"] = True
            if len(data) > WIRE_LIMIT:
                raise ValueError("oversize research cache")
            if nba_cache is not None:
                data = nba_cache.append(data, out, at, WIRE_LIMIT, deadline)
            data = _photo_links(data, lg, photo_rows, photo_ids, out, deadline, key_of)
            if lg == "nba" and paired:
                if len(data) - 1 + len(paired) <= WIRE_LIMIT:
                    data = data[:-1] + paired
                    stats["pair_bytes"] = len(paired)
                else:
                    stats["pair_state"] = "wire_limit"
            if parts:
                if early and (regular["series"] is not out or len(data) + len(details or b"") - 1 > WIRE_LIMIT):
                    # A reduced series or a smaller wire allowance must use
                    # only the rows that survived the primary budget.
                    early, details = False, None
                if not early and time.monotonic() < deadline:
                    details = fantasy.extension(lg, photo_rows, out, parts, at, deadline, WIRE_LIMIT - len(data))
                if details and len(data) - 1 + len(details) <= WIRE_LIMIT:
                    data = data[:-1] + details
                    stats["fantasy_bytes"] = len(details)
            if lg == "nfl" and paired:
                if len(data) - 1 + len(paired) <= WIRE_LIMIT:
                    data = data[:-1] + paired
                    stats["pair_bytes"] = len(paired)
                else:
                    stats["pair_state"] = "wire_limit"
            if nba_cache is not None and nba_cache.milestones:
                # Optional binary history cannot fail the primary publication.
                try:
                    extended = nba_cache.append_milestones(data, out, at, WIRE_LIMIT, deadline)
                    if extended is not data and time.monotonic() < deadline:
                        stats["milestone_bytes"] = len(extended) - len(data)
                        data = extended
                except (KeyError, IndexError, TypeError, ValueError, OverflowError):
                    stats["milestone_invalid"] = True
            if ladder_log is not None and not stats.get("ladder_overflow"):
                try:
                    data = ladder_log.append(data, out, at, deadline, WIRE_LIMIT, team, stats)
                except (TypeError, ValueError, KeyError, IndexError, AttributeError, OverflowError, zlib.error):
                    stats["ladder_period_invalid"] = True
            if sums:
                pack = b',"period_sums":' + json.dumps({k: sums[k] for k in out if k in sums}, separators=(",", ":")).encode() + b"}"
                if len(data) - 1 + len(pack) <= WIRE_LIMIT:
                    data = data[:-1] + pack
                    stats["period_sums_bytes"] = len(pack)
            if review is not None and review.pending and not stats.get("ladder_overflow"):
                try:
                    data = review.append(data, out, at, deadline, WIRE_LIMIT, team)
                except nfl_period_form.INVALID:
                    stats["period_form_invalid"] = True
            if catches is not None and catches.pending and not stats.get("ladder_overflow"):
                try:
                    data = catches.append(data, out, at, deadline, WIRE_LIMIT, team)
                except nfl_catch.INVALID:
                    stats["catch_invalid"] = True
            more = b""
            if log:
                more = listed_newest.pack(root.parent / "snapshots" / lg / "history", lg,
                                          {k: v for k, v in log.items() if k in out}, at, deadline, days)
            if more:
                stats["newest_bytes"] = len(more)
            if days:
                pack = b',"game_days":' + json.dumps({k: sorted(v) for k, v in days.items()}, separators=(",", ":")).encode() + b"}"
                if len(data) - 1 + len(pack) <= WIRE_LIMIT:
                    data = data[:-1] + pack
                    stats["game_days_bytes"] = len(pack)
            if more and len(data) - 1 + len(more) <= WIRE_LIMIT:    # last: it never takes the room of what the file held before
                data = data[:-1] + more
            tmp.write_bytes(data)
            os.replace(tmp, final)
            stats.update(ready=len(out.keys() & active), file_bytes=len(data), age=0)
            if longer == lg and time.monotonic() - begin > seconds:
                stats["slow"] = True
            report[lg] = len(out)
        except Exception as exc:
            # sqlite3 reports an interrupted progress handler as OperationalError.
            # Distinguish a deadline from a lock, I/O failure or schema error.
            sql_code = getattr(exc, "sqlite_errorname", None)
            if isinstance(exc, sqlite3.Error) and isinstance(sql_code, str):
                stats["sqlite_code"] = sql_code
            exhausted = sql_code == "SQLITE_INTERRUPT" and time.monotonic() >= deadline
            report[lg] = "TimeoutError" if exhausted else type(exc).__name__
            if report[lg] not in ("TimeoutError", "OperationalError"):
                stats["where"] = _where(exc)
            if report[lg] in ("TimeoutError", "OperationalError"):
                stats["misses"] = min(1000, recent.get(lg, (0, False, None))[0] + 1)
                if (noted.get(lg) or {}).get("slow") is True:
                    stats["slow"] = True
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
