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


def lookup(proof, row, now):
    forms = proof.get("nba_forms")
    if not isinstance(forms, dict) or not forms or not enabled():
        return
    identity = _identity(row)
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
                    return item
            except (ValueError, TypeError, RecursionError):
                return


class Pregame:
    """Only active native full-game requests. A retained request cannot seed more forms."""

    def __init__(self, rows, binding):
        groups = defaultdict(dict)
        names = defaultdict(set)
        ids = defaultdict(set)
        for row in rows:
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

    def token(self):
        if not self.requests:
            return b""
        keys = [(k, sorted(markets)) for k, markets in self.requests.items()]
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


def _count(n):
    return type(n) in (int, float) and 0 <= n <= 1000 and int(n) == n
