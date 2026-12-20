"""Background NBA/NFL role benchmarks. No feed, price or model reads.

Each player (including the target) contributes one mean per exact stat/period,
over their last ten valid observations in the past year. Games = contributing
player appearances. Position is the latest available ESPN roster / box role.
Only the disposable cache is writable; a cold pass can resume between jobs.
"""
from collections import defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import zlib

from . import identity, listed, listed_stats as scores, nba_observed
from .games import store
from .listed_research import _DB


def _position(raw):
    p = str(raw or "").upper().strip().replace("-", "/")
    return p if re.fullmatch(r"[A-Z]{1,4}(?:/[A-Z]{1,4})?", p) and p not in ("NA", "N/A", "UNK") else None


def _game(db, sport, g):
    key = sport, g["event_id"]
    teams = {g["home_id"], g["away_id"]}
    roster = {r["athlete_id"]: r for r in db.execute(
        """SELECT athlete_id, position, team_id, opp_id, starter, stats
           FROM sports_game_players WHERE league=? AND event_id=? AND played=1""", key)}
    boxes = {}
    for pid, row in roster.items():
        if not pid or None in teams or len(teams) != 2 or {row["team_id"], row["opp_id"]} != teams:
            continue
        try:
            facts = json.loads(row["stats"] or "{}")
        except (ValueError, TypeError):
            continue
        if not isinstance(facts, dict):
            continue
        if sport == "nba" and not (scores.number(facts.get("minutes")) and facts["minutes"] > 0):
            continue
        box = boxes[pid] = scores.box(sport, facts)
        if sport == "nba":
            box.update(nba_observed.observed(facts))
    if sport == "nfl":
        clubs = {}
        for tid, opp, raw in db.execute(
                "SELECT team_id,opp_id,stats FROM sports_game_teams WHERE league=? AND event_id=?", key):
            try:
                facts = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if isinstance(facts, dict) and {tid, opp} == teams:
                clubs[tid] = {"opp": opp, "stats": facts}
        if len(boxes) == len(roster) and set(clubs) == teams:
            scores.reconcile(boxes, roster, clubs)
        else:
            for box in boxes.values():
                box.pop("defensive_ints", None)
                box.pop("fumbles_lost", None)
    extra = {}
    if boxes and g["pbp_source"] == "full" and g["participants"] == 1 and 0 < (g["n_plays"] or 0) <= 1800:
        try:
            plays = store.plays(_DB(db), *key)
            if scores.valid_plays(plays, g["n_plays"]):
                if sport == "nba":
                    starters = {pid for pid in boxes if roster[pid]["starter"] == 1}
                    extra = scores.basketball(plays, boxes, starters)
                else:
                    extra = scores.football(plays, boxes)
                    scores.pp_scores(plays, boxes, extra)
        except (ValueError, TypeError, AttributeError, IndexError, KeyError, zlib.error):
            extra = {}
    out = {}
    for pid, box in boxes.items():
        cells = {stat + "|full_game": v for stat, v in box.items() if scores.number(v)}
        for scope, values in extra.get(pid, {}).items():
            for stat, v in values.items():
                if scores.number(v):
                    cells.setdefault(stat + "|" + scope, v)
        if cells:
            out[pid] = [_position(roster[pid]["position"]), cells]
    return out


def _aggregate(sport, at, games, roles):
    samples = defaultdict(dict)
    for appearances in games:  # ordered newest first
        for pid, (pos, cells) in appearances.items():
            if pos and not roles.get(pid):
                roles[pid] = pos
            player = samples[pid]
            for k, value in cells.items():
                cell = player.get(k)
                if cell is None:
                    player[k] = [value, 1]
                elif cell[1] < 10:
                    cell[0] += value
                    cell[1] += 1
    cohorts, players = {}, {}
    for pid, values in samples.items():
        role = roles.get(pid)
        if not role:
            continue
        players[identity.player_id(sport, pid)] = role
        cohort = cohorts.setdefault(role, dict(label=role, kind="position", markets={}))
        for key, (total, n) in values.items():
            market = cohort["markets"].setdefault(key, dict(avg=0, players=0, games=0))
            market["avg"] += total / n
            market["players"] += 1
            market["games"] += n
    for cohort in cohorts.values():
        for market in cohort["markets"].values():
            market["avg"] = round(market["avg"] / market["players"], 4)
    if players:
        return dict(sport=sport, as_of=listed.iso(at), players=players, cohorts=cohorts)


