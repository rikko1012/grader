"""Optional, local-only B12 research. The importer collects final NBA play counts.
The Sports worker reads one small file or the current slate's indexed NFL kickoff forecasts.
No provider calls, and no input to the forecast engine, grades or standard game logs.
"""
from collections import defaultdict
from contextlib import closing
import json
import os
import sqlite3
import time

from . import config, listed
from .names import team_abbr


_ZONES = {"rim": "At rim", "short_mid": "Short midrange", "long_mid": "Long midrange", "corner3": "Corner three"}
_CONTEXT = {"pullup_fga": "Pull-up attempts", "spotup_fga": "Jump shots",
            "assisted_fgm": "Assisted makes", "oreb_live_misses_on": "Team misses while on court",
            "dreb_live_misses_on": "Opponent misses while on court"}      # = player_research_details.TRACKING
_MAX_BYTES = 1_500_000
_ZONE_FILE = "basketball-zones.json"


def _count(x):
    return type(x) in (int, float) and 0 <= x <= 200 and x == int(x)


def _sum_pair(bucket, key, a, b):
    pair = bucket.setdefault(key, [0, 0])
    pair[0] += int(a)
    pair[1] += int(b)


class Zones:
    """Use the same as-of, full box identities and opponents as the 120-day directory.
    Only completed, full ESPN play-by-play records with a joined athlete contribute.
    No inferred counts when a derived stat was not published.
    """

    def __init__(self, at):
        self.at = int(at)
        self.players = {}
        self.defense = defaultdict(dict)
        self.games = defaultdict(set)
        self.off = False

    def game(self, db, g):
        if (self.off or g["pbp_source"] != "full" or g["participants"] != 1
                or not 0 < (g["n_plays"] or 0) <= 1800):
            return {}
        try:
            rows = db.execute("""SELECT entity_id,team_id,stats FROM sports_game_derived
                WHERE league='nba' AND event_id=? AND level='player' AND version='derive-1'
                AND length(stats)<=6000 LIMIT 51""", (g["event_id"],)).fetchall()
            if len(rows) > 50:
                return {}
            return {(pid, team): json.loads(stats) for pid, team, stats in rows}
        except sqlite3.Error:
            self.off = True
        except (TypeError, ValueError, RecursionError):
            pass
        return {}

    def add(self, pid, oid, eid, stats):
        if self.off or not isinstance(stats, dict):
            return
        if len(self.players) >= 1400 or len(self.defense) > 30:
            self.off = True
            return
        # games.derive.basketball_game stores _fgm=0 on a missed attempt.
        # Pull-up / plain jump shot tags overlap zones and stay separate.
        p = self.players.setdefault(pid, {"games": 0, "z": {}, "t": {}})
        p["games"] += 1
        for key in _ZONES:
            hits, att = stats.get(key+"_fgm"), stats.get(key+"_fga")
            if not _count(hits) or not _count(att) or not 0 <= hits <= att or not att:
                continue
            _sum_pair(p["z"], key, hits, att)
            _sum_pair(self.defense[oid], key, hits, att)
            self.games[oid, key].add(eid)
        for key in _CONTEXT:
            if _count(stats.get(key)):
                _sum_pair(p["t"], key, stats[key], 1)

    def data(self, deadline):
        if self.off or not self.players or time.monotonic() >= deadline:
            return None
        teams = defaultdict(dict)
        for key in _ZONES:
            ranked = {oid: row[key][0] / row[key][1] for oid, row in self.defense.items()
                      if key in row and row[key][1] >= 25 and len(self.games[oid, key]) >= 5}
            for oid, row in self.defense.items():
                if key not in row:
                    continue
                hits, att = row[key]
                z = teams[oid][key] = {"opp_allowed_pct": round(100 * hits / att, 1), "opp_attempts": att}
                if oid in ranked and 4 <= len(ranked) <= 30:
                    z.update(opp_rank=1 + sum(v < ranked[oid] for v in ranked.values()), teams=len(ranked))
        doc = {"at": self.at, "players": self.players, "teams": teams}
        data = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("ascii")
        return data if len(data) <= _MAX_BYTES and time.monotonic() < deadline else None

    def save(self, path, deadline):
        from .role_publish import _write
        data = self.data(deadline)
        if data:
            _write(path / _ZONE_FILE, data)


def _shooting(index, pid, opp):
    p = index["players"].get(pid)
    if not p:
        return {}
    defense = index["teams"].get(opp, {})
    zones = [dict(name=_ZONES[key], made=made, attempts=att, **defense.get(key, {}))
             for key, (made, att) in p["z"].items() if key in _ZONES]
    tracking = [dict(label=_CONTEXT[key], value=round(value / n, 2), n=n)
                for key, (value, n) in p["t"].items() if key in _CONTEXT and n > 0]
    if zones or tracking:
        return {"shooting": dict(games=p["games"], days=120, as_of=listed.iso(index["at"]),
                                 zones=zones, tracking=tracking)}
    return {}


def _text(v):
    return " ".join(v.split())[:96] if isinstance(v, str) else ""


