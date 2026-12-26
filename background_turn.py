"""mem-1223 (SCOUT_ONE_HEAVY, default on; "0" = as before): one large background remake at a time over all sports.

A board answer, its picture list and the cards' price index each lay 60 to 150 MB of rows and texts side by side while they are made.
The NBA and the NFL pass, and the card index behind them, used to run at the same moment, so the peaks added up.

turn(most) lets the running one finish first, for at most `most` seconds, then goes on beside it: nothing is ever skipped and nothing can
wait for ever. Only a background thread calls it, as its first step and with no lock in its hand. A member's request never does."""
import os
import threading
import time
from contextlib import contextmanager

_ONE = threading.Lock()
STATS = {"turns": 0, "waited": 0, "beside": 0, "longest_s": 0.0}
_REFRESH = threading.Lock()
REFRESH_S = 8.0
REFRESHED = {"turns": 0, "waited": 0, "beside": 0, "longest_s": 0.0}


def on():
    return os.environ.get("SCOUT_ONE_HEAVY", "1").strip().lower() not in ("0", "false", "off", "no")


@contextmanager
def turn(most):
    """-> True while this pass runs alone, False when it goes on beside another one."""
    with _alone(_ONE, STATS, most) as mine:
        yield mine


@contextmanager
def refresh():
    """mem-1224: the same for the shared answers server.shared remakes behind a reader who already has the last one. Several of them used
    to run at once (a board, its price sheet and +EV in the same minute: 2.2 to 3.5 GB, Dec 24), and the room they took stayed with the
    process. A lock of its own, because a refresh may start a pass that asks for turn(). Waits at most REFRESH_S, then goes on beside."""
    with _alone(_REFRESH, REFRESHED, REFRESH_S) as mine:
        yield mine


@contextmanager
def _alone(lock, stats, most):
    if not on():
        yield False
        return
    t = time.monotonic()
    mine = lock.acquire(blocking=False)
    if not mine:
        stats["waited"] += 1
        mine = lock.acquire(timeout=max(0.0, most))
        stats["longest_s"] = max(stats["longest_s"], round(time.monotonic() - t, 2))
    stats["turns" if mine else "beside"] += 1
    try:
        yield mine
    finally:
        if mine:
            lock.release()


# mem-1226. A timeout on _ONE or _REFRESH used to let *every* waiter
# allocate at once. Check real process headroom after those waits. Never
# hold a lock while a caller waits for a related key, and never queue hits.
# A tab and the snapshots it calls share one reservation on the same thread.
LOCAL = threading.local()
COLD_WAIT_S = 3.0
RECHECK_S = .10
MAX_LEADERS = 3
_HEAVY = threading.BoundedSemaphore(MAX_LEADERS)
# The next board, card or price read can arrive just after a burst of warmers.
# A full set of optional leaders would otherwise block it before _WAITING sees it.
_OPTIONAL = threading.BoundedSemaphore(MAX_LEADERS - 1)
COUNTS = {"running": 0, "high": 0, "delayed": 0, "admitted": 0, "deferred": 0}
_WAITING = 0
_BOARD_WAITING = 0
_COUNTER_LOCK = threading.Lock()
_BY_KIND = {"cold": {}, "optional": {}}
_KINDS = ("boards", "edge", "sheet", "cut", "ev", "cards", "grade", "prices")


def _row(kind, optional):
    # Called under _COUNTER_LOCK. Never retain request keys, routes or caller-supplied labels.
    group = _BY_KIND["optional" if optional else "cold"]
    label = kind if type(kind) is str and kind in _KINDS else "other"
    return group.setdefault(label, {})


def _add(row, event):
    row[event] = row.get(event, 0) + 1


def _wait_peak(row, started):
    row["max_wait_ms"] = max(row.get("max_wait_ms", 0), round(1000 * (time.monotonic() - started)))


def cold_failure(kind, event, *, admission=False):
    """One outer shared() result. A child used to build another answer isn't a second reader."""
    if getattr(LOCAL, "building", False) or event not in ("leader_503", "joined_503", "cached_503", "wait_timeouts"):
        return
    with _COUNTER_LOCK:
        row = _row(kind, False)
        _add(row, event)
        if admission:
            _add(row, "admission_503")


def report():
    """Private counters since this process started. No per-request storage."""
    with _COUNTER_LOCK:
        detail = {mode: {kind: dict(row) for kind, row in rows.items()} for mode, rows in _BY_KIND.items()}
        return dict(COUNTS, cap=MAX_LEADERS, enabled=pressure_on(), by_class=detail, waiting_capacity=_WAITING)


def pressure_on():
    return on() and os.environ.get("SCOUT_WEB_HEADROOM", "1").strip().lower() not in ("0", "false", "off", "no")


