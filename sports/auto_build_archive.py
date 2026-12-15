"""A resumable read of immutable NBA/NFL offer bytes, local to Results.

Every invocation starts from the canonical hot table, the archive index and a
fresh manifest. A saved line only saves XZ decoding. It cannot introduce an ID,
an event, a display, a price, a decision or a settlement by itself. The caller
still verifies the exact payload and all as-of checks on every pass.
"""

import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from . import archive

_MAX_BYTES = 8 * 1024 * 1024
_LINE = 16384


def _stamp(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest().encode("ascii")


def _keys(con, root, wanted, identifiers, deadline):
    """Require both the immutable manifest identity and the same physical file."""
    stamps, keys = {}, {}
    for number, (fid, line) in archive._locate(con, list(wanted)).items():
        if fid not in stamps:
            if time.monotonic() >= deadline:
                raise TimeoutError("offer index budget")
            row = con.execute(
                "SELECT file,sha256,bytes,version FROM main.archive_files WHERE id=?", (fid,)
            ).fetchone()
            if not row:
                raise ValueError("missing archive")
            info = (root / "archive" / "records" / row[0]).stat()
            if info.st_size != row[2]:
                raise ValueError("archive length mismatch")
            stamps[fid] = (tuple(row), info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)
        keys[number] = _stamp(stamps[fid], line, number, identifiers[number])
    if len(keys) != len(wanted):
        raise ValueError("unlocated archive row")
    return keys


def _existing(path, keys):
    """A cache miss, damage, or an interrupted replacement -> original archive."""
    lookup = {key: n for n, key in keys.items()}
    try:
        if path.stat().st_size > _MAX_BYTES:
            return
        with path.open("rb") as f:
            while raw := f.readline(_LINE + 1):
                if len(raw) > _LINE or raw[-1:] != b"\n":
                    break
                key, digest, payload = raw[:64], raw[64:128], raw[128:-1]
                if key in lookup and hashlib.sha256(key + payload).hexdigest().encode("ascii") == digest:
                    yield lookup.pop(key), payload.decode("utf-8")
    except (OSError, UnicodeError):
        return


@contextmanager
def _checkpoint(path):
    # One scheduler writer per league. Use one bounded temporary file, also
    # after a hard restart. A failed write leaves the old index untouched.
    pending = path.with_suffix(".partial")
    try:
        out = pending.open("wb")
    except OSError:
        yield lambda *_: None
        return
    failed = False

    def keep(key, payload):
        nonlocal failed
        if failed or not isinstance(payload, str):
            return
        blob = payload.encode("utf-8")
        if len(blob) + 129 > _LINE or b"\n" in blob:
            return
        try:
            if out.tell() + 129 + len(blob) <= _MAX_BYTES:
                out.write(key + hashlib.sha256(key + blob).hexdigest().encode("ascii") + blob + b"\n")
        except OSError:
            failed = True

    try:
        yield keep
    finally:
        try:
            out.close()
            if not failed:
                os.replace(pending, path)
        except OSError:
            pass


def read(con, league, wanted, identifiers, deadline):
    if not wanted:
        return
    db = con.execute("PRAGMA database_list").fetchone()[2]
    if not db or league not in ("nba", "nfl") or os.getenv("SPORTS_AB_RESUME_1215", "1") != "1":
        yield from archive.stream_payloads(con, wanted, deadline=deadline)
        return
    root = Path(db).parent
    path = root / f"ab-offer-v1-{league}.cache"
    keys = _keys(con, root, wanted, identifiers, deadline)
    remaining = set(wanted)
    with _checkpoint(path) as save:
        for number, payload in _existing(path, keys):
            remaining.remove(number)
            save(keys[number], payload)
            yield number, payload
        if remaining:
            for number, payload in archive.stream_payloads(con, sorted(remaining), deadline=deadline):
                remaining.remove(number)
                save(keys[number], payload)
                yield number, payload
    if remaining:
        raise ValueError("incomplete archived offers")
