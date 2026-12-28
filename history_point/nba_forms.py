"""Precompute exact NBA box histories for later full-game PrizePicks lines.

There are no offers, prices or grades here. A player binding alone is never a
license to show a result. The next listing must match the same native game,
athlete and start, and its own stat must have enough completed observations.
"""

import hashlib
import json
import os
import time
from collections import defaultdict
from datetime import UTC, datetime

from . import estimate

PARTS = {
    "pa": ("points", "assists"),
    "pr": ("points", "rebounds"),
    "ra": ("rebounds", "assists"),
    "pra": ("points", "rebounds", "assists"),
    "threes": ("threes",),
    "points": ("points",),
    "assists": ("assists",),
    "rebounds": ("rebounds",),
}
# PrizePicks can publish these after the final-box worker has already run.
# Keep the older markets first when the optional payload is close to full.
EXTRA = {
    "stocks": ("blocks", "steals"),
    "turnovers": ("turnovers",),
    "blocks": ("blocks",),
    "steals": ("steals",),
}
MAX_PLAYERS = 256
MAX_BYTES = 800_000
MILESTONES = {
    "pp_a8a21b1a15eddda6": ("Double-Double", "double_double", 2),
    "pp_81edc39ed44cc71a": ("Triple-Double", "triple_double", 3),
}


def form_probability(stat, hits, n):
    """Display-only binary form. Never a wager, a payout or a count forecast."""
    # Keep the existing double-double rule. Rare triple-doubles use half a
    # hit and half a miss to avoid both absolute certainty and a four-hit prior.
    spec = MILESTONES.get(stat)
    if (not spec or type(hits) is not int or type(n) is not int or not 5 <= n <= 20
            or not 0 <= hits <= n or 2*hits == n):
        return None
    weight = .5 if spec[2] == 3 else 4
    return round((hits + weight) / (n + 2 * weight), 6)


def _milestone(row):
    """Exact current PP over-only full-game contract. No player-only joins."""
    if (row[8] not in MILESTONES or row[9] != MILESTONES[row[8]][0]
            or row[14] or row[10] != "full_game" or row[5] == row[6] or row[5] == "LA"
            or row[11] != 0.5 or row[12] is not True or row[13] is not None
            or not all(isinstance(s, str) and s and len(s) <= 160 for s in row[2:8])
            or not all(s.isascii() and s.isdigit() and len(s) <= 20 for s in row[2:4])):
        return
    return tuple(row[1:8])


def enabled():
    return os.environ.get("SPORTS_NBA_LATE_FORM", "1").strip().lower() in ("1", "on", "true", "yes")


def _identity(row):
    if (
        row[14]
        or row[10] != "full_game"
        or (row[8] not in PARTS and row[8] not in EXTRA)
        or row[5] == row[6]
        or not all(isinstance(s, str) and s and len(s) <= 160 for s in row[2:8])
    ):
        return None
    return tuple(row[1:8])