@contextmanager
def discovery():
    """Inventory reads can help populate the cache but never take its last build slot."""
    prior = getattr(LOCAL, "discovery", False)
    if not prior:
        LOCAL.discovery_deferred = False
        LOCAL.discovery_until = 0
    LOCAL.discovery = True
    try:
        yield
    finally:
        LOCAL.discovery = prior
        if not prior:
            LOCAL.discovery_deferred = False
            LOCAL.discovery_until = 0


def discovered_busy(stale_until=0):
    if discovering():
        LOCAL.discovery_deferred = True
        LOCAL.discovery_until = stale_until


def discovery_stale():
    """A prior 200 is inside its original stale window on this thread."""
    return discovering() and time.time() < getattr(LOCAL, "discovery_until", 0)


def discovery_deferred():
    return discovering() and getattr(LOCAL, "discovery_deferred", False)


def discovering():
    return getattr(LOCAL, "discovery", False) and pressure_on()


def _take_slot(optional, kind, waited):
    if not _HEAVY.acquire(blocking=False):
        return False
    if ((optional and (_WAITING or discovering())) or
            (kind != "boards" and (_BOARD_WAITING or (_WAITING and not waited)))):
        # Leave the last slot for an earlier member, even if a second price
        # read arrives between polls. The primary board still has priority.
        try:
            return _HEAVY.acquire(blocking=False)
        finally:
            _HEAVY.release()
    return True


@contextmanager
def allocation(reserve_mb, *, optional=False, kind="other"):
    """Limit only allocation *leaders*. Cache hits and coalesced readers take no permit.

    An optional refresh already handed back the current copy. A cold request
    gets a short chance for an earlier build to finish. A nested input must
    never queue behind its own caller. All limits are released on failure.
    """
    global _WAITING, _BOARD_WAITING
    if not pressure_on():
        yield True
        return
    import membudget
    if getattr(LOCAL, "building", False):
        # A small parent can need a larger child. Increase only by the
        # difference, without competing with this thread for another slot.
        with membudget.optional_turn(reserve_mb) as allowed:
            if not allowed:
                with _COUNTER_LOCK:
                    COUNTS["deferred"] += 1
                    _add(_row(kind, optional or getattr(LOCAL, "optional", False)), "nested_memory")
            yield allowed
        return
    started = time.monotonic()
    end = started + (0 if optional else COLD_WAIT_S)
    waited = False
    # The price and card routes can spend a few more polls behind a board
    # that really is finishing. Never extend a memory refusal or a stalled queue.
    progress = None
    while True:
        reason = "capacity"
        acquired = _take_slot(optional, kind, waited)
        if acquired and optional and not _OPTIONAL.acquire(blocking=False):
            _HEAVY.release()
            acquired = False
        if acquired:
            reason = "memory"
            try:
                with membudget.optional_turn(reserve_mb) as allowed:
                    if allowed:
                        LOCAL.building = True
                        LOCAL.optional = optional
                        with _COUNTER_LOCK:
                            COUNTS["running"] += 1
                            COUNTS["high"] = max(COUNTS["running"], COUNTS["high"])
                            COUNTS["admitted"] += 1
                            row = _row(kind, optional)
                            _add(row, "admitted")
                            if waited:
                                _wait_peak(row, started)
                        try:
                            yield True
                        finally:
                            LOCAL.building = LOCAL.optional = False
                            with _COUNTER_LOCK:
                                COUNTS["running"] -= 1
                        return
            finally:
                if optional:
                    _OPTIONAL.release()
                _HEAVY.release()
        if reason == "memory":
            progress = None
            end = min(end, started + COLD_WAIT_S)
        left = end - time.monotonic()
        if left <= 0 and progress is not None:
            with _COUNTER_LOCK:
                if COUNTS["admitted"] - COUNTS["running"] > progress:
                    # Still inside the 10s shared read and 15s client limits.
                    end += min(1.5, COLD_WAIT_S / 2)
                    left = end - time.monotonic()
                    if left > 0:
                        _add(_row(kind, False), "capacity_grace")
                progress = None
        if left <= 0:
            with _COUNTER_LOCK:
                COUNTS["deferred"] += 1
                row = _row(kind, optional)
                _add(row, "deferred_" + reason)
                if not optional:
                    _wait_peak(row, started)
            yield False
            return
        if not waited:
            with _COUNTER_LOCK:
                COUNTS["delayed"] += 1
                if reason == "capacity" and not optional and kind in ("cards", "edge"):
                    progress = COUNTS["admitted"] - COUNTS["running"]
                _add(_row(kind, optional), "delayed_" + reason)
            waited = True
        if reason == "capacity":
            with _COUNTER_LOCK:
                _WAITING += 1
                if kind == "boards":
                    _BOARD_WAITING += 1
            try:
                time.sleep(min(RECHECK_S, left))
            finally:
                with _COUNTER_LOCK:
                    _WAITING -= 1
                    if kind == "boards":
                        _BOARD_WAITING -= 1
        else:
            time.sleep(min(RECHECK_S, left))
