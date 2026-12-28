"""Materialize final CFB game values on a pinned, unmodified source.

Only the large, optional PrizePicks pass uses this file. A value is eligible
only after seeing EVERY source revision for the player and proving no future
observation, game start or import could change the selected rows. Both stores
must match for a split. Never store a quote, forecast, point estimate or grade.
"""
import hashlib
from functools import lru_cache
import json
from pathlib import Path
import shutil
import time

from offer_contracts import new_sports_prices as wire, pp_final
from . import nhl_sources, store
from .nhl_pp_facts import BAD, _publish, _raw

NAME = ".cfb-pp-games-v1.bin"
LIMIT = 1_048_576
MAX_LINES = 1400
MAX_LINE = 2800


@lru_cache(maxsize=1)
def _version():
    # A changed scoring rule or selection policy must read the original rows.
    names = ("splits", "research", "store", "nhl_sources", "nhl_window", "member_research", "cfb_pp_facts")
    version = hashlib.sha256()
    for name in names:
        version.update(Path(__file__).with_name(name + ".py").read_bytes())
    version.update(Path(pp_final.__file__).read_bytes())
    return version.hexdigest()


def _signature(source):
    return wire.digest(source[0]) if source else None


def retire(directory):
    try:
        path = directory / NAME
        if path.is_file() and path.stat().st_size > 32:
            _publish(path, b"")
    except BAD:
        pass


class Games:
    def __init__(self, directory, history, at, end):
        self.path = directory / NAME
        self.db = directory / "history.db"
        self.splits = directory / "splits" / "history.db"
        self.at, self.end = at, end
        self.cutoff = store._instant(at)
        self.version = _version()
        self.ready = {}
        self.hits = 0
        self.main = history.cfb_fact_source(self.db, at)
        self.detail = history.cfb_fact_source(self.splits, at) if self.main and self.splits.is_file() else None
        if self.main:
            try:
                self._load()
            except BAD:
                self.ready.clear()

    def _load(self):
        with self.path.open("rb") as f:
            checksum, blob = f.read(32), f.read(LIMIT)
        if len(blob) + 32 > LIMIT or checksum != hashlib.sha256(blob).digest():
            return
        head, *lines = blob.splitlines()
        version, at, seen, main, detail = json.loads(head)
        if (version != self.version or not 0 < len(lines) <= MAX_LINES
                or not 0 <= wire.ts(self.at) - wire.ts(at) < wire.LIFE
                or not 0 <= wire.ts(at) - wire.ts(seen) < wire.LIFE or main != _signature(self.main)):
            return
        split_ok = detail and detail == _signature(self.detail)
        self.seen = wire.ts(seen)
        for line in lines:
            key, scope, raw = line.split(b" ", 2)
            if len(key) != 32 or scope not in (b"0", b"1") or not 0 < len(raw) <= MAX_LINE:
                raise ValueError("invalid game entry")
            if scope == b"0" or split_ok:
                self.ready[key.decode("ascii")] = raw

    def lookup(self, row, proof, detail, warm):
        # The caller has already re-resolved this offer on the current calendar
        # and roster, including the scorer role and every optional market guard.
        o = row["offer"]
        if (not self.main or warm or "forecast" in row or not row.get("_ladder_key")
                or o["sport"] != "cfb" or o["platform"] != wire.PP or o["variant"] not in ("goblin", "demon")
                or o["scope"] not in ("full_game", "first_half") or (o["scope"] == "first_half" and not detail)
                or proof.get("source") != "espn" or proof.get("checked_at") != self.at
                or not o.get("role") or proof.get("role") != o["role"] or proof["source_start"] != o["start"]
                or not self.main[2]() or (detail and not (self.detail and self.detail[2]()))):
            return
        key = wire.digest([row["_ladder_key"], row.get("source_lock"), detail, proof["player_id"], proof["event_id"],
                           proof["team_id"], proof["opponent_id"], proof["role"], proof["source_start"]])
        row["_cfb_games"] = key, detail
        raw = self.ready.get(key)
        if not raw:
            return
        try:
            if not self.seen <= wire.ts(o["observed_at"]) < self.seen + wire.LIFE:
                return
            rows = json.loads(raw)
            if not isinstance(rows, list) or not 0 < len(rows) <= 20:
                return
            games, seen, before = [], {proof["event_id"]}, wire.ts(self.at)
            for eid, start, opponent, value in rows:
                when = wire.ts(start)
                if (not pp_final.source_id("cfb", eid) or eid in seen or when >= before or not wire.number(value)
                        or not isinstance(opponent, str) or not opponent):
                    return
                seen.add(eid)
                before = when
                games.append(dict(event_id=eid, start=start, opponent=opponent, value=value))
            row["_cfb_hit"] = True
            self.hits += 1
            return games
        except BAD:
            return

    def detach(self):
        # Never hold an open reader across a filesystem write.
        self.main = self.main[:2] if self.main and self.main[2]() else None
        self.detail = self.detail[:2] if self.detail and self.detail[2]() else None
        self.ready.clear()

    def save(self, rows):
        if not self.main or time.monotonic() >= self.end:
            return 0
        seen = rows[0]["offer"]["observed_at"]
        out = bytearray(_raw([self.version, self.at, seen, _signature(self.main), _signature(self.detail)]) + b"\n")
        kept = 0
        for row in rows:
            if time.monotonic() >= self.end:
                return 0
            log = row.get("research_log")
            if not log or "_cfb_games" not in row or row["offer"]["observed_at"] != seen:
                continue
            key, detail = row["_cfb_games"]
            if detail and not self.detail:
                continue
            pid = log["player_id"]
            if not row.get("_cfb_hit") and (self.main[1].get(pid) != self.cutoff or
                                             (detail and self.detail[1].get(pid) != self.cutoff)):
                continue
            raw = _raw(log["games"])
            if len(raw) > MAX_LINE:
                continue
            line = key.encode("ascii") + (b" 1 " if detail else b" 0 ") + raw + b"\n"
            if len(out) + len(line) + 32 > LIMIT or kept == MAX_LINES:
                break
            out.extend(line)
            kept += 1
        if not kept:
            retire(self.path.parent)
            return 0
        if (shutil.disk_usage(self.path.parent).free < 512 * 1024 * 1024
                or nhl_sources.start(self.db, sport="cfb") != self.main[0]
                or (self.detail and nhl_sources.start(self.splits, sport="cfb") != self.detail[0])
                or time.monotonic() >= self.end):
            return 0
        _publish(self.path, out)
        return kept
