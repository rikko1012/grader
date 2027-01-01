"""Keep a skater's finished games for his PrizePicks lines as long as HIS stored rows are the same ones.

nhl_pp_facts compares the two whole history files. On the live service that lost games from reading to reading:
 * the collector writes a coverage row for every box it reads again, new result or not, and each delivery from GitHub touches
   the split file: every saved game of every skater was dropped, and one pass (3 s) cannot read them all again;
 * a skater with more than 256 stored split rows (about four versions of every game) is read past the packed window, which is
   the only place that marked a history complete: his first-period, shots and power-play lines were never saved at all;
 * a commit during a pass emptied the file, and 300 s between two passes did too.

Here the pinned read counts one skater's rows through the index (count, newest row id, newest observation). The same three
numbers = the same rows, in the same append-only table. New rows are looked at one by one: a row for one of the listed
games, or for any game that could enter the list, or a row that is gone, drops the line to the ordinary reader. Every offer
still resolves its own skater, team, role, event and start in this pass, exactly as before, and only then may use a value.
No quote, projection, grade or period proof is stored. A game without a value for a market stays absent, never zero.

SPORTS_NHL_PP_KEEP_1227 ("1" by default). "0" = nhl_pp_facts alone.
SPORTS_NHL_PP_KEEP_R15_1231 ("1" by default). "0" requires this reader's exact version.
SPORTS_NHL_PP_FINISH_1229 ("1" by default). "0" = original three-second pass.
SPORTS_NHL_PP_MIXED_1229 ("1" by default). "0" disables only the bounded large-slate finish.
SPORTS_NHL_PP_SEAL_1229 ("1" by default). "0" ends optional period sealing at the ordinary deadline.
SPORTS_NHL_PP_MIDDLE_1230 ("1" by default). "0" disables the finish for mixed boards that fit only without price bytes.
SPORTS_NHL_PP_PERIOD_FRAMES_1230 ("1" by default). "0" charges each period offer a separate turn on those boards.
SPORTS_NHL_PP_ROOMY_1230 ("1" by default). "0" keeps the original early exit when all estimates fit with their prices.
SPORTS_NHL_PP_EARLY_1230 ("1" by default). "0" requires a period hit before the optional period finish.
SPORTS_NHL_PP_DUE_1231 ("1" by default). "0" leaves unchecked lines to full payload reads.
SPORTS_NHL_PP_COMMITTED_DUE_1231 ("1" by default). "0" excludes stamped box files from that check.
SPORTS_NHL_PP_WORKER_DUE_1231 ("1" by default). "0" restores the old worker tail limit and spare-turn behavior.
SPORTS_NHL_PP_COLD_DUE_1231 ("1" by default). "0" leaves larger unchecked tails to ordinary payload reads.
SPORTS_NHL_PP_MARKS_1231 ("1" by default). "0" checks unstamped box indexes one skater at a time.
SPORTS_NHL_PP_DETACH_1231 ("1" by default). "0" leaves the original quarter-second mark window.
SPORTS_NHL_PP_SPLIT_MARKS_1231 ("1" by default). "0" checks changed split indexes one skater at a time.
SPORTS_NHL_PP_TIGHT_SPLITS_1231 ("1" by default). "0" keeps split groups exclusive to the spare worker.
SPORTS_NHL_PP_SIBLING_MARKS_0101 ("1" by default). "0" repeats index checks on unchanged skater files.
"""
from collections import deque
from functools import lru_cache
from itertools import groupby, islice
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

from offer_contracts import new_sports_prices as wire
from .nhl_pp_facts import BAD, Facts, LIMIT, _publish, _raw, retire

# The file stores a short version. Pin the full destination digest for any exception.
_READER = hashlib.sha256(b"".join((Path(__file__).parent / (n + ".py")).read_bytes() for n in (
    "splits", "nhl_first_period", "research", "store", "nhl_window", "nhl_sources"))).hexdigest()
VERSION = "keep-1-" + _READER[:12]
LIFE = 1800              # between two passes. The rows themselves are compared every time a file changed.
MAX_LINES = wire.MAX_GROUPS + wire.MAX_PERIOD_GROUPS
TAIL = .25               # seconds after the last line of a pass to note which rows were read
MAX_PLAYER = 8192        # bytes of one skater's saved games
SHOWN = 20               # the reader's own limit: an older game cannot enter a full list
IMPORTS = 8192           # newest import stamps to compare with this pass's clock
MARK_GROUP = 16          # skater frames, not offers. Never cross a file-stamp boundary.
_MARK = ("COUNT(*),MAX(rowid),MAX(observed) FROM observations INDEXED BY revision_latest "
         "WHERE sport='nhl' AND player=")