def _forecast(db, event, start, at):
    # Identical weather updates touch last_seen_at but do not duplicate the stored snapshot.
    row = db.execute("""SELECT s.data,s.observed_at,l.last_seen_at FROM sports_game_snapshots s
        LEFT JOIN sports_game_line_state l ON l.key=? AND l.tbl='sports_game_snapshots'
            AND l.last_id=s.id AND l.digest=s.digest
        WHERE s.league='nfl' AND s.event_id=? AND s.kind='weather' AND s.source='nws' AND s.late=0
            AND s.observed_at<=? AND length(s.data)<=4096 ORDER BY s.id DESC LIMIT 1""",
                     ("snap:nfl:" + event + ":weather:nws", event, listed.iso(at))).fetchone()
    if not row:
        return None
    raw, first, last = row
    seen = listed.timestamp(first)
    checked = listed.timestamp(last)
    if checked and seen and seen <= checked <= at:
        seen = checked
    if not seen or not 0 <= at - seen <= 21600 or at >= start:
        return None
    weather = json.loads(raw)
    if not isinstance(weather, dict) or type(weather.get("indoor")) is not bool:
        return None
    indoor = weather["indoor"]
    data = {"indoor": indoor, "as_of": listed.iso(seen)}
    if not indoor:
        t = listed.timestamp(weather.get("forecast_for"))
        if not t or not 0 <= start - t < 3600:
            return None
        data.update(forecast_for=listed.iso(t), sky=_text(weather.get("short")), venue=_text(weather.get("venue")))
        for label, key, lo, hi in (("temperature_f", "temp_f", -100, 150), ("wind_mph", "wind_mph", 0, 180),
                                   ("precipitation_pct", "precip_pct", 0, 100)):
            v = weather.get(key)
            if type(v) in (int, float) and lo <= v <= hi:
                data[label] = v
        if not any(key in data for key in ("temperature_f", "wind_mph", "precipitation_pct")):
            return None
    # Scheduled games need not have a box record yet. Never source venue details
    # from another home game, or a record fetched after the observation cutoff.
    game = db.execute("""SELECT start,completed,venue,city,region,grass,fetched_at
        FROM sports_game_games WHERE league='nfl' AND event_id=?""", (event,)).fetchone()
    if game and 0 < (listed.timestamp(game[6]) or 0) <= at:
        if listed.timestamp(game[0]) != start or game[1]:
            return None
        if not data.get("venue") or not game[2] or _text(game[2]) == data["venue"]:
            data.update(city=_text(game[3]), state=_text(game[4]))
            if _text(game[2]):
                data["venue"] = _text(game[2])
            if game[5] == 1:
                data["surface"] = "Grass"
    return {k: v for k, v in data.items() if v != ""}


def read(league, events, now):
    """Once per slate, not per player. No request path opens a store or an archive."""
    if os.getenv("SCOUT_RESEARCH_1220") == "0" or league not in ("nba", "nfl"):
        return {}
    try:
        at = listed.timestamp(now)
        if not at:
            return {}
        if league == "nba":
            path = config.DATA_DIR / "research-120d" / _ZONE_FILE
            with path.open("rb") as f:
                raw = f.read(_MAX_BYTES + 1)
            if len(raw) <= _MAX_BYTES:
                doc = json.loads(raw)
                if 0 <= at - doc["at"] <= 86400:
                    return doc
            return {}
        path = config.DATA_DIR / "games.db"
        if not path.is_file() or not events:
            return {}
        result, deadline = {}, time.monotonic() + .25
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.03)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA cache_size=-1024")
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 500)
            db.execute("BEGIN")
            for i, (eid, entry) in enumerate(events.items()):
                if i >= 64 or time.monotonic() >= deadline:
                    break
                if not eid.startswith("nfl:espn:") or not eid[9:].isdigit() or entry[1].event_id != eid:
                    continue
                start = listed.timestamp(entry[1].start_utc)
                if start and at < start <= at + 8 * 86400:
                    try:
                        w = _forecast(db, eid[9:], start, at)
                        if w:
                            result[eid] = w
                    except (TypeError, ValueError):
                        continue
        return result
    except (OSError, KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError,
            sqlite3.Error, RecursionError):
        return {}


def block(league, pid, next_ev, index):
    if not index or not next_ev:
        return {}
    try:
        eid, kickoff = next_ev["event_id"], next_ev["start_utc"]
        if not eid.startswith(league + ":espn:") or not pid.startswith(league + ":player:espn:"):
            return {}
        if league == "nba":
            opponent = next_ev.get("opponent") or {}
            oid, label = opponent.get("team_id"), team_abbr(league, opponent.get("abbr"))
            if not label or not oid or not oid.startswith("nba:team:espn:"):
                return {}
            if not index["at"] < listed.timestamp(kickoff):
                return {}
            details = _shooting(index, pid, oid)
            if details:
                details["opponent"] = label
        elif league == "nfl" and eid in index:
            details = {"weather": index[eid]}
        else:
            return {}
        if details:
            return {"research_context": dict(event_id=eid, start_utc=kickoff, **details)}
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
        pass
    return {}
