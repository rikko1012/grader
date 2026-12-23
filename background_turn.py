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


def on():
    return os.environ.get("SCOUT_ONE_HEAVY", "1").strip().lower() not in ("0", "false", "off", "no")


@contextmanager
def turn(most):
    """-> True while this pass runs alone, False when it goes on beside another one."""
    if not on():
        yield False
        return
    t = time.monotonic()
    mine = _ONE.acquire(blocking=False)
    if not mine:
        STATS["waited"] += 1
        mine = _ONE.acquire(timeout=max(0.0, most))
        STATS["longest_s"] = max(STATS["longest_s"], round(time.monotonic() - t, 2))
    STATS["turns" if mine else "beside"] += 1
    try:
        yield mine
    finally:
        if mine:
            _ONE.release()
