"""Small, optional cache of actual appearances for same-game NBA and NFL combined lines."""

from collections import defaultdict
from functools import lru_cache
import hashlib
import json
import os
import sqlite3
import time

from history_point import fantasy, offer_stats, paired, paired_games as contract
from . import listed, listed_stats


def token(rows, at, league="nba", people=()):
    if not paired.active():
        return b""
    try:
        keys = sorted({contract.key(r, league) for r in rows if contract.parse(league, r, at)})
        if keys and league == "nfl":
            native = sorted({tuple(r[1:8]) for r in rows if not r[14] and r[10] == "full_game"})
            return b"nfl-pair-games-1|" + hashlib.sha256(json.dumps([keys, people, native]).encode()).digest()
        if keys:
            return b"paired-games-1|" + hashlib.sha256("".join(keys).encode()).digest()
    except (TypeError, ValueError, KeyError, IndexError):
        pass
    return b""


SQL = """SELECT g.event_id,g.start,g.ended_at,g.fetched_at,g.home_id,g.away_id,g.home_abbr,g.away_abbr,
                p.athlete_id,p.team_id,p.opp_id,p.stats{witness}
       FROM sports_game_players p INDEXED BY sports_game_players_ath
       CROSS JOIN sports_game_games g ON g.league=p.league AND p.event_id=g.event_id
       WHERE p.league=? AND p.athlete_id IN ({}) AND p.played=1
         AND g.completed=1 AND g.state='post' AND g.season_type IN (2,3) AND g.box_source='full'
         AND g.start>=? AND g.start<? AND g.fetched_at<=?
       ORDER BY g.start DESC LIMIT 16001"""


def _resolve(db, requests, at, deadline, team):
    """Only two-sided matches with prior same-club punting and a unique exact native name."""
    from . import names

    missing = {name for _, slots, persons in requests.values()
               for (name, _), (_, pid) in zip(slots, persons) if pid is None}
    if not missing or len(missing) > 64:
        return {}
    # The native reference did not carry an offered side. Resolve it as
    # an identity only, never by constructing a playable single.
    sql = """SELECT DISTINCT p.athlete_id, p.player, p.player_key FROM sports_game_players p
             INDEXED BY sports_game_players_key JOIN sports_game_games g USING(league,event_id)
             WHERE p.league='nfl' AND p.player_key IN ({}) AND p.played=1
             AND g.completed=1 AND g.state='post' AND g.season_type IN (2,3) AND g.box_source='full'
             AND g.start>=? AND g.start<? AND g.fetched_at<=? LIMIT 257"""
    hits = defaultdict(set)
    for i, row in enumerate(db.execute(sql.format(",".join("?" for _ in missing)),
            [*(names.key(n) for n in missing), listed.iso(at - contract.LOOKBACK), listed.iso(at), listed.iso(at)])):
        if i >= 256 or time.monotonic() >= deadline:
            return {}
        hits[row["player_key"]].add((row["player"], str(row["athlete_id"])))
    return {n: pid for n in missing if len(hits[names.key(n)]) == 1
            for name, pid in hits[names.key(n)] if name == n and contract._id(pid)}


def _nfl(facts, stat, plays):
    if stat in contract.YARDS:
        return facts.get(listed_stats.NFL_FIELDS[stat])
    if stat.startswith("punt"):
        n = facts.get("punting.punts")
        if not paired.number(n) or n != int(n) or n <= 0:
            return
        if stat == "punts":
            return n
        backs = facts.get("punting.touchbacks")
        if paired.number(backs) and 0 <= backs <= n:
            return backs
        return
    made, attempts, xp, xp_att, points = (facts.get(listed_stats.NFL_FIELDS[k]) for k in (
        "field_goals", "fg_att", "extra_points", "xp_att", "kicking_points"))
    if not (all(paired.number(v) and 0 <= v == int(v) for v in (made, attempts, xp, xp_att, points))
            and attempts + xp_att > 0 and made <= attempts and xp <= xp_att and points == xp + 3 * made):
        return
    if stat == "field_goals":
        return made
    if stat == "kicking_points":
        return points
    longest = facts.get("kicking.longFieldGoalMade")
    if stat == "fg_long":
        return longest if made else None
    if not plays:
        return
    distances, halves, overtime = plays
    if stat in ("first_half", "second_half"):
        if stat == "second_half" and overtime:
            return
        return halves[stat == "second_half"]
    if (stat in ("fg_yards", "fg_short") and made and len(distances) == made and max(distances) == longest
            and all(contract.valid_value("nfl", "fg_long", v) for v in distances)):
        return sum(distances) if stat == "fg_yards" else min(distances)


def _appearance(game, player):
    return (game["event_id"], game["start"], game["ended_at"], game["fetched_at"],
            game["home_id"], game["away_id"], game["home_abbr"], game["away_abbr"],
            game["pbp_source"], game["participants"], game["n_plays"],
            player["athlete_id"], player["team_id"], player["opp_id"])


