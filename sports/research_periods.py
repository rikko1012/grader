"""Disposable, exact-input memo for verified period observations.

Production research can hit its deadline halfway through reading a season.
Keep only completed games in this local, bounded cache. The usual all-or-
nothing research output is still the only file a member request can read.
"""

import base64
import hashlib
import json
import os
from pathlib import Path
import zlib

from history_point import fantasy, offer_stats
from . import listed_stats, nba_observed
from .games import store


MAX_BYTES = 6_000_000
MAX_ITEMS = 1800
MAX_GAME = 160_000


def _version():
    try:
        digest = hashlib.sha256(b"periods-1")
        for source in (listed_stats.__file__, store.__file__, nba_observed.__file__, offer_stats.__file__, fantasy.__file__):
            digest.update(Path(source).read_bytes())
        return digest.digest()
    except (OSError, TypeError):
        return None


class Packed:
    """Use the exact bytes that were fingerprinted, even during a correction."""

    def __init__(self, row):
        self.row = row

    def one(self, sql, args):
        return self.row


class Summaries:
    def __init__(self, root, league):
        self.path = root / ("listed-" + league + "-periods.v1")
        self.version = _version() if os.environ.get("SPORTS_PERIOD_SUMMARIES_1213", "1").strip().lower() in (
            "1", "on", "true", "yes"
        ) else None
        self.league = league
        self.data = {}
        self.changed = False
        self.size = 0
        self.hits = self.added = 0

    def __enter__(self):
        if self.version:
            try:
                if self.path.stat().st_size <= MAX_BYTES:
                    with self.path.open("rb") as src:
                        for row in src:
                            key, _, payload = row.rstrip(b"\n").partition(b" ")
                            if len(key) != 64 or not payload or key in self.data:
                                continue
                            if len(self.data) == MAX_ITEMS or self.size + len(row) > MAX_BYTES:
                                break
                            self.data[key] = payload
                            self.size += len(key) + len(payload) + 2
            except OSError:
                pass
        return self

    def __exit__(self, *exc):
        if not self.changed:
            return
        tmp = self.path.with_suffix(".part")
        try:
            with tmp.open("wb") as dst:
                for key, payload in self.data.items():
                    dst.write(key + b" " + payload + b"\n")
            os.replace(tmp, self.path)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def get(self, db, eid, n, boxes, starters):
        if not self.version:
            return None, db, None
        row = db.one("SELECT cols, data FROM sports_game_plays_z WHERE league = ? AND event_id = ?",
                     (self.league, eid))
        if not row or not isinstance(row["data"], str):
            return None, db, None
        packed = Packed(row)
        meta = json.dumps(
            [self.league, eid, n, boxes, sorted(starters), row["cols"]], separators=(",", ":"), sort_keys=True
        ).encode()
        digest = hashlib.sha256(self.version + meta)
        digest.update(row["data"].encode())
        key = digest.hexdigest().encode()
        payload = self.data.pop(key, None)
        if payload is None:
            return key, packed, None
        try:
            value = base64.b64decode(payload, validate=True)
            if hashlib.sha256(key + value[32:]).digest() == value[:32]:
                decoder = zlib.decompressobj()
                result = decoder.decompress(value[32:], MAX_GAME + 1)
                if decoder.eof and not decoder.unused_data and len(result) <= MAX_GAME:
                    got = json.loads(result)
                    if isinstance(got, dict) and all(i in boxes for i in got):
                        self.data[key] = payload
                        self.hits += 1
                        return key, packed, got
        except (zlib.error, ValueError, RecursionError):
            pass
        self.size -= len(key) + len(payload) + 2
        return key, packed, None

    def put(self, key, values):
        if key is None or key in self.data:
            return
        body = json.dumps(values, separators=(",", ":")).encode()
        if len(body) > MAX_GAME:
            return
        blob = zlib.compress(body, 1)
        payload = base64.b64encode(hashlib.sha256(key + blob).digest() + blob)
        n = len(key) + len(payload) + 2
        if n > MAX_BYTES:
            return
        while self.data and (len(self.data) >= MAX_ITEMS or self.size + n > MAX_BYTES):
            old = next(iter(self.data))
            self.size -= len(old) + len(self.data.pop(old)) + 2
        self.data[key] = payload
        self.size += n
        self.added += 1
        self.changed = True
