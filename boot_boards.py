"""G8c (SCOUT_SAVED_BOARD_BOOT_0101, default on; "0" = exact prior behavior):
serve the first boards after a website restart at once from the last verified
upstream sports snapshots saved on DATA_DIR, rebuilt through the NEW process's
own code, switches, self-audit holds and current clock.

Unlike board_handoff.bin (which carries pre-rendered bytes across a same-code
SIGTERM shutdown only and rejects any code deploy), saving the raw upstream
sports snapshots periodically while running lets a newly deployed web process:
  1. Re-run its own board builder, eligibility / start-time / quote-expiry
     filters, grading pipeline, and self-audit holds at current `now` — so a
     code deploy never serves stale grades from the previous release.
  2. Answer immediately (0 ms network wait) during cold startup or when the
     sports service is busy, while kicking off the live refresh in the
     background.
  3. Enforce strict per-sport boot age caps (NBA/NFL <= 5 min, Soccer/Tennis
     <= 2 min, new sports <= SNAPSHOT_MAX_AGE_S 3 min), never extend any
     quote/forecast/source/game clock, never overwrite live _SNAP (slip checks
     still require a live sports read), and drop permanently the instant the
     first live board succeeds.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import os
from pathlib import Path
import queue
import threading
import time
import zlib

SWITCH = "SCOUT_SAVED_BOARD_BOOT_0101"
DIR_NAME = "boot_boards_v1"
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_RAW_BYTES = 32 * 1024 * 1024
SAVE_EVERY_S = 25.0

MAX_AGE_S = {
    "nfl": 300.0,
    "nba": 300.0,
    "soccer": 120.0,
    "tennis": 120.0,
    "nhl": 180.0,
    "cbb": 180.0,
    "cfb": 180.0,
    "wnba": 180.0,
    "mlb": 180.0,
    "valorant": 180.0,
    "cod": 180.0,
}

_LOCK = threading.Lock()
_LOADS: dict[str, threading.Event] = {}
_DIR: Path | None = None
_LIVE: set[str] = set()
_CACHE: dict[str, dict] = {}
_LAST_SAVED: dict[str, float] = {}
_PENDING: dict[str, tuple[str, float, dict]] = {}
_WRITE_Q: queue.Queue = queue.Queue()
_WRITER_STARTED = False
STATS = {"saved": 0, "served": 0, "built": 0, "expired": 0, "errors": 0}


def on() -> bool:
    return os.environ.get(SWITCH, "1").strip().lower() not in ("0", "false", "off", "no")


def configure(folder) -> None:
    global _DIR
    with _LOCK:
        _DIR = Path(folder) if folder is not None else None


def reset(*, clear_dir: bool = False) -> None:
    global _DIR
    with _LOCK:
        for done in _LOADS.values():
            done.set()
        _LOADS.clear()
        _LIVE.clear()
        _CACHE.clear()
        _LAST_SAVED.clear()
        _PENDING.clear()
        if clear_dir:
            _DIR = None
        STATS.update(saved=0, served=0, built=0, expired=0, errors=0)


def _dir() -> Path | None:
    # Only a real server start names the folder (server.py, configure): nothing is saved or served before that.
    with _LOCK:
        base = _DIR
    if base is None:
        return None
    return base / DIR_NAME


def mark_live(sport: str) -> None:
    """First live board succeeded: drop any boot fallback for this sport forever."""
    with _LOCK:
        _LIVE.add(sport)
        done = _LOADS.pop(sport, None)
        if done is not None:
            done.set()
        _CACHE.pop(sport, None)


def _write_one(folder: Path, sport: str, kind: str, saved_at: float, data: dict) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"v": 1, "sport": sport, "kind": kind, "saved_at": float(saved_at), "data": data},
            default=str, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
        if len(payload) > MAX_RAW_BYTES:
            return False
        compressed = zlib.compress(payload, 1)
        if len(compressed) + 32 > MAX_FILE_BYTES:
            return False
        digest = hashlib.sha256(compressed).digest()
        target = folder / f"{sport}.bin"
        tmp = target.with_name(f"{sport}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with open(tmp, "wb") as f:
                f.write(digest)
                f.write(compressed)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            os.replace(tmp, target)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        with _LOCK:
            STATS["saved"] += 1
        return True
    except Exception:  # noqa: BLE001 - optional persistence never breaks a live board
        with _LOCK:
            STATS["errors"] += 1
        return False


def _writer_loop() -> None:
    while True:
        item = _WRITE_Q.get()
        try:
            if item is None:
                continue
            folder, sport = item
            with _LOCK:
                entry = _PENDING.pop(sport, None)
            if entry is not None:
                kind, saved_at, data = entry
                _write_one(folder, sport, kind, saved_at, data)
        except Exception:  # noqa: BLE001
            with _LOCK:
                STATS["errors"] += 1
        finally:
            _WRITE_Q.task_done()


def _ensure_writer() -> None:
    global _WRITER_STARTED
    if not _WRITER_STARTED:
        _WRITER_STARTED = True
        threading.Thread(target=_writer_loop, name="boot-boards-save", daemon=True).start()


def _schedule_save(sport: str, kind: str, saved_at: float, data: dict, *, sync: bool = False) -> None:
    if not on() or sport not in MAX_AGE_S:
        return
    folder = _dir()
    if folder is None:
        return
    now = time.time()
    with _LOCK:
        if not sync and now - _LAST_SAVED.get(sport, 0.0) < SAVE_EVERY_S:
            return
        _LAST_SAVED[sport] = now
        if not sync:
            already = sport in _PENDING
            _PENDING[sport] = (kind, float(saved_at), data)
            _ensure_writer()
            if not already:
                _WRITE_Q.put((folder, sport))
            return
    _write_one(folder, sport, kind, saved_at, data)


def save_major(sport: str, head: dict, view_doc: dict | None, more_doc: dict | None, saved_at: float, *, sync: bool = False) -> None:
    if sport in ("nba", "nfl") and isinstance(head, dict):
        _schedule_save(sport, "major", saved_at, {"head": head, "view": view_doc, "more": more_doc}, sync=sync)


def save_expansion(sport: str, doc: dict, saved_at: float, *, sync: bool = False) -> None:
    if sport in ("soccer", "tennis") and isinstance(doc, dict) and isinstance(doc.get("offers"), list):
        _schedule_save(sport, "expansion", saved_at, {"doc": doc}, sync=sync)


def save_newsports(sport: str, doc: dict, saved_at: float, *, sync: bool = False) -> None:
    if sport in MAX_AGE_S and sport not in ("nba", "nfl", "soccer", "tennis") and isinstance(doc, dict):
        _schedule_save(sport, "newsports", saved_at, {"doc": doc}, sync=sync)


def flush(timeout: float = 2.0) -> None:
    """Best-effort flush of any queued disk writes on orderly stop."""
    folder = _dir()
    if folder is None or not on():
        return
    end = time.monotonic() + max(0.0, timeout)
    with _LOCK:
        items = list(_PENDING.items())
        _PENDING.clear()
    for sport, (kind, saved_at, data) in items:
        if time.monotonic() >= end:
            break
        _write_one(folder, sport, kind, saved_at, data)


def _read_disk(sport: str, expected_kind: str, now: float) -> tuple[float, dict] | None:
    folder = _dir()
    if folder is None:
        return None
    path = folder / f"{sport}.bin"
    try:
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        raw = path.read_bytes()
        if len(raw) <= 32 or len(raw) > MAX_FILE_BYTES:
            return None
        digest, compressed = raw[:32], raw[32:]
        if hashlib.sha256(compressed).digest() != digest:
            return None
        unpacked = zlib.decompress(compressed)
        if len(unpacked) > MAX_RAW_BYTES:
            return None
        env = json.loads(unpacked)
        if (not isinstance(env, dict) or env.get("v") != 1 or env.get("sport") != sport
                or env.get("kind") != expected_kind or not isinstance(env.get("data"), dict)):
            return None
        saved_at = float(env["saved_at"])
        max_age = MAX_AGE_S.get(sport, 0.0)
        if not 0.0 <= now - saved_at <= max_age:
            with _LOCK:
                STATS["expired"] += 1
            return None
        return saved_at, env["data"]
    except Exception:  # noqa: BLE001 - damaged/missing file falls back to normal startup
        return None


def _rebuild(srv, sport, kind, now, started, done):
    """Only the owner reads and grades the saved snapshot. A live publish cancels it."""
    try:
        import membudget
        with membudget.optional_turn() as room:
            if room and not done.is_set():
                _load_saved(srv, sport, kind, now, started, done)
    except Exception:  # noqa: BLE001 - a failed saved read never prevents a live answer
        with _LOCK:
            STATS["errors"] += 1
    finally:
        with _LOCK:
            if _LOADS.get(sport) is done:
                _LOADS.pop(sport)
        done.set()


def _load_saved(srv, sport, kind, now, started, done):
    import board_handoff
    import grade_every
    import workspace_api as api

    def clock():
        # Include disk, rebuild, grade and compression time, also for injected clocks.
        return now + (time.monotonic() - started)

    loaded = _read_disk(sport, kind, clock())
    if not loaded or done.is_set():
        return
    saved_at, data = loaded
    state = board_handoff.state_of(sport)
    built_at = clock()
    if kind == "major":
        import workspace_sports as ws
        raw, meta = ws.build_boot_body(sport, data.get("head"), data.get("view"), data.get("more"), saved_at, built_at)
    elif kind == "expansion":
        import workspace_expansion as we
        raw, meta = we.build_boot_body(sport, data.get("doc"), saved_at, built_at)
    else:
        import workspace_newsports as wn
        if sport not in wn.enabled():
            return
        raw, meta = wn.build_boot_body(sport, data.get("doc"), saved_at, built_at)
    del data, loaded
    if not isinstance(raw, bytes) or not raw or not meta or done.is_set():
        return
    hard = min(saved_at + MAX_AGE_S[sport], float(meta.get("until") or float("inf")))
    first = board_handoff.first_lock(raw, built_at)
    if first is not None:
        hard = min(hard, first)

    def current():
        return not done.is_set() and clock() < hard

    if not current():
        return
    body = api._held_body(sport, raw, None)
    del raw
    if grade_every.enabled():
        # Same primary grade pass as grade_every._make. A temporary board
        # must never queue on, or publish over, the live grade cache.
        funding = {}
        body = grade_every.build(sport, body, drop=True, funding=funding, report=False, checkpoint=current)[0]
        for key in ("until", "poll_until", "exchange_until", "alternate_until", "donor_until"):
            if funding.get(key) is not None:
                hard = min(hard, funding[key])
    if not body or not current():
        return
    etag, br = srv.compress_br(body, "application/json")
    if not current() or not on() or state != board_handoff.state_of(sport):
        return
    with _LOCK:
        if _LOADS.get(sport) is not done or sport in _LIVE or not current():
            return
        _CACHE[sport] = dict(body=body, etag=etag, br=br, saved_at=saved_at, hard=hard, state=state)
        STATS["built"] += 1


def _serve(srv, sport: str, kind: str, now: float | None = None) -> dict | None:
    if not on() or sport not in MAX_AGE_S:
        return None
    import board_handoff
    started = time.monotonic()
    now = time.time() if now is None else float(now)

    def cached():
        with _LOCK:
            item = _CACHE.get(sport)
        if item is None:
            return None
        valid = on() and item["state"] == board_handoff.state_of(sport)
        with _LOCK:
            if _CACHE.get(sport) is not item or sport in _LIVE:
                return None
            if not valid or now + (time.monotonic() - started) >= item["hard"]:
                _CACHE.pop(sport)
                return None
            STATS["served"] += 1
        return {"body": item["body"], "etag": item["etag"], "br": item["br"]}

    answer = cached()
    if answer is not None:
        return answer
    with _LOCK:
        if _DIR is None or sport in _LIVE:
            return None
        done = _LOADS.get(sport)
        owner = done is None and sport not in _CACHE
        if owner:
            _LOADS[sport] = done = threading.Event()
    if owner:
        try:
            ctx = contextvars.copy_context()
            threading.Thread(target=ctx.run, args=(_rebuild, srv, sport, kind, now, started, done),
                             name="boot-board-" + sport, daemon=True).start()
        except (RuntimeError, OSError, MemoryError):
            with _LOCK:
                if _LOADS.get(sport) is done:
                    _LOADS.pop(sport)
                STATS["errors"] += 1
            done.set()
    # A joiner shares the original reader budget with the live path. Never
    # strand a member on a lock behind a 60s build. A retry joins the same work.
    if done is not None:
        board_handoff.wait_first(done)
    return cached()


def first_major(srv, sport: str, now: float | None = None) -> dict | None:
    if sport not in ("nba", "nfl"):
        return None
    return _serve(srv, sport, "major", now)


def first_league(srv, sport: str, now: float | None = None) -> dict | None:
    if sport in ("soccer", "tennis"):
        return _serve(srv, sport, "expansion", now)
    if sport in MAX_AGE_S and sport not in ("nba", "nfl"):
        return _serve(srv, sport, "newsports", now)
    return None


def state() -> dict:
    with _LOCK:
        return {"on": on(), "live": sorted(_LIVE), "cached": sorted(_CACHE), **STATS}
