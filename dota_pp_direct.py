"""dota_pp_direct.py - PrizePicks' Dota 2 lines read by the grader itself (partner API, league 174). The Dota board's ONLY
PrizePicks source (owner 2026-12-03: "Keep it like that get rid of the scrapers version without losing data").

Why: the board read the collector's saved snapshot (dota.scraper_state 'prizepicks_board_v1'). At 04:55Z that copy was 30+
minutes old and held 10 lines while the partner API listed 108. The grader already reads the same partner API for CS2
(prizepicks.py, league 265); this reads league 174 the same way, with its complete-board paging rule (a partial board is a
failed read, never shown).

Nothing is lost:
- SNAPSHOT (DATA_DIR/.cache/dota_pp_last.json): the last good board, written atomically after every successful read and
  loaded again after a restart or deploy, so the board does not blank out while the first read runs.
- LINES (DATA_DIR/.cache/dota_pp_lines.jsonl): append-only history of every line the grader sees - one row the first time a
  projection id appears and one each time its line, status, sides or start change. Never rewritten or pruned; a hard size
  cap only skips new rows (counted), it never deletes.
- The collector's own tables (prop_line_snapshots, scraper_state) are only ever read, never touched; their history stays
  available to the card history and the evaluation.

A member request never waits on PrizePicks. board() returns what is in memory and starts at most ONE background read when
the last read or attempt is older than REFRESH (700 members at once start one read; a failed read is not retried before
REFRESH). A failed read keeps the last good board: 'ok' while FRESH_S old, then 'stale', then dropped after KEEP_S.
A successful read with zero Dota lines is a real empty board (Codex 2026-12-03 decision 3).

SCOUT_DOTA_PP_DIRECT (default on); '0' = the collector snapshot, as before (emergency rollback only).
"""
import hashlib
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import prizepicks
from bo3 import DATA_DIR

LEAGUE = 174                # Dota 2 on PrizePicks (workspace_dota.normalize keeps league 174 rows only)
REFRESH = 2 * 60            # the CS2 direct read's pace: one read per 2 minutes at most, a failed one included
FRESH_S = 30 * 60           # dota_history.FRESH_SECONDS: younger = 'ok'
KEEP_S = prizepicks.STALE_MIN * 60      # older than this the board is dropped ('failed'), as the CS2 PrizePicks board
RESEARCH_MAX_S = 30 * 60    # research forecasts use only a board this young (the old collector rule)
POLL_S = 20                 # poll_forever wake-up (a 120 s sleep would skip every other read: 'at' is the read's end)
BUSY_MAX = 120              # a read still running after this long no longer blocks the next one (its answer is ignored)
# esm-1211 bounded failure backoff: the first retry after a failed read waits REFRESH as before, each further consecutive failure
# doubles the wait up to BACKOFF_MAX; a provider Retry-After is honoured up to RETRY_AFTER_MAX. Both stay under FRESH_S, so a
# recovered feed is read again before its board turns stale. A success resets it. The last good read keeps its own time.
BACKOFF_MAX = 600
RETRY_AFTER_MAX = 900
TIMEOUT = 25                # prizepicks._direct_page's read timeout (background only)
LINES_MAX_BYTES = 200 * 1024 * 1024
FAILED = "Grader could not read this feed just now"
SNAPSHOT = Path(DATA_DIR) / ".cache" / "dota_pp_last.json"
LINES = Path(DATA_DIR) / ".cache" / "dota_pp_lines.jsonl"

_B = {"at": 0.0, "tried": 0.0, "body": None, "seen": None, "error": None, "busy": 0.0, "gen": 0, "loaded": False,
      "fails": 0, "retry_after": 0.0}
_LOCK = threading.Lock()
_SEEN = {"by": None}        # projection id -> last written line-state digest (rebuilt from LINES once)
STATS = {"lines_written": 0, "lines_skipped_cap": 0, "save_errors": 0, "lines_errors": 0, "polls": 0}


def enabled():
    return os.environ.get("SCOUT_DOTA_PP_DIRECT", "1") != "0"


def reset():
    with _LOCK:
        _B.update(at=0.0, tried=0.0, body=None, seen=None, error=None, busy=0.0, gen=_B["gen"] + 1, loaded=False, fails=0,
                  retry_after=0.0, held=False)
        _SEEN["by"] = None


def _fetch():
    """The one network call (tests replace it): prizepicks' complete-board read with the Dota league."""
    import requests
    import feedgate
    send = feedgate.wrap_get(requests.get, "web")     # feeds-noblock-1221: the web service's shared PrizePicks gate

    def get(url, params=None, **kw):
        kw["timeout"] = TIMEOUT
        return send(url, params=dict(params or {}, league_id=LEAGUE), **kw)
    return prizepicks._direct_read(get)


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _epoch(iso):
    return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()


def _save_snapshot(body, seen):
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    tmp = SNAPSHOT.with_name(SNAPSHOT.name + f".{os.getpid()}.part")   # not *.tmp: kvstore.migrate() deletes those in .cache
    tmp.write_text(json.dumps({"observed_at": seen, "body": body}), encoding="utf-8")
    os.replace(tmp, SNAPSHOT)