def _encode(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def _key(identity, stat):
    return hashlib.sha256(_encode(["nba", "prizepicks", "full_game", identity, stat])).hexdigest()[:32]


def _checksum(key, at, item):
    return hashlib.sha256(_encode([key, at, item])).hexdigest()


def lookup(proof, row, now, *, milestone=False):
    forms = proof.get("nba_milestones" if milestone else "nba_forms")
    if not isinstance(forms, dict) or not forms or not enabled():
        return
    identity = _milestone(row) if milestone else _identity(row)
    if (
        identity
        and proof.get("league") == "nba"
        and proof.get("v") == 1
        and type(proof.get("at")) in (int, float)
        and 0 <= now - proof["at"] < 2400
        and row[1] > now
    ):
        key = _key(identity, row[8])
        value = forms.get(key)
        if isinstance(value, list) and len(value) == 2:
            digest, item = value
            try:
                if digest == _checksum(key, proof["at"], item):
                    if milestone and (
                        not isinstance(item, list) or len(item) != 3 or item[2] is not None
                        or not isinstance(item[1], list) or not 3 <= len(item[1]) <= 20
                        or any(not isinstance(g, list) or len(g) != 3 or type(g[2]) is not int
                               or g[2] not in (0, 1) for g in item[1])
                    ):
                        return
                    return item
            except (ValueError, TypeError, RecursionError):
                return


class Pregame:
    """Only active native full-game requests. A retained request cannot seed more forms."""

    def __init__(self, rows, binding):
        groups = defaultdict(dict)
        names = defaultdict(set)
        ids = defaultdict(set)
        proposed = set()
        for row in rows:
            if identity := _milestone(row):
                proposed.add((identity, row[8]))
            identity = _identity(row)
            if identity is None:
                continue
            native = identity[1:3]
            names[identity[0], *identity[3:]].add(native)
            ids[native].add(identity)
            groups[identity][row[8]] = binding("nba", row)
        self.requests = {}
        if len(groups) <= MAX_PLAYERS:
            for identity, markets in sorted(groups.items()):
                if len(ids[identity[1:3]]) == len(names[identity[0], *identity[3:]]) == 1:
                    self.requests[identity] = markets
        self.histories = {}
        # A binary market must never seed a player, select between identities,
        # displace an ordinary request or create another database read.
        self.milestones = sorted((i, stat) for i, stat in proposed if i in self.requests)

    def token(self):
        if not self.requests:
            return b""
        keys = [(k, sorted(markets)) for k, markets in self.requests.items()]
        if self.milestones:
            keys.append(("milestones-1", self.milestones))
        return b"nba-forms-2|" + hashlib.sha256(_encode(keys)).digest()

    def bind(self, proof):
        for markets in self.requests.values():
            for key in markets.values():
                if key in proof:
                    self.histories.setdefault(proof[key], [])

    def observe(self, pid, event, start, opponent, box):
        history = self.histories.get(pid)
        if history is not None:
            history.append((event, start, opponent, box))

    def append(self, document, series, at, limit, deadline):
        """Serialize last. Under size or time pressure keep the whole regular document."""
        before = datetime.fromtimestamp(at, UTC).isoformat()
        forms = {}
        supplementary = []
        for identity, markets in self.requests.items():
            if time.monotonic() >= deadline:
                return document
            players = {series[key][0] for key in markets.values() if key in series}
            if len(players) != 1:
                continue
            pid = next(iter(players))
            history = self.histories.get(pid, ())
            if len(history) < 3:
                continue
            for stat, parts in (PARTS | EXTRA).items():
                if stat in markets:
                    continue
                samples = []
                details = []
                for eid, start, opp, box in history:
                    # The canonical box parser already made the per-game sum.
                    # A missing component is never a zero or a different period.
                    if stat not in box or not all(_count(box.get(c)) for c in parts):
                        continue
                    value = box[stat]
                    if value != sum(box[c] for c in parts):
                        continue
                    samples.append((eid, start, value))
                    details.append([start[:10], opp, value])
                    if len(samples) == 20:
                        break
                point = estimate(samples, "upcoming:" + identity[1], before=before)
                if point:
                    key = _key(identity, stat)
                    item = [pid, details, point]
                    value = [_checksum(key, at, item), item]
                    if stat in EXTRA:
                        supplementary.append((key, value))
                    else:
                        forms[key] = value
        if not forms and not supplementary:
            return document
        budget = min(MAX_BYTES, limit - len(document))
        end = b',"nba_forms":' + _encode(forms)
        if len(end) > budget or time.monotonic() >= deadline:
            return document
        # Serialize each optional item once. An incomplete list must never
        # truncate a player's games or displace the ordinary payload.
        chunks = [end[:-1]]
        used, comma = len(end), bool(forms)
        for key, value in supplementary:
            if used >= budget or time.monotonic() >= deadline:
                break
            item = (b"," if comma else b"") + _encode({key: value})[1:-1]
            if used + len(item) <= budget:
                chunks.append(item)
                used += len(item)
                comma = True
        if not comma or time.monotonic() >= deadline:
            return document
        return document[:-1] + b"".join(chunks) + b"}}"

    def append_milestones(self, document, series, at, limit, deadline):
        """Use already bound final boxes, after all previous wire allocations."""
        if not self.milestones or len(self.milestones) > MAX_PLAYERS or len(document) >= limit:
            return document
        fields = ("points", "rebounds", "assists", "steals", "blocks")
        forms = {}
        for identity, stat in self.milestones:
            if time.monotonic() >= deadline:
                return document
            players = {series[k][0] for k in self.requests[identity].values() if k in series}
            if len(players) != 1 or identity[0] <= at:
                continue
            pid, = players
            history = self.histories.get(pid, ())[:20]
            if len(history) < 3 or len({g[0] for g in history}) != len(history):
                continue
            _, field, required = MILESTONES[stat]
            games = []
            for _, start, opp, box in history:
                # Require the canonical box value and every component. Do not
                # skip an incomplete appearance or turn missing stats into zero.
                value = box.get(field)
                if (type(value) is not int or not all(_count(box.get(c)) for c in fields)
                        or value != int(sum(box[c] >= 10 for c in fields) >= required)):
                    break
                games.append([start[:10], opp, value])
            else:
                key = _key(identity, stat)
                item = [pid, games, None]
                forms[key] = [_checksum(key, at, item), item]
        if not forms:
            return document
        tail = b',"nba_milestones":' + _encode(forms) + b"}"
        if len(tail) <= min(160_000, limit - len(document)) and time.monotonic() < deadline:
            return document[:-1] + tail
        return document


def _count(n):
    return type(n) in (int, float) and 0 <= n <= 1000 and int(n) == n