def _read(db, memo, path, sport, at, end):
    def check():
        if time.monotonic() >= end:
            raise TimeoutError("role league budget")

    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA cache_size=-2048")
    db.set_progress_handler(lambda: int(time.monotonic() >= end), 5000)
    oldest, now = listed.iso(at - 365 * 86400), listed.iso(at)
    games = db.execute("""SELECT event_id,start,home_id,away_id,n_plays,pbp_source,participants,ended_at,fetched_at
        FROM sports_game_games WHERE league=? AND start>=? AND start<? AND completed=1
        AND season_type IN (2,3) AND state='post' AND box_source='full' AND ended_at<=? AND fetched_at<=?
        ORDER BY start DESC,event_id""", (sport, oldest, now, now, now)).fetchall()
    roles = {pid: _position(pos) for pid, pos in db.execute(
        "SELECT athlete_id,position FROM sports_game_athletes WHERE league=? AND updated_at BETWEEN ? AND ?",
        (sport, oldest, now))}
    version = hashlib.sha256(str(path.stat().st_ino).encode())
    for source in (__file__, scores.__file__, nba_observed.__file__, store.__file__):
        version.update(Path(source).read_bytes())
    prefix = version.hexdigest()
    memo.execute("CREATE TABLE IF NOT EXISTS games (eid TEXT PRIMARY KEY, revision TEXT, payload BLOB)")
    existing = dict(memo.execute("SELECT eid, revision FROM games"))
    kept = []
    try:
        for g in games:
            check()
            start = listed.timestamp(g["start"])
            if not start or not all(start <= (listed.timestamp(g[k]) or 0) <= at for k in ("ended_at", "fetched_at")):
                continue
            eid = g["event_id"]
            rev = prefix + repr(tuple(g))
            kept.append(eid)
            if existing.pop(eid, None) == rev:
                continue
            # A correction cannot split the game and its play-by-play across versions.
            with db:
                db.execute("BEGIN")
                stamp = db.execute("SELECT fetched_at FROM sports_game_games WHERE league=? AND event_id=?",
                                   (sport, eid)).fetchone()
                if not stamp or stamp[0] != g["fetched_at"]:
                    return None
                data = _game(db, sport, g)
            packed = zlib.compress(json.dumps(data, separators=(",", ":"), allow_nan=False).encode(), 1)
            memo.execute("INSERT OR REPLACE INTO games VALUES(?,?,?)", (eid, rev, packed))
        memo.executemany("DELETE FROM games WHERE eid=?", ((k,) for k in existing))
    finally:
        memo.commit()  # preserve complete games when the background budget expires

    def appearances():
        for eid in kept:
            check()
            raw = memo.execute("SELECT payload FROM games WHERE eid=?", (eid,)).fetchone()[0]
            yield json.loads(zlib.decompress(raw))

    result = _aggregate(sport, at, appearances(), roles)
    check()
    return result


def build(root, sport, at=None, *, seconds=8.0):
    """root = listed_research root. None means keep the previous successful publication."""
    root = Path(root)
    path = root.parent / "games.db"
    if sport not in ("nba", "nfl") or not path.is_file() or seconds <= 0:
        return None
    end = time.monotonic() + seconds
    at = int(time.time() if at is None else at)
    folder = root / "role-league"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db, \
                closing(sqlite3.connect(folder / (sport + ".sqlite"), timeout=0.05)) as memo:
            return _read(db, memo, path, sport, at, end)
    except (sqlite3.Error, OSError, TimeoutError, ValueError, zlib.error):
        return None