def load_saved(max_age, now=None):
    """(body, observed_iso) from SNAPSHOT when it is no older than max_age, else None. Any process can call it (research job)."""
    now = time.time() if now is None else now
    try:
        saved = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        body, seen = saved["body"], saved["observed_at"]
        if isinstance(body, dict) and isinstance(body.get("data"), list) and 0 <= now - _epoch(seen) <= max_age:
            return body, seen
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _line_rows(body, seen):
    """One compact row per projection: what a line IS at this read (no derived fields)."""
    inc = {(x.get("type"), str(x.get("id"))): x for x in body.get("included") or []}
    for p in body.get("data") or []:
        a, rel = p.get("attributes") or {}, p.get("relationships") or {}

        def ref(name):
            d = (rel.get(name) or {}).get("data") or {}
            return str(d.get("id")) if d.get("id") is not None else None
        player = inc.get(("new_player", ref("new_player")), {}).get("attributes") or {}
        dur = inc.get(("duration", ref("duration")), {}).get("attributes") or {}
        state = {"id": str(p.get("id")), "line": a.get("line_score"), "stat": a.get("stat_display_name") or a.get("stat_type"),
                 "period": dur.get("name"), "odds_type": a.get("odds_type"), "status": a.get("status"),
                 "allowed_wager_types": a.get("allowed_wager_types"), "adjusted_odds": a.get("adjusted_odds"),
                 "start_time": a.get("start_time"), "league": ref("league"), "game": ref("game"),
                 "player_id": ref("new_player"), "player": player.get("name"), "team": player.get("team")}
        yield state


def _record_lines(body, seen):
    """Append the lines that are new or changed since the last row written for them. Never rewrites the file."""
    if _SEEN["by"] is None:
        by = {}
        try:
            with LINES.open(encoding="utf-8") as f:
                for ln in f:
                    try:
                        r = json.loads(ln); by[r["id"]] = r["digest"]
                    except (ValueError, KeyError, TypeError):
                        continue
        except OSError:
            pass
        _SEEN["by"] = by
    out = []
    for st in _line_rows(body, seen):
        dig = hashlib.sha256(json.dumps(st, sort_keys=True, default=str).encode()).hexdigest()[:16]
        if _SEEN["by"].get(st["id"]) != dig:
            out.append(dict(st, digest=dig, seen_at=seen, first=st["id"] not in _SEEN["by"]))
    if not out:
        return
    LINES.parent.mkdir(parents=True, exist_ok=True)
    size = LINES.stat().st_size if LINES.exists() else 0
    if size > LINES_MAX_BYTES:
        STATS["lines_skipped_cap"] += len(out)
        return
    lead = ""
    if size:                                            # a row torn by a crash stays on its own line (the rebuild skips it)
        with LINES.open("rb") as f:
            f.seek(-1, os.SEEK_END)
            lead = "" if f.read(1) == b"\n" else "\n"
    with LINES.open("a", encoding="utf-8") as f:
        f.write(lead + "".join(json.dumps(r, default=str) + "\n" for r in out))
    for r in out:                                       # marked written only once the rows are on disk
        _SEEN["by"][r["id"]] = r["digest"]
    STATS["lines_written"] += len(out)


def _refresh(gen):
    try:
        body = _fetch()
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise ValueError("unexpected PrizePicks response")
        import workspace_dota
        workspace_dota.normalize(body, time.time())     # a body the board cannot read is a failed read, never an empty board
        now = time.time()
        seen = _iso(now)
        with _LOCK:
            if gen != _B["gen"]:
                return
            _B.update(at=now, body=body, seen=seen, error=None, fails=0, retry_after=0.0, held=False)
        try:                                            # persistence never fails the read; counted instead
            _save_snapshot(body, seen)
        except Exception:
            STATS["save_errors"] += 1
        try:                                            # the line history is written even when the board save failed
            _record_lines(body, seen)
        except Exception:
            STATS["lines_errors"] += 1
    except Exception as e:                              # keep the last good board; the next read waits next_wait()
        with _LOCK:
            if gen == _B["gen"] and getattr(e, "held", False) and hasattr(e, "until"):
                # feeds-noblock-1221: the shared gate sent nothing (hold / budget / pace) - not a failed read
                _B["retry_after"] = max(0.0, float(e.wait))
                _B["held"] = True
                return
            if gen == _B["gen"]:
                _B["held"] = False
                _B["error"] = f"{type(e).__name__}: {str(e)[:160]}"
                _B["fails"] = _B.get("fails", 0) + 1
                _B["retry_after"] = _retry_after(e)
    finally:
        with _LOCK:
            if gen == _B["gen"]:
                _B["busy"] = 0.0


