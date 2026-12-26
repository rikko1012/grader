"""GET /api/sports/results/values: one player's number in one finished game, for picks that have no saved forecast (et-1).

The pick was tracked with the source's own game and player ids, bound before the start by the listing / research pass, so nothing is
matched by name here. The number is the one the card's game log counts (listed_stats for NBA / NFL, the new sports' history store),
and the new sports go through new_sports.settle's own rules. Anything short of a finished game with that player's number is "open":
a missing box row is never zero and never a did-not-play.

items: JSON [[platform, event id, player id, stat, period, start], ...], at most 40, at most 12 games a call (the rest answer "open" and
are asked again on the settler's next pass). Read only; one game is worked out once and kept packed for a while (KEEP games, some 20 KB
each; unpacked an NFL game is 2 MB)."""
import collections
import json
import math
import re
import sqlite3
import threading
import time
import zlib
from contextlib import closing
from datetime import datetime, timezone

from history_point import offer_stats

ITEMS, GAMES, KEEP = 40, 12, 24
FINAL_S, OPEN_S = 900, 60
OPEN = {"status": "open"}
_CACHE, _LOCK, _BUILD = collections.OrderedDict(), threading.Lock(), threading.Lock()
_LEAGUE = {"nba": re.compile(r"^nba:(?:player:)?espn:(\d{1,20})$"), "nfl": re.compile(r"^nfl:(?:player:)?espn:(\d{1,20})$")}


def reset():
    with _LOCK:
        _CACHE.clear()


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


def _number(v):
    return type(v) in (int, float) and math.isfinite(v)


