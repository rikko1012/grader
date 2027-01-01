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
_SPORT_LOCKS: dict[str, threading.Lock] = {}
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
        _LIVE.clear()
        _CACHE.clear()
        _LAST_SAVED.clear()
        _PENDING.clear()
        if clear_dir:
            _DIR = None
        STATS.update(saved=0, served=0, built=0, expired=0, errors=0)


def _dir() -> Path | None:
    with _LOCK:
        base = _DIR
    if base is None:
        env_dir = os.environ.get("CS2_DATA_DIR")
        if env_dir:
            p = Path(env_dir)
            if p.is_dir():
                base = p
    if base is None:
        return None
    return base / DIR_NAME


def _sport_lock(sport: str) -> threading.Lock:
    with _LOCK:
        lk = _SPORT_LOCKS.get(sport)
        if lk is None:
            lk = _SPORT_LOCKS[sport] = threading.Lock()
        return lk


def mark_live(sport: str) -> None:
    """First live board succeeded: drop any boot fallback for this sport forever."""
    with _LOCK:
        _LIVE.add(sport)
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


def _finalize(srv, sport: str, raw_body: bytes, meta: dict, now: float) -> dict | None:
    import board_handoff
    import grade_every
    import workspace_api as api

    if not isinstance(raw_body, bytes) or not raw_body:
        return None
    saved_at = float(meta["saved_at"])
    max_until = saved_at + MAX_AGE_S[sport]
    hard = min(max_until, float(meta.get("until") or float("inf")))
    if now >= hard:
        return None
    held = api._held_body(sport, raw_body, None)
    graded = grade_every.board_body(sport, held, wait=True)
    body = graded if isinstance(graded, bytes) and graded else held
    lock = board_handoff.first_lock(body, now)
    if lock is not None:
        hard = min(hard, lock)
    if now >= hard:
        return None
    etag, br = srv.compress_br(body, "application/json")
    return {
        "body": body,
        "etag": etag,
        "br": br,
        "saved_at": saved_at,
        "hard": hard,
        "state": board_handoff.state_of(sport),
        "state_at": now,
    }


def _serve(srv, sport: str, kind: str, now: float | None = None) -> dict | None:
    if not on() or sport not in MAX_AGE_S:
        return None
    with _LOCK:
        if sport in _LIVE:
            return None
        cached = _CACHE.get(sport)
    now = time.time() if now is None else float(now)
    import board_handoff
    if cached is not None and now < cached["hard"]:
        if now - cached["state_at"] < 1.0 or cached["state"] == board_handoff.state_of(sport):
            cached["state_at"] = now
            with _LOCK:
                if sport in _LIVE:
                    return None
                STATS["served"] += 1
            return {"body": cached["body"], "etag": cached["etag"], "br": cached["br"]}
    with _sport_lock(sport):
        with _LOCK:
            if sport in _LIVE:
                return None
            cached = _CACHE.get(sport)
        if cached is not None and now < cached["hard"] and cached["state"] == board_handoff.state_of(sport):
            cached["state_at"] = now
            with _LOCK:
                STATS["served"] += 1
            return {"body": cached["body"], "etag": cached["etag"], "br": cached["br"]}
        loaded = _read_disk(sport, kind, now)
        if loaded is None:
            with _LOCK:
                _CACHE.pop(sport, None)
            return None
        saved_at, data = loaded
        try:
            if kind == "major":
                import workspace_sports as ws
                raw_body, meta = ws.build_boot_body(sport, data.get("head"), data.get("view"), data.get("more"), saved_at, now)
            elif kind == "expansion":
                import workspace_expansion as we
                raw_body, meta = we.build_boot_body(sport, data.get("doc"), saved_at, now)
            else:
                import workspace_newsports as wn
                if sport not in wn.enabled():
                    return None
                raw_body, meta = wn.build_boot_body(sport, data.get("doc"), saved_at, now)
            if not raw_body or not meta:
                with _LOCK:
                    _CACHE.pop(sport, None)
                return None
            entry = _finalize(srv, sport, raw_body, meta, now)
        except Exception:  # noqa: BLE001 - fail closed to normal live path
            with _LOCK:
                STATS["errors"] += 1
                _CACHE.pop(sport, None)
            return None
        if entry is None:
            with _LOCK:
                _CACHE.pop(sport, None)
            return None
        with _LOCK:
            if sport in _LIVE:
                return None
            _CACHE[sport] = entry
            STATS["built"] += 1
            STATS["served"] += 1
        return {"body": entry["body"], "etag": entry["etag"], "br": entry["br"]}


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