def enabled():
    return os.getenv("SPORTS_NHL_PP_KEEP_1227", "1") == "1"


def _compatible(version):
    # 7f1215c1a -> b5be6f99d: only same-pass scheduling hints after a
    # cancelled primary query changed. Never inherit this exception on a
    # later reader. The normal pins, timestamps, marks and offer checks follow.
    return version == VERSION or (
        version == "keep-1-078ef5c267e0" and VERSION == "keep-1-e4185c552845"
        and _READER == "e4185c55284577b0794296aeaff5a1a9f876be90f890954020bf92590e87c268"
        and sys.platform == "linux" and os.getenv("SPORTS_NHL_PP_KEEP_R15_1231", "1") == "1"
    )


class Source:
    """One pinned history file. Index reads only: no page with a result is opened, nothing is decided by a name."""

    def __init__(self, view, cutoff):
        self.stamp = wire.digest(view[0]) if view[0] is not None else None
        self.alive, self.con = view[2], view[3]
        self.cutoff = cutoff
        self.marks, self.done, self.known = {}, {}, {}
        self.settled = None

    def _one(self, sql, *args):
        if not self.alive():
            raise sqlite3.OperationalError("the pinned read has ended")
        return self.con.execute(sql, args).fetchone()

    def mark(self, pid):
        if pid not in self.marks:
            found = self._one("SELECT " + _MARK + "?", pid)
            self.marks[pid] = list(found) if found[0] else None
        return self.marks[pid]

    def remember(self, pid, mark):
        # Only a previously checked sibling on this same file. complete()
        # still tests this read's cutoff, including imports and overflow.
        if (pid not in self.marks and isinstance(mark, list) and len(mark) == 3
                and type(mark[0]) is int and type(mark[1]) is int and 0 < mark[0] <= mark[1]
                and isinstance(mark[2], str) and mark[2] and mark[2] <= self.cutoff and self.alive()):
            try:
                if wire.ts(mark[2]) <= wire.ts(self.cutoff):
                    self.marks[pid] = mark
            except BAD:
                pass  # A malformed saved mark still needs the ordinary query.

    def prime_marks(self, players, stop):
        """Preload only the same covering-index facts as mark(), on this live pin."""
        keys = sorted(set(players) - self.marks.keys())
        if len(keys) < 2:
            return True
        if time.monotonic() >= stop or not self.alive():
            return False
        try:
            self.con.set_progress_handler(lambda: int(time.monotonic() >= stop), 1024)
            try:
                # SQLite's numbered parameter binds the returned ID and the
                # lookup to the same player. Keep one index seek per skater.
                sql = " UNION ALL ".join(f"SELECT ?{i},{_MARK}?{i}" for i in range(1, len(keys) + 1))
                rows = self.con.execute(sql, keys).fetchall()
            finally:
                self.con.set_progress_handler(None, 0)
            # One aggregate per requested ID, including zero rows. Mirror
            # mark() so complete() rejects just the player with no games.
            # An incomplete query or lost transaction still invalidates all.
            marks = {pid: [count, latest, observed] if count else None
                     for pid, count, latest, observed in rows}
            if len(rows) != len(keys) or marks.keys() != set(keys) or time.monotonic() >= stop or not self.alive():
                return False
            self.marks.update(marks)
            return True
        except BAD:
            return False

    def added(self, pid, old):
        """[(event, start)] of the rows stored since `old`, or None when one of the earlier rows is gone or another one."""
        now = self.mark(pid)
        if now == old:
            return []
        if not now or not old or now[1] <= old[1]:
            return None
        rows = self.con.execute("SELECT event,start FROM observations INDEXED BY revision_latest "
                                "WHERE sport='nhl' AND player=? AND rowid>?", (pid, old[1])).fetchall()
        # In a replaced file other rows may have taken the same numbers.
        same = self._one("SELECT COUNT(*),MAX(observed) FROM observations INDEXED BY revision_latest "
                         "WHERE sport='nhl' AND player=? AND rowid<=?", pid, old[1])
        return rows if list(same) == [old[0], old[2]] else None

    def complete(self, pid):
        """True when no row he already has could become readable later through the clock alone."""
        if self.known.get(pid) == self.cutoff:
            return True         # the packed window saw every one of his rows
        if pid not in self.done:
            mark = self.mark(pid)
            self.done[pid] = bool(
                mark and mark[2] <= self.cutoff and self._stamped()
                and self._one("SELECT MAX(start) FROM observations INDEXED BY player_history "
                              "WHERE sport='nhl' AND player=?", pid)[0] < self.cutoff)
        return self.done[pid]

    def _stamped(self):
        # Import stamps are written in row order. A delivery newer than this pass's own clock is not readable yet.
        if self.settled is None:
            if not self._one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'"):
                self.settled = True
            else:
                newest = self._one("SELECT MAX(imported_at) FROM (SELECT imported_at FROM import_availability "
                                   "ORDER BY rowid DESC LIMIT %d)" % IMPORTS)[0]
                self.settled = newest is None or newest <= self.cutoff
        return self.settled