def game(db, lg, eid):
    """{"at", "values": {player id: {(period, stat): number}}, "out": {player ids the source says did not play}} of one finished NBA / NFL
    game, or None. The same reads and checks, in the same order, as listed_research.compute makes for one game."""
    from . import listed_stats as scores, nba_observed
    from .games import store
    from .listed_research import _DB
    g = db.execute("SELECT start,home_id,away_id,n_plays,pbp_source,participants,ended_at,fetched_at FROM sports_game_games WHERE league=? AND "
                   "event_id=? AND completed=1 AND state='post' AND box_source='full'", (lg, eid)).fetchone()
    if g is None:
        return None
    roster = {str(r["athlete_id"]): r for r in db.execute(
        "SELECT athlete_id,team_id,opp_id,starter,played,stats FROM sports_game_players WHERE league=? AND event_id=?", (lg, eid))}
    out = {pid for pid, r in roster.items() if r["played"] == 0}
    played = {pid: r for pid, r in roster.items() if r["played"] == 1 and {r["team_id"], r["opp_id"]} == {g["home_id"], g["away_id"]}}
    boxes = {}
    for pid, r in played.items():
        try:
            facts = json.loads(r["stats"] or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(facts, dict) or (lg == "nba" and not (_number(facts.get("minutes")) and facts["minutes"] > 0)):
            continue
        boxes[pid] = scores.box(lg, facts)
        if lg == "nba":
            boxes[pid].update(nba_observed.observed(facts))
    if lg == "nfl":
        clubs = {}
        if len(boxes) == len(played):
            for tid, oid, raw in db.execute("SELECT team_id,opp_id,stats FROM sports_game_teams WHERE league=? AND event_id=?", (lg, eid)):
                try:
                    stats = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if isinstance(stats, dict):
                    clubs[tid] = {"opp": oid, "stats": stats}
        if set(clubs) == {g["home_id"], g["away_id"]}:
            scores.reconcile(boxes, played, clubs)
        else:
            for bx in boxes.values():
                bx.pop("defensive_ints", None)
                bx.pop("fumbles_lost", None)
    extra = {}
    if g["pbp_source"] == "full" and g["participants"] == 1 and 0 < (g["n_plays"] or 0) <= 1800:
        try:
            plays = store.plays(_DB(db), lg, eid)
            if scores.valid_plays(plays, g["n_plays"]):
                if lg == "nba":
                    extra = scores.basketball(plays, boxes, {pid for pid, r in played.items() if r["starter"] == 1})
                else:
                    extra = scores.football(plays, boxes, with_fantasy=True)
        except Exception:                                     # noqa: BLE001 - a damaged play log costs the periods, never the box score
            extra = {}
    values = {}
    for pid, bx in boxes.items():
        mine = values[pid] = {}
        for scope, stats in (extra.get(pid) or {}).items():
            mine.update({(scope, k): v for k, v in stats.items() if _number(v)})
        mine.update({("full_game", k): v for k, v in bx.items() if _number(v)})
    return {"at": g["ended_at"] or g["fetched_at"], "values": values, "out": out}


def _league_game(lg, eid):
    from . import config
    path = config.DATA_DIR / "games.db"
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA cache_size=-2048")
        stop = time.monotonic() + 3
        db.set_progress_handler(lambda: int(time.monotonic() >= stop), 5000)
        got = game(db, lg, eid)
    return got and {"at": got["at"], "out": sorted(got["out"]),
                    "values": {p: {f"{scope}|{stat}": v for (scope, stat), v in mine.items()} for p, mine in got["values"].items()}}


def _cached(key, make, held):
    """One game's numbers. held: what this call already unpacked, dropped with its answer."""
    if key in held:
        return held[key]

    def kept():
        with _LOCK:
            hit = _CACHE.get(key)
            if hit and hit[0] > time.time():
                _CACHE.move_to_end(key)
                return hit[1]
    packed = kept()
    if packed is None:
        with _BUILD:                                          # one game at a time: the settler asks, no member waits for this
            packed = kept()
            if packed is None:
                got = make()
                packed = zlib.compress(json.dumps(got, separators=(",", ":")).encode())
                with _LOCK:
                    _CACHE[key] = (time.time() + (FINAL_S if got else OPEN_S), packed)
                    _CACHE.move_to_end(key)
                    while len(_CACHE) > KEEP:
                        _CACHE.popitem(last=False)
    held[key] = json.loads(zlib.decompress(packed))
    return held[key]


def _league_value(lg, platform, event, player, stat, scope, held):
    e, p = _LEAGUE[lg].fullmatch(event), _LEAGUE[lg].fullmatch(player)
    if (not e or not p or ":player:" in event or ":player:" not in player
            or not offer_stats.can_settle(lg, platform, stat, scope)):
        return OPEN
    got = _cached((lg, e[1]), lambda: _league_game(lg, e[1]), held)
    if not got:
        return OPEN
    if p[1] in got["out"]:
        return {"status": "void", "at": got["at"]}
    v = (got["values"].get(p[1]) or {}).get(f"{scope}|{stat}")
    return {"status": "final", "value": v, "at": got["at"]} if v is not None else OPEN


def _final_rows(path, sport, event, at, held):
    """One physical fixture, including committed corrections and import availability."""
    from .new_sports import nhl_sources, settle
    key = (path, sport, event)
    if key not in held:
        def read():
            return settle.event_rows(path, sport, event, at)
        # An explicit as-of calculation gets its own snapshot. Shared current
        # results are reusable only while both the DB and its WAL are unchanged.
        stamp = None
        if not held.get("as_of"):
            try:
                stamp = tuple(nhl_sources._stamp(path))
            except (OSError, ValueError, RuntimeError):
                pass
        held[key] = _cached((sport,event,stamp),read,held) if stamp else read()
    return held[key]


def _sport_value(root, sport, platform, event, player, stat, scope, start, now, held):
    from .new_sports import research, settle, splits
    from offer_contracts import physical_results, pp_final
    if not physical_results.allowed(sport,platform,stat,scope):
        return OPEN
    path = root / sport / "history.db"
    market = {"platform": platform, "scope": scope, "stat": stat}
    if stat in pp_final.ALL and not pp_final.result_key(sport, platform, event, player, stat, scope):
        return OPEN
    if sport == "nhl":
        from offer_contracts import nhl_market
        if (nhl_market.precise(platform, stat, scope)
                and not nhl_market.result_key(platform, event, player, stat, scope)):
            return OPEN
    if scope != "full_game" and not splits.supported(sport, market):
        return OPEN
    at = _iso(now)
    rows = _final_rows(path, sport, event, at, held)
    if sport == "cfb":
        from offer_contracts import cfb_pairs
        if stat in cfb_pairs.LABELS:
            if not cfb_pairs.result_key(platform, event, player, stat, scope):
                return OPEN
            from .new_sports.cfb_pairs import result
            return result(rows or (), event, player, stat, start, at) or OPEN
    mine = next((r for r in rows or () if r.get("player_id") == player and r.get("scope") == "full_game"), None)
    if mine is None:
        return OPEN
    if stat in pp_final.ALL:
        from .new_sports import final_values
        if (mine.get("event_id") != event or not final_values.valid(mine, sport, at)
                or abs((settle.instant(mine["start"]) - settle.instant(start)).total_seconds()) > settle.START_TOLERANCE_S):
            return OPEN
        if settle._dnp_row(sport, mine):
            return {"status":"void", "at":mine["known_at"]}
        if stat != pp_final.ANY:
            result = final_values.value(mine, stat)
            return {k:v for k,v in result.items() if k != "parts"} if result else OPEN
    offer = {"sport": sport, "platform": platform, "offer_id": "-", "stat": stat, "scope": "full_game", "line": 0.5, "sides": {"over": {}},
             "start": start}
    if stat in research.MARKETS.get(sport, {}) and scope == "full_game":
        r = settle.settle(offer, {"event_id": event, "player_id": player}, "over", rows, settled_at=at, bound=True)
        if r["status"] == "void":
            return {"status": "void", "at": mine.get("known_at")}
        if r["status"] in settle.DECIDED and _number(r["value"]):
            return {"status": "final", "value": r["value"], "at": mine.get("known_at")}
        # The ESPN college box usually omits the longest completed pass.
        # Only the same proof used by the player card may fill that absence.
        if not (sport == "cfb" and stat == "longest_completion" and r["reason"] == "stat_not_recorded"
                and stat not in mine["stats"] and mine.get("source") == "espn"
                and pp_final.source_id(sport, event) and pp_final.source_id(sport, player)):
            return OPEN
    if settle._dnp_row(sport, mine):
        return {"status": "void", "at": mine.get("known_at")}
    if sport == "nhl" and not (settle.number((mine.get("stats") or {}).get("minutes")) or 0) > 0:
        return OPEN
    if (mine.get("context") or {}).get("completed") is not True or abs((settle.instant(mine["start"]) - settle.instant(start)).total_seconds()) > settle.START_TOLERANCE_S:
        return OPEN
    if scope == "full_game" and stat in research.LOG_ONLY.get(sport, {}):
        v = settle.number((mine.get("stats") or {}).get(research.LOG_ONLY[sport][stat][0]))
        return {"status": "final", "value": v, "at": mine.get("known_at")} if v is not None else OPEN
    split_db = root / sport / "splits" / "history.db"
    if not splits.supported(sport, market) or not split_db.is_file():
        return OPEN
    # Read the requested event even after forty newer appearances. One
    # as-of read per fixture serves every player and period in this batch.
    detail = _final_rows(split_db, sport, event, at, held)
    for g in splits.games(sport, dict(offer, scope=scope, start=at), {"player_id": player, "event_id": "", "source_start": at},
                          [mine], detail, at, include_void=True):
        if g["event_id"] == event:
            if g.get("void"):
                return {"status": "void", "at": g["known_at"]}
            return {"status": "final", "value": g["value"], "at": g.get("known_at", mine.get("known_at"))}
    return OPEN


def answers(sport, items, *, root=None, now=None):
    held = {"as_of": now is not None}
    now = time.time() if now is None else now
    if root is None:
        from . import config
        root = config.DATA_DIR / "new_sports"
    out, games = [], set()
    for platform, event, player, stat, scope, start in items:
        games.add(event)
        if len(games) > GAMES:
            games.discard(event)
            out.append(OPEN)
            continue
        try:
            out.append(_league_value(sport, platform, event, player, stat, scope, held) if sport in _LEAGUE else
                       _sport_value(root, sport, platform, event, player, stat, scope, start, now, held))
        except (KeyError, TypeError, ValueError):             # one odd row stays open; a store that cannot be read raises (no result moves)
            out.append(OPEN)
    return out


SPORTS = ("nba", "nfl", "wnba", "cbb", "cfb", "mlb", "nhl")


def values(req):
    from offer_contracts import physical_results
    sport = req.query.get("sport")
    try:
        items = json.loads(req.query.get("items") or "")
    except ValueError:
        items = None
    if (sport not in SPORTS or not isinstance(items, list) or not 1 <= len(items) <= ITEMS
            or any(not isinstance(i, list) or len(i) != 6 or any(not isinstance(v, str) or not 0 < len(v) <= 90 for v in i) for i in items)):
        return 400, {"error": "bad items"}
    results = answers(sport, items)
    for i, (item, result) in enumerate(zip(items, results)):
        if sport in physical_results.SPORTS and result["status"] in ("final", "void"):
            results[i] = dict(result, source=item)
        if sport in _LEAGUE and item[3] in offer_stats.EXACT and result["status"] in ("final", "void"):
            # The two books can have a different total for the very same player.
            # Echo the exact question so even reordered batches cannot cross-settle.
            results[i] = dict(result, source=item[:5])
    return 200, {"sport": sport, "values": results}
