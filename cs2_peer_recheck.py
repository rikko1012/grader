"""One bounded, on-demand second read for cold CS2 opponent history.

There is no queue, timer, or write path. Only a timed-out, small opponent
panel can start a read. The member request never waits for it. Its receipt
contains strictly the fields used to render previously verified public picks.
"""
import json
import os
import threading
import time
from pathlib import Path

_FIELDS = ("player", "team", "opponent", "book", "prop", "scope", "match_slug",
           "line_type", "line", "lambda", "actual", "logged_at")
_LOCK = threading.Lock()
_ACTIVE = None
_RECENT = {}
_MAX_SNAPSHOT = 128 * 1024
_MAX_RECEIPT = 96 * 1024


def _stamp(path):
    # Grading commits for unrelated players continually change both the
    # database and its WAL. Bind to this database's identity instead.
    # Receipt lifetime still bounds corrections in the same file to 25 s.
    db = path.stat()
    return (str(path), db.st_dev, db.st_ino)


def identity(opponent, x, data, since):
    if (os.getenv("SCOUT_CS2_PEER_RECHECK_1231", "1") != "1"
            or os.getenv("SCOUT_CS2_PEER_IO_1231", "1") != "1"
            or x.get("prop") not in ("kills", "hs") or str(x.get("scope")) not in ("1", "12", "123")
            or not isinstance(opponent, str) or not 0 < len(opponent) <= 150
            or not data.get("team_id") or not 2 <= len(data["series"]) < 300):
        return None
    eligible = [g for g in data["series"] if g.get("player_id") and str(g.get("date") or "")[:10] >= since]
    if (not 2 <= len({str(g["id"]) for g in eligible}) <= 10
            or not 2 <= len({g["player_id"] for g in eligible}) <= 50):
        return None
    import picklog
    import smoke_ns
    path = Path(picklog.DB).resolve()
    # Snapshot by value. The source cache can rotate while the disk is busy.
    payload = json.dumps({"team_id": data["team_id"], "series": data["series"]},
                         separators=(",", ":"), allow_nan=False).encode()
    if len(payload) > _MAX_SNAPSHOT:
        return None
    return (_stamp(path), x.get("_archive_binding"), os.getenv("SCOUT_CS2_LEGACY_1231", "1"),
            smoke_ns.active(), opponent, x["prop"], str(x["scope"]), payload)


def _public(verified):
    if len(verified) > 200:
        return None
    clean = {k: {f: p[f] for f in _FIELDS if f in p} for k, p in verified.items()}
    if len(json.dumps(list(clean.values()), allow_nan=False).encode()) > _MAX_RECEIPT:
        return None
    return clean


def lookup(key):
    with _LOCK:
        entry = _RECENT.get(key)
        if entry and entry[0] > time.monotonic():
            return entry[1], entry[2]
    return None


def _finish(key, initial, read, deadline):
    global _ACTIVE
    keep, pending = initial, True
    try:
        import research_cs2 as R
        _, _, _, _, opponent, prop, scope, snapshot = key
        market = {"opp_name": opponent, "prop": prop, "scope": scope}
        started = time.monotonic()
        if started >= deadline:
            return
        facts, incomplete = read(R, market, json.loads(snapshot), started, until=deadline)
        if _stamp(Path(key[0][0])) != key[0]:
            keep = None
            return
        clean = _public(facts)
        if clean is not None:
            if all(clean.get(k) == p for k, p in initial.items()):
                keep, pending = clean, incomplete
            elif not incomplete or any(k in clean and clean[k] != p for k, p in initial.items()):
                # A complete withdrawal or even a partial contradiction
                # needs a fresh read. A timeout alone cannot erase a line.
                keep = None
    except Exception:
        # A recheck cannot invalidate the first receipt or fail a foreground read.
        pass
    finally:
        with _LOCK:
            now = time.monotonic()
            if now >= deadline or keep is None:
                _RECENT.pop(key, None)
            else:
                _RECENT[key] = (now + (3 if pending else 25), keep, pending)
            _ACTIVE = None


def submit(key, verified, read):
    global _ACTIVE
    try:
        initial = _public(verified)
    except (TypeError, ValueError, OverflowError):
        return
    if initial is None:
        return
    now = time.monotonic()
    with _LOCK:
        for old in [k for k, entry in _RECENT.items() if entry[0] <= now]:
            del _RECENT[old]
        if _ACTIVE is not None or (key in _RECENT and _RECENT[key][0] > now):
            return
        while len(_RECENT) >= 4:
            del _RECENT[next(iter(_RECENT))]
        _ACTIVE = key
        _RECENT[key] = (now + 8, initial, True)
    try:
        threading.Thread(name="cs2-peer-recheck", daemon=True, target=_finish,
                         args=(key, initial, read, now + 8)).start()
    except (OSError, RuntimeError):
        with _LOCK:
            _RECENT.pop(key, None)
            _ACTIVE = None