def quarter_evidence(game, player, periods):
    """Keep the existing verified kick breakdown for this one worker pass."""
    try:
        if (game["pbp_source"] == "full" and game["participants"] == 1 and 0 < game["n_plays"] <= 1800
                and "q1" in periods):
            parts = tuple((periods[s]["_parts"], periods[s][offer_stats.PP_NFL])
                          for s in ("full_game", "first_half", "q1"))
            return _appearance(game, player), parts
    except (KeyError, TypeError, IndexError):
        return


def _first_quarter(row, facts, ledger, evidence):
    """Only an observed kicking appearance can supply a quarter, including a zero."""
    try:
        if not evidence or not ledger or evidence[0] != _appearance(row, row):
            return
        # The full ledger already requires unambiguous unpenalized kicks,
        # scorer agreement and matching final makes, attempts and PATs.
        half = _nfl(facts, "first_half", ledger)
        if type(half) is not int or half < 0:
            return
        distances, halves, ot = ledger
        if (type(ot) is not bool or not isinstance(halves, list) or len(halves) != 2
                or not isinstance(distances, list)
                or len(distances) > 100 or any(not contract.valid_value("nfl", "fg_long", d) for d in distances)):
            return
        second = 0 if halves[1] is None else halves[1]
        if (type(second) is not int or second < 0 or half + second > len(distances)
                or (half + second < len(distances)) != ot):
            return
        for counts, score in evidence[1]:
            if (not isinstance(counts, list) or len(counts) != 6 or not paired.number(score)
                    or any(type(v) is not int or not 0 <= v <= 100 for v in counts)
                    or not sum(counts)
                    or score * 100 != sum(n * rate for n, (_, _, rate) in zip(counts, fantasy.KICKING))):
                return
        (full, _), (first, _), (q1, _) = evidence[1]
        made, attempts, xp, xp_att = (facts[listed_stats.NFL_FIELDS[k]]
                                       for k in ("field_goals", "fg_att", "extra_points", "xp_att"))
        longest = facts.get("kicking.longFieldGoalMade")
        if (len(distances) != made or (made and max(distances) != longest) or (not made and longest not in (0, None))
                or full[:3] != [sum(d < 40 for d in distances), sum(40 <= d < 50 for d in distances),
                               sum(d >= 50 for d in distances)]
                or full[3:] != [xp, attempts - made, xp_att - xp] or sum(first[:3]) != half
                or any(not a <= b <= c for a, b, c in zip(q1, first, full))):
            return
        return sum(q1[:3])
    except (KeyError, TypeError, IndexError, ValueError):
        return


def _read(db, wanted, at, deadline, team, league="nba", kicks=None, report=None):
    if not wanted or len(wanted) > (128 if league == "nfl" else 80):
        if report is not None:
            report["pair_state"] = "player_limit" if wanted else "no_players"
        return {}
    quarter = league == "nfl" and any(stat == "q1" for fields in wanted.values() for _, stat in fields)
    sql = SQL.format(",".join("?" for _ in wanted),
                     witness=",g.pbp_source,g.participants,g.n_plays" if quarter else "")
    logs = defaultdict(dict)
    # Consecutive rows usually share their exact event timestamps. Reuse
    # parsing only for this cursor, and still enforce every clock below.
    timestamp = lru_cache(maxsize=96)(listed.timestamp) if league == "nfl" else listed.timestamp
    before = listed.iso(at)
    seen = set()
    for i, r in enumerate(db.execute(sql, [league, *wanted, listed.iso(at - contract.LOOKBACK), before, before])):
        if i >= 16000 or time.monotonic() >= deadline:
            if report is not None:
                report["pair_state"] = "row_limit" if i >= 16000 else "read_deadline"
            return {}
        pid, eid = str(r["athlete_id"]), str(r["event_id"])
        if (pid, eid) in seen:
            if report is not None:
                report["pair_state"] = "duplicate_box"
            return {}
        seen.add((pid, eid))
        if not eid.isascii() or not eid.isdigit():
            continue
        start, known = timestamp(r["start"]), timestamp(r["fetched_at"])
        # A full, final box can exist without a play log. A recorded final
        # fetch before the board cutoff proves availability even in that case.
        if not (start and known and at - contract.LOOKBACK <= start < known <= at):
            continue
        if r["ended_at"] is not None and not (start < (timestamp(r["ended_at"]) or 0) <= known):
            continue
        clubs = {r["home_id"]: r["home_abbr"], r["away_id"]: r["away_abbr"]}
        if (len(clubs) != 2 or not all(clubs) or not all(clubs.values())
                or {r["team_id"], r["opp_id"]} != set(clubs)):
            continue
        club, other = team(league, clubs[r["team_id"]]), team(league, clubs[r["opp_id"]])
        if club == other:
            continue
        try:
            facts = json.loads(r["stats"])
        except (TypeError, ValueError):
            continue
        if not isinstance(facts, dict) or (league == "nba" and not (
                paired.number(facts.get("minutes")) and facts["minutes"] > 0)):
            continue
        for side, stat in wanted[pid]:
            if side != club:
                continue
            if league == "nfl":
                if not r["ended_at"]:
                    continue
                ledger = (kicks or {}).get((pid, eid))
                v = (_first_quarter(r, facts, ledger, (kicks or {}).get((pid, eid, "q1")))
                     if stat == "q1" else _nfl(facts, stat, ledger))
            else:
                v = facts.get(listed_stats.NBA_FIELDS[stat])
            if paired.number(v) and int(v) == v and contract.valid_value(league, stat, int(v)):
                logs[pid, side, stat][eid] = [eid, start, known, club, other, int(v)]
    return logs