def _retry_after(e):
    """A provider's Retry-After in seconds (requests' HTTPError carries the response), bounded; 0 when absent or unreadable."""
    raw = str(((getattr(getattr(e, "response", None), "headers", None) or {}).get("Retry-After")) or 0).strip()
    try:
        v = float(raw)
    except (TypeError, ValueError):
        try:                                # audit-1215 #37: the HTTP-date form of Retry-After
            from email.utils import parsedate_to_datetime
            v = parsedate_to_datetime(raw).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError, OSError):
            return 0.0
    return max(0.0, min(v, RETRY_AFTER_MAX))


def next_wait():
    """Seconds after the last read or attempt before the next read may start (REFRESH, or the bounded failure backoff)."""
    n = _B.get("fails", 0)
    if _B.get("held") and not n:
        return max(1.0, _B.get("retry_after") or 0.0)
    wait = REFRESH if n <= 1 else min(BACKOFF_MAX, REFRESH * 2 ** (n - 1))
    return max(wait, _B.get("retry_after") or 0.0)


def board(now=None):
    """{'at', 'body', 'seen', 'error', 'tried'} in memory now (the saved board after a restart); starts at most one background
    read; never waits."""
    now = time.time() if now is None else now
    with _LOCK:
        if not _B["loaded"]:
            _B["loaded"] = True
            saved = load_saved(KEEP_S, now)
            if saved and not _B["at"]:
                _B.update(body=saved[0], seen=saved[1], at=_epoch(saved[1]))
        busy = _B["busy"] and now - _B["busy"] < BUSY_MAX
        start = not busy and now - max(_B["at"], _B["tried"]) > next_wait()
        if start:
            _B["gen"] += 1
            _B.update(busy=now, tried=now)
            gen = _B["gen"]
        out = {k: _B[k] for k in ("at", "body", "seen", "error", "tried")}
        out["busy"] = bool(start or busy)
    if start:
        try:
            threading.Thread(target=_refresh, args=(gen,), daemon=True, name="dota-pp-direct").start()
        except Exception as e:                          # no thread available: keep what is shown, try again after REFRESH
            with _LOCK:
                if gen == _B["gen"]:
                    _B.update(busy=0.0, error=f"{type(e).__name__}: {str(e)[:160]}")
    return out


def reading():
    """True while a background read is running: the board build is then kept only a few seconds, so the new read shows
    as soon as it lands instead of after the 60 s board cache."""
    with _LOCK:
        return bool(_B["busy"]) and time.time() - _B["busy"] < BUSY_MAX


def feed(b, now):
    """(feed state, usable) with the other feeds' words: loading before the first read, ok, stale, failed. With no usable
    board while a read is running the feed is 'loading' (rebuilt within seconds), never 'failed'."""
    if (not b["at"] or now - b["at"] > KEEP_S) and b.get("busy") and not b["error"]:   # a retry after a failure stays 'failed'
        return {"state": "loading", "at": b["seen"] if b["at"] else None, "error": None}, False
    if not b["at"]:
        if b["error"]:
            return {"state": "failed", "at": None, "error": FAILED}, False
        return {"state": "loading", "at": None, "error": None}, False
    age = now - b["at"]
    if age > KEEP_S:
        return {"state": "failed", "at": b["seen"], "error": FAILED}, False
    return {"state": "ok" if age <= FRESH_S else "stale", "at": b["seen"], "error": FAILED if b["error"] else None}, True


def poll_forever(sleep=time.sleep):
    """Background reader (server.py starts it): keeps the board and its line history current even when nobody opens the
    Dota board. Wakes every POLL_S; board() itself starts a read only when the last one is older than REFRESH, so reads run
    about every 2 minutes. Reads only while Dota and the direct read are on. The collector keeps running: its
    prop_line_snapshots table is what the research export and the evaluation read - do not retire it on this basis."""
    sleep(30)
    warm_left = 40  # up to ~13 min while the other startup jobs and first capture take turns
    while True:
        try:
            if os.environ.get("SCOUT_DOTA_ENABLED") == "1" and enabled():
                board()
                STATS["polls"] += 1
        except Exception:
            pass
        if warm_left:
            warm_left -= 1
            try:
                import dota_restart
                if dota_restart.warm():
                    warm_left = 0
            except Exception:
                pass  # Cold or unavailable local cache. Normal readers still run.
        sleep(POLL_S)


def status():
    """Owner diagnostics: the read's state and the persistence counters (no secrets, no bodies)."""
    with _LOCK:
        b = {k: _B[k] for k in ("at", "seen", "error", "tried")}
        busy = bool(_B["busy"])
        rows = len(((_B.get("body") or {}).get("data")) or [])
    try:
        size = LINES.stat().st_size
    except OSError:
        size = 0
    return {"enabled": enabled(), "observed_at": b["seen"], "lines_on_board": rows, "last_error": b["error"], "reading": busy,
            "line_history_bytes": size, **STATS}


def research_board():
    """The PrizePicks board for the research forecast writers (dota_projection_forward / _job): the grader's own saved
    board, no older than RESEARCH_MAX_S. Where there is no such board (the direct read switched off, or a run away from the
    web service's disk) the collector snapshot, read only, as before this change."""
    import dota_history
    saved = load_saved(RESEARCH_MAX_S) if enabled() else None
    return saved if saved is not None else dota_history.board()
