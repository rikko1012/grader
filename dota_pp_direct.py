"""dota_pp_direct.py - PrizePicks' Dota 2 lines read by the grader itself (partner API, league 174), for the Dota member board.

Why (owner 2026-12-03 "PrizePicks Dota board is full"): the board read only the collector's saved snapshot
(dota.scraper_state 'prizepicks_board_v1'). At 04:55Z that copy was 30+ minutes old and held 10 lines while the partner API
listed 108. The grader already reads the same partner API for CS2 (prizepicks.py, league 265); this reads league 174 the
same way, including its complete-board paging rule (a partial board is a failed read, never shown).

A member request never waits on PrizePicks. board() returns what is in memory and starts at most ONE background read when
the last read or attempt is older than REFRESH (700 members at once start one read; a failed read is not retried before
REFRESH). A failed read keeps the last good board. workspace_dota uses this board while it is younger than FRESH_S and
falls back to the collector snapshot otherwise (cold start, partner API down), so the board never gets worse than before.

A successful read with zero Dota lines is a real empty board (Codex 2026-12-03 decision 3), not a failure.
SCOUT_DOTA_PP_DIRECT (default on); '0' = the collector snapshot only, as before. The research path (dota_projection_*)
still reads the collector snapshot.
"""
import os
import threading
import time
from datetime import datetime, timezone

import prizepicks

LEAGUE = 174                # Dota 2 on PrizePicks (workspace_dota.normalize keeps league 174 rows only)
REFRESH = 2 * 60            # the CS2 direct read's pace: one read per 2 minutes at most, a failed one included
FRESH_S = 15 * 60           # a direct board younger than this is used; older -> the collector snapshot
BUSY_MAX = 120              # a read still running after this long no longer blocks the next one (its answer is ignored)
TIMEOUT = 25                # prizepicks._direct_page's read timeout (background only)

_B = {"at": 0.0, "tried": 0.0, "body": None, "seen": None, "error": None, "busy": 0.0, "gen": 0}
_LOCK = threading.Lock()


def enabled():
    return os.environ.get("SCOUT_DOTA_PP_DIRECT", "1") != "0"


def reset():
    with _LOCK:
        _B.update(at=0.0, tried=0.0, body=None, seen=None, error=None, busy=0.0, gen=_B["gen"] + 1)


def _fetch():
    """The one network call (tests replace it): prizepicks' complete-board read with the Dota league."""
    import requests

    def get(url, params=None, **kw):
        kw["timeout"] = TIMEOUT
        return requests.get(url, params=dict(params or {}, league_id=LEAGUE), **kw)
    return prizepicks._direct_read(get)


def _stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _refresh(gen):
    try:
        body = _fetch()
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise ValueError("unexpected PrizePicks response")
        import workspace_dota
        workspace_dota.normalize(body, time.time())     # a body the board cannot read is a failed read, never an empty board
        with _LOCK:
            if gen == _B["gen"]:
                now = time.time()
                _B.update(at=now, body=body, seen=_stamp(now), error=None)
    except Exception as e:                              # keep the last good board; the next read waits REFRESH
        with _LOCK:
            if gen == _B["gen"]:
                _B["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    finally:
        with _LOCK:
            if gen == _B["gen"]:
                _B["busy"] = 0.0


def board(now=None):
    """{'at', 'body', 'seen', 'error', 'tried'} in memory now; starts at most one background read; never waits."""
    now = time.time() if now is None else now
    with _LOCK:
        busy = _B["busy"] and now - _B["busy"] < BUSY_MAX
        start = not busy and now - max(_B["at"], _B["tried"]) > REFRESH
        if start:
            _B["gen"] += 1
            _B.update(busy=now, tried=now)
            gen = _B["gen"]
        out = {k: _B[k] for k in ("at", "body", "seen", "error", "tried")}
    if start:
        threading.Thread(target=_refresh, args=(gen,), daemon=True, name="dota-pp-direct").start()
    return out


def current(now=None):
    """(body, observed_iso) when the direct board is fresh enough to use, else None (caller uses the collector snapshot)."""
    if not enabled():
        return None
    now = time.time() if now is None else now
    b = board(now)
    if b["at"] and b["body"] is not None and 0 <= now - b["at"] <= FRESH_S:
        return b["body"], b["seen"]
    return None