def _block(line, timestamp=wire.ts):
    """One skater: [binding, id, box mark, split mark, [[event, start, opponent]...], {line key: [split?, [value...]]}]."""
    binding, pid, box, split, games, offers = json.loads(line)
    prev = None
    for eid, start, _ in games:
        at = timestamp(start)
        if not eid.startswith("nhl:nhl:") or (prev is not None and at >= prev):
            raise ValueError("invalid saved game")
        prev = at
    if len({g[0] for g in games}) != len(games) or not games:
        raise ValueError("repeated saved game")
    for detail, values in offers.values():
        if type(detail) is not bool or len(values) != len(games) or not 0 < sum(v is not None for v in values) <= SHOWN:
            raise ValueError("invalid saved line")
    return binding, pid, box, split, games, offers


def _same_list(added, games, values):
    """True when none of the added rows can change this line's list."""
    if added is None:
        return False
    if not added:
        return True
    listed = [g for g, v in zip(games, values) if v is not None]
    ids, last = {g[0] for g in listed}, wire.ts(listed[-1][1])
    return len(listed) == SHOWN and all(eid not in ids and wire.ts(start) < last for eid, start in added)


class Kept(Facts):
    first_reads = True
    group_fresh = False
    grouped_keys = limited_keys = unverified_lines = verified_lines = 0
    periods_only = False
    period_group = None
    group_periods = False
    early_full = False
    group_scope = "first_period"
    due_end = None
    extended_due = False
    due_stopped = False

    def __init__(self, directory, history, at, stop=float("inf"), *, ordinary_end=None, split_batch=False, box_batch=False):
        self.stop = stop                    # end of the comparison, on this pass's own clock
        self.split_batch = split_batch
        self.box_batch = box_batch or split_batch
        self.worker_due = self.box_batch and os.getenv("SPORTS_NHL_PP_WORKER_DUE_1231", "1") == "1"
        self.slow_due = False
        self.cold_due = False
        self.cold_sample = None
        self.read_until = None
        self.late_left = None
        self.late_stop = None
        self.box = self.rink = None
        self.unchecked = [False, False]
        self.lines, self.marks, self.whole, self.spare = [], {}, {}, {}
        self.again = {}                     # skaters read the ordinary way in this pass
        self.open, self.stale, self.carried = (None, None), 0, 0
        self.siblings = None
        self.sound = False
        self.fast = os.getenv("SPORTS_NHL_PP_FAST_1229", "1") == "1"
        self.snapshot = (getattr(history, "rate_snapshot", None)
                         if directory.name == "nhl" and os.getenv("SPORTS_NHL_WINDOW_REUSE", "1") == "1"
                         and os.getenv("SPORTS_NHL_LARGE_SLATE_1217", "1") == "1"
                         and os.getenv("SPORTS_NHL_PP_PIN_1228", "1") == "1" else None)
        super().__init__(directory, history, at)
        self.snapshot = None
        if not self.sound:
            self.ready.clear()
            self.spare.clear()
        elif (ordinary_end is not None and self.fast and not self.stale and len(self.ready) >= 400
              and self.spare and self.unchecked == [True, False]
              and self.box and self.rink and self.rink.stamp
              and os.getenv("SPORTS_NHL_PP_DUE_1231", "1") == "1"):
            # The split file matched every pending frame. A committed box
            # file can change during restart with every skater unchanged.
            # Recheck each outstanding mark only on its own ordinary turn.
            if self.box.stamp is None:
                if len(self.spare) <= 80:
                    self.due_end = ordinary_end
            # A guarded worker that proved at least 800 keys may have up to
            # as many unchecked after a cold open. Each still needs its own
            # live proof, 400 actual hits and the same ordinary deadline.
            elif os.getenv("SPORTS_NHL_PP_COMMITTED_DUE_1231", "1") == "1":
                if len(self.spare) <= 400 and len(self.ready) >= 3 * len(self.spare):
                    self.due_end = ordinary_end
                elif self.worker_due and len(self.spare) <= 800 <= len(self.ready):
                    self.due_end = ordinary_end
                    self.extended_due = True
                elif (self.worker_due and 800 < len(self.spare) <= 1200 and 400 <= len(self.ready) < 800
                      and os.getenv("SPORTS_NHL_PP_DUE_ORDER_1231") != "1"
                      and os.getenv("SPORTS_NHL_PP_COLD_DUE_1231", "1") == "1"):
                    # A cold pass can prove only a quarter before the comparison
                    # stop. Still require 400 live hits, the unchanged split
                    # file and an exact box mark on this skater's own turn.
                    self.due_end = ordinary_end
                    self.extended_due = self.cold_due = True

    def _source(self, path):
        # A collector commit during open can invalidate the physical stamp
        # while the batch still has a complete WAL snapshot. Use the same
        # transaction for per-player comparisons only. No relayed pages,
        # file-level shortcut, second reader or segmented store.
        before = path.stat() if self.snapshot else None
        view = self.read(path, self.at, pin=True)
        if view:
            return Source(view, self.cutoff)
        if before is None or not os.path.samestat(before, path.stat()):
            return
        con = self.snapshot(path)
        if con is not None and con.in_transaction:
            return Source((None, {}, lambda: con.in_transaction, con), self.cutoff)

    def _load(self):
        self.box = self._source(self.db)
        if not self.box:
            return
        self.rink = self._source(self.split) if self.split.is_file() else None
        self.pinned = self.box.alive, self.rink.alive if self.rink else (lambda: False)
        try:
            with self.path.open("rb") as f:
                checksum, blob = f.read(32), f.read(LIMIT)
        except FileNotFoundError:
            return
        if len(blob) + 32 > LIMIT or checksum != hashlib.sha256(blob).digest():
            return
        header, *self.lines = blob.splitlines()
        version, checked, seen, stamps = json.loads(header)
        if not _compatible(version) or not 0 <= wire.ts(self.at) - wire.ts(checked) < LIFE:
            return
        self.seen = wire.ts(seen)
        # A file nobody wrote holds the same rows, without one query. Most writes touch only the box file.
        # Two missing stamps must never be treated as equal.
        # An interrupted comparison puts the unverified skaters first. The remainder still has a
        # current file stamp. Older readers only see the first two (conservative) stamps.
        pending = 0
        if stamps and len(stamps) == 5:
            pending = stamps[2]
            if type(pending) is not int or pending <= 0:
                return
        elif stamps and len(stamps) != 2:
            return
        # Thousands of skater games share a few hundred starts. The
        # timezone-aware parser and ordering checks stay exactly the same.
        timestamp = lru_cache(maxsize=256)(wire.ts) if self.fast else wire.ts
        batch = (self.fast and self.snapshot and len(self.lines) >= 128 and self.box.stamp is None
                 and self.rink and self.rink.stamp and os.getenv("SPORTS_NHL_PP_MARKS_1231", "1") == "1")
        # A split-only delivery can move the file stamp without changing
        # any of these skaters. Check only the same saved split marks, on
        # the same pin and comparison clock. Never cross a pending prefix.
        # A worker can afford the same index checks without reserving a
        # full-sized envelope per offer. It gets no extra time or bytes.
        tight_split = (self.box_batch and not self.split_batch
                       and os.getenv("SPORTS_NHL_PP_TIGHT_SPLITS_1231", "1") == "1")
        split_batch = ((self.split_batch or tight_split) and not pending and self.fast and self.snapshot and len(self.lines) >= 128
                       and self.box.stamp and self.rink and self.rink.stamp and stamps and stamps[1]
                       and os.getenv("SPORTS_NHL_PP_SPLIT_MARKS_1231", "1") == "1")
        # A commit to the *box* database also invalidates a physical stamp.
        # An unchanged skater still needs the ordinary per-index check. Do
        # these in the same bounded groups, only on the worker's full pass.
        changed_files = (self.box_batch and not pending and self.fast and self.snapshot and len(self.lines) >= 128
                         and self.box.stamp and self.rink and self.rink.stamp and stamps and all(stamps)
                         and os.getenv("SPORTS_NHL_PP_FILE_MARKS_1231", "1") == "1")
        frames = deque()
        reserve = .025
        for i, line in enumerate(self.lines):
            if i == 0 or i == pending:
                files = stamps if i < pending or not pending else stamps[3:]
                same_box = bool(files and files[0]) and files[0] == self.box.stamp
                same_rink = bool(files and files[1]) and self.rink is not None and files[1] == self.rink.stamp
            if ((batch and same_rink or split_batch and same_box and not same_rink or changed_files and not same_box)
                    and not frames and (start := time.monotonic()) + reserve < self.stop):
                # Preserve the saved priority of skaters not reached last time.
                # No new window, mark shortcut or extra turn after the deadline.
                # Sample half a group on committed-file misses. Scale up
                # only with headroom, then return to individual checks.
                # Probe tight split-only reads as well. Keep the existing
                # roomy split and unstamped box ordering unchanged.
                changing = (changed_files and not same_box) or (tight_split and same_box and not same_rink)
                small = changing and i == 0
                until = min(i + (MARK_GROUP // 2 if small else MARK_GROUP),
                            pending if i < pending else len(self.lines))
                frames.extend(_block(raw, timestamp) for raw in self.lines[i:until])
                if changed_files and not same_box:
                    changed_files = self.box.prime_marks((frame[1] for frame in frames), self.stop)
                    if changed_files and not same_rink:
                        changed_files = self.rink.prime_marks((f[1] for f in frames if f[3]), self.stop)
                elif same_rink:
                    batch = self.box.prime_marks((frame[1] for frame in frames), self.stop)
                else:
                    split_batch = self.rink.prime_marks((f[1] for f in frames if f[3]), self.stop)
                # When latency is per skater rather than per statement, leave
                # the last fraction of a group to the ordinary single checks.
                elapsed = time.monotonic() - start
                reserve = max(reserve, elapsed * 2 if changing else elapsed)
            binding, pid, box, split, games, offers = frames.popleft() if frames else _block(line, timestamp)
            if not (same_box and same_rink) and time.monotonic() >= self.stop:
                # An unchanged box is sufficient only on lines which need no split data.
                self.marks[binding] = box, split
                for key, (detail, values) in offers.items():
                    if same_box and not detail:
                        self.ready[key] = detail, i
                    else:
                        self.spare[key] = detail, i
                        self.unchecked[0] |= not same_box
                        self.unchecked[1] |= not same_rink
                continue
            new = [] if same_box else self.box.added(pid, box)
            more = [] if same_rink else self.rink.added(pid, split) if self.rink and split else None
            self.marks[binding] = (box if same_box else self.box.mark(pid),
                                   split if same_rink else self.rink.mark(pid) if self.rink and split else None)
            for key, (detail, values) in offers.items():
                if _same_list(new, games, values) and (not detail or _same_list(more, games, values)):
                    self.ready[key] = detail, i
                else:
                    self.stale += 1
        self.lines = tuple(self.lines)
        self.sound = True
        if (self.fast and not pending and not self.spare and not self.stale and len(self.ready) >= 400
                and (same_box or same_rink) and os.getenv("SPORTS_NHL_PP_SIBLING_MARKS_0101", "1") == "1"):
            self.same_box, self.same_rink = same_box, same_rink
            self.siblings = {}

    def finish(self, rows, end, metrics, *, periods_only=False):
        """Under pressure allow only current, already pinned facts to finish.

        Use the caller's spare time once. No second comparison, roster read,
        unverified prefix, new box/split lookup or change to the evidence clock.
        """
        limit = metrics.pop("_nhl_pp_finish_periods" if periods_only else "_nhl_pp_finish_at", None)
        mixed = metrics.pop("_nhl_pp_finish_mixed", False)
        if (limit is None or limit <= end or not self.sound or self.spare or self.stale or self.due_end is not None
                or len(self.ready) < 400 or not self.rink or not self.box
                or not 0 <= wire.ts(self.at) - self.seen < LIFE):
            return end
        now = time.monotonic()
        if now >= limit or not self.pinned[0]() or not self.pinned[1]():
            return end
        if mixed or periods_only:
            # The 2 KiB estimate exceeds either the whole wire or the
            # space after current prices. Count only current offer keys.
            stop = min(limit, end + .55, now + 1.75)
            if now >= stop or stop <= end or (not periods_only and len(rows) * 2048 <= wire.MAX_WIRE):
                return end
            full = ready = periods = 0
            for r in rows:
                hit = r.get("_ladder_key") in self.ready
                if r["offer"]["scope"] == "full_game":
                    full += 1
                    ready += hit
                elif r["offer"]["scope"] == "first_period":
                    periods += hit
            if ready < 400 or ready * 4 < full * 3 or not periods:
                return end
            if periods_only:
                size = metrics.pop("_nhl_pp_small_periods", 0)
                # Only finish a smaller slate after a real first-period
                # hit and a verified majority. Do not loosen the original
                # 400-ready gate on larger slates or start a cold queue.
                small = 0 < size < 400 and self.first > 0 and size >= periods and periods * 4 >= size * 3
                if now < end or (periods < 400 and not small):
                    return end
            if periods_only and not self.first:
                # A genuine cutoff can precede the first period. Require
                # a productive prefix of current exact full-game hits in
                # its place. Charge both scopes to the same 400 turns.
                if self.hits < 400 or os.getenv("SPORTS_NHL_PP_EARLY_1230", "1") != "1":
                    return end
                self.early_full = True
            self.periods_only = periods_only
            self.group_periods = (periods_only and self.fast
                                  and os.getenv("SPORTS_NHL_PP_PERIOD_FRAMES_1230", "1") == "1")
            self.late_left = 400
            self.late_stop = stop
        else:
            early = end - now >= 1
            standby = metrics.pop("_nhl_pp_roomy_periods", None)
            if (early and not standby) or sum(r.get("_ladder_key") in self.ready for r in rows) * 4 < len(rows) * 3:
                return end
            if early:
                # The regular finish declines solely because time looks
                # ample. Arm a check at a real cutoff. Never add it to
                # an active finish or drop the original 75% requirement.
                metrics["_nhl_pp_finish_periods"], metrics["_nhl_pp_seal_periods"] = standby
                return end
            stop = min(limit, now + 1.25, end + 1.25)
        self.read_until = end
        metrics["nhl_finish_ms"] = int(1000 * (stop - end))
        return stop

    def _same_period_frame(self, row):
        # A scheduling check only. Each market still proves its current
        # price, official identity, role, stat and split values separately.
        if not self.period_group:
            return False
        frame, event, player, stats = self.period_group
        o = row["offer"]
        entry = self.ready.get(row["_ladder_key"])
        return (self.open is frame and entry is not None and entry[1] == frame[0] and self.group_scope == o["scope"]
                and (entry[0] or self.early_full and self.group_scope == "full_game")
                and (o["event_id"], o["player_id"]) == (event, player)
                and o["stat"] not in stats and len(stats) < 4)

    def late_ready(self, row, tick):
        if self.periods_only:
            period = row.get("price_ladder_only")
            if row.get("source_lock") or not (period or self.early_full):
                return False
            if row["offer"]["scope"] != ("first_period" if period else "full_game"):
                return False
        return (self.late_left is not None and tick < self.late_stop and row.get("_ladder_key") in self.ready
                and (self.late_left or self._same_period_frame(row))
                and self.pinned[0]() and self.pinned[1]())

    def _due(self, row, proof, detail):
        """On this ordinary turn only, try the index check otherwise due at detach."""
        key = row.get("_ladder_key")
        entry = self.spare.get(key)
        if (not entry or entry[0] != detail or key in self.ready or row.get("source_lock")
                or self.box.stamp is not None and self.hits < 400):
            return
        end = self.due_end
        try:
            binding, pid, box, split, _, _ = self._frame(entry[1])
            if (row.get("_game_binding") != (binding, detail) or proof["player_id"] != pid
                    or not box or box[2] > self.cutoff or detail and (not split or split[2] > self.cutoff)
                    or self.marks.get(binding) != (box, split)
                    or not 0 <= wire.ts(self.at) - self.seen < LIFE
                    or not self.seen <= wire.ts(row["offer"]["observed_at"]) < self.seen + LIFE
                    or not all(pin() for pin in self.pinned)):
                return
            # Only new index reads cost another seek. A later first-period
            # line can reuse this skater's earlier mark on the same open
            # transaction. It must still match the saved box and both pins.
            if self.slow_due and pid not in self.box.marks:
                return
            started = time.monotonic()
            if self.cold_due:
                # Keep ordinary reads on a fast disk. The first waiting line
                # gets its own complete turn before trying an optional seek.
                if self.cold_sample is None:
                    self.cold_sample = row, started, pid
                    return
                if self.cold_sample:
                    sample, began, first_skater = self.cold_sample
                    # Never spend a seek on the payload just read. Wait
                    # until the next skater actually needs a new page.
                    if pid == first_skater:
                        return
                    self.cold_sample = ()
                    if not sample.get("research_log") or started - began < .025:
                        self.due_end = None
                        return
            matched = started < end and self.box.mark(pid) == box and all(pin() for pin in self.pinned)
            # At 10 ms per skater, 150 new marks could take all 1.5 seconds.
            # Stop optional seeks without discarding already verified marks.
            if self.extended_due and round(time.monotonic() - started, 6) > (.003 if self.cold_due else .010):
                self.slow_due = True
        except BAD:
            matched = False
            self.due_end = None  # Never retry a failed check on the next market.
        if time.monotonic() >= end:
            self.due_stopped = True
            return []  # No acceptance or cold fallback after a blocking check.
        if matched:
            self.ready[key] = self.spare.pop(key)
            return super().lookup(row, proof, detail, False)

    def lookup(self, row, proof, detail, warm):
        if warm == "reserve":
            # A tentative match is neither a published hit nor a new page
            # request. Do not mark a miss for another SQL check at detach.
            if (not detail or row["offer"]["scope"] != "first_period"
                    or self.read_until is None or time.monotonic() >= self.read_until):
                return
            return super().lookup(dict(row), proof, detail, False, preview=True)
        grouped = False
        if self.late_left is not None and (tick := time.monotonic()) >= self.read_until:
            # [] is a definite miss. None would send this row to the cold
            # reader. Do not count an unpinned or unavailable row as a hit.
            if warm or not self.late_ready(row, tick):
                return []
            grouped = self.group_periods
            same = grouped and self._same_period_frame(row)
            if not same:
                self.late_left -= 1
            row["_nhl_pp_late"] = True
            if self.periods_only:
                row["_nhl_period_finish" if row.get("price_ladder_only") else "_nhl_full_finish"] = True
        card = super().lookup(row, proof, detail, warm)
        if (card is None and self.due_end is not None and not warm and self.read_until is None
                and "_game_binding" in row):
            card = self._due(row, proof, detail)
        if self.siblings is not None and card and row.get("_games_matched"):
            # The actual resolved binding and player, never a scheduling hint.
            binding, pid, box, split = self.open[1][:4]
            if self.marks.get(binding) == (box, split):
                self.siblings[binding, detail] = pid
        if grouped:
            # A successful lookup owns one of 400 frame turns. Only the
            # other three stats already decoded in that same turn can join.
            if not card:
                self.period_group = None
            elif same:
                self.period_group[3].add(row["offer"]["stat"])
            else:
                o = row["offer"]
                self.group_scope = o["scope"]
                self.period_group = self.open, o["event_id"], o["player_id"], {o["stat"]}
        if card is None and self.read_until is not None and time.monotonic() >= self.read_until:
            # None asks the caller to open a cold page. An empty game list
            # publishes nothing and leaves this line for its next normal turn.
            return []
        if card is None and "_game_binding" in row:
            self.again[row["_game_binding"]] = proof["player_id"]
        return card

    def _frame(self, i):
        # _load validated every immutable byte string before exposing the
        # index. Keep only one decoded skater, including when saving a tail.
        if self.open[0] != i:
            self.open = i, (json.loads(self.lines[i]) if self.fast and self.sound else _block(self.lines[i]))
        return self.open[1]

    def _games(self, entry, o, proof, binding, detail, key):
        previous, pid, _, _, games, offers = self._frame(entry[1])
        if (previous != binding or pid != proof["player_id"] or offers[key][0] != detail
                or not self.seen <= wire.ts(o["observed_at"]) < self.seen + LIFE
                or wire.ts(games[0][1]) >= wire.ts(self.at) or any(g[0] == proof["event_id"] for g in games)):
            return
        return [dict(event_id=g[0], start=g[1], opponent=g[2], value=v)
                for g, v in zip(games, offers[key][1]) if v is not None]

    def _fresh(self, stop):
        """Group only consecutive box checks during the original verification window."""
        ok = True
        for detail, pending in groupby(self.again.items(), key=lambda item: item[0][1]):
            if detail or not ok:
                yield from pending
                continue
            # Time two ordinary checks before risking an eight-skater query.
            # Leave the tail on single checks when the disk is slow.
            start = time.monotonic()
            yield from islice(pending, 2)
            sample = time.monotonic() - start
            if sample < .0005:  # At this rate even 1,000 single checks fit.
                yield from pending
                continue
            size = MARK_GROUP // 2
            reserve = sample * size
            while ok and time.monotonic() + reserve < stop:
                group = list(islice(pending, size))
                if not group:
                    break
                keys = {pid for _, pid in group if pid not in self.box.marks}
                start = time.monotonic()
                ok = len(keys) < 2 or self.box.prime_marks(keys, stop)
                if ok and len(keys) >= 2:
                    self.grouped_keys += len(keys)
                # This only preloads mark(). Every skater still needs complete().
                yield from group
                reserve = (time.monotonic() - start) * (4 if size < MARK_GROUP else 2)
                size = MARK_GROUP
            yield from pending

    def detach(self, *, spare=None):
        # The snapshot is opened once in a batch and never begun again. While it is still alive, every read of this pass
        # came from it, so the rows noted now are the rows that were read. No line waits for this.
        stop = time.monotonic() + TAIL
        extended = False

        def extra():
            return time.monotonic() < stop + .5 and spare()

        for source, path in ((self.box, self.db), (self.rink, self.split)):
            if source:
                source.known = (self.read(path, self.at) or (None, {}))[1]
        group = self.group_fresh and self.fast and self.box is not None and len(self.again) >= 2 * MARK_GROUP
        pending = self._fresh(stop) if group else self.again.items()
        reuse = self.group_fresh and self.siblings and self.hits >= 400 and len(self.again) <= MARK_GROUP
        for i, ((binding, detail), pid) in enumerate(pending):
            if not self.box or detail and not self.rink:
                continue            # archived or unreadable: this kind of line is never kept
            if time.monotonic() >= stop:
                if not spare or not extra():
                    self.limited_keys = len(self.again) - i
                    break
                if not extended:
                    # Each skater can require several index seeks. Recheck the
                    # local, worker and CPU clocks before every one on this pin.
                    for source in (self.box, self.rink):
                        if source:
                            source.alive = lambda pin=source.alive: extra() and pin()
                    extended = True
            try:
                old = self.marks.get(binding, (None, None))
                if reuse:
                    # A new quote has already read its own games. Avoid repeating
                    # only the same aggregate, never the split proof on a box hit.
                    split_hit = self.siblings.get((binding, True)) == pid
                    if self.same_box and (split_hit or self.siblings.get((binding, False)) == pid):
                        self.box.remember(pid, old[0])
                    if detail and self.same_rink and split_hit:
                        self.rink.remember(pid, old[1])
                marks = self.box.mark(pid), self.rink.mark(pid) if detail else old[1]
                complete = self.box.complete(pid) and (not detail or self.rink.complete(pid))
                if (extended or group or reuse) and (not self.box.alive() or detail and not self.rink.alive()):
                    self.limited_keys = len(self.again) - i
                    break           # a seek returned late or the snapshot ended
                self.whole[binding, detail] = complete
                self.marks[binding] = marks
            except BAD:
                self.whole.pop((binding, detail), None)
        self.siblings = self.read = self.pinned = None
        for source in (self.box, self.rink):
            if source:
                source.con = source.alive = None
                source.known = {}

    def save(self, rows):
        self.verified_lines = self.unverified_lines = 0
        if not self.box:
            return 0        # This pass could not pin the file. The last games stay and are compared again before any use.
        seen = rows[0]["offer"]["observed_at"]
        people, kept, carried, late = {}, 0, 0, {}
        again = {binding for binding, _ in self.again}
        for row in rows:
            key, record = row.get("_ladder_key"), row.get("research_log")
            if not key or row["offer"]["observed_at"] != seen:
                continue
            if record and "_game_binding" in row:
                binding, detail = row["_game_binding"]
                if row.get("_games_matched") or self.whole.get((binding, detail)):
                    people.setdefault((binding, record["player_id"]), {})[key] = detail, record["games"]
                    self.verified_lines += 1
                else:
                    self.unverified_lines += 1
            elif not record and (key in self.ready or key in self.spare):
                # The clock ran out before this current line. Offer its games to the next pass, with the rows they came from.
                detail, i = self.ready.get(key) or self.spare[key]
                binding, pid, _, _, games, offers = self._frame(i)
                if key in self.spare:
                    if binding in again:
                        continue            # his marks are newer than this line
                    late[(binding, pid)] = i
                people.setdefault((binding, pid), {})[key] = detail, [
                    [*g, v] for g, v in zip(games, offers[key][1]) if v is not None]
                carried += 1
        # Clear only the unverified file stamps, and only for the leading skaters still awaiting
        # comparison. Skipping a too-large block below can only make this prefix more conservative.
        stamps = [self.box.stamp, self.rink.stamp if self.rink else None]
        if late:
            prefix = [None if pending else stamp for pending, stamp in zip(self.unchecked, stamps)]
            stamps = [*prefix, len(late), *stamps]
        data = bytearray(_raw([VERSION, self.at, seen, stamps]) + b"\n")
        timestamp = lru_cache(maxsize=256)(wire.ts) if self.fast else wire.ts
        # Only carried, unchecked skaters belong in the prefix. A cold read can have a spare key too.
        for (binding, pid), offers in sorted(people.items(), key=lambda x: late.get(x[0], len(self.lines))):
            box, split = self.marks.get(binding, (None, None))
            first = {}
            for _, listed in offers.values():
                for g in listed:
                    first.setdefault(g[0], g[:3])
            games = sorted(first.values(), key=lambda g: timestamp(g[1]), reverse=True)
            lines = {}
            for key, (detail, listed) in offers.items():
                values = {g[0]: g[3] for g in listed}
                if (box and (split or not detail) and all(g[:3] == first[g[0]] for g in listed)
                        and all(type(v) in (int, float) and -1000 <= v <= 1000 for v in values.values())):
                    lines[key] = [detail, [values.get(g[0]) for g in games]]
            line = _raw([binding, pid, box, split, games, lines])
            try:
                _block(line, timestamp)
            except BAD:
                continue
            if not lines or len(line) > MAX_PLAYER:
                continue
            if len(data) + len(line) + 33 > LIMIT or kept + len(lines) > MAX_LINES:
                break
            data += line + b"\n"
            kept += len(lines)
        self.carried = carried
        if not kept:
            retire(self.path.parent)
            return 0
        if shutil.disk_usage(self.path.parent).free < 512 * 1024 * 1024:
            return 0
        _publish(self.path, data)
        return kept
