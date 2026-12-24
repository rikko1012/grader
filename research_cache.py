"""research-1220: the research layer's own bounded cache (700 members at once).

One read per key at a time (single flight: callers arriving while it runs wait for it, never a read of their own), the answer
kept `ttl` seconds in a byte-bounded LRU (membudget.BudgetLRU, RESEARCH_MEM_MB, default 48 MB), and the transient-failure rule:
a failed read keeps serving the last good answer (retried after FAIL_TTL s) and is never stored as "no data"; with no good answer
the failure is handed to everyone asking for FAIL_TTL s (one retry per key per FAIL_TTL whatever the load), then raised again.
No database, network or sport import here."""
import threading
import time

import membudget

FAIL_TTL = 30
WAIT = 1.25                    # give back the request worker if another caller's read is slow


class Unavailable(RuntimeError):
    """The read failed and no good answer is kept."""


class Busy(RuntimeError):
    """The leader's read is still running after WAIT seconds."""


_MEM = membudget.BudgetLRU("research", membudget.env_mb("RESEARCH_MEM_MB", 48))
_FLIGHTS = {}
_LOCK = threading.Lock()
STATS = {"reads": 0, "hits": 0, "stale": 0, "failed": 0, "busy": 0}


def clear():
    with _LOCK:
        _FLIGHTS.clear()
    _MEM.clear()


def peek(key):
    """The kept good answer (any age) or None."""
    hit = _MEM.get(key)
    return hit[1] if hit is not None and hit[2] else None


def fresh(key):
    """The kept good answer while it is young, else None."""
    hit = _MEM.get(key)
    return hit[1] if hit is not None and hit[2] and time.time() < hit[0] else None


def keep_old(key, val):
    """A good answer from elsewhere (a copy on disk): shown by peek(), read again by the next fetch()."""
    _MEM.put(key, (0.0, val, True))


def fetch(key, read, ttl, wait=WAIT):
    """read() once per key per ttl seconds, shared. -> the answer. Raises Unavailable / Busy (never a made-up answer)."""
    now = time.time()
    hit = _MEM.get(key)
    if hit is not None and now < hit[0]:
        if hit[2]:
            STATS["hits"] += 1
            return hit[1]
        raise Unavailable(str(hit[1]))
    with _LOCK:
        ev = _FLIGHTS.get(key)
        lead = ev is None
        if lead:
            ev = _FLIGHTS[key] = threading.Event()
    if not lead:
        if not ev.wait(wait):
            raise Busy(str(key)[:80])
        hit = _MEM.get(key)
        if hit is None:
            raise Busy(str(key)[:80])                  # the leader found its read slots busy and kept nothing: try again
        if hit[2]:
            return hit[1]
        raise Unavailable(str(hit[1]))
    try:
        STATS["reads"] += 1
        try:
            val = read()
        except Busy:
            # no free read slot: load, not a failed read - nothing is stored (the next request tries again at once), the last
            # good answer is served when there is one
            STATS["busy"] = STATS.get("busy", 0) + 1
            if hit is not None and hit[2]:
                STATS["stale"] += 1
                return hit[1]
            raise
        except Exception as e:                       # noqa: BLE001 - the transient-failure rule below
            STATS["failed"] += 1
            old = hit if hit is not None and hit[2] else None
            if old is not None:
                STATS["stale"] += 1
                _MEM.put(key, (now + FAIL_TTL, old[1], True))     # the last good answer, re-read after FAIL_TTL
                return old[1]
            _MEM.put(key, (now + FAIL_TTL, f"{type(e).__name__}", False), cost=200)
            raise Unavailable(type(e).__name__) from e
        _MEM.put(key, (time.time() + ttl, val, True))
        return val
    finally:
        with _LOCK:
            _FLIGHTS.pop(key, None)
        ev.set()
