"""Public team and player facts for the two services. No probabilities, stakes or personal data.

Each input row is a verified appearance, not a line listing. Adapters collapse map scopes
to an appearance per player and map. For field sports the appearance is a full game.
"""
from array import array
from collections import defaultdict
from datetime import date, datetime, time, timezone
import json
import math
import re
from time import monotonic


DAY = 86400
MAX_APPEARANCES = 240_000
MAX_PLAYERS = 50_000
MAX_CELLS = 80_000
MAX_TEAM_SAMPLES = 4_000_000
MAX_LABELS = 256
MAX_BYTES = 6 * 1024 * 1024
MIN_GAMES = 5
MIN_MAPS = 10
MAP_SPORTS = frozenset(("cs2", "dota", "lol", "valorant", "cod"))
MIN_TEAMS = 4
_UNSAFE = re.compile(r"[\x00-\x1f\x7f]")


def short(x, limit=100):
    if x is None or type(x) not in (int, str):
        return ""
    raw = str(x).strip()
    if not raw or len(raw) > limit or _UNSAFE.search(raw):
        return ""
    return raw


def seconds(value):
    if type(value) in (float, int) and math.isfinite(value):
        return value
    if isinstance(value, str):
        try:
            value = (date.fromisoformat(value) if len(value) == 10 else
                     datetime.fromisoformat(value.replace("Z", "+00:00")))
        except ValueError:
            return None
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, time(), tzinfo=timezone.utc)
    return value.timestamp() if isinstance(value, datetime) and value.tzinfo else None


def _check(end):
    if end is not None and monotonic() >= end:
        raise TimeoutError("research catalog deadline")


def pack(doc, *, max_bytes=MAX_BYTES, deadline=None):
    """One public wire format for both services. Bound serialization in chunks.

    No source rows, raw provider payloads, account data or arbitrary extra
    columns are forwarded when the other service changes its response.
    """
    _check(deadline)
    keys = ("sport", "at", "source", "days", "unit", "labels", "min_games", "min_teams", "scope")
    header = {key: doc[key] for key in keys if key in doc}
    maps = short(header.get("sport"), 24) in MAP_SPORTS
    minimum = MIN_MAPS if maps else MIN_GAMES
    if (not short(header.get("sport"), 24) or not short(header.get("source"), 100)
            or header.get("unit") != ("map" if maps else "game") or header.get("days") != 120
            or header.get("min_games") != minimum or header.get("min_teams") != MIN_TEAMS
            or type(header.get("at")) not in (int, float)
            or header.get("scope") not in (None, "regulation", "full_game")):
        raise ValueError("catalog identity")
    labels = header.get("labels")
    if (not isinstance(labels, dict) or len(labels) > MAX_LABELS or
            any(not short(k, 64) or not short(v) for k, v in labels.items())):
        raise ValueError("catalog labels")
    def dump(value):
        return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
    out = bytearray(dump(header)[:-1])
    for key, width, limit in (("players", 9, MAX_PLAYERS), ("defense", 11, MAX_CELLS)):
        rows = doc.get(key)
        if not isinstance(rows, list) or len(rows) > limit:
            raise ValueError("catalog rows")
        out.extend(b',' + dump(key) + b':[')
        for offset in range(0, len(rows), 512):
            _check(deadline)
            batch = rows[offset:offset + 512]
            if any(not isinstance(r, (list, tuple)) or len(r) != width or any(
                    type(v) not in (str, int, float) or isinstance(v, str) and len(v) > 160 for v in r)
                    for r in batch):
                raise ValueError("catalog row shape")
            if key == "defense" and any(type(r[4]) is not int or r[4] < minimum for r in batch):
                raise ValueError("catalog defense sample")
            if offset:
                out.extend(b',')
            out.extend(dump(batch)[1:-1])
            if len(out) > max_bytes:
                raise OverflowError("catalog byte budget")
        out.extend(b']')
    out.extend(b'}')
    if len(out) > max_bytes:
        raise OverflowError("catalog byte budget")
    _check(deadline)
    return bytes(out)


