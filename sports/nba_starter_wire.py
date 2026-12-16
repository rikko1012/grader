"""Small optional NBA starter correction list for the workspace's primary board read.

The writer owns expiry. Serve only verified wire fields at or after observation.
No board parse, model work, database read or per-member state.
"""
import json
import re
import stat
import threading
from bisect import bisect_right
from datetime import datetime
from time import time

from . import config

_MAX_BYTES = 32768
_KEYS = ("event", "player", "start", "home", "away", "team", "prior", "seen")
_PREFIX = {"event": "nba:espn:", "player": "nba:player:espn:", "home": "nba:team:espn:", "away": "nba:team:espn:"}
_LOCK = threading.Lock()
_SOURCE = None     # (file stamp, sorted observation times, encoded allowlisted rows)
_JOINED = None     # (board bytes, source, visible count, combined bytes)


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("duplicate field")
    return obj


def _rows(raw):
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if (not isinstance(doc, dict) or set(doc) != {"v", "rows"} or type(doc["v"]) is not int or doc["v"] != 1
            or not isinstance(doc["rows"], list) or len(doc["rows"]) > 128):
        raise ValueError("invalid starter changes")
    out = []
    for row in doc["rows"]:
        if not isinstance(row, dict) or len(row) != len(_KEYS) or not all(isinstance(row.get(k), str) for k in _KEYS):
            raise ValueError("invalid starter fields")
        if (any(not re.fullmatch(prefix + r"[1-9][0-9]{0,11}", row[k]) for k, prefix in _PREFIX.items())
                or row["home"] == row["away"] or row["team"] not in (row["home"], row["away"])):
            raise ValueError("invalid starter identity")
        for k in ("start", "prior", "seen"):
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", row[k]):
                raise ValueError("invalid starter clock")
            datetime.fromisoformat(row[k])
        if not row["prior"] < row["seen"] < row["start"]:
            raise ValueError("invalid observation order")
        packed = json.dumps({k: row[k] for k in _KEYS}, separators=(",", ":")).encode()
        out.append((datetime.fromisoformat(row["seen"]).timestamp(), packed))
    return sorted(out)


def _source():
    global _SOURCE
    path = config.DATA_DIR / "model" / "nba-starter-changes.json"
    st = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= _MAX_BYTES:
        return None
    # An atomic replacement can have the same size and mtime as its predecessor.
    stamp = (path, st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    if _SOURCE is None or stamp != _SOURCE[0]:
        with path.open("rb") as f:
            raw = f.read(_MAX_BYTES + 1)
        if len(raw) != st.st_size:
            return None
        try:
            rows = _rows(raw)
        except (ValueError, TypeError, OverflowError, RecursionError):
            rows = []
        _SOURCE = stamp, [t for t, _ in rows], [r for _, r in rows]
    return _SOURCE


def include(board):
    """Share one joined object across concurrent hits. Never mutate or reserialize the snapshot."""
    global _JOINED
    if len(board) < 3 or not board.startswith(b"{") or not board.endswith(b"}"):
        return board
    with _LOCK:
        try:
            source = _source()
        except OSError:
            source = None
        # News observation times round up to a whole second. A just-written row
        # can become visible even when neither file changes again.
        n = bisect_right(source[1], time()) if source else 0
        if not n:
            _JOINED = None
            return board
        if _JOINED and _JOINED[0] is board and _JOINED[1] is source and _JOINED[2] == n:
            return _JOINED[3]
        joined = b"".join((memoryview(board)[:-1], b',"nba_starter_changes":{"v":1,"rows":[',
                           b",".join(source[2][:n]), b"]}}"))
        _JOINED = board, source, n, joined
        return joined
