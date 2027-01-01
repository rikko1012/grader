"""One publication of split values for the same current Underdog skater.

This is a shortcut for splits.games(), not a second quote or identity reader.
The ordinary join and log builder still run. No disk lookups per player and no
old hit can seed the next file. All misses keep their usual turn.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import time

from gradecore import new_sports_protocol as protocol
from offer_contracts import new_sports_prices as wire, nhl_period
from . import forecast, member as m, nhl_board_pages as pages, nhl_position, nhl_refresh, splits
from .nhl_pp_facts import BAD, _publish, _raw


NAME = ".nhl-board-facts-v1.bin"
LIMIT, PER_ROW, COUNT = 1536 * 1024, 8192, 512
READER = hashlib.sha256(b"".join(
    Path(__file__).with_name(name + ".py").read_bytes() for name in
    ("identity", "settle", "member", "member_research", "nhl_board_pages", "nhl_refresh",
     "nhl_position", "nhl_board_facts")
)).hexdigest()
MARKETS = {("first_goal_scorer", "full_game"), ("power_play_points", "full_game"),
           ("shots_on_goal", "first_period")}
WINDOW = m.SNAPSHOT_MAX_AGE_S + m.QUOTE_MAX_AGE_S
MIXED = "SPORTS_NHL_BOARD_MIXED_1231"


def _version():
    return wire.digest(["ud-1", pages.VERSION, READER, m.VERSION, m.SCHEMA, forecast.VERSION,
                        forecast.ARTIFACT_SHA256, protocol.PROTOCOL, protocol.PROTOCOL_SHA256])


def _generation(directory):
    # A withdrawal, a disabled or interrupted writer, and an intervening
    # publication without proofs all invalidate the last file.
    result = []
    for name in (m.SNAPSHOT_NAME, nhl_refresh.NAME):
        f = (directory / name).stat()
        if not f.st_ino or not f.st_size:
            raise ValueError("missing publication")
        result.append([f.st_dev, f.st_ino, f.st_size, f.st_mtime_ns, f.st_ctime_ns])
    return result


def _pins(slate, paths, pid, *, capture):
    # A prefetch hint cannot seed a fact. Require both actual validated
    # reads. On reuse require the exact same DB, WAL and import corrections,
    # even if an individual player mark would still permit a full re-read.
    stamps = []
    for path in paths:
        active = slate.files.get(path)
        if not active or not active.source.stamp or not active.source.alive():
            return
        if pid not in active.slots or capture and pid not in active.validated:
            return
        stamp, mark, snapshot, frame = active.slots[pid]
        if snapshot != active.source.stamp or not 0 <= active.now - stamp < pages.LIFE:
            return
        stamps.append([stamp, mark, snapshot, active.origin, hashlib.sha256(frame).hexdigest()])
    return stamps


def _primary_prefix(slate, paths):
    # No additional reader, SQL, or change to the prime. Both existing
    # snapshots (including WAL and import corrections) must still match.
    if not slate.direct:
        return
    pins = []
    for path in paths:
        page = slate.files.get(path)
        if not page or not page.source.stamp or not page.source.alive():
            return
        pins.append([page.source.stamp, page.origin])
    return b"P" + wire.digest(pins).encode("ascii") + b" "


def _primary_pins(slate, paths, pid, at, *, saved=None):
    """Both files must have either an exhaustive primary read or their exact validated frame."""
    if not slate.direct or len(paths) != 2 or saved is not None and len(saved) != 2:
        return
    result = []
    framed = False
    for i, path in enumerate(paths):
        page = slate.files.get(path)
        if (not page or not page.source.stamp or not page.source.alive()
                or not 0 <= page.now - at < pages.LIFE):
            return
        marks = slate.history.nhl_board_marks.get(path, {})
        # A compressed page can be resident for just one of the two stores.
        # Recheck its actual frame and retain its earlier clock. A priming
        # hint alone cannot substitute for either an actual read or a pin.
        resident = pid not in page.direct if saved is None else saved[i] is None
        if resident:
            if framed or os.getenv(MIXED, "1") != "1":
                return
            if saved is None and (pid not in page.ready or pid not in page.validated):
                return
            pins = _pins(slate, (path,), pid, capture=saved is None)
            if not pins or pins[0][0] >= at:
                return
            mark = pins[0][1]
            if marks.get(pid, mark) != mark or page.source.marks.get(pid, mark) != mark:
                return
            result.extend(pins)
            framed = True
            continue
        if saved is None:
            count = page.direct.get(pid)
            if not count or pid not in marks or page.now != at:
                return
            view = slate.history.nhl_fact_source(path, slate.at)
            if (not view or view[3] is not page.source.con or not view[2]()
                    or view[1].get(pid) != page.cutoff or wire.digest(view[0]) != page.source.stamp):
                return
            mark = marks[pid]
        else:
            count, mark = 1, saved[i]
        total, last, observed = mark
        if (type(total) is not int or total < count or type(last) is not int or last < 1
                or wire.ts(observed) > at or marks.get(pid, mark) != mark
                or page.source.marks.get(pid, mark) != mark):
            return
        result.append([at, mark, page.source.stamp, page.origin, "primary"])
    return result


def _selected(row):
    o = row["offer"]
    return (o.get("platform") == wire.UD and (o.get("stat"), o.get("scope")) in MARKETS
            and set(row) == {"row_id", "offer", "no_forecast", "quote", "link"}
            and isinstance(row["link"], dict) and isinstance(row["quote"], dict)
            and set(row["link"]) == set(nhl_refresh.IDS) and o.get("variant") == "standard"
            and not row["quote"].get("missing_reason"))


def _pack(games):
    result = []
    for g in games:
        ctx = g.get("context") or {}
        if ctx.get("map_contexts"):
            raise ValueError("unexpected split context")
        result.append([g["event_id"], g["start"], g["opponent"], g["value"], g["known_at"], ctx.get("opponent_id")])
    return result


def _unpack(items, event, stat, cutoff):
    if not isinstance(items, list) or not 0 < len(items) <= 40:
        return
    games, seen, before = [], {event}, cutoff
    for eid, start, opponent, value, known, opp_id in items:
        when = wire.ts(start)
        if (not nhl_period.OFFICIAL.fullmatch(eid) or eid in seen or not when < before
                or not when < wire.ts(known) <= cutoff or not splits.whole(value) or value < 0
                or stat == "first_goal_scorer" and value not in (0, 1)
                or type(opponent) not in (str, int) or opp_id is not None and type(opp_id) not in (str, int)):
            return
        before = when
        seen.add(eid)
        games.append(dict(event_id=eid, start=start, opponent=opponent, value=value, known_at=known,
                          context={"opponent_id": opp_id}))
    return games


class Board:
    def __init__(self, directory, at, source):
        self.source, self.feed = source
        self.at, self.now = at, wire.ts(at)
        self.when = m._instant(at)
        self.used, self.out, self.saved = {}, {}, {}
        self.mixed = []
        self.has_primary = False
        self.free = LIMIT - 2048
        self.left = .25
        try:
            with (directory / NAME).open("rb") as f:
                check, raw = f.read(32), f.read(LIMIT)
            if len(raw) + 32 > LIMIT or hashlib.sha256(raw).digest() != check:
                return
            header, *lines = raw.split(b"\n", COUNT + 1)
            if len(header) > 1024 or len(lines) > COUNT:
                return
            version, generation, self.previous, source, quote = json.loads(header)
            if (version != _version() or source != self.source or generation != _generation(directory)
                    or not 0 <= self.now - source < m.SOURCE_MAX_AGE_S or self.feed["state"] != "ok"
                    or not 0 < self.now - self.previous < pages.LIFE - WINDOW
                    or not quote <= wire.ts(self.feed["at"])):
                return
            lookup = {}
            for line in lines:
                rid, encoded = line.split(b" ", 1)
                if len(line) > PER_ROW or rid in lookup or len(rid) != 26:
                    return
                self.has_primary |= encoded.startswith(b"P")
                lookup[rid] = encoded
            self.saved = {rid.decode("ascii"): raw for rid, raw in lookup.items()}
        except BAD:
            pass

    def turns(self, ordered, pending, siblings, slate, paths, end):
        start = time.monotonic()
        stop = min(end - .05, start + min(self.left, slate.left))
        if self.saved and all(slate.files.get(path) for path in paths):
            # Skip the prefix entirely after an unrelated source write.
            # These are hints only, lookup verifies the live pins and blobs.
            ready = set.intersection(*(
                {pid for pid, slot in page.slots.items() if slot[2] and slot[2] == page.source.stamp}
                for page in (slate.files[path] for path in paths)))
            primary = _primary_prefix(slate, paths) if self.has_primary else None
            mixed_enabled = os.getenv(MIXED, "1") == "1"
            extra = []
            for row in ordered:
                if (not ready and not primary) or time.monotonic() >= stop:
                    break
                encoded = self.saved.get(row.get("row_id"))
                if not encoded or not _selected(row):
                    continue
                if encoded.startswith(b"P"):
                    if not primary or not encoded.startswith(primary):
                        continue
                elif row["link"]["player_id"] not in ready:
                    continue
                # Do not skip a read needed by pending or position siblings.
                o = row["offer"]
                key = o["event_id"], o["player_id"]
                pid = row["link"]["player_id"]
                if (pid in pending.wait
                        or (os.getenv("SPORTS_NHL_PENDING_CARRY_0101", "1").strip().lower() not in ("0", "false", "off", "no")
                            and (pid in pending._stale or pid in pending._later))
                        or siblings and (key in siblings.wanted or key in siblings.first)):
                    continue
                if primary and encoded.startswith(primary + b"M"):
                    if mixed_enabled:
                        extra.append(row)
                    continue
                yield 0, row, "board"
            # All existing two-frame and two-primary hits get their usual turn first.
            for row in extra:
                if time.monotonic() >= stop:
                    break
                yield 0, row, "board"
            elapsed = time.monotonic() - start
            self.left -= elapsed
            slate.left -= elapsed
        self.saved.clear()
        for i, row in enumerate(ordered):
            if row.get("row_id") not in self.used:
                yield i, row, False

    def _bind(self, row, proof, players, events, proofs, pins):
        rid, o = row["row_id"], row["offer"]
        bare = m._bare_row("nhl", rid, o, self.when)
        if (not pins or not _selected(row) or not wire.valid(o) or rid != wire.rid(o)
                or any(bare[k] != row[k] for k in bare) or proof["checked_at"] != self.at
                or self.feed["state"] != "ok" or self.feed["at"] != o["observed_at"]
                or not m._offer_ok("nhl", wire.UD, o, self.when, {}) or not nhl_position._revision(o)
                or proof["role"] != {"C": "C", "D": "D", "RW": "R", "LW": "L"}.get(o["role"])
                or any(row["link"][k] != proof[k] or proofs.links.get((k, o[k])) != proof[k]
                       for k in nhl_refresh.IDS)
                or not nhl_position.unique_roster(o, proof, players, events)):
            return
        # Same official evidence, including *both* observation clocks. Only
        # the fresh quote observation and the time we rechecked may advance.
        return wire.digest([rid, {k: v for k, v in o.items() if k != "observed_at"},
                            {k: v for k, v in proof.items() if k != "checked_at"}, pins])

    def lookup(self, row, proof, players, events, proofs, slate, paths):
        try:
            rid = row["row_id"]
            encoded = self.saved[rid]
            if encoded.startswith(b"P"):
                prefix = _primary_prefix(slate, paths)
                if not prefix or not encoded.startswith(prefix):
                    return
                mixed = encoded.startswith(prefix + b"M")
                binding, stop, games, marks = json.loads(encoded[len(prefix) + int(mixed):])
                if not isinstance(marks, list) or marks.count(None) != int(mixed):
                    return
                pins = _primary_pins(slate, paths, proof["player_id"], self.previous, saved=marks)
            else:
                binding, stop, games = json.loads(encoded)
                pins = _pins(slate, paths, proof["player_id"], capture=False)
            key = self._bind(row, proof, players, events, proofs, pins)
            if not key:
                return
            checked = nhl_refresh.Proofs()
            checked.observe(row, proof, self.at)
            _, oldest, _ = checked.verified[rid]
            if (key != binding or not self.now + WINDOW < stop <= min(
                    self.previous + nhl_refresh.LIFE, min(self.source, oldest) + m.SOURCE_MAX_AGE_S,
                    *(stamp + pages.LIFE for stamp, *_ in pins))):
                return
            current = _unpack(games, proof["event_id"], row["offer"]["stat"], self.previous)
            if current:
                return current, stop
        except BAD:
            return

    def capture(self, row, proof, games, players, events, proofs, slate, paths):
        if (self.left <= 0 or slate.left <= 0
                or not self.mixed and (self.free <= 0 or len(self.out) >= COUNT)):
            return
        start = time.monotonic()
        try:
            rid = row["row_id"]
            if rid not in proofs.verified or rid in self.used or rid in self.out or not 0 < len(games) <= 40:
                return
            bare = {k: v for k, v in row.items() if k not in ("research_log", "meetings")}
            if not _selected(bare):
                return
            pins = _pins(slate, paths, proof["player_id"], capture=True)
            prefix = b""
            if not pins:
                pins = _primary_pins(slate, paths, proof["player_id"], self.now)
                if not pins:
                    return
                prefix = _primary_prefix(slate, paths)
                if not prefix:
                    return
            key = self._bind(bare, proof, players, events, proofs, pins)
            if not key:
                return
            stop = min(self.now + nhl_refresh.LIFE, min(self.source, proofs.verified[rid][1]) + m.SOURCE_MAX_AGE_S,
                       *(stamp + pages.LIFE for stamp, *_ in pins))
            if stop <= self.now + WINDOW:
                return
            items = _pack(games)
            entry = [key, stop, items]
            mixed = False
            if prefix:
                entry.append([p[1] if p[-1] == "primary" else None for p in pins])
                if None in entry[-1]:
                    mixed = True
                    prefix += b"M"
            line = rid.encode("ascii") + b" " + prefix + _raw(entry)
            if len(line) > PER_ROW or [g[:4] for g in items[:m.HISTORY_MAX]] != row["research_log"]["games"]:
                return
            # Mixed entries only use spare slots and bytes. Later ordinary
            # evidence can reclaim those slots within the same original cap.
            while not mixed and self.mixed and (len(line) >= self.free or len(self.out) >= COUNT):
                _, discarded = self.out.pop(self.mixed.pop())
                self.free += len(discarded) + 1
            if len(line) < self.free and len(self.out) < COUNT:
                self.out[rid] = (wire.digest(row), line)
                self.free -= len(line) + 1
                if mixed:
                    self.mixed.append(rid)
        except BAD:
            pass
        finally:
            elapsed = time.monotonic() - start
            self.left -= elapsed
            slate.left -= elapsed

    def save(self, directory, doc, records):
        # This runs after read-back. Only records accepted by the independent
        # full proof writer in this publication can enter the next file.
        try:
            if (not self.out or doc["built_at"] != self.at or doc["sport"] != "nhl"
                    or doc["version"] != m.VERSION or doc["schema"] != m.SCHEMA
                    or doc["model"] != {"version": forecast.VERSION, "artifact_sha256": forecast.ARTIFACT_SHA256}
                    or doc["protocol"] != {"id": protocol.PROTOCOL, "sha256": protocol.PROTOCOL_SHA256}
                    or doc["feeds"][wire.UD] != self.feed
                    or doc["source"]["last_success"] != datetime.fromtimestamp(self.source, timezone.utc).isoformat()
                    or shutil.disk_usage(directory).free < 512 * 1024 * 1024):
                return
            header = _raw([_version(), _generation(directory), self.now, self.source, wire.ts(self.feed["at"])])
            lines = [header]
            for row in doc["rows"]:
                rid = row.get("row_id")
                if rid in self.out and rid in records and rid not in self.used:
                    digest, line = self.out.pop(rid)
                    # The projection joins the row after its facts were captured. It is made from them and is never saved here.
                    same = wire.digest({k: v for k, v in row.items() if k != "sport_forecast"}) == digest
                    if records[rid][6].get("verified_splits") is True and same:
                        lines.append(line)
            if len(lines) > 1 and len(header) <= 1024:
                _publish(directory / NAME, b"\n".join(lines))
        except BAD:
            pass
