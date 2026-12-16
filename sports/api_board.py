"""Prop Grader Sports read endpoints for the member workspace (UI agent). Registered in sports/web.py ROUTES, run in the
sports service process. Every answer is a PRECOMPUTED snapshot file written by the worker (sports/snapshots.py): no
store query, no model work per request - a handler reads bytes from disk once per file change (mtime + size) and
serves them from a bounded in-memory cache.

  GET /api/sports/manifest?league=nba          build time, versions, per-source freshness, counts
  GET /api/sports/slate?league=nba             games, injuries, coverage
  GET /api/sports/board?league=nba[&part=more|view|prices] prop board or direct-book price snapshot
  GET /api/sports/forecast?league=nba&id=fc-.. one forecast record view (the same copy every surface renders)
  GET /api/sports/player?league=nba&id=nba:player:espn:123   Player Workspace
  GET /api/sports/history?league=nba&id=nba:player:espn:123  per-game history with typed record ids
  GET /api/sports/results?league=nba           results ledger (accuracy separate from recorded payouts)

Errors: 400 bad parameter, 404 unknown player / forecast, 503 {"error": "snapshot_not_ready"} before the first build.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from . import snapshots

LEAGUES = ("nba", "nfl")
CACHE_FILES = int(os.environ.get("SPORTS_BOARD_CACHE_FILES", "96"))   # bounded: board/slate/... + recent players
CACHE_BYTES = int(float(os.environ.get("SPORTS_BOARD_CACHE_MB", "48")) * 1_000_000)   # Starter template: 16
_ID = re.compile(r"^(nba|nfl):player:[a-z]+:[A-Za-z0-9._-]{1,40}$")
_FC = re.compile(r"^fc-[0-9a-f]{8,64}$")
_LOCK = threading.Lock()
_FILES = {}                         # path -> (mtime_ns, size, bytes)
_PARSED = {}                        # path -> (mtime_ns, size, obj): parsed snapshot objects (api_board.parsed)
_LOADING = {}                       # path -> Lock: ONE disk read / parse per file change (single flight)


class NotReady(Exception):
    pass


def _path_lock(key):
    with _LOCK:
        lk = _LOADING.get(key)
        if lk is None:
            lk = _LOADING[key] = threading.Lock()
        return lk


def _root():
    return snapshots.snap_root()


def _read(path: Path) -> bytes:
    try:
        st = path.stat()
    except OSError:
        raise NotReady(path.name) from None
    key = str(path)
    with _LOCK:
        hit = _FILES.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
    # single flight: right after a snapshot rewrite every member's request misses at once; one thread reads the file,
    # the others wait for its bytes (was: one full copy of a multi-MB board per concurrent request)
    with _path_lock(key):
        try:
            st = path.stat()
        except OSError:
            raise NotReady(path.name) from None
        with _LOCK:
            hit = _FILES.get(key)
            if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
                return hit[2]
        try:
            data = path.read_bytes()
        except OSError:
            raise NotReady(path.name) from None
        _store(key, st, data)
    return data


def _store(key, st, data):
    with _LOCK:
        total = sum(len(v[2]) for v in _FILES.values())
        if len(_FILES) >= CACHE_FILES or total + len(data) > CACHE_BYTES:
            for k in list(_FILES)[:max(1, len(_FILES) // 3)]:      # oldest inserted first
                total -= len(_FILES.pop(k, (0, 0, b""))[2])
            # sched-sweep-1212 (memory): one third was evicted and the file inserted whatever the total, so the cache
            # could hold well past CACHE_BYTES; now the oldest go until it fits (a single larger file is still kept alone)
            for k in list(_FILES):
                if total + len(data) <= CACHE_BYTES:
                    break
                total -= len(_FILES.pop(k)[2])
        _FILES[key] = (st.st_mtime_ns, st.st_size, data)


def parsed(path: Path, build=None):
    """The JSON object of a snapshot file (optionally transformed by build(obj)), parsed ONCE per file change
    (mtime + size) under a per-file single flight. Raises NotReady when the file does not exist."""
    key = "parsed|" + str(path) + ("|" + build.__name__ if build else "")    # never _read's lock key
    try:
        st = path.stat()
    except OSError:
        raise NotReady(path.name) from None
    with _LOCK:
        hit = _PARSED.get(key)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    with _path_lock(key):
        try:
            st = path.stat()
        except OSError:
            raise NotReady(path.name) from None
        with _LOCK:
            hit = _PARSED.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
        obj = json.loads(_read(path))
        if build is not None:
            obj = build(obj)
        with _LOCK:
            _PARSED[key] = (st.st_mtime_ns, st.st_size, obj)
        return obj


def _league(req):
    lg = (req.query.get("league") or "").lower()
    if lg not in LEAGUES:
        return None
    return lg


def _serve(path):
    try:
        return 200, _read(path), "application/json"
    except NotReady:
        return 503, {"error": "snapshot_not_ready"}


def _simple(name):
    def fn(req):
        lg = _league(req)
        if not lg:
            return 400, {"error": "league must be nba or nfl"}
        return _serve(_root() / lg / name)
    fn.__name__ = name.split(".")[0]
    return fn


manifest = _simple("manifest.json")
slate = _simple("slate.json")
results = _simple("results.json")


def board(req):
    lg = _league(req)
    if not lg:
        return 400, {"error": "league must be nba or nfl"}
    part = req.query.get("part") or "primary"
    if part == "prices":
        from .books import live_prices
        if not live_prices.enabled():
            return 503, {"error": "snapshot_not_ready"}
        return _serve(_root() / lg / live_prices.FILE)
    if part == "inventory":
        from . import listed, pp_slate
        root = pp_slate.location().parent
        original = listed.response(root, lg)
        try:
            # Only prebuilt optional form summaries. No member-time model work.
            from history_point import paired
            return paired.include(original, root, lg, _read)
        except Exception:
            return original
    files = {"primary": "board.json", "more": "board_more.json", "view": "board_view.json"}
    if part not in files:
        return 400, {"error": "part must be primary, more, view or prices"}
    response = _serve(_root() / lg / files[part])
    if lg == "nba" and req.query.get("part") == "primary" and response[0] == 200:
        try:
            from . import nba_starter_wire
            return 200, nba_starter_wire.include(response[1]), response[2]
        except Exception:
            pass  # The optional handoff must never interrupt the prebuilt board.
    return response


def _player_file(req, folder):
    lg = _league(req)
    if not lg:
        return 400, {"error": "league must be nba or nfl"}
    pid = req.query.get("id") or ""
    if not _ID.match(pid) or not pid.startswith(lg + ":"):
        return 400, {"error": "id must be a player id of this league"}
    path = _root() / lg / folder / f"{snapshots.safe_name(pid)}.json"
    if not path.exists():
        if not (_root() / lg / "manifest.json").exists():
            return 503, {"error": "snapshot_not_ready"}
        return 404, {"error": "player_not_on_board"}
    return _serve(path)


def player(req):
    return _player_file(req, "players")


def history(req):
    return _player_file(req, "history")


def forecast(req):
    lg = _league(req)
    if not lg:
        return 400, {"error": "league must be nba or nfl"}
    fid = req.query.get("id") or ""
    if not _FC.match(fid):
        return 400, {"error": "id must be a forecast id"}
    try:
        obj = parsed(_root() / lg / "forecasts.json")
    except NotReady:
        return 503, {"error": "snapshot_not_ready"}
    f = (obj.get("forecasts") or {}).get(fid)
    if f is None:
        return 404, {"error": "forecast_not_on_board"}
    return 200, {"version": obj.get("version"), "built_at": obj.get("built_at"), "forecast": f}


def cache_info():
    with _LOCK:
        return {"files": len(_FILES), "bytes": sum(len(v[2]) for v in _FILES.values()), "max_files": CACHE_FILES,
                "max_bytes": CACHE_BYTES, "pid": os.getpid()}