class Catalog:
    """Bounded, order-independent accumulation. Discard a failed run rather than rank a partial league."""
    def __init__(self, sport, at, source, *, deadline=None, guard=None):
        self.sport, self.at, self.source = sport, at, source
        self.seen, self.players, self.cells = set(), {}, {}
        self.labels = {}
        self.names = {}
        self.game_ids, self.player_ids = {}, {}
        self.team_samples, self.deadline, self.guard = 0, deadline, guard
        self.wide = sport in ("nba", "nfl", "nhl", "cbb", "cfb", "wnba", "mlb", "lol", "dota")
        self.min_time = at - 120 * DAY

    def add(self, pid, name, team, opp, role, game, when, stats, *, league="", key="", opponent_id="", team_id=""):
        ts = seconds(when)
        if ts is None or not self.min_time <= ts < self.at:
            return
        pid, key, game = short(pid, 160), short(key, 160), short(game, 180)
        name, role, league = short(name), short(role, 36), short(league)
        team, opp = short(team), short(opp)
        identity = pid or key
        if not identity or not game:
            return
        # Short integer references avoid retaining player and game strings
        # for every appearance and every position/stat/defense cell.
        game_id = self.game_ids.setdefault((league, game), len(self.game_ids))
        player_id = self.player_ids.setdefault(identity, len(self.player_ids))
        if player_id >= MAX_PLAYERS:
            raise OverflowError("research player budget")
        event = game_id * MAX_PLAYERS + player_id
        if event in self.seen:
            return
        if len(self.seen) >= MAX_APPEARANCES:
            raise OverflowError("research appearance budget")
        if not len(self.seen) % 256:
            _check(self.deadline)
            if self.guard:
                self.guard()
        self.seen.add(event)
        if name:
            old = self.players.get(identity)
            rows = 1 + (old[7] if old else 0)
            if not old or (ts, game) > (old[6], old[9]):
                self.players[identity] = [pid, key, name, team, role, league, int(ts), rows, short(team_id), game]
            else:
                old[7] = rows
        if not opp or not team or opp.casefold() == team.casefold() or not stats:
            return
        if team_id and opponent_id and str(team_id) == str(opponent_id):
            return
        opponent = short(opponent_id) or opp.casefold()
        if (ts, game) >= self.names.get((league, opponent), ((0, ""),))[0]:
            self.names[league, opponent] = (ts, game), opp, short(opponent_id)
        for stat, entry in stats.items():
            label, val = entry if isinstance(entry, (tuple, list)) and len(entry) == 2 else ("", entry)
            stat = short(stat, 64)
            if not stat or type(val) not in (int, float) or not math.isfinite(val) or abs(val) > 1e6:
                continue
            if stat not in self.labels or label:
                self.labels[stat] = short(label) or self.labels.get(stat) or stat.replace("_", " ").capitalize()
                if len(self.labels) > MAX_LABELS:
                    raise OverflowError("research stat budget")
            for group in (("", role) if self.wide and role else ("",)):
                k = league, stat, group, opponent
                cell = self.cells.get(k)
                if cell is None:
                    if len(self.cells) >= MAX_CELLS:
                        raise OverflowError("research summary budget")
                    cell = self.cells[k] = [0., 0, array("I")]
                cell[0] += val
                cell[1] += 1
                if not cell[2] or cell[2][-1] != game_id:
                    if self.team_samples >= MAX_TEAM_SAMPLES:
                        raise OverflowError("research sample budget")
                    cell[2].append(game_id)
                    self.team_samples += 1

    def allowed(self, league, name, team_id, game, when, sums):
        """One finished match of a team, already added up: {stat: [total, appearances]} of the players it met. For
        competitions whose single rows are archived; the caller never adds the same match with add() too."""
        ts, league, game = seconds(when), short(league), short(game, 180)
        name, team_id = short(name), short(team_id)
        if ts is None or not self.min_time <= ts < self.at or not game or not name or not team_id:
            return
        game_id = self.game_ids.setdefault((league, game), len(self.game_ids))
        if (ts, game) >= self.names.get((league, team_id), ((0, ""),))[0]:
            self.names[league, team_id] = (ts, game), name, team_id
        for stat, (total, n) in sums.items():
            stat = short(stat, 64)
            if (not stat or type(n) is not int or n < 1 or type(total) not in (int, float) or not math.isfinite(total)
                    or abs(total) > 1e6):
                continue
            self.labels.setdefault(stat, stat.replace("_", " ").capitalize())
            cell = self.cells.setdefault((league, stat, "", team_id), [0., 0, array("I")])
            cell[0] += total
            cell[1] += n
            cell[2].append(game_id)
            self.team_samples += 1
        if len(self.labels) > MAX_LABELS or len(self.cells) > MAX_CELLS or self.team_samples > MAX_TEAM_SAMPLES:
            raise OverflowError("research summary budget")

    def finish(self):
        _check(self.deadline)
        unit = "map" if self.sport in MAP_SPORTS else "game"
        minimum = MIN_MAPS if unit == "map" else MIN_GAMES
        cohorts = defaultdict(list)
        for i, ((league, stat, role, other), (total, n, games)) in enumerate(self.cells.items()):
            if not i % 512:
                _check(self.deadline)
                if self.guard:
                    self.guard()
            if len(games) >= minimum and (ngames := len(set(games))) >= minimum:
                _, name, tid = self.names[league, other]
                cohorts[league, stat, role].append((round(total/n, 4), name, n, ngames, tid))
        defense = []
        for (league, stat, role), rows in sorted(cohorts.items()):
            _check(self.deadline)
            if len(rows) < MIN_TEAMS:
                continue
            rows.sort(key=lambda row: (-row[0], row[1], row[4]))
            # Unweighted mean of eligible team rates, to avoid overweighting busy schedules.
            avg = sum(row[0] for row in rows)/len(rows)
            last, rank = None, 0
            for i, (rate, name, n, games, tid) in enumerate(rows, 1):
                if self.guard and not len(defense) % 512:
                    self.guard()
                if last != rate:
                    last, rank = rate, i
                defense.append([name, stat, rate, n, games, round(avg, 4), rank, len(rows), role, league, tid])
        _check(self.deadline)
        return {"sport": self.sport, "at": int(self.at), "source": self.source, "days": 120, "unit": unit,
                "labels": self.labels, "players": [v[:9] for v in sorted(self.players.values(), key=lambda x: (-x[6],x[2],x[0]))],
                "defense": defense, "min_games": minimum, "min_teams": MIN_TEAMS}
