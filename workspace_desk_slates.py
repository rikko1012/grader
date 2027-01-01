"""Optional operator-published salary catalogs, never a provider or upload URL.

Set SCOUT_DFS_SLATE_DIR to an absolute, private, real directory outside the
web root. Publish only authorized salary lists as <sport>-draftkings.csv or
<sport>-fanduel.csv. FanDuel additionally needs <sport>-fanduel.json:
{"start":"2031-01-01T01:00:00Z","sha256":"<lowercase SHA256 of the raw CSV>"}
An optional "games" object must map EVERY AWAY@HOME to its ISO start and
agree with the earliest lock. Otherwise individual starts are not inferred.

Stage new files separately and atomically rename them into place, CSV first
then its matching manifest. Remove either to withdraw. Files expire after
24 hours or the first game lock, whichever comes first. Never publish entry
exports, credentials or member files. No reader writes or automatic polling.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import csv
from datetime import datetime
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import threading
import time
from zoneinfo import ZoneInfoNotFoundError

import background_turn
import membudget
import workspace_desk as desk
from dfs_sources import draftkings, fanduel


_MAX_AGE = 24 * 60 * 60
_LIMIT = {"draftkings": 512 * 1024, "fanduel": 1_000_000}
_FD_FIELDS = frozenset({
    "id", "position", "first name", "nickname", "last name", "fppg", "played",
    "salary", "game", "team", "opponent", "injury indicator", "injury details",
    "tier", "", "roster position", "min exposure", "max exposure", "projected ownership",
})
# Retain only bounded, immutable normalized output. Every hit still reopens,
# dates, hashes and checks the live files. Never retain a user's input file.
_CACHE_BYTES = 4 * 1024 * 1024
_CACHE = OrderedDict()
_LOCK = threading.Lock()


def _reparse(info):
    attrs = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _root():
    raw = os.environ.get("SCOUT_DFS_SLATE_DIR", "")
    path = Path(raw)
    if (not raw or not path.is_absolute() or not path.name or ".." in path.parts
            or raw.startswith(("//", "\\\\")) or not raw.isprintable()
            or (os.name == "nt" and (len(path.drive) != 2 or ":" in raw[2:]))):
        raise ValueError
    # Refuse directory links (including Windows junctions) as well as leaf
    # links. Only literal allowlisted basenames are appended below.
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if _reparse(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError
    return path, info.st_dev, info.st_ino


def _unavailable(error):
    # Access failures (including Windows sharing violations) do not prove
    # withdrawal. Defer without issuing any salary data or renewed deadline.
    return (isinstance(error, (FileNotFoundError, NotADirectoryError, IsADirectoryError))
            or getattr(error, "errno", None) in (
                errno.ENOENT, errno.ENOTDIR, errno.EISDIR, errno.ELOOP, errno.ENAMETOOLONG))


def configured():
    directory = os.environ.get("SCOUT_DFS_SLATE_DIR")
    try:
        _root()
    except ValueError:
        return False
    except (OSError, MemoryError) as error:
        # This flag only enables a checked read. Turning it off also clears
        # existing lineups, so let the reader prove availability or defer.
        if _unavailable(error):
            return False
    return bool(directory and directory == os.environ.get("SCOUT_DFS_SLATE_DIR"))


def _fingerprint(info):
    if _reparse(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError
    # Windows lstat and fstat can disagree on ctime (creation vs change).
    # Compare birth time there and verify exact bytes after decoding below.
    change = getattr(info, "st_birthtime_ns", None) if os.name == "nt" else info.st_ctime_ns
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, change


def _read_file(path, fingerprint):
    flags = os.O_RDONLY
    for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_BINARY", "O_CLOEXEC"):
        flags |= getattr(os, name, 0)
    fd = os.open(path, flags)
    try:
        with os.fdopen(fd, "rb", closefd=False) as stream:
            if _fingerprint(os.fstat(fd)) != fingerprint:
                raise ValueError
            data = stream.read(fingerprint[2]+1)
            if _fingerprint(os.fstat(fd)) != fingerprint:
                raise ValueError
            if data is None or len(data) < fingerprint[2]:
                raise OSError(errno.EIO, "Incomplete salary read")
            if len(data) != fingerprint[2]:
                raise ValueError
    finally:
        os.close(fd)
    return data


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _normalize(sport, site, raw, manifest):
    text = raw.decode("utf-8-sig")
    if site == "draftkings":
        slate, players = draftkings.import_csv(text, sport)
    else:
        # The general FD importer deliberately tolerates extra columns. A
        # shared publication has a narrower salary-only allowlist.
        line, sep, _ = text[:4096].partition("\n")
        if not sep:
            raise ValueError
        header = [v.strip().lower() for v in next(csv.reader([line.rstrip("\r")], strict=True))]
        if not set(header) <= _FD_FIELDS:
            raise ValueError
        meta = json.loads(manifest.decode("utf-8-sig"), object_pairs_hook=_unique)
        if (not isinstance(meta, dict) or set(meta) not in ({"start", "sha256"}, {"start", "sha256", "games"})
                or meta["sha256"] != hashlib.sha256(raw).hexdigest()
                or ("games" in meta and not isinstance(meta["games"], dict))):
            raise ValueError
        first = fanduel._utc(meta["start"])
        slate, players = fanduel.import_csv(text, sport, start=meta.get("games", first))
        if slate["start"] != first or any("@" in p["name"] or "://" in p["name"] for p in players):
            raise ValueError
    if not players or not slate["games"] or not slate["start"]:
        raise ValueError
    return {"slate": slate, "players": players}


def _published(sport, site, now):
    root = _root()
    base = root[0] / (sport + "-" + site)
    files = [(base.with_suffix(".csv"), _LIMIT[site])]
    if site == "fanduel":
        files.append((base.with_suffix(".json"), 8192))
    stamps = [_fingerprint(path.lstat()) for path, _ in files]
    deadline = math.inf
    for (_, limit), proof in zip(files, stamps):
        stamp = proof[3] / 1e9
        if not 0 < proof[2] <= limit or not 0 <= now-stamp < _MAX_AGE:
            raise ValueError
        deadline = min(deadline, stamp+_MAX_AGE)
    raw = _read_file(files[0][0], stamps[0])
    manifest = _read_file(files[1][0], stamps[1]) if len(files) > 1 else b""
    digest = hashlib.sha256((sport+"|"+site+"|").encode("ascii"))
    digest.update(raw)
    digest.update(b"\0")
    digest.update(manifest)
    revision = digest.hexdigest()
    key = sport, site
    with _LOCK:
        current = _CACHE.get(key)
        hit = current is not None and current[0] == revision
        if hit:
            _CACHE.move_to_end(key)
    if hit:
        _, payload, lock = current
    else:
        with background_turn.allocation(32, optional=True, kind="other") as allowed:
            if not allowed:
                return _BUSY
            result = _normalize(sport, site, raw, manifest)
            payload = json.dumps(result, separators=(",", ":"), allow_nan=False).encode("ascii")
            lock = datetime.fromisoformat(result["slate"]["start"].replace("Z", "+00:00")).timestamp()
    # Guard replacement or a same-size in-place edit during either parse,
    # including systems where the creation timestamp is not a change clock.
    if any(_read_file(path, proof) != data for (path, _), proof, data in zip(files, stamps, (raw, manifest))):
        raise ValueError
    until = int(min(deadline, lock)*1000)
    if root != _root() or any(_fingerprint(path.lstat()) != proof for (path, _), proof in zip(files, stamps)):
        raise ValueError
    checked = int(max(now, time.time())*1000)
    if checked >= until:
        raise ValueError
    if not hit and len(payload) <= _CACHE_BYTES:
        with _LOCK:
            _CACHE[key] = revision, payload, lock
            _CACHE.move_to_end(key)
            while sum(len(v[1]) for v in _CACHE.values()) > _CACHE_BYTES:
                _CACHE.popitem(last=False)
    # Only normalized public salary fields are shared, never a submitted
    # entry, a member setting, or any request header. Build the wire form once.
    envelope = json.dumps(dict(available=True, now=checked, until=until,
                               revision=revision[:32]), separators=(",", ":")).encode("ascii")
    wire = b"".join((payload[:-1], b",", envelope[1:]))
    return _Snapshot(wire, root, tuple(f for f, _ in files), tuple(stamps), until)


@dataclass(frozen=True)
class _Snapshot:
    wire: bytes
    root: tuple
    paths: tuple
    stamps: tuple
    until: int

    def valid(self, now):
        # Recheck identity and the real clock after waiting. Even a member
        # arriving late in the group cannot receive a locked/removed slate.
        return (self.root == _root()
                and all(_fingerprint(path.lstat()) == expected
                        for path, expected in zip(self.paths, self.stamps))
                and int(max(now, time.time())*1000) < self.until)


# A single read per sport/site, with separate admission from private uploads.
# The normalized LRU is content-addressed. A delivered wire result exists
# only for the overlapping group. A later caller starts a new file proof.
_BUSY = object()
_OPERATORS = threading.BoundedSemaphore(3)
_READ_WAIT_LIMIT = 256
_READ_WAIT_SECONDS = 0.75
_READERS = {}
_READER_LOCK = threading.Lock()


class _Flight:
    def __init__(self):
        self.done = threading.Event()
        self.waiters = 0
        self.result = _BUSY


def _join(key):
    with _READER_LOCK:
        group = _READERS.get(key)
        if group is None:
            _READERS[key] = group = _Flight()
            return group, True
        if sum(g.waiters for g in _READERS.values()) >= _READ_WAIT_LIMIT:
            return None, False
        group.waiters += 1
        return group, False


def _take(sport, site, now):
    key = sport, site
    group, first = _join(key)
    if not group:
        return _BUSY
    if not first:
        try:
            return group.result if group.done.wait(_READ_WAIT_SECONDS) else _BUSY
        finally:
            with _READER_LOCK:
                group.waiters -= 1
    try:
        if not _OPERATORS.acquire(blocking=False):
            return _BUSY
        try:
            with membudget.optional_turn(32) as allowed:
                result = _published(sport, site, now) if allowed else _BUSY
        finally:
            _OPERATORS.release()
        group.result = result
        return group.result
    except (OSError, MemoryError) as error:
        # Publish the same disposition to all waiters. Neither a cached
        # normalization nor an incomplete receipt can replace a failed read.
        group.result = None if _unavailable(error) else _BUSY
        return group.result
    except _INVALID:
        # A missing/replaced file, bad data, or invalid manifest is an
        # actual withdrawal for the entire group.
        group.result = None
        return None
    finally:
        with _READER_LOCK:
            del _READERS[key]
            group.done.set()


_INVALID = (ValueError, TypeError, OverflowError, RecursionError, csv.Error,
            ZoneInfoNotFoundError, StopIteration)


def _defer(directory):
    # An operator disabling or replacing the root overrides a failed read.
    if directory != os.environ.get("SCOUT_DFS_SLATE_DIR"):
        return {"available": False}
    return {"pending": True, "retryAfter": 3}


def read(sport, site, now, *, encoded=False):
    """Distinguish a deferred read from a confirmed withdrawal. Time in seconds."""
    directory = os.environ.get("SCOUT_DFS_SLATE_DIR")
    if (type(sport) is not str or sport not in desk.DFS_SPORTS or type(site) is not str or site not in _LIMIT
            or type(now) not in (float, int) or not 0 < now < 1e11 or not math.isfinite(now)
            or not directory):
        return {"available": False}
    try:
        result = _take(sport, site, now)
        if result is _BUSY:
            return _defer(directory)
        if result is not None and result.valid(now):
            if encoded:
                return result.wire
            # For in-process consumers, provide an independent mutable copy.
            data = json.loads(result.wire)
            if result.valid(now):
                return data
    except (OSError, MemoryError) as error:
        if not _unavailable(error):
            return _defer(directory)
    except _INVALID:
        # Do not disclose paths, raw values or parser diagnostics.
        pass
    return {"available": False}
