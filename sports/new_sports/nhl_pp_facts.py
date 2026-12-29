"""Completed NHL game observations for the background PrizePicks detail pass.

Remember only counts from an exhaustive terminal source selection. We still
open a new pinned snapshot, resolve the live catalog and check the exact
offer every pass. No quote, projection, price, decision, session or current
period proof is copied. A miss uses the ordinary reader.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

from offer_contracts import new_sports_prices as wire
from . import nhl_sources, store

LIMIT = 1_600_000
MAX_ROWS = 1400
NAME = ".nhl-pp-game-values-v1.bin"
FULL = frozenset(("goals", "assists", "points", "shots_on_goal", "power_play_points",
                  "blocked_shots", "hits", "plus_minus"))
BAD = (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, RecursionError,
       OSError, sqlite3.Error, RuntimeError)


def _raw(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode("ascii")


def _source(view):
    return wire.digest(view[0]) if view else None


class Facts:
    first_reads = False     # nhl_pp_keep.Kept: every line that needs no read goes before the lines that do

    def __init__(self, directory, history, at):
        self.path = directory / NAME
        self.db = directory / "history.db"
        self.split = directory / "splits" / "history.db"
        self.read = history.nhl_fact_source
        self.at = at
        self.cutoff = store._instant(at)
        self.ready = {}
        self.hits = 0
        self.first = 0
        try:
            self._load()
        except BAD:
            self.ready.clear()

    def _load(self):
        # Byte cap before parsing. Keep untouched lines encoded. Decode at
        # most one player's games per look-up, with no second board in RAM.
        with self.path.open("rb") as f:
            checksum, blob = f.read(32), f.read(LIMIT)
        if len(blob) + 32 > LIMIT or checksum != hashlib.sha256(blob).digest():
            return
        header, *lines = blob.splitlines()
        checked, seen, base, detail = json.loads(header)
        if not (0 <= wire.ts(self.at) - wire.ts(checked) < wire.LIFE and 0 < len(lines) <= MAX_ROWS):
            return
        main = self.read(self.db, self.at, pin=True)
        if not base or base != _source(main):
            return
        split = self.read(self.split, self.at, pin=True) if detail else None
        splits = split and detail == _source(split)
        self.pinned = main[2], split[2] if splits else None
        self.seen = wire.ts(seen)
        for line in lines:
            key, kind, games = line.split(b" ", 2)
            if len(key) != 32 or not 0 < len(games) <= 2800 or kind not in (b"0", b"1"):
                raise ValueError("invalid fact row")
            if kind == b"0" or splits:
                self.ready[key.decode("ascii")] = (kind == b"1", games)

    def lookup(self, row, proof, detail, warm, *, preview=False):
        # Called only AFTER ordinary identity, role, lock and scope checks.
        # A complete game's numeric value can be used at a later time only
        # if both source files and every price term are unchanged.
        o = row["offer"]
        key = row.get("_ladder_key")
        if (not key or "forecast" in row or o["platform"] != wire.PP or o["sport"] != "nhl"
                or o["scope"] not in ("full_game", "first_period")
                or (o["scope"] == "full_game" and o["stat"] not in FULL)
                or o["scope"] == "first_period" and not detail
                or proof.get("source") != "nhl" or proof.get("resolved") is not True
                or wire.ts(proof["source_start"]) != wire.ts(o["start"]) or proof.get("checked_at") != self.at):
            return
        binding = wire.digest([proof[k] for k in ("event_id", "player_id", "role", "team_id",
                                                 "opponent_id", "source_start")])
        row["_game_binding"] = binding, detail
        if warm:
            return
        entry = self.ready.get(key)
        if not entry or entry[0] != detail:
            return
        try:
            # Interrupted transactions must take the authoritative fallback.
            if not self.pinned[0]() or (detail and not self.pinned[1]()):
                return
            card = self._games(entry, o, proof, binding, detail, key)
            if not card:
                return
            if not preview:
                self.hits += 1
                self.first += o["scope"] == "first_period"
                row["_games_matched"] = True
            return card
        except BAD:
            return

    def _games(self, entry, o, proof, binding, detail, key):
        if not self.seen <= wire.ts(o["observed_at"]) < self.seen + wire.LIFE:
            return
        previous, games = json.loads(entry[1])
        if previous != binding or not isinstance(games, list) or not 0 < len(games) <= 20:
            return
        card = []
        prev = wire.ts(self.at)
        ids = {proof["event_id"]}
        for eid, start, opponent, count in games:
            if (not eid.startswith("nhl:nhl:") or eid in ids or wire.ts(start) >= prev
                    or type(count) not in (int, float) or not -1000 <= count <= 1000):
                return
            prev = wire.ts(start)
            ids.add(eid)
            card.append(dict(event_id=eid, start=start, opponent=opponent, value=count))
        return card

    def detach(self):
        # Filesystem writes happen outside both pinned read transactions.
        self.main = (self.read(self.db, self.at) or ())[:2]
        self.detail = (self.read(self.split, self.at) or ())[:2]
        self.ready.clear()
        self.read = self.pinned = None

    def save(self, rows):
        # Save only the current slate. Recheck both pinned generations at
        # the write boundary. Never keep an interrupted read or future input.
        main, split = self.main, self.detail
        if not main or nhl_sources.start(self.db) != main[0]:
            retire(self.path.parent)
            return 0
        if split and nhl_sources.start(self.split) != split[0]:
            split = None
        seen = rows[0]["offer"]["observed_at"]
        data = bytearray(_raw([self.at, seen, _source(main), _source(split)]) + b"\n")
        kept = 0
        for row in rows:
            record = row.get("research_log")
            if not record or "_game_binding" not in row or row["offer"]["observed_at"] != seen:
                continue
            binding, detail = row["_game_binding"]
            if detail and not split:
                continue
            pid = record["player_id"]
            if (not row.get("_games_matched") and
                    (main[1].get(pid) != self.cutoff or (detail and split[1].get(pid) != self.cutoff))):
                continue
            encoded = _raw([binding, record["games"]])
            if len(encoded) > 2800:
                continue
            line = row["_ladder_key"].encode("ascii") + (b" 1 " if detail else b" 0 ") + encoded + b"\n"
            if len(data) + len(line) + 32 > LIMIT or kept >= MAX_ROWS:
                break
            data.extend(line)
            kept += 1
        if not kept:
            retire(self.path.parent)
            return 0
        if shutil.disk_usage(self.path.parent).free < 512 * 1024 * 1024:
            return 0
        _publish(self.path, data)
        return kept


def _publish(path, data):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".pp-games-", delete=False) as f:
            tmp = Path(f.name)
            f.write(hashlib.sha256(data).digest())
            f.write(data)
        os.replace(tmp, path)
    finally:
        if tmp and tmp.exists():
            tmp.unlink()


def retire(directory):
    """A confirmed withdrawal breaks continuity, even on a completely empty slate."""
    try:
        path = directory / NAME
        if path.is_file() and path.stat().st_size > 32:
            _publish(path, b"")
    except BAD:
        pass
