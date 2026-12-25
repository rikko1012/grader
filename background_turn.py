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
