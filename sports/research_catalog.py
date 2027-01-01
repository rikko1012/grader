"""Local, read-only player directory and opponent rates for the idle importer.

Use one snapshot transaction and only verified appearances from the live store.
A relevant archive segment, interrupted scan or exceeded budget invalidates the
whole build. Never page through old segments or fetch data to fill holes. Roles
are game-time positions only. Missing roles still contribute to overall rates.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from itertools import groupby
import json
from operator import itemgetter
import re
import sqlite3
import time
import zlib

from offer_contracts.research import Catalog, seconds, short
from price_contracts.nhl_clubs import _NHL_SHORT

from . import config, identity, listed, markets as grade_markets, names, nba_observed, role_league
from .new_sports import research, role_league as expansion, source_archive
from .new_sports.settle import STARTER_STATS


_SOURCES = {"nba": "ESPN", "nfl": "ESPN", "wnba": "ESPN", "cbb": "ESPN",
            "cfb": "ESPN", "mlb": "MLB", "nhl": "NHL", "valorant": "VLR",
            "cod": "Breaking Point", "soccer": "ESPN local regulation boxes",
            "tennis": "ESPN / 365Scores singles finals"}
_MAX_RECORDS = 400_000


def _labels(c):
    """Keep the canonical stat keys on links and provide readable headings."""
    known = {}
    if c.sport in ("nba", "wnba", "cbb", "nfl", "cfb"):
        family = "football" if c.sport in ("nfl", "cfb") else "basketball"
        known.update({k: v["label"] for k, v in grade_markets.MARKETS[family].items()})
    if c.sport == "nba":
        known.update(nba_observed.LABELS)
    known.update({"rbi": "RBI", "hits_runs_rbi": "Hits + runs + RBI", "pass_rush_rec_td": "Pass + rush + rec TDs",
                  "rush_rec_td": "Rush + receiving TDs", "rush_td": "Rush TDs", "rec_td": "Receiving TDs",
                  "completion_pct": "Completion %", "defensive_ints": "Defensive interceptions",
                  "xp_att": "Extra points attempted", "fg_att": "Field goals attempted"})
    for k in c.labels:
        if k in known:
            c.labels[k] = known[k]


# The fixed word of the last build() that returned nothing ("" = it returned a catalog). One build at a time.
failed = ""


class _Archived(ValueError):
    pass


def reason(exc, deadline):
    """One fixed word for a failed build. Never the text of an error or anything out of a row."""
    if isinstance(exc, MemoryError):
        return "skipped_memory"
    # The progress handler ends a read as a plain database error, so ask the clock and not only the class.
    if isinstance(exc, TimeoutError) or time.monotonic() >= deadline:
        return "time"
    if isinstance(exc, OverflowError):
        return "size"
    if isinstance(exc, _Archived):
        return "archive"
    if isinstance(exc, (sqlite3.Error, OSError)):
        return "storage"
    if isinstance(exc, (ValueError, KeyError, AttributeError, TypeError, IndexError, zlib.error)):
        return "bad_row"
    return "error"


def _check(deadline):
    if time.monotonic() >= deadline:
        raise TimeoutError("research catalog budget")


def _espn(db, c, deadline, zones=None):
    sport = c.sport
    lo, hi = listed.iso(c.min_time), listed.iso(c.at)
    games = db.execute("""SELECT event_id,start,home_id,away_id,home_abbr,away_abbr,ended_at,fetched_at,
        pbp_source,n_plays,participants
        FROM sports_game_games WHERE league=? AND start>=? AND start<? AND completed=1
        AND season_type IN (2,3) AND state='post' AND box_source='full' AND ended_at<=? AND fetched_at<=?
        ORDER BY start DESC,event_id""", (sport, lo, hi, hi, hi))
    for i, g in enumerate(games):
        _check(deadline)
        if i >= 5000:
            raise OverflowError("research games")
        start = listed.timestamp(g["start"])
        if not start or not all(start <= (listed.timestamp(g[k]) or 0) <= c.at for k in ("ended_at", "fetched_at")):
            continue
        eid = g["event_id"]
        if not eid or not g["home_id"] or not g["away_id"] or g["home_id"] == g["away_id"]:
            continue
        labels = {g[side+"_id"]: names.team_abbr(sport, g[side+"_abbr"]) for side in ("home", "away")}
        for tid, abbr in db.execute(
                "SELECT team_id,abbr FROM sports_game_teams WHERE league=? AND event_id=?", (sport, eid)):
            if tid in labels and not labels[tid]:
                labels[tid] = names.team_abbr(sport, abbr)
        # Same verified box/reconciliation rules as role benchmarks, without
        # decoding thousands of play sequences to recover period-only extras.
        boxes = role_league._game(db, sport, dict(g, pbp_source=None))
        derived = zones.game(db, g) if zones is not None and sport == "nba" else {}
        players = db.execute("""SELECT athlete_id,player,team_id,opp_id FROM sports_game_players
                                 WHERE league=? AND event_id=? AND played=1""", (sport, eid))
        for aid, name, tid, oid in players:
            if aid not in boxes:
                continue
            pos, cells = boxes[aid]
            stats = {k.split("|")[0]: v for k, v in cells.items() if k.endswith("|full_game")}
            pid = identity.player_id(sport, aid)
            c.add(pid, name, labels[tid], labels[oid], pos, eid, start, stats,
                  key=re.sub("[^a-z0-9]", "", pid.lower()), team_id=identity.team_id(sport, tid),
                  opponent_id=identity.team_id(sport, oid))
            if derived:
                zones.add(pid, identity.team_id(sport, oid), eid, derived.get((aid, tid)))


def _source(db, path):
    """Which file and which rows a build that takes several turns reads: [file, layout, sealed segments, moved import
    times, newest row, its revision]. Rows only ever join behind the newest one, so an ordinary import changes nothing
    here; a replaced, restored, vacuumed or rotated file does. In-place edits of older rows are not seen (no writer
    makes them)."""
    row = db.execute("SELECT rowid,revision FROM observations ORDER BY rowid DESC LIMIT 1").fetchone()
    moved = ("import_availability_corrections" in source_archive._names(db)
             and db.execute("SELECT MAX(rowid) FROM import_availability_corrections").fetchone()[0])
    return [path.stat().st_ino, db.execute("PRAGMA schema_version").fetchone()[0],
            len(source_archive._entries(db, "history")), moved or 0, *(row or (0, ""))]


def _same_source(db, path, old):
    """The rows a saved source could see are still there under the same numbers."""
    now = _source(db, path)
    kept = db.execute("SELECT revision FROM observations WHERE rowid=?", (old[4],)).fetchone()
    return old[:4] == now[:4] and kept is not None and kept[0] == old[5]


def _players(db, c, deadline, after="", newest=None):
    """(player, latest as-of revisions) in player order, including DNP corrections. A player without a valid game comes
    with an empty list. after / newest: go on behind that player and leave rows out that joined after that row."""
    sport = c.sport
    source = expansion._SOURCES[sport]
    prefix = sport + ":" + source + ":"
    lo, hi = (datetime.fromtimestamp(t, timezone.utc).isoformat() for t in (c.min_time, c.at))
    if source_archive._relevant(db, "history", lo):
        raise _Archived("research needs an archived segment")
    guard = ""
    args = (sport, lo, hi, hi)
    if "import_availability" in source_archive._names(db):
        guard = """ AND NOT EXISTS (SELECT 1 FROM import_availability i
                      WHERE i.revision=o.revision AND i.imported_at>?)"""
        args += (hi,)
    index = ""
    if newest is not None:
        # Every writer creates this index (store.open_store). It holds the start, so rows of earlier seasons are passed over
        # without being read. SQLite may otherwise take revision_latest, which reads every row the league ever stored.
        index = " INDEXED BY player_history"
        guard += " AND o.player>? AND +o.rowid<=?"    # "+": a filter, never a reason to leave the player index
        args += (after, newest)
    rows = db.execute("""SELECT player,event,scope,observed,rowid,payload FROM observations o""" + index + """
        WHERE sport=? AND start>=? AND start<? AND observed<=?""" + guard + " ORDER BY player", args)
    count = 0
    for pid, group in groupby(rows, itemgetter(0)):
        _check(deadline)
        latest = {}
        for _, eid, scope, seen, rid, data in group:
            count += 1
            if count > _MAX_RECORDS or len(latest) > 2000:
                raise OverflowError("research observations")
            if not pid.startswith(prefix) or not eid.startswith(prefix):
                continue
            if (eid, scope) not in latest or (seen, rid) > latest[eid, scope][:2]:
                latest[eid, scope] = seen, rid, data
        games = []
        for (eid, scope), (_, _, data) in latest.items():
            r = json.loads(data)
            ctx = r["context"]
            start, stamp = seconds(r["start"]), seconds(r["known_at"])
            if (r["sport"] == sport and r["source"] == source and r["player_id"] == pid
                    and r["event_id"] == eid and r["scope"] == scope and ctx.get("completed") is True
                    and not ctx.get("did_not_play") and ctx.get("participation") != "did_not_play"
                    and start and stamp and c.min_time <= start <= stamp <= c.at):
                games.append(r)
        yield pid, games


def _frame(path, at):
    """Bounded local team labels. Absence does not turn a numeric ID into a name."""
    try:
        if path.stat().st_size <= 2_000_000:
            data = json.loads(path.read_bytes())
            if 0 < (seconds(data.get("observed_at") or data.get("event", {}).get("observed_at")) or 0) <= at:
                return data
    except (OSError, TypeError, ValueError, AttributeError, OverflowError):
        pass
    return {}


def _label(team):
    return next((short(v) for v in team.get("aliases") or [] if short(v) and not short(v).isdigit()), "")


def _team_labels(folder, c, deadline):
    """{team id: label} from the roster files of nhl and mlb. A file counts only if it was read before the catalog's time,
    and the files are renewed all day: a build of several turns asks once, in its first turn."""
    labels = {}
    if c.sport in ("nhl", "mlb"):
        for i, path in enumerate((folder / "rosters").glob("*.json")):
            _check(deadline)
            if i > 128:
                raise OverflowError("research rosters")
            if not path.stem.isdigit():
                continue
            team = _frame(path, c.at).get("team") or {}
            if short(team.get("id")) == path.stem:
                label = _label(team)
                # the board's short NHL codes (TB, LA, NJ, SJ), so "opponent" on the card and in the index is one word
                labels[path.stem] = _NHL_SHORT.get(label, label) if c.sport == "nhl" else label
    return labels


def _team_lookup(folder, c, deadline, labels=None):
    events = {}
    if labels is None:
        labels = _team_labels(folder, c, deadline)

    def lookup(row):
        ctx, eid = row["context"], row["event_id"]
        if c.sport not in ("nhl", "mlb", "cod"):
            return row.get("team"), row.get("opponent"), ctx.get("team_id"), ctx.get("opponent_id")
        a, b = short(row.get("team")), short(row.get("opponent"))
        by_id = labels
        if c.sport == "cod":
            if eid not in events:
                if len(events) > 2500:
                    raise OverflowError("research events")
                events[eid] = {}
                mid = eid.rsplit(":", 1)[-1]
                if re.fullmatch("[0-9]{1,18}", mid):
                    event = _frame(folder / "upcoming" / (mid + ".json"), c.at).get("event") or {}
                    if event.get("id") == eid and event.get("sport") == c.sport:
                        events[eid] = {short(t["id"]): _label(t) for t in event["teams"]}
            by_id = events[eid]
        return by_id.get(a), by_id.get(b), a, b
    return lookup


def _box(sport, row, markets):
    """No usage-inferred positions, bench-only entries or unconfirmed starts."""
    ctx, s = row["context"], row["stats"]
    if row["scope"] != "full_game" or not s:
        return None
    pos = str(ctx.get("position") or "").upper().replace("/", "-")
    if pos not in expansion._POSITIONS[sport]:
        pos = ""
    stats = dict(expansion._values(s, markets))
    if sport in ("wnba", "cbb") and not expansion._positive(s.get("min")):
        return None
    if sport == "nhl":
        if not expansion._positive(s.get("minutes")):
            return None
        goalie = pos == "G" or ctx.get("role") == "goalie"
        if goalie and ctx.get("goalie_started") is not True:
            return None
        if goalie:
            pos = "G"
        stats = {k: v for k, v in stats.items() if (k in STARTER_STATS[sport]) == goalie}
    if sport == "mlb":
        pitcher = ctx.get("pitcher_started") is True and expansion._positive(s.get("batters_faced"))
        hitter = expansion._positive(s.get("plate_appearances"))
        if not pitcher and not hitter:
            return None
        # One appearance per game. A two-way player can contribute to both
        # overall categories but neither stat belongs under the other's role.
        if pitcher:
            pos = "" if hitter else "SP"
        stats = {k: v for k, v in stats.items() if (pitcher if k in STARTER_STATS[sport] else hitter)}
    return pos, stats


def _maps(c, rows, lookup, markets):
    series = {}
    for row in rows:
        ctx = row["context"]
        pos = ctx.get("map_position")
        if (type(pos) is int and 1 <= pos <= 7 and row["scope"] == f"map{pos}" and ctx.get("map_id")
                and (c.sport != "cod" or ctx.get("title_id"))):
            series.setdefault(row["event_id"], []).append(row)
    for eid, group in series.items():
        if (len({str(r["context"]["map_id"]) for r in group}) != len(group)
                or any(len({r.get(k) for r in group}) != 1 for k in ("team", "opponent", "start"))
                or len({r["context"].get("title_id") for r in group}) != 1):
            continue
        for r in group:
            pid, ctx = r["player_id"], r["context"]
            stats = {k: v for k, v in expansion._values(r["stats"], markets) if v >= 0}
            if not stats:
                continue
            team, opp, tid, oid = lookup(r)
            title = "Title " + str(ctx["title_id"]) if c.sport == "cod" else ""
            c.add(pid, r.get("name"), team, opp, "", eid + ":" + r["scope"], r["start"], stats,
                  league=title, key=pid, opponent_id=oid, team_id=tid)


def _adder(folder, c, deadline, labels=None):
    """The one way a player's games enter the catalog, for a whole build and for a build in steps (labels: _team_labels
    of its first turn)."""
    sport = c.sport
    lookup = _team_lookup(folder, c, deadline, labels)
    markets = {**research.MARKETS[sport], **research.LOG_ONLY.get(sport, {})}
    if sport == "valorant":
        markets["headshots"] = ("headshots",)

    def add(games):
        if sport in ("cod", "valorant"):
            _maps(c, games, lookup, markets)
            return
        for row in games:
            result = _box(sport, row, markets)
            if result is None:
                continue
            team, opp, tid, oid = lookup(row)
            pos, stats = result
            pid = row["player_id"]
            c.add(pid, row.get("name"), team, opp, pos, row["event_id"], row["start"], stats,
                  key=pid, team_id=tid, opponent_id=oid)
    return add


def _other(db, folder, c, deadline):
    add = _adder(folder, c, deadline)
    for _, games in _players(db, c, deadline):
        add(games)


@contextmanager
def _reader(path, deadline):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA cache_size=-2048")
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 5000)
        db.execute("BEGIN")
        yield db


def _tennis(c, match, league, source):
    """Only complete ordinary singles sets, as in the two official parsers.

    No server, aces, venue, role, or match format is inferred from a score.
    """
    players, scores = match["participants"], match.get("set_scores") or {}
    tour = match["competition"]
    ids = [p["id"] for p in players]
    if (len(set(ids)) != 2 or set(scores) != set(ids)
            or any(not v.startswith(f"{league}:player:{source}:") for v in ids)):
        return
    sets = [scores[pid] for pid in ids]
    n = len(sets[0])
    if (n != len(sets[1]) or not 2 <= n <= (3 if source == "365scores" else 5)
            or not all(expansion._valid(v) and 0 <= v <= 7 and v == int(v) for s in sets for v in s)):
        return
    if not all((max(a, b) == 6 and min(a, b) <= 4) or (max(a, b) == 7 and min(a, b) in (5, 6))
               for a, b in zip(*sets)):
        return
    won = [sum(a > b for a, b in zip(sets[i], sets[1-i])) for i in (0, 1)]
    target = max(won)
    if (target not in (2, 3) or min(won) >= target or (league != "atp" or source != "espn") and target > 2
            or any(sum(a > b for a, b in zip(sets[i][:-1], sets[1-i][:-1])) >= target for i in (0, 1))):
        return
    for i, pid in enumerate(ids):
        stats = {"games_won": sum(sets[i]), "games_played": sum(map(sum, sets)),
                 "sets_won": won[i], "sets_played": n,
                 "tie_breakers_played": sum(min(a, b) == 6 for a, b in zip(*sets))}
        c.add(pid, players[i]["name"], players[i]["name"], players[1-i]["name"], "",
              match["event_id"], match["start"], stats, league=tour, key=pid, team_id=pid, opponent_id=ids[1-i])


def _soccer(c, match, db, now, coverage, thin=()):
    """Use played stat rows, never a listed roster or unused bench as an appearance.

    Competition stores compact older stats. Directory entries from remaining
    verified players stay useful, but ranking a hot subset as a league isn't.
    """
    from . import soccer_allowed, store
    squads = soccer_allowed.squads(match)
    if squads is None:
        return
    teams, by_pid = squads
    checked = match.get("summary_checked_at")
    if checked and not (0 < (seconds(checked) or 0) <= c.at):
        return
    eid, latest = match["event_id"], {}
    rows = db.execute("""SELECT player_id,stat,source_key,revision,payload
        FROM records INDEXED BY records_event
        WHERE kind='stat' AND event_id=? AND known_at<=? AND league='soccer'
        AND source='espn' AND late=0 LIMIT 1501""", (eid, now))
    for i, (pid, stat, key, rev, data) in enumerate(rows):
        if i >= 1500:
            raise OverflowError("soccer records")
        if pid not in by_pid or stat not in soccer_allowed.LISTED:
            continue
        if key not in latest or rev > latest[key][0]:
            latest[key] = rev, pid, stat, data
    observations = {}
    for _, pid, stat, data in latest.values():
        v = store._unpack(data)
        if soccer_allowed.counted(v, eid, pid, stat):
            observations.setdefault(pid, {})[stat] = v["value"]
    for pid, stats in observations.items():
        p = by_pid[pid]
        tid = p.get("team_id")
        if tid not in teams:
            continue
        oid = next(t for t in teams if t != tid)
        shown = {k: v for k, v in stats.items() if k in soccer_allowed.STATS} if coverage and oid not in thin else {}
        c.add(pid, p["name"], teams[tid], teams[oid], "", eid, match["start"], shown, league=match["competition"], key=pid,
              team_id=tid, opponent_id=oid)


def _competitions(c, deadline):
    """Read only existing live files. No archive views, hydration, or migrations."""
    from . import expansion_board, soccer_allowed, store
    from .expansion import COMPETITIONS
    root, now = expansion_board.root(c.sport), listed.iso(c.at)
    total = 0
    for comp, (sport, league) in COMPETITIONS.items():
        if sport != c.sport:
            continue
        _check(deadline)
        path = root / comp / "canonical.db"
        schedule = path.with_name("matches.json")
        if not path.is_file() or not schedule.is_file():
            continue
        size = schedule.stat().st_size
        total += size
        if size > 5_000_000 or total > 128_000_000:
            raise OverflowError("competition listings")
        source = "365scores" if comp in ("atp_challenger", "wta125") else "espn"
        with _reader(path, deadline) as db:
            coverage = "stat" not in store.archived_kinds(db)
            matches, finals, lost = json.loads(schedule.read_bytes()), {}, 0
            for eid, match in matches.items():
                _check(deadline)
                start = seconds(match.get("start"))
                if (match.get("competition") != comp or match.get("status") != "final"
                        or not start or not c.min_time <= start < c.at or match.get("event_id") != eid
                        or len(match.get("participants") or ()) != 2
                        or not eid.startswith(f"{league}:{source}:{comp}:")):
                    continue
                event = db.execute("""SELECT payload,known_at FROM records INDEXED BY records_event
                    WHERE kind='event' AND event_id=? AND known_at<=? AND league=? AND source=? AND late=0
                    ORDER BY revision DESC LIMIT 1""", (eid, now, league, source)).fetchone()
                if event is None or not start < (seconds(event[1]) or 0) <= c.at:
                    continue
                final = store._unpack(event[0])
                if (final.get("event_id") != eid or final.get("status") != "final"
                        or seconds(final.get("start_utc")) != start):
                    continue
                if sport == "soccer":
                    finals[eid] = start
                else:
                    _tennis(c, match, league, source)
            if not finals:
                continue
            if sport == "soccer" and not coverage:
                lost = soccer_allowed.lost(comp, finals, matches, c.at)
            # Old rows of this store are archived: the saved sums of those matches, and live rows for the newest. Without
            # every match the players are listed and no team is ranked.
            none = {}, (), ()
            saved, live, thin = (({}, finals, ()) if coverage else
                                 none if lost else soccer_allowed.sums(comp, finals, matches, c.at) or none)
            for eid in finals:
                _check(deadline)
                _soccer(c, matches[eid], db, now, eid in live, thin)
            for eid, row in saved.items():
                for tid, sums in row["allowed"].items():
                    if tid in thin:
                        continue
                    c.allowed(comp, row["teams"][tid], tid, eid, row["start"], sums)


def build(sport, at, deadline, zones=None, guard=None):
    """Return one complete local catalog or None. The caller owns publication. `failed` names the reason of a None."""
    global failed
    failed = "no_file"
    if sport not in _SOURCES:
        return None
    try:
        _check(deadline)
        if guard:
            guard()
        c = Catalog(sport, at, _SOURCES[sport], deadline=deadline, guard=guard)
        if sport in ("soccer", "tennis"):
            _competitions(c, deadline)
        else:
            native = sport in ("nba", "nfl")
            path = (config.DATA_DIR / "games.db" if native else
                    config.DATA_DIR / "new_sports" / sport / "history.db")
            if not path.is_file():
                return None
            with _reader(path, deadline) as db:
                if native:
                    _espn(db, c, deadline, zones)
                else:
                    _other(db, path.parent, c, deadline)
        _check(deadline)
        _labels(c)
        doc = c.finish()
        if sport == "soccer":
            doc["scope"] = "regulation"
        _check(deadline)
        failed = "" if doc["players"] else "no_players"
        return doc if doc["players"] else None
    except (sqlite3.Error, OSError, ValueError, KeyError, AttributeError, TypeError, IndexError, OverflowError, zlib.error) as exc:
        failed = reason(exc, deadline)
        return None