def extension(db, rows, series, at, deadline, team, league="nba", kicks=None, people=(), report=None,
              key_of=contract.binding):
    """One indexed batch. Omit optional work before it can displace regular stats."""
    # Operator-only bounded counts and reason codes. No input, ID or error text.
    started = time.monotonic()
    note = {}
    try:
        if not rows or started >= deadline - .08:
            note["pair_state"] = "no_rows" if not rows else "reserve"
            return b""
        # Keep one indexed box read and the existing hard league deadline.
        # NBA has more optional evidence to append, so borrow unused time
        # only when at least 250 ms will remain for that work.
        nfl = league == "nfl" and os.getenv("SPORTS_NFL_PAIR_BUDGET_1226", "1") == "1"
        nba = league == "nba" and deadline - started >= .70
        deadline = min(deadline - (.25 if nba else .05), started + (.45 if nfl or nba else .20))
        note["pair_budget_ms"] = round(1000 * (deadline - started))
        requests = contract.requests(rows, series, at, league, people, key_of=key_of)
        if league == "nba" and report is not None:
            targets = {contract.key(r, league) for r in rows if contract.parse(league, r, at)}
            note.update(pair_targets=len(targets), pair_matched=len(requests))
            if not requests:
                note["pair_state"] = ("disabled" if not paired.active() else
                                      "request_limit" if len(targets) > contract.MAX_PAIRS else
                                      "identity" if targets else "no_eligible")
                return b""
        if league == "nfl":
            resolved = _resolve(db, requests, at, deadline, team)
            targets = {contract.key(r, league): r[10] for r in rows if contract.parse(league, r, at)}
            verified = {}
            for k, (stat, slots, persons) in requests.items():
                ids = [(aid, pid or resolved.get(name)) for (name, _), (aid, pid) in zip(slots, persons)]
                if ids[0][1] and ids[1][1] and ids[0][1] != ids[1][1]:
                    verified[k] = stat if targets[k] == "full_game" else targets[k], slots, ids
            note.update(pair_targets=len(targets), pair_matched=len(requests), pair_verified=len(verified))
            if not verified:
                note["pair_state"] = ("disabled" if not paired.active() else
                                      "request_limit" if len(targets) > contract.MAX_PAIRS else
                                      "identity" if targets else "no_eligible")
            requests = verified
        wanted = defaultdict(set)
        for stat, slots, people in requests.values():
            for (_, pid), (_, club) in zip(people, slots):
                wanted[pid].add((team(league, club), stat))
        if time.monotonic() >= deadline:
            note["pair_state"] = "match_deadline"
            return b""
        if not wanted:
            return b""
        logs = _read(db, wanted, at, deadline, team, league, kicks, note)
        pairs = {}
        for k, (stat, slots, people) in requests.items():
            if time.monotonic() >= deadline:
                note.setdefault("pair_state", "pack_deadline")
                return b""
            sides = [logs.get((pid, team(league, club), stat)) for (_, pid), (_, club) in zip(people, slots)]
            if not all(sides):
                continue
            # Retrieve earlier common appearances even when one player has
            # logged many more recent games than the other.
            common = [] if stat == "q1" else [eid for eid in sides[0] if eid in sides[1]][:contract.MEETINGS]
            games = [[g for i, (eid, g) in enumerate(side.items()) if i < contract.RECENT or eid in common]
                     for side in sides]
            pairs[k] = contract.pack(k, at, people, games)
            if league == "nfl":
                pairs[k].append(people)
        note["pair_ready"] = len(pairs)
        note.setdefault("pair_state", "no_matching_boxes")
        if pairs:
            raw = b',"pair_games":' + json.dumps(pairs, separators=(",", ":"), allow_nan=False).encode() + b"}"
            if len(raw) <= contract.MAX_BYTES and time.monotonic() < deadline:
                note["pair_state"] = "ready"
                return raw
            note["pair_state"] = "payload_limit" if len(raw) > contract.MAX_BYTES else "encode_deadline"
    except sqlite3.Error as exc:
        note["pair_state"] = "interrupted" if getattr(exc, "sqlite_errorname", "") == "SQLITE_INTERRUPT" else "sqlite"
    except (TypeError, AttributeError, KeyError, ValueError, IndexError, OverflowError, OSError):
        note["pair_state"] = "invalid"
    finally:
        if report is not None:
            report.update(note, pair_elapsed_ms=round(1000 * (time.monotonic() - started)))
    return b""
